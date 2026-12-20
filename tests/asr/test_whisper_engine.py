"""Unit and scenario tests for OfflineWhisperEngine (S-01, S-10, S-12, G-01, G-L1, G-M3)."""

import logging
import socket
import unicodedata
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from src.asr.profile_catalog import REQUIRED_MODEL_FILES, get_profile_spec
from src.asr.whisper_engine import OfflineWhisperEngine, _fit_hotwords_to_budget
from src.domain.enums import EngineProfile
from src.domain.errors import ModelLoadError
from src.domain.models import AudioChunk, GlossaryEntry

MAX_HOTWORDS = 60
EXTRA_GLOSSARY_TERMS = 75
FAST_LOW_RAM_BEAM_SIZE = 2
BALANCED_BEAM_SIZE = 1
DEFAULT_THREADS = 4
SAMPLE_RATE_HZ = 16000
TOKEN_BUDGET = 180
EXPECTED_RETRY_CALLS = 2


@dataclass(frozen=True)
class _FakeSegment:
    text: str


class _StubWhisperModel:
    """In-RAM stub implementing faster-whisper's transcribe surface."""

    def __init__(
        self,
        segments: list[_FakeSegment] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._segments = segments if segments is not None else [_FakeSegment("ഹർജി")]
        self._error = error
        self.calls: list[tuple[NDArray[np.float32], dict[str, Any]]] = []

    def transcribe(
        self,
        audio: NDArray[np.float32],
        **kwargs: object,
    ) -> tuple[list[_FakeSegment], object]:
        self.calls.append((audio, dict(kwargs)))
        if self._error is not None:
            raise self._error
        return self._segments, object()


def _create_valid_model_dir(models_dir: Path, profile: EngineProfile) -> Path:
    spec = get_profile_spec(profile)
    target = models_dir / spec.dirname
    target.mkdir(parents=True, exist_ok=True)
    for name in (*REQUIRED_MODEL_FILES, "vocabulary.json"):
        (target / name).write_text("stub-weight-data", encoding="utf-8")
    return target


def _make_chunk(seq_id: int = 1, duration_ms: int = 1200, *, empty: bool = False) -> AudioChunk:
    samples = 0 if empty else int(SAMPLE_RATE_HZ * (duration_ms / 1000.0))
    pcm = (
        np.zeros(samples, dtype=np.float32)
        if samples == 0
        else np.full(samples, 0.05, dtype=np.float32)
    )
    return AudioChunk(
        pcm=pcm,
        duration_ms=0 if empty else duration_ms,
        is_pause_isolated=False,
        is_forced_split=False,
        seq_id=seq_id,
    )


def _snapshot_tree(root: Path) -> dict[Path, tuple[int, int]]:
    return {
        p: (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_default_factory_initializes_whisper_model_local_files_only_int8(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default factory must pass local_files_only=True, device=cpu, compute_type=int8."""
    model_dir = _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    captured: list[tuple[tuple[object, ...], dict[str, object]]] = []
    stub_model = _StubWhisperModel()

    def _fake_whisper_ctor(*args: object, **kwargs: object) -> _StubWhisperModel:
        captured.append((args, dict(kwargs)))
        return stub_model

    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: 0)
    monkeypatch.setattr("src.asr.whisper_engine.WhisperModel", _fake_whisper_ctor)
    engine = OfflineWhisperEngine(tmp_path)
    engine.load_profile(EngineProfile.BALANCED, cpu_threads=DEFAULT_THREADS)

    assert engine.models_dir == tmp_path
    assert engine.is_loaded is True
    assert engine.active_spec is not None
    assert engine.active_spec.profile == EngineProfile.BALANCED
    assert len(captured) == 1
    args, kwargs = captured[0]
    assert args == (str(model_dir),)
    assert kwargs == {
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": DEFAULT_THREADS,
        "local_files_only": True,
    }


def test_load_profile_missing_dir_raises_plain_word_model_load_error(tmp_path: Path) -> None:
    """Missing local model folder must raise plain-word ModelLoadError without crash."""
    engine = OfflineWhisperEngine(tmp_path)

    with pytest.raises(ModelLoadError) as exc_info:
        engine.load_profile(EngineProfile.BALANCED)

    assert exc_info.value.code == "model_missing"
    assert "not found locally" in exc_info.value.user_message.lower()
    assert engine.is_loaded is False
    assert engine.active_spec is None


def test_load_profile_incomplete_dir_raises_corrupt_model_load_error(tmp_path: Path) -> None:
    """Missing required files in model dir must raise ModelLoadError(code='model_corrupt')."""
    spec = get_profile_spec(EngineProfile.FAST_LOW_RAM)
    model_dir = tmp_path / spec.dirname
    model_dir.mkdir(parents=True)
    (model_dir / "config.json").write_text("{}", encoding="utf-8")

    engine = OfflineWhisperEngine(tmp_path)
    with pytest.raises(ModelLoadError) as exc_info:
        engine.load_profile(EngineProfile.FAST_LOW_RAM)

    assert exc_info.value.code == "model_corrupt"
    assert "model.bin" in exc_info.value.user_message


def test_load_profile_invalid_cpu_threads_raises_model_load_error(tmp_path: Path) -> None:
    """Thread counts below 1 must raise ModelLoadError(code='invalid_cpu_threads')."""
    engine = OfflineWhisperEngine(tmp_path)

    with pytest.raises(ModelLoadError) as exc_info:
        engine.load_profile(EngineProfile.BALANCED, cpu_threads=0)

    assert exc_info.value.code == "invalid_cpu_threads"


def test_load_profile_factory_failure_wraps_into_model_load_error(tmp_path: Path) -> None:
    """Runtime errors from CTranslate2 loading must wrap into plain-word ModelLoadError."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)

    def _broken_factory(_dir: Path, _spec: object, _threads: int) -> _StubWhisperModel:
        raise RuntimeError("corrupt binary header")

    engine = OfflineWhisperEngine(tmp_path, model_factory=_broken_factory)
    with pytest.raises(ModelLoadError) as exc_info:
        engine.load_profile(EngineProfile.BALANCED)

    assert exc_info.value.code == "model_corrupt"
    assert "missing or damaged" in exc_info.value.user_message.lower()
    assert engine.is_loaded is False


def test_load_profile_factory_model_load_error_propagates(tmp_path: Path) -> None:
    """Explicit ModelLoadError from factory must propagate unchanged."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)

    def _model_error_factory(_dir: Path, _spec: object, _threads: int) -> _StubWhisperModel:
        raise ModelLoadError("bad model", code="custom_load_err")

    engine = OfflineWhisperEngine(tmp_path, model_factory=_model_error_factory)
    with pytest.raises(ModelLoadError) as exc_info:
        engine.load_profile(EngineProfile.BALANCED)

    assert exc_info.value.code == "custom_load_err"


def test_update_bias_caps_at_60_deduplicates_and_normalizes_nfc(tmp_path: Path) -> None:
    """update_bias must deduplicate, skip blanks, normalize NFC, and cap at 60 terms."""
    engine = OfflineWhisperEngine(tmp_path)
    nfd_term = unicodedata.normalize("NFD", "ഹർജി")
    entries = [
        GlossaryEntry(id="blank", canonical="   ", script="en"),
        GlossaryEntry(id="nfd", canonical=nfd_term, script="ml"),
        GlossaryEntry(id="dup", canonical="ഹർജി", script="ml"),
        *[
            GlossaryEntry(id=f"term-{i}", canonical=f"LegalTerm{i}", script="en")
            for i in range(EXTRA_GLOSSARY_TERMS)
        ],
    ]

    engine.update_bias(entries)

    assert engine.hotwords is not None
    selected = engine.hotwords.split(", ")
    assert len(selected) == MAX_HOTWORDS
    assert selected[0] == "ഹർജി"
    assert unicodedata.is_normalized("NFC", selected[0])
    assert selected[1] == "LegalTerm0"
    assert selected[-1] == "LegalTerm58"

    engine.update_bias([])
    assert engine.hotwords is None


def test_transcribe_before_load_raises_model_not_loaded(tmp_path: Path) -> None:
    """Calling transcribe before load_profile must raise ModelLoadError."""
    engine = OfflineWhisperEngine(tmp_path)

    with pytest.raises(ModelLoadError) as exc_info:
        engine.transcribe(_make_chunk())

    assert exc_info.value.code == "model_not_loaded"


def test_transcribe_empty_pcm_returns_empty_without_invoking_model(tmp_path: Path) -> None:
    """Empty AudioChunk must return empty string without calling Whisper."""
    _create_valid_model_dir(tmp_path, EngineProfile.FAST_LOW_RAM)
    stub_model = _StubWhisperModel()
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.FAST_LOW_RAM)

    result = engine.transcribe(_make_chunk(empty=True))

    assert result == ""
    assert stub_model.calls == []


def test_transcribe_passes_required_flags_and_normalizes_nfc(tmp_path: Path) -> None:
    """transcribe must pass required ASR flags, contiguous PCM, and normalize output to NFC."""
    _create_valid_model_dir(tmp_path, EngineProfile.FAST_LOW_RAM)
    nfd_ml = unicodedata.normalize("NFD", "ബഹുമാനപ്പെട്ട കോടതി")
    stub_model = _StubWhisperModel(
        segments=[_FakeSegment(f"  {nfd_ml}  "), _FakeSegment("   "), _FakeSegment("Writ Petition")]
    )
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.FAST_LOW_RAM)
    engine.update_bias([GlossaryEntry(id="g1", canonical="Writ Petition", script="en")])

    non_contiguous = np.linspace(-0.2, 0.2, 1600, dtype=np.float32)[::2]
    chunk = AudioChunk(
        pcm=non_contiguous,
        duration_ms=50,
        is_pause_isolated=True,
        is_forced_split=False,
        seq_id=7,
    )
    text = engine.transcribe(chunk)

    assert text == "ബഹുമാനപ്പെട്ട കോടതി Writ Petition"
    assert unicodedata.is_normalized("NFC", text)
    passed_audio, kwargs = stub_model.calls[0]
    assert passed_audio.flags["C_CONTIGUOUS"]
    assert passed_audio.dtype == np.float32
    assert kwargs["language"] == "ml"
    assert kwargs["beam_size"] == FAST_LOW_RAM_BEAM_SIZE
    assert kwargs["vad_filter"] is False
    assert kwargs["condition_on_previous_text"] is False
    assert kwargs["prefix"] is None
    assert kwargs["hotwords"] == "Writ Petition"
    assert kwargs["initial_prompt"] == get_profile_spec(EngineProfile.FAST_LOW_RAM).initial_prompt


def test_transcribe_runtime_error_raises_transcription_failed(tmp_path: Path) -> None:
    """Unexpected inference errors must surface as plain-word ModelLoadError."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    stub_model = _StubWhisperModel(error=OSError("decoder failed"))
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.BALANCED)

    with pytest.raises(ModelLoadError) as exc_info:
        engine.transcribe(_make_chunk())

    assert exc_info.value.code == "transcription_failed"


def test_transcribe_model_load_error_propagates(tmp_path: Path) -> None:
    """ModelLoadError raised inside model.transcribe must propagate unchanged."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    stub_model = _StubWhisperModel(error=ModelLoadError("halt", code="inner_model_err"))
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.BALANCED)

    with pytest.raises(ModelLoadError) as exc_info:
        engine.transcribe(_make_chunk())

    assert exc_info.value.code == "inner_model_err"


def test_s01_mixed_malayalam_english_dictation_with_starter_glossary(
    tmp_path: Path,
    starter_glossary: list[GlossaryEntry],
) -> None:
    """S-01: Adv. Krishnan Nair dictates mixed ML+EN Writ Petition with glossary hotwords."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    expected = (
        "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന Writ Petition പ്രകാരം "
        "Section 482 CrPC അനുസരിച്ച് comma Interim Stay ആവശ്യപ്പെട്ടുകൊണ്ടുള്ള Affidavit ആണിത്"
    )
    stub_model = _StubWhisperModel(segments=[_FakeSegment(expected)])
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)

    engine.load_profile(EngineProfile.BALANCED, cpu_threads=DEFAULT_THREADS)
    engine.update_bias(starter_glossary)
    output = engine.transcribe(_make_chunk(seq_id=1, duration_ms=2400))

    assert output == expected
    assert engine.hotwords is not None
    for term in ("CrPC", "Writ Petition", "Affidavit", "Interim Stay", "ഹർജി"):
        assert term in engine.hotwords
    _, kwargs = stub_model.calls[0]
    assert kwargs["language"] == "ml"
    assert kwargs["beam_size"] == BALANCED_BEAM_SIZE
    assert kwargs["vad_filter"] is False
    assert kwargs["condition_on_previous_text"] is False


def test_s10_offline_engine_zero_network_calls_even_when_network_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S-10: OfflineWhisperEngine makes zero outbound network calls even offline."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    stub_model = _StubWhisperModel(segments=[_FakeSegment("കോടതി ഹർജി")])

    def _deny_network(*_args: object, **_kwargs: object) -> object:
        raise OSError("Network is disabled in offline mode")

    monkeypatch.setattr(socket, "create_connection", _deny_network)
    monkeypatch.setattr(urllib.request, "urlopen", _deny_network)
    monkeypatch.setattr("src.asr.whisper_engine.WhisperModel", lambda *_a, **_kw: stub_model)

    engine = OfflineWhisperEngine(tmp_path)
    engine.load_profile(EngineProfile.BALANCED)
    assert engine.transcribe(_make_chunk()) == "കോടതി ഹർജി"

    missing_root = tmp_path / "no_weights"
    missing_engine = OfflineWhisperEngine(missing_root)
    with pytest.raises(ModelLoadError) as exc_info:
        missing_engine.load_profile(EngineProfile.FAST_LOW_RAM)
    assert exc_info.value.code == "model_missing"


def test_s12_offline_engine_writes_zero_audio_or_transcript_to_disk_or_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """S-12: Confidential dictation must leave zero audio/transcript traces on disk or logs."""
    models_root = tmp_path / "models"
    _create_valid_model_dir(models_root, EngineProfile.BALANCED)
    confidential = "Client Mathew Joseph Crime No. 88/2026 പ്രതിക്ക് ജാമ്യം അനുവദിക്കണം"
    stub_model = _StubWhisperModel(segments=[_FakeSegment(confidential)])
    before_files = _snapshot_tree(tmp_path)

    with caplog.at_level(logging.DEBUG, logger="src.asr.whisper_engine"):
        engine = OfflineWhisperEngine(models_root, model_factory=lambda *_: stub_model)
        engine.load_profile(EngineProfile.BALANCED)
        engine.update_bias([GlossaryEntry(id="g1", canonical="Bail", script="en")])
        result = engine.transcribe(_make_chunk(seq_id=42, duration_ms=1800))

    after_files = _snapshot_tree(tmp_path)
    assert result == confidential
    assert after_files == before_files
    joined_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "Mathew Joseph" not in joined_logs
    assert "88/2026" not in joined_logs
    assert "ജാമ്യം" not in joined_logs


class _FakeTokenizer:
    """Deterministic char-per-token stub for _fit_hotwords_to_budget tests."""

    def encode(self, text: str) -> list[int]:
        return list(range(len(text)))


def test_fit_hotwords_to_budget_trims_overflowing_terms_and_checks_prompt() -> None:
    """_fit_hotwords_to_budget must drop trailing terms until prompt + hotwords <= 180."""
    model_with_tok = type("TokModel", (), {"hf_tokenizer": _FakeTokenizer()})()

    assert _fit_hotwords_to_budget(model_with_tok, "prompt", None) is None
    assert _fit_hotwords_to_budget(model_with_tok, "x" * (TOKEN_BUDGET + 1), "CrPC, BNS") is None

    prompt = "p" * 100
    hotwords = ", ".join(f"Term{i:02d}" for i in range(20))
    fitted = _fit_hotwords_to_budget(model_with_tok, prompt, hotwords)
    assert fitted is not None
    assert len(prompt) + len(fitted) <= TOKEN_BUDGET
    assert fitted.startswith("Term00")
    assert "Term19" not in fitted


def test_transcribe_retries_once_without_prompt_on_448_position_encoding_error(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """448-position RuntimeError triggers one retry without prompt/hotwords, then fails."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    calls: list[dict[str, object]] = []

    class _RetryModel:
        def transcribe(
            self, _audio: NDArray[np.float32], **kwargs: object
        ) -> tuple[list[_FakeSegment], object]:
            calls.append(dict(kwargs))
            if len(calls) == 1:
                raise RuntimeError(
                    "No position encodings are defined for positions >= 448, but got position 448"
                )
            return [_FakeSegment("ഹർജി")], object()

    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: _RetryModel())
    engine.load_profile(EngineProfile.BALANCED)
    engine.update_bias([GlossaryEntry(id="g1", canonical="CrPC", script="en")])

    with caplog.at_level(logging.WARNING, logger="src.asr.whisper_engine"):
        text = engine.transcribe(_make_chunk(seq_id=9))

    assert text == "ഹർജി"
    assert len(calls) == EXPECTED_RETRY_CALLS
    assert calls[0]["initial_prompt"] is not None
    assert calls[0]["hotwords"] == "CrPC"
    assert calls[1]["initial_prompt"] is None
    assert calls[1]["hotwords"] is None
    assert any("asr_prompt_budget_fallback seq_id=9" in r.getMessage() for r in caplog.records)

    always_448 = _StubWhisperModel(
        error=RuntimeError("No position encodings are defined for positions >= 448")
    )
    failing_engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: always_448)
    failing_engine.load_profile(EngineProfile.BALANCED)
    with pytest.raises(ModelLoadError) as exc_info:
        failing_engine.transcribe(_make_chunk(seq_id=10))
    assert exc_info.value.code == "transcription_failed"
    assert len(always_448.calls) == EXPECTED_RETRY_CALLS


def test_transcribe_passes_deterministic_flags_and_filters_hallucinated_segments(
    tmp_path: Path,
) -> None:
    """transcribe disables temperature fallback and strips degenerate/foreign-script output."""

    @dataclass(frozen=True)
    class _RichSegment:
        text: str
        no_speech_prob: float = 0.0
        compression_ratio: float = 1.1
        avg_logprob: float = -0.3

    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    stub_model = _StubWhisperModel(
        segments=[
            _RichSegment("കുകുചുചു", compression_ratio=4.2),  # type: ignore[list-item]
            _RichSegment("ഹർജി", no_speech_prob=0.85),  # type: ignore[list-item]
            _RichSegment("noise", avg_logprob=-1.8),  # type: ignore[list-item]
            _RichSegment("കോടതി\ufffd 갔了喔 High Court ₹500"),  # type: ignore[list-item]
        ]
    )
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.BALANCED)

    output = engine.transcribe(_make_chunk(seq_id=12))

    assert output == "കോടതി High Court ₹500"
    _, kwargs = stub_model.calls[0]
    assert kwargs["temperature"] == 0.0
    assert kwargs["without_timestamps"] is True
    assert kwargs["suppress_blank"] is True
    assert kwargs["max_new_tokens"] > 0
