"""Unit tests for domain models, invariants, errors, ports, and starter defaults."""

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError as PydanticValidationError

from src.domain import (
    AlertLevel,
    Alignment,
    AppEnvSettings,
    AppSettings,
    AudioChunk,
    AudioSourcePort,
    BackupError,
    BackupPayload,
    ConfigStorePort,
    ConflictChoice,
    DictationControllerPort,
    DomainError,
    EngineProfile,
    FormattingState,
    GlossaryEntry,
    ImportConflict,
    ImportPreview,
    LastInsertionRef,
    LayoutPreset,
    MicDisconnectedError,
    MicUnavailableError,
    ModelLoadError,
    PauseReason,
    ProcessedOutput,
    SafetyAlert,
    ScriptKind,
    SessionState,
    SpeechTranscriberPort,
    StoreCorruptError,
    StudioViewPort,
    TextProcessorPort,
    TextSpan,
    UndoConflictError,
    ValidationError,
    VoiceCommand,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
    WordSelectionError,
    WordTargetPort,
)
from tests.conftest import (
    FakeAudioSource,
    FakeConfigStore,
    FakeDictationController,
    FakeSpeechTranscriber,
    FakeStudioView,
    FakeTextProcessor,
    FakeWordTarget,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DOMAIN_DIR = _REPO_ROOT / "src" / "domain"
_EXPECTED_PRESET_NAMES = {"Legal Petition", "Affidavit", "Court Notice"}
_SAMPLE_PCM_LEN = 160
_SAMPLE_DURATION_MS = 10
_SAMPLE_SEQ_ID = 7
_SAMPLE_END_POS = 12


def test_audio_chunk_valid_and_frozen() -> None:
    """AudioChunk accepts 1-D float32 PCM and enforces frozen immutability."""
    pcm = np.zeros(_SAMPLE_PCM_LEN, dtype=np.float32)
    chunk = AudioChunk(
        pcm=pcm,
        duration_ms=_SAMPLE_DURATION_MS,
        is_pause_isolated=True,
        is_forced_split=False,
        seq_id=_SAMPLE_SEQ_ID,
    )
    assert chunk.duration_ms == _SAMPLE_DURATION_MS
    assert chunk.seq_id == _SAMPLE_SEQ_ID
    assert chunk.is_pause_isolated is True
    assert chunk.is_forced_split is False
    with pytest.raises(FrozenInstanceError):
        chunk.seq_id = 99  # type: ignore[misc]


@pytest.mark.parametrize(
    ("kwargs", "expected_msg"),
    [
        (
            {
                "pcm": np.zeros(_SAMPLE_PCM_LEN, dtype=np.float32),
                "duration_ms": -1,
                "is_pause_isolated": False,
                "is_forced_split": False,
                "seq_id": 0,
            },
            "duration_ms must be non-negative",
        ),
        (
            {
                "pcm": np.zeros(_SAMPLE_PCM_LEN, dtype=np.float32),
                "duration_ms": 0,
                "is_pause_isolated": False,
                "is_forced_split": False,
                "seq_id": -1,
            },
            "seq_id must be non-negative",
        ),
        (
            {
                "pcm": np.zeros((2, _SAMPLE_PCM_LEN), dtype=np.float32),
                "duration_ms": 10,
                "is_pause_isolated": False,
                "is_forced_split": False,
                "seq_id": 0,
            },
            "1-D mono",
        ),
        (
            {
                "pcm": np.zeros(_SAMPLE_PCM_LEN, dtype=np.float64),  # type: ignore[arg-type]
                "duration_ms": 10,
                "is_pause_isolated": False,
                "is_forced_split": False,
                "seq_id": 0,
            },
            "float32",
        ),
    ],
)
def test_audio_chunk_rejects_invalid_invariants(
    kwargs: dict[str, object], expected_msg: str
) -> None:
    """AudioChunk rejects negative counters, multi-dimensional arrays, and non-float32 PCM."""
    with pytest.raises(ValueError, match=expected_msg):
        AudioChunk(**kwargs)  # type: ignore[arg-type]


def test_last_insertion_ref_valid_and_frozen() -> None:
    """LastInsertionRef preserves valid Word range invariants and immutability."""
    ref = LastInsertionRef(
        doc_id="doc-1",
        start_pos=0,
        end_pos=_SAMPLE_END_POS,
        expected_text="ഹർജി",
    )
    assert ref.has_trailing_toolbar is False
    assert ref.end_pos == _SAMPLE_END_POS
    with pytest.raises(FrozenInstanceError):
        ref.end_pos = 0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("doc_id", "start_pos", "end_pos", "expected_msg"),
    [
        ("", 0, 5, "doc_id must be non-empty"),
        ("doc-1", -1, 5, "Invalid Word range"),
        ("doc-1", 10, 5, "Invalid Word range"),
    ],
)
def test_last_insertion_ref_rejects_invalid_invariants(
    doc_id: str, start_pos: int, end_pos: int, expected_msg: str
) -> None:
    """LastInsertionRef rejects empty doc_id, negative start, or inverted range."""
    with pytest.raises(ValueError, match=expected_msg):
        LastInsertionRef(doc_id=doc_id, start_pos=start_pos, end_pos=end_pos, expected_text="x")


