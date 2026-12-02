"""Comprehensive M2 readiness E2E tests (S-06, S-10, S-11, S-12, G-03..G-M5)."""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
import time
import tracemalloc
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import TypeAdapter
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QAbstractButton, QApplication, QFileDialog, QLabel, QWidget
from pytestqt.qtbot import QtBot

from scripts import build_exe
from src.app.container import AppContainer, AppFactories, build_container
from src.asr.profile_catalog import REQUIRED_MODEL_FILES, get_profile_spec
from src.asr.whisper_engine import OfflineWhisperEngine
from src.audio.vad_segmenter import VadSegmenter
from src.dictation.coordinator import DictationCoordinator
from src.domain.constants import (
    AUDIO_SAMPLE_RATE_HZ,
    CHUNK_QUEUE_MAX_SIZE,
    OFFLINE_BADGE_TEXT,
    PHRASE_HARD_SPLIT_MAX_MS,
    PHRASE_HARD_SPLIT_MIN_MS,
    PRE_ROLL_MS,
    VAD_FRAME_SAMPLES,
)
from src.domain.enums import (
    Alignment,
    EngineProfile,
    PauseReason,
    ScriptKind,
    SessionState,
    VoiceCommand,
)
from src.domain.errors import MicDisconnectedError
from src.domain.models import (
    AppEnvSettings,
    AudioChunk,
    FormattingState,
    GlossaryEntry,
    LayoutPreset,
)
from src.nlp import TextGlossaryProcessor
from src.store import JsonConfigGlossaryStore
from src.ui.dialogs.backup_dialog import BackupDialog
from src.ui.dialogs.glossary_dialog import GlossaryDialog
from src.ui.dialogs.presets_dialog import PresetsDialog
from src.ui.studio_window import StudioMainWindow
from src.ui.widgets.formatting_bar import FormattingBar, PresetGlossaryPanel
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.word import Win32FocusGuard, WordComBridge
from tests.conftest import DEFAULTS_DIR
from tests.fakes_pipeline import FakeAudioSource, FakeSpeechTranscriber
from tests.fakes_studio import FakeStudioView
from tests.word.conftest import FakeWin32Backend, FakeWordComClient

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_WAIT_MS = 4000
_DIALOG_ACTION_MS = 25
_FONT_SIZE_13 = 13.0
_MARGIN_LEFT_PT = 108.0
_MARGIN_SIDE_PT = 72.0
_LINE_SPACING_1_5 = 1.5
_FRAME_MS = (VAD_FRAME_SAMPLES * 1000) // AUDIO_SAMPLE_RATE_HZ
_FORTY_FIVE_MIN_MS = 45 * 60 * 1000
_FORTY_MIN_PHRASES = 200
_SILENCE_40S_FRAMES = 40_000 // _FRAME_MS
_SPEECH_15S_FRAMES = (15_000 + _FRAME_MS - 1) // _FRAME_MS
_HARD_SPLIT_DIP_MOD = 150
_HARD_SPLIT_DIP_IDX = 149
_MAX_SOAK_HEAP_BYTES = 8 * 1024 * 1024
_LAG_BURST_COUNT = 5
_LAG_STEP_S = 1.2
_FAST_STEP_S = 0.1
_BASELINE_MAX_WER = 0.15
_BASELINE_MIN_TERM_RETENTION = 0.95
_BASELINE_MAX_MEAN_MS = 2500.0
_BASELINE_MAX_SINGLE_MS = 3000.0
_MIN_FORCED_SPLITS = 2
_SHORT_SPEECH_FRAMES = 18
_PRE_SILENCE_FRAMES = 12
_POST_SILENCE_FRAMES = 13
_NORMAL_SPEECH_FRAMES = 70
_PAUSE_FLUSH_SPEECH_FRAMES = 20
_PAUSE_CHECK_BLOCKS = (10, 30)
_SILENCE_AMP = 0.0005
_SPEECH_AMP = 0.25
_DIP_SPEECH_AMP = 0.12
_SPEECH_THRESHOLD_AMP = 0.1
_SILENT_PROB = 0.05
_SPEECH_PROB = 0.92
_EVAL_SAMPLE_RATE = 16000
_SOAK_BLOCK_FRAMES = (
    _SILENCE_40S_FRAMES
    + _SPEECH_15S_FRAMES
    + _POST_SILENCE_FRAMES
    + _PRE_SILENCE_FRAMES
    + _SHORT_SPEECH_FRAMES
    + _POST_SILENCE_FRAMES
    + _NORMAL_SPEECH_FRAMES
    + _POST_SILENCE_FRAMES
)
_SOAK_BLOCK_MS = _SOAK_BLOCK_FRAMES * _FRAME_MS

_SILENCE_FRAME = np.full(VAD_FRAME_SAMPLES, _SILENCE_AMP, dtype=np.float32)
_SPEECH_FRAME = np.full(VAD_FRAME_SAMPLES, _SPEECH_AMP, dtype=np.float32)
_DIP_SPEECH_FRAME = np.full(VAD_FRAME_SAMPLES, _DIP_SPEECH_AMP, dtype=np.float32)


@dataclass(frozen=True)
class _EvalSegment:
    text: str


@dataclass(frozen=True)
class _IntegratedEvalCase:
    seq_id: int
    duration_ms: int
    is_pause_isolated: bool
    asr_segments: tuple[str, ...]
    expected_text: str
    expected_command: VoiceCommand | None
    required_terms: tuple[str, ...]


class _AmplitudeVadRunner:
    """Zero-allocation OnnxVadRunner classifying pre-allocated silence/speech frames."""

    def __init__(self) -> None:
        self.reset_calls = 0

    def prob(self, frame_512: NDArray[np.float32], sample_rate: int) -> float:
        _ = sample_rate
        return _SPEECH_PROB if float(frame_512[0]) > _SPEECH_THRESHOLD_AMP else _SILENT_PROB

    def reset(self) -> None:
        self.reset_calls += 1


class _StubEvalWhisperModel:
    """Deterministic faster-whisper model stub returning fixture segments by seq_id marker."""

    def __init__(self, cases_by_id: dict[int, _IntegratedEvalCase]) -> None:
        self._cases_by_id = cases_by_id

    def transcribe(
        self, audio: NDArray[np.float32], **kwargs: object
    ) -> tuple[list[_EvalSegment], object]:
        assert kwargs.get("language") == "ml"
        assert kwargs.get("vad_filter") is False
        assert kwargs.get("condition_on_previous_text") is False
        seq_id = round(float(audio[0]) * 1000)
        case = self._cases_by_id[seq_id]
        return [_EvalSegment(text) for text in case.asr_segments], object()


@dataclass
class _HarnessRefs:
    container: AppContainer
    audio: FakeAudioSource
    asr: FakeSpeechTranscriber
    word_com: FakeWordComClient
    window: StudioMainWindow
    header: SessionHeaderWidget
    mic_panel: LiveMicPanel
    fmt_panel: FormattingBar
    preset_panel: PresetGlossaryPanel


@contextmanager
def _default_backup_harness(
    qtbot: QtBot,
    tmp_path: Path,
    *,
    ml_fonts: set[str] | None = None,
    en_fonts: set[str] | None = None,
    asr_override: OfflineWhisperEngine | FakeSpeechTranscriber | None = None,
) -> Iterator[_HarnessRefs]:
    audio = FakeAudioSource()
    asr = asr_override if asr_override is not None else FakeSpeechTranscriber()
    word_com = FakeWordComClient(doc_id="SecondPC.docx::1001")
    bridge = WordComBridge(
        guard=Win32FocusGuard(backend=FakeWin32Backend()),
        installed_ml_fonts=set(ml_fonts or {"Noto Sans Malayalam", "Nirmala UI"}),
        installed_en_fonts=set(en_fonts or {"Times New Roman", "Calibri"}),
        com_client=word_com,
    )
    env = AppEnvSettings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    factories = AppFactories(
        audio=audio,
        asr=asr,
        word=bridge,
        com_init=lambda: None,
        com_uninit=lambda: None,
    )
    container = build_container(env, factories=factories)
    window = container.window
    assert isinstance(window, StudioMainWindow)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    header = window.findChild(SessionHeaderWidget)
    mic_panel = window.findChild(LiveMicPanel)
    fmt_panel = window.findChild(FormattingBar)
    preset_panel = window.findChild(PresetGlossaryPanel)
    assert header is not None
    assert mic_panel is not None
    assert fmt_panel is not None
    assert preset_panel is not None
    try:
        fake_asr = asr if isinstance(asr, FakeSpeechTranscriber) else FakeSpeechTranscriber()
        yield _HarnessRefs(
            container=container,
            audio=audio,
            asr=fake_asr,
            word_com=word_com,
            window=window,
            header=header,
            mic_panel=mic_panel,
            fmt_panel=fmt_panel,
            preset_panel=preset_panel,
        )
    finally:
        window.close()
        container.shutdown()