def test_pydantic_models_forbid_extra_and_freeze() -> None:
    """All domain Pydantic models enforce extra='forbid' and frozen=True."""
    span = TextSpan(text="ഹർജി", script=ScriptKind.MALAYALAM)
    processed = ProcessedOutput(spans=[span], commands=[VoiceCommand.FULL_STOP])
    fmt = FormattingState()
    preset = LayoutPreset(id="p1", name="Test", formatting=fmt)
    glossary = GlossaryEntry(id="g1", canonical="CrPC", spoken_variants=["C R P C"], script="en")
    backup = BackupPayload(exported_at_utc="2026-01-01T00:00:00Z", presets=[preset], glossary=[])
    conflict = ImportConflict(key="crpc", kind="glossary", name="CrPC", existing="a", incoming="b")
    preview = ImportPreview(payload=backup, new_presets=1, new_glossary=0, conflicts=[conflict])
    settings = AppSettings()
    alert = SafetyAlert(
        level=AlertLevel.WARNING,
        code="focus_lost",
        message="Paused",
        pause_reason=PauseReason.THIRD_PARTY_FOCUS,
    )

    instances = [span, processed, fmt, preset, glossary, backup, conflict, preview, settings, alert]
    for model_obj in instances:
        with pytest.raises(PydanticValidationError):
            type(model_obj).model_validate({**model_obj.model_dump(), "unexpected_field": 1})
        first_field = next(iter(type(model_obj).model_fields))
        with pytest.raises(PydanticValidationError):
            setattr(model_obj, first_field, getattr(model_obj, first_field))


def test_pydantic_numeric_bounds_enforced() -> None:
    """FormattingState, LayoutPreset, and AppSettings reject invalid numeric bounds."""
    with pytest.raises(PydanticValidationError):
        FormattingState(font_size_pt=0)
    with pytest.raises(PydanticValidationError):
        LayoutPreset(id="p", name="P", formatting=FormattingState(), margin_left_in=-0.1)
    with pytest.raises(PydanticValidationError):
        LayoutPreset(id="p", name="P", formatting=FormattingState(), line_spacing=0)
    with pytest.raises(PydanticValidationError):
        AppSettings(cpu_threads=0)


def test_app_settings_input_device_name_normalization_and_backup_exclusion() -> None:
    """AppSettings.input_device_name normalizes blank strings to None and is absent from backups."""
    assert AppSettings().input_device_name is None
    assert AppSettings(input_device_name="").input_device_name is None
    assert AppSettings(input_device_name="   \t ").input_device_name is None
    assert AppSettings(input_device_name="  USB Headset Mic  ").input_device_name == (
        "USB Headset Mic"
    )
    assert "input_device_name" not in BackupPayload.model_fields


def test_app_env_settings_normalization_and_directory_resolution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AppEnvSettings normalizes MLDS_* overrides and resolves data/models paths."""
    monkeypatch.setenv("MLDS_DATA_DIR", "   ")
    monkeypatch.setenv("MLDS_MODELS_DIR", "")
    monkeypatch.setenv("MLDS_LOG_LEVEL", "  debug ")
    local_app = tmp_path / "LocalApp"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))

    env = AppEnvSettings()
    assert env.data_dir is None
    assert env.models_dir is None
    assert env.log_level == "DEBUG"
    assert env.resolve_data_dir() == local_app / "MalayalamLegalDictation" / "data"
    assert env.resolve_models_dir() == local_app / "MalayalamLegalDictation" / "models"
    app_dir = tmp_path / "app_bundle"
    assert env.resolve_models_dir(app_dir=app_dir) == app_dir / "models"

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("MLDS_LOG_LEVEL", "   ")
    fallback_env = AppEnvSettings(data_dir=tmp_path / "d", models_dir=tmp_path / "m")
    assert fallback_env.log_level == "INFO"
    assert fallback_env.resolve_data_dir() == tmp_path / "d"
    assert fallback_env.resolve_models_dir() == tmp_path / "m"

    no_local_env = AppEnvSettings()
    assert no_local_env.resolve_data_dir().parts[-2:] == ("MalayalamLegalDictation", "data")
    assert no_local_env.resolve_models_dir().parts[-2:] == ("MalayalamLegalDictation", "models")


def test_env_example_and_gitattributes_cover_all_settings_and_eol() -> None:
    """Verify .env.example documents all MLDS_* keys and .gitattributes enforces LF on *.sh."""
    env_example = (_REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for field_name in AppEnvSettings.model_fields:
        expected_key = f"MLDS_{field_name.upper()}="
        assert expected_key in env_example

    gitattributes = (_REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in gitattributes


def test_voice_command_excludes_undo_and_enums_match_contract() -> None:
    """VoiceCommand excludes 'undo' and core enums expose expected members."""
    assert "undo" not in {cmd.value for cmd in VoiceCommand}
    assert Alignment.JUSTIFY.value == "justify"
    assert ConflictChoice.UPDATE.value == "update"
    assert EngineProfile.FAST_LOW_RAM.value == "fast_low_ram"
    assert SessionState.LISTENING.value == "listening"


def test_domain_errors_carry_codes_and_user_messages() -> None:
    """DomainError hierarchy preserves default and overridden codes and user messages."""
    error_classes = [
        DomainError,
        MicUnavailableError,
        MicDisconnectedError,
        ModelLoadError,
        WordFocusError,
        WordReadOnlyError,
        WordDialogError,
        WordSelectionError,
        UndoConflictError,
        ValidationError,
        StoreCorruptError,
        BackupError,
    ]
    for err_cls in error_classes:
        err = err_cls("Readable user message")
        assert err.code == err_cls.default_code
        assert err.user_message == "Readable user message"
        custom = err_cls("Custom", code="custom_code")
        assert custom.code == "custom_code"


def test_starter_defaults_validate(
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """Starter JSON defaults validate and include required presets and bilingual terms."""
    assert {p.name for p in starter_presets} >= _EXPECTED_PRESET_NAMES
    assert all(p.is_builtin for p in starter_presets)
    assert any(g.script == "ml" and g.spoken_variants for g in starter_glossary)
    assert any(g.script == "en" and g.spoken_variants for g in starter_glossary)


def test_conftest_pipeline_fakes_match_protocols(
    fake_audio_source: FakeAudioSource,
    fake_transcriber: FakeSpeechTranscriber,
    fake_text_processor: FakeTextProcessor,
    fake_word_target: FakeWordTarget,
) -> None:
    """All pipeline fakes in conftest satisfy their runtime-checkable domain Protocols."""
    assert isinstance(fake_audio_source, AudioSourcePort)
    assert isinstance(fake_transcriber, SpeechTranscriberPort)
    assert isinstance(fake_text_processor, TextProcessorPort)
    assert isinstance(fake_word_target, WordTargetPort)


def test_conftest_studio_fakes_match_protocols(
    fake_config_store: FakeConfigStore,
    fake_studio_view: FakeStudioView,
    fake_controller: FakeDictationController,
) -> None:
    """All studio fakes in conftest satisfy their runtime-checkable domain Protocols."""
    assert isinstance(fake_config_store, ConfigStorePort)
    assert isinstance(fake_studio_view, StudioViewPort)
    assert isinstance(fake_controller, DictationControllerPort)


def test_domain_package_contains_zero_io_calls() -> None:
    """src/domain/ must stay pure with zero file, network, or hardware I/O."""
    forbidden_imports = {"urllib", "requests", "httpx", "socket", "sounddevice", "win32com"}
    forbidden_calls = {"open", "read_text", "write_text", "read_bytes", "write_bytes"}

    for py_file in _DOMAIN_DIR.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_imports
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in forbidden_calls