def _create_second_pc_backup(tmp_path: Path) -> Path:
    pc1_store = JsonConfigGlossaryStore(data_dir=tmp_path / "pc1_data", defaults_dir=DEFAULTS_DIR)
    pc1_store.load_all()
    pc1_store.upsert_preset(
        LayoutPreset(
            id="pc1-hc-writ",
            name="High Court Writ",
            is_builtin=False,
            formatting=FormattingState(
                malayalam_font="Rachana",
                english_font="Times New Roman",
                font_size_pt=_FONT_SIZE_13,
                bold=True,
                alignment=Alignment.JUSTIFY,
            ),
            margin_left_in=1.5,
            margin_right_in=1.0,
            margin_top_in=1.0,
            margin_bottom_in=1.0,
            line_spacing=_LINE_SPACING_1_5,
            heading_numbering_enabled=True,
        )
    )
    pc1_store.upsert_glossary(
        GlossaryEntry(
            id="pc1-locus-standi",
            canonical="locus standi",
            spoken_variants=["ലോകസ് സ്റ്റാൻഡി"],
            script="en",
        )
    )
    pc1_store.upsert_glossary(
        GlossaryEntry(
            id="pc1-writ-appeal",
            canonical="Writ Appeal",
            spoken_variants=["റിട്ട് അപ്പീൽ"],
            script="en",
        )
    )
    backup_path = tmp_path / "legal-studio-backup.json"
    pc1_store.export_backup(backup_path)
    return backup_path


def _token_edit_distance(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r_tok in enumerate(ref, start=1):
        curr = [i]
        for j, h_tok in enumerate(hyp, start=1):
            cost = 0 if r_tok == h_tok else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _write_local_model_files(models_dir: Path, profile: EngineProfile) -> None:
    spec = get_profile_spec(profile)
    target = models_dir / spec.dirname
    target.mkdir(parents=True, exist_ok=True)
    for name in (*REQUIRED_MODEL_FILES, "vocabulary.json"):
        (target / name).write_text("offline-model-stub", encoding="utf-8")


def _emit_chunk_and_wait(qtbot: QtBot, h: _HarnessRefs, seq_id: int, text: str) -> None:
    h.asr.queued_texts.append(text)
    chunk = AudioChunk(
        pcm=np.zeros(AUDIO_SAMPLE_RATE_HZ // 10, dtype=np.float32),
        duration_ms=1000,
        is_pause_isolated=False,
        is_forced_split=False,
        seq_id=seq_id,
    )
    h.audio.emit_chunk(chunk)
    qtbot.waitUntil(
        lambda: h.container.coordinator.queue_depth == 0 and not h.asr.queued_texts,
        timeout=_WAIT_MS,
    )


def _feed_frames(
    segmenter: VadSegmenter, frame: NDArray[np.float32], count: int
) -> list[AudioChunk]:
    emitted: list[AudioChunk] = []
    for _ in range(count):
        if (chunk := segmenter.feed_frame(frame)) is not None:
            emitted.append(chunk)
    return emitted


def _feed_15s_unbroken_speech(segmenter: VadSegmenter) -> tuple[list[AudioChunk], int]:
    emitted: list[AudioChunk] = []
    forced_count = 0
    for idx in range(_SPEECH_15S_FRAMES):
        frame = (
            _DIP_SPEECH_FRAME if idx % _HARD_SPLIT_DIP_MOD == _HARD_SPLIT_DIP_IDX else _SPEECH_FRAME
        )
        if (chunk := segmenter.feed_frame(frame)) is not None:
            if chunk.is_forced_split:
                assert PHRASE_HARD_SPLIT_MIN_MS <= chunk.duration_ms <= PHRASE_HARD_SPLIT_MAX_MS
                forced_count += 1
            emitted.append(chunk)
    emitted.extend(_feed_frames(segmenter, _SILENCE_FRAME, _POST_SILENCE_FRAMES))
    return emitted, forced_count


def _feed_soak_block(
    segmenter: VadSegmenter,
    coordinator: DictationCoordinator,
    asr: FakeSpeechTranscriber,
    block_idx: int,
) -> int:
    """Feed 40s silence + 15s unbroken speech + pause-isolated + normal phrase (~60s)."""
    assert _feed_frames(segmenter, _SILENCE_FRAME, _SILENCE_40S_FRAMES) == []
    assert segmenter.pre_roll_frame_count <= max(1, (PRE_ROLL_MS + _FRAME_MS - 1) // _FRAME_MS)

    emitted_chunks, forced_count = _feed_15s_unbroken_speech(segmenter)
    assert _feed_frames(segmenter, _SILENCE_FRAME, _PRE_SILENCE_FRAMES) == []
    assert _feed_frames(segmenter, _SPEECH_FRAME, _SHORT_SPEECH_FRAMES) == []
    isolated = _feed_frames(segmenter, _SILENCE_FRAME, _POST_SILENCE_FRAMES)
    assert len(isolated) == 1
    assert isolated[0].is_pause_isolated is True
    emitted_chunks.extend(isolated)

    emitted_chunks.extend(_feed_frames(segmenter, _SPEECH_FRAME, _NORMAL_SPEECH_FRAMES))
    emitted_chunks.extend(_feed_frames(segmenter, _SILENCE_FRAME, _POST_SILENCE_FRAMES))

    for chunk in emitted_chunks:
        asr.queued_texts.append("comma" if chunk.is_pause_isolated else f"Phrase {block_idx}")
        coordinator.on_audio_chunk(chunk)
        assert coordinator.queue_depth <= CHUNK_QUEUE_MAX_SIZE
        assert coordinator.process_next_chunk() is True
    return forced_count


@dataclass
class _SoakContext:
    segmenter: VadSegmenter
    audio: FakeAudioSource
    asr: FakeSpeechTranscriber
    bridge: WordComBridge
    view: FakeStudioView
    coordinator: DictationCoordinator
    now_s: list[float]


def _exercise_lag_and_mic_recovery(ctx: _SoakContext) -> None:
    for burst_idx in range(_LAG_BURST_COUNT):
        ctx.now_s[0] += _LAG_STEP_S
        ctx.coordinator.on_audio_chunk(
            AudioChunk(
                pcm=_SPEECH_FRAME,
                duration_ms=1000,
                is_pause_isolated=False,
                is_forced_split=False,
                seq_id=10_000 + burst_idx,
            )
        )
        assert ctx.coordinator.queue_depth <= CHUNK_QUEUE_MAX_SIZE
    assert ctx.coordinator.cpu_lag_active is True
    assert any(flag and depth == CHUNK_QUEUE_MAX_SIZE for flag, depth, _ in ctx.view.cpu_lags)

    while ctx.coordinator.queue_depth > 0:
        ctx.now_s[0] += _FAST_STEP_S
        ctx.asr.queued_texts.append("Lag drained phrase")
        assert ctx.coordinator.process_next_chunk() is True
    assert ctx.coordinator.cpu_lag_active is False
    assert ctx.view.cpu_lags[-1][0] is False

    ctx.audio.emit_error(MicDisconnectedError("USB mic unplugged"))
    assert ctx.coordinator.state == SessionState.PAUSED
    assert ctx.view.state_events[-1][1] is not None
    assert ctx.view.state_events[-1][1].pause_reason == PauseReason.MIC_DISCONNECTED
    assert ctx.bridge.can_undo() is True
    ctx.coordinator.start_or_resume()
    assert ctx.coordinator.state == SessionState.LISTENING

    _feed_frames(ctx.segmenter, _SPEECH_FRAME, _PAUSE_FLUSH_SPEECH_FRAMES)
    ctx.audio.flush_chunk = ctx.segmenter.flush()
    ctx.asr.queued_texts.append("Final stop flush")
    ctx.coordinator.stop()
    assert ctx.coordinator.state == SessionState.STOPPED
    assert ctx.coordinator.queue_depth == 0
    assert ctx.bridge.can_undo() is False


def test_s11_default_backup_dialog_wiring_and_second_pc_preset_import(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S-11: Default build_container wires BackupDialog, refreshes ASR/NLP/UI, and falls back."""
    backup_path = _create_second_pc_backup(tmp_path)
    observed: dict[str, object] = {}

    with _default_backup_harness(
        qtbot,
        tmp_path,
        ml_fonts={"Noto Sans Malayalam", "Nirmala UI"},
        en_fonts={"Times New Roman", "Calibri"},
    ) as h:
        assert h.container.backup_opener is not None
        assert h.window.manage_backup_btn.isEnabled()

        monkeypatch.setattr(
            QFileDialog,
            "getOpenFileName",
            staticmethod(lambda *_a, **_kw: (str(backup_path), "JSON Backup Files (*.json)")),
        )

        def _drive_backup_dialog() -> None:
            dlg = cast(BackupDialog | None, QApplication.activeModalWidget())
            assert isinstance(dlg, BackupDialog)
            qtbot.mouseClick(dlg.select_import_btn, Qt.MouseButton.LeftButton)
            assert dlg.apply_import_btn.isEnabled()
            qtbot.mouseClick(dlg.apply_import_btn, Qt.MouseButton.LeftButton)
            observed["asr_terms"] = {g.canonical for g in h.asr.bias_glossary}
            observed["nlp_alias"] = h.container.nlp.process("ലോകസ് സ്റ്റാൻഡി", False).spans[0].text
            observed["combo_idx"] = h.preset_panel.preset_combo.findText("High Court Writ")
            observed["glossary_label"] = h.preset_panel.glossary_summary_label.text()
            dlg.accept()

        QTimer.singleShot(_DIALOG_ACTION_MS, _drive_backup_dialog)
        qtbot.mouseClick(h.window.manage_backup_btn, Qt.MouseButton.LeftButton)

        assert {"locus standi", "Writ Appeal"}.issubset(cast(set[str], observed["asr_terms"]))
        assert observed["nlp_alias"] == "locus standi"
        assert cast(int, observed["combo_idx"]) >= 0
        assert "legal terms" in cast(str, observed["glossary_label"])

        preset_idx = h.preset_panel.preset_combo.findText("High Court Writ")
        assert preset_idx >= 0
        h.preset_panel.preset_combo.setCurrentIndex(preset_idx)
        qtbot.mouseClick(h.preset_panel.apply_btn, Qt.MouseButton.LeftButton)

        qtbot.waitUntil(
            lambda: h.fmt_panel.ml_font_combo.currentText() == "Noto Sans Malayalam",
            timeout=_WAIT_MS,
        )
        assert h.fmt_panel.size_combo.currentData() == _FONT_SIZE_13
        assert h.fmt_panel.bold_btn.isChecked() is True
        assert h.fmt_panel.align_buttons[Alignment.JUSTIFY].isChecked() is True
        assert h.word_com.page_setup.LeftMargin == _MARGIN_LEFT_PT
        assert h.word_com.page_setup.RightMargin == _MARGIN_SIDE_PT
        qtbot.waitUntil(h.header.safety_banner.isVisible, timeout=_WAIT_MS)
        banner_text = h.header.safety_banner.text()
        assert "Rachana" in banner_text
        assert "Noto Sans Malayalam" in banner_text


def test_packaging_dry_run_spec_and_readme_offline_contracts(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """G-03/G-06/G-L3: Verify build_exe --dry-run, PyInstaller spec, defaults, and README."""
    exit_code = build_exe.main(["--dry-run"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "mode=--onedir --noconsole" in out
    assert "external models placeholder only" in out
    assert "Dry-run validation passed." in out

    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "scripts" / "build_exe.py"), "--dry-run"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "Dry-run validation passed." in proc.stdout

    spec_path = _REPO_ROOT / "packaging" / "malayalam_legal_dictation.spec"
    spec_text = spec_path.read_text(encoding="utf-8")
    compile(spec_text, str(spec_path), "exec")
    for token in (
        "console=False",
        "exclude_binaries=True",
        "COLLECT(",
        "MalayalamLegalDictation",
        "assets",
        "*.json",
        "silero_vad",
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "sounddevice",
        "win32com.client",
        "PySide6.QtWidgets",
    ):
        assert token in spec_text

    presets_raw = (DEFAULTS_DIR / "starter_presets.json").read_text(encoding="utf-8")
    glossary_raw = (DEFAULTS_DIR / "starter_glossary.json").read_text(encoding="utf-8")
    assert len(TypeAdapter(list[LayoutPreset]).validate_json(presets_raw)) >= 1
    assert len(TypeAdapter(list[GlossaryEntry]).validate_json(glossary_raw)) >= 1

    readme_text = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for expected in (
        "uv sync",
        "uv run python scripts/fetch_models.py",
        "uv run python -m src.app.main",
        "uv run python scripts/build_exe.py --dry-run",
        "uv run python scripts/build_exe.py",
        r".\dist\MalayalamLegalDictation\MalayalamLegalDictation.exe",
        OFFLINE_BADGE_TEXT,
        "zero outbound network calls",
        "zero dictated text",
        "legal-studio-backup.json",
        "resets cleanly to built-in defaults",
    ):
        assert expected in readme_text


def test_packaging_prepare_models_dir_fallback_and_include_models(tmp_path: Path) -> None:
    """Verify _prepare_models_dir fallback, --include-models copy, and SameFileError guard."""
    dist_no_models = tmp_path / "dist_no_models"
    args_none = build_exe.build_parser().parse_args(
        ["--dist-dir", str(dist_no_models), "--work-dir", str(tmp_path / "work_none")]
    )
    plan_none = build_exe._create_plan(args_none, "6.19.0")
    assert plan_none.include_models_dir is None
    build_exe._prepare_models_dir(plan_none)
    readme_none = plan_none.exe_path.parent / "MODELS_README.txt"
    assert readme_none.is_file()
    assert "models/large-v3-turbo-ct2/" in readme_none.read_text(encoding="utf-8")
    assert not plan_none.models_target_dir.exists()

    src_models = tmp_path / "source_models"
    (src_models / "small").mkdir(parents=True)
    (src_models / "small" / "model.bin").write_bytes(b"weights")
    (src_models / "manifest.json").write_text('{"profile": "small"}', encoding="utf-8")
    dist_with_models = tmp_path / "dist_with_models"
    args_with = build_exe.build_parser().parse_args(
        [
            "--dist-dir",
            str(dist_with_models),
            "--work-dir",
            str(tmp_path / "work_with"),
            "--include-models",
            str(src_models),
        ]
    )
    plan_with = build_exe._create_plan(args_with, "6.19.0")
    assert plan_with.include_models_dir == src_models
    build_exe._prepare_models_dir(plan_with)
    assert (plan_with.exe_path.parent / "MODELS_README.txt").is_file()
    assert (plan_with.models_target_dir / "small" / "model.bin").read_bytes() == b"weights"
    assert (plan_with.models_target_dir / "manifest.json").read_text(encoding="utf-8") == (
        '{"profile": "small"}'
    )

    args_same = build_exe.build_parser().parse_args(
        [
            "--dist-dir",
            str(dist_with_models),
            "--work-dir",
            str(tmp_path / "work_same"),
            "--include-models",
            str(plan_with.models_target_dir),
        ]
    )
    plan_same = build_exe._create_plan(args_same, "6.19.0")
    build_exe._prepare_models_dir(plan_same)
    assert (plan_same.exe_path.parent / "MODELS_README.txt").is_file()
    assert (plan_same.models_target_dir / "small" / "model.bin").read_bytes() == b"weights"


def test_s06_accelerated_45_minute_soak_vad_coordinator_and_recovery(
    tmp_path: Path,
    starter_glossary: list[GlossaryEntry],
) -> None:
    """S-06: 45-min VAD+Coordinator soak covers 40s silence, 15s split, lag, unplug, flush."""
    segmenter = VadSegmenter(_AmplitudeVadRunner())
    audio = FakeAudioSource()
    asr = FakeSpeechTranscriber()
    nlp = TextGlossaryProcessor(starter_glossary)
    word_com = FakeWordComClient(doc_id="Soak_45min.docx::1001")
    bridge = WordComBridge(
        Win32FocusGuard(backend=FakeWin32Backend()),
        {"Noto Sans Malayalam"},
        {"Times New Roman"},
        com_client=word_com,
    )
    store = JsonConfigGlossaryStore(tmp_path / "soak_data", DEFAULTS_DIR)
    view = FakeStudioView()
    now_s = [100.0]
    coordinator = DictationCoordinator(audio, asr, nlp, bridge, store, view, clock=lambda: now_s[0])
    coordinator.start_or_resume()
    assert coordinator.state == SessionState.LISTENING

    blocks_for_45m = (_FORTY_FIVE_MIN_MS + _SOAK_BLOCK_MS - 1) // _SOAK_BLOCK_MS
    total_forced = 0
    total_timeline_ms = 0
    tracemalloc.start()
    start_mem, _ = tracemalloc.get_traced_memory()
    for block_idx in range(blocks_for_45m):
        total_forced += _feed_soak_block(segmenter, coordinator, asr, block_idx)
        total_timeline_ms += _SOAK_BLOCK_MS
        if block_idx in _PAUSE_CHECK_BLOCKS:
            _feed_frames(segmenter, _SPEECH_FRAME, _PAUSE_FLUSH_SPEECH_FRAMES)
            audio.flush_chunk = segmenter.flush()
            asr.queued_texts.append(f"Paused flush {block_idx}")
            coordinator.pause()
            assert coordinator.state == SessionState.PAUSED
            assert bridge.can_undo() is True
            coordinator.start_or_resume()
    _, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert total_timeline_ms >= _FORTY_FIVE_MIN_MS
    assert total_forced >= _MIN_FORCED_SPLITS * blocks_for_45m
    assert (peak_mem - start_mem) < _MAX_SOAK_HEAP_BYTES

    _exercise_lag_and_mic_recovery(
        _SoakContext(
            segmenter=segmenter,
            audio=audio,
            asr=asr,
            bridge=bridge,
            view=view,
            coordinator=coordinator,
            now_s=now_s,
        )
    )
    assert "Final stop flush" in word_com.buffer


def test_g_m1_integrated_asr_and_nlp_legal_eval_benchmark(
    tmp_path: Path,
    starter_glossary: list[GlossaryEntry],
) -> None:
    """G-M1: Integrated OfflineWhisperEngine + TextGlossaryProcessor legal eval check."""
    _write_local_model_files(tmp_path, EngineProfile.BALANCED)
    cases: tuple[_IntegratedEvalCase, ...] = (
        _IntegratedEvalCase(
            seq_id=1,
            duration_ms=2300,
            is_pause_isolated=False,
            asr_segments=(
                unicodedata.normalize(
                    "NFD",
                    "ബഹുമാനപെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന റിട്ട് പെറ്റീഷൻ",
                ),
                "പ്രകാരം സെക്ഷൻ 482 സി ആർ പി സി അനുസരിച്ച്",
            ),
            expected_text=(
                "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന Writ Petition പ്രകാരം Section 482 CrPC അനുസരിച്ച്"
            ),
            expected_command=None,
            required_terms=("High Court", "Writ Petition", "Section 482 CrPC"),
        ),
        _IntegratedEvalCase(
            seq_id=2,
            duration_ms=2200,
            is_pause_isolated=False,
            asr_segments=(
                "One fourth share in two point seven five cents valued at "
                "Rupees two lakhs fifty thousand only in O S No 142/2026",
            ),
            expected_text="1/4 share in 2.75 cents valued at ₹ 2,50,000/- in O.S. No. 142/2026",
            expected_command=None,
            required_terms=("1/4", "2.75 cents", "₹ 2,50,000/-", "O.S. No. 142/2026"),
        ),
        _IntegratedEvalCase(
            seq_id=3,
            duration_ms=700,
            is_pause_isolated=True,
            asr_segments=("puthiya khandika",),
            expected_text="",
            expected_command=VoiceCommand.NEW_PARAGRAPH,
            required_terms=(),
        ),
        _IntegratedEvalCase(
            seq_id=4,
            duration_ms=1900,
            is_pause_isolated=False,
            asr_segments=("The suit is within the limitation period",),
            expected_text="The suit is within the limitation period",
            expected_command=None,
            required_terms=("limitation period",),
        ),
    )
    stub_model = _StubEvalWhisperModel({c.seq_id: c for c in cases})
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.BALANCED)
    engine.update_bias(starter_glossary)
    nlp = TextGlossaryProcessor(starter_glossary)

    edits, ref_tokens, retained_terms, total_terms = 0, 0, 0, 0
    latencies_ms: list[float] = []
    for case in cases:
        pcm = np.zeros(int(_EVAL_SAMPLE_RATE * (case.duration_ms / 1000.0)), dtype=np.float32)
        pcm[0] = case.seq_id / 1000.0
        chunk = AudioChunk(
            pcm=pcm,
            duration_ms=case.duration_ms,
            is_pause_isolated=case.is_pause_isolated,
            is_forced_split=False,
            seq_id=case.seq_id,
        )
        t0 = time.perf_counter()
        raw = engine.transcribe(chunk)
        processed = nlp.process(raw, case.is_pause_isolated)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        assert unicodedata.is_normalized("NFC", raw)
        if case.expected_command is not None:
            assert processed.commands == [case.expected_command]
            assert processed.spans == []
            continue
        rendered = "".join(span.text for span in processed.spans)
        assert processed.commands == []
        assert unicodedata.is_normalized("NFC", rendered)
        ref = case.expected_text.split()
        edits += _token_edit_distance(ref, rendered.split())
        ref_tokens += len(ref)
        total_terms += len(case.required_terms)
        retained_terms += sum(1 for term in case.required_terms if term in rendered)

    assert (edits / ref_tokens) <= _BASELINE_MAX_WER
    assert (retained_terms / total_terms) >= _BASELINE_MIN_TERM_RETENTION
    assert (sum(latencies_ms) / len(latencies_ms)) <= _BASELINE_MAX_MEAN_MS
    assert max(latencies_ms) <= _BASELINE_MAX_SINGLE_MS
    assert nlp.process("undo", is_pause_isolated=True).commands == []
    assert [s.script for s in nlp.process("High Court ഹർജി", False).spans] == [
        ScriptKind.ENGLISH,
        ScriptKind.MALAYALAM,
    ]


def test_s10_blocked_network_offline_audit_and_zero_online_controls(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S-10/G-L1: Zero socket calls across full Studio lifecycle and zero online/login UI."""

    def _forbid_network(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("Outbound network forbidden")

    monkeypatch.setattr(socket, "socket", _forbid_network)
    monkeypatch.setattr(socket, "create_connection", _forbid_network)

    models_dir = tmp_path / "models"
    _write_local_model_files(models_dir, EngineProfile.BALANCED)
    offline_cases = {
        1: _IntegratedEvalCase(
            seq_id=1,
            duration_ms=1200,
            is_pause_isolated=False,
            asr_segments=("ഹർജി സമർപ്പിക്കുന്നു",),
            expected_text="ഹർജി സമർപ്പിക്കുന്നു",
            expected_command=None,
            required_terms=(),
        )
    }
    real_engine = OfflineWhisperEngine(
        models_dir, model_factory=lambda *_: _StubEvalWhisperModel(offline_cases)
    )
    backup_path = tmp_path / "offline-backup.json"

    with _default_backup_harness(qtbot, tmp_path, asr_override=real_engine) as h:
        assert h.header.offline_badge.text() == OFFLINE_BADGE_TEXT
        forbidden_ui_tokens = (
            "internet mode",
            "online",
            "login",
            "sign in",
            "subscribe",
            "api key",
            "cloud sync",
        )
        for widget in h.window.findChildren(QWidget):
            if isinstance(widget, QAbstractButton | QLabel):
                text = widget.text().casefold()
                assert not any(tok in text for tok in forbidden_ui_tokens), widget.text()

        qtbot.mouseClick(h.mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.LISTENING, timeout=_WAIT_MS
        )
        pcm = np.zeros(AUDIO_SAMPLE_RATE_HZ // 10, dtype=np.float32)
        pcm[0] = 1 / 1000.0
        h.audio.emit_chunk(
            AudioChunk(
                pcm=pcm,
                duration_ms=1200,
                is_pause_isolated=False,
                is_forced_split=False,
                seq_id=1,
            )
        )
        qtbot.waitUntil(lambda: "ഹർജി സമർപ്പിക്കുന്നു" in h.word_com.buffer, timeout=_WAIT_MS)

        QTimer.singleShot(
            _DIALOG_ACTION_MS,
            lambda: cast(PresetsDialog, QApplication.activeModalWidget()).accept(),
        )
        qtbot.mouseClick(h.window.manage_presets_btn, Qt.MouseButton.LeftButton)

        QTimer.singleShot(
            _DIALOG_ACTION_MS,
            lambda: cast(GlossaryDialog, QApplication.activeModalWidget()).accept(),
        )
        qtbot.mouseClick(h.window.manage_glossary_btn, Qt.MouseButton.LeftButton)

        def _export_and_close_backup() -> None:
            dlg = cast(BackupDialog, QApplication.activeModalWidget())
            assert dlg.export_to_path(backup_path) is True
            dlg.accept()

        QTimer.singleShot(_DIALOG_ACTION_MS, _export_and_close_backup)
        qtbot.mouseClick(h.window.manage_backup_btn, Qt.MouseButton.LeftButton)
        assert backup_path.is_file()

        qtbot.mouseClick(h.mic_panel.stop_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.STOPPED, timeout=_WAIT_MS
        )


def test_s12_40_minute_confidential_zero_disk_and_log_trace_audit(
    qtbot: QtBot,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    """S-12/G-M5: 40-min confidential dictation + Stop + backup leaves zero disk/log traces."""
    caplog.set_level(logging.DEBUG)
    sentinels = (
        "Mathew Joseph",
        "Crime No. 88/2026",
        "Confidential Malayalam Sentinel",
        "രഹസ്യ മൊഴി",
    )
    backup_path = tmp_path / "exported-setup.json"

    with _default_backup_harness(qtbot, tmp_path) as h:
        qtbot.mouseClick(h.mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.LISTENING, timeout=_WAIT_MS
        )
        for idx in range(_FORTY_MIN_PHRASES):
            phrase = f"{sentinels[idx % len(sentinels)]} phrase {idx}"
            _emit_chunk_and_wait(qtbot, h, seq_id=idx + 1, text=phrase)

        qtbot.mouseClick(h.mic_panel.stop_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.STOPPED, timeout=_WAIT_MS
        )
        h.container.store.export_backup(backup_path)

    for disk_file in tmp_path.rglob("*"):
        if not disk_file.is_file():
            continue
        raw_bytes = disk_file.read_bytes()
        text_content = raw_bytes.decode("utf-8", errors="ignore")
        assert "expected_text" not in text_content
        for sentinel in sentinels:
            assert sentinel not in text_content, f"Leaked '{sentinel}' in {disk_file}"
            assert sentinel.encode("utf-8") not in raw_bytes

    log_blob = "\n".join([caplog.text, *(rec.getMessage() for rec in caplog.records)])
    for sentinel in sentinels:
        assert sentinel not in log_blob
    assert "expected_text" not in log_blob

    backup_json = json.loads(backup_path.read_text(encoding="utf-8"))
    assert set(backup_json.keys()) == {"schema_version", "exported_at_utc", "presets", "glossary"}

    wiped_data = tmp_path / "wiped_pc_data"
    fresh_store = JsonConfigGlossaryStore(wiped_data, DEFAULTS_DIR)
    _, presets, glossary, warnings = fresh_store.load_all()
    assert warnings == []
    assert {p.name for p in presets} == {"Legal Petition", "Affidavit", "Court Notice"}
    assert len(glossary) > 0


def test_fresh_subprocess_import_main_without_circular_pydantic_error() -> None:
    """Launching `python -m src.app.main` cleanly loads Pydantic before shiboken6."""
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-c", "import src.app.main; print('MAIN_IMPORT_OK')"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "MAIN_IMPORT_OK" in proc.stdout
