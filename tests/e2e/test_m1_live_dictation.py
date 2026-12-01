"""Comprehensive M1 E2E & container/worker integration tests (S-01..S-05, S-07, S-08)."""

from __future__ import annotations

import logging
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np
import pytest
from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot

from src.app.container import AppContainer, AppFactories, build_container
from src.app.workers import AsrWorker, SessionTimerController, StaWordProxy, WordComWorker
from src.asr import OfflineWhisperEngine
from src.domain.constants import AUDIO_SAMPLE_RATE_HZ
from src.domain.enums import Alignment, PauseReason, ScriptKind, SessionState, VoiceCommand
from src.domain.errors import ModelLoadError, WordFocusError
from src.domain.models import (
    AppEnvSettings,
    AudioChunk,
    FormattingState,
    GlossaryEntry,
    LastInsertionRef,
    LayoutPreset,
    TextSpan,
)
from src.domain.ports import WordTargetPort
from src.nlp import TextGlossaryProcessor
from src.nlp.command_parser import parse_isolated_command
from src.store import JsonConfigGlossaryStore
from src.ui.dialogs.glossary_dialog import GlossaryDialog
from src.ui.dialogs.presets_dialog import PresetsDialog
from src.ui.studio_window import StudioMainWindow
from src.ui.widgets.formatting_bar import FormattingPanel, PresetGlossaryPanel
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.ui.widgets.toolbar_panel import CommandToolbarPanel
from src.word import Win32FocusGuard, WordComBridge
from tests.fakes_pipeline import FakeAudioSource, FakeSpeechTranscriber
from tests.word.conftest import (
    FakeWin32Backend,
    FakeWordComClient,
    default_petition_preset,
    make_cause_title_paragraph,
)

_WAIT_MS = 4000
_SHORT_WAIT_MS = 1500
_WHATSAPP_HWND = 2002
_WORD_HWND = 1001
_WHITELIST_TEST_HWND = 5001
_SAMPLE_DURATION_MS = 1200
_FONT_SIZE_13 = 13.0
_FONT_SIZE_14 = 14.0
_FONT_SIZE_16 = 16.0
_TWO_ITEMS = 2
_THREE_ITEMS = 3
_NESTED_INVOKE_VAL = 42
_INVOKE_TIMEOUT_S = 0.08
_LONG_INVOKE_TIMEOUT_S = 30.0
_CONCURRENT_SHUTDOWN_MAX_S = 1.0
_SHUTDOWN_WAIT_MS = 2000
_SLOW_INVOKE_SLEEP_S = 0.15
_TIMER_POLL_MS = 25
_POPUP_SETTLE_MS = 220
_DIALOG_ACTION_MS = 25
_MARGIN_LEFT_PT = 108.0
_MARGIN_SIDE_PT = 72.0
_SEL_HIGHLIGHT_START = 10
_SEL_HIGHLIGHT_END = 42


def _make_chunk(seq_id: int, *, is_pause_isolated: bool = False) -> AudioChunk:
    pcm = np.zeros(AUDIO_SAMPLE_RATE_HZ // 10, dtype=np.float32)
    return AudioChunk(
        pcm=pcm,
        duration_ms=_SAMPLE_DURATION_MS,
        is_pause_isolated=is_pause_isolated,
        is_forced_split=False,
        seq_id=seq_id,
    )


class _FailingLoadTranscriber(FakeSpeechTranscriber):
    def load_profile(self, profile: object, cpu_threads: int) -> None:
        _ = (profile, cpu_threads)
        raise ModelLoadError("Offline Whisper model files not found in models directory.")


class _SpyWordTarget:
    """Thread-safe WordTargetPort wrapper recording set_whitelisted_hwnds updates."""

    def __init__(self, inner: WordTargetPort) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self.whitelist_updates: list[list[int]] = []

    def latest_whitelist(self) -> list[int]:
        with self._lock:
            return list(self.whitelist_updates[-1]) if self.whitelist_updates else []

    def contains_hwnd_in_history(self, hwnd: int) -> bool:
        with self._lock:
            return any(hwnd in batch for batch in self.whitelist_updates)

    def set_whitelisted_hwnds(self, hwnds: Sequence[int]) -> None:
        with self._lock:
            self.whitelist_updates.append([int(h) for h in hwnds])
        self._inner.set_whitelisted_hwnds(hwnds)

    def lock_active_document(self) -> str:
        return self._inner.lock_active_document()

    def check_guard(self) -> PauseReason | None:
        return self._inner.check_guard()

    def insert_spans(
        self, spans: Sequence[TextSpan], fmt: FormattingState, *, attach_to_last: bool
    ) -> LastInsertionRef | None:
        return self._inner.insert_spans(spans, fmt, attach_to_last=attach_to_last)

    def insert_command(
        self, cmd: VoiceCommand, fmt: FormattingState, *, attach_to_last: bool
    ) -> LastInsertionRef | None:
        return self._inner.insert_command(cmd, fmt, attach_to_last=attach_to_last)

    def apply_layout_preset(self, preset: LayoutPreset) -> tuple[FormattingState, list[str]]:
        return self._inner.apply_layout_preset(preset)

    def undo_last_insertion(self) -> bool:
        return self._inner.undo_last_insertion()

    def can_undo(self) -> bool:
        return self._inner.can_undo()

    def clear_undo_ref(self) -> None:
        self._inner.clear_undo_ref()


@dataclass(frozen=True, slots=True)
class _HarnessOpts:
    ml_fonts: frozenset[str] = frozenset({"Noto Sans Malayalam", "Nirmala UI", "Rachana"})
    en_fonts: frozenset[str] = frozenset({"Times New Roman", "Calibri"})
    initial_text: str = ""
    doc_id: str = "Draft.docx::1001"
    backup_opener: Callable[[QWidget], None] | None = None


class _Harness:
    """Bundled real AppContainer + hardware/COM boundary fakes for M1 E2E scenarios."""

    def __init__(
        self,
        qtbot: QtBot,
        container: AppContainer,
        fakes: tuple[FakeAudioSource, FakeSpeechTranscriber, FakeWin32Backend, FakeWordComClient],
    ) -> None:
        self._qtbot = qtbot
        self.container = container
        self.audio, self.asr, self.win32, self.word_com = fakes
        self.seq = 0

    @property
    def window(self) -> StudioMainWindow:
        assert isinstance(self.container.view, StudioMainWindow)
        return self.container.view

    @property
    def header(self) -> SessionHeaderWidget:
        panel = self.window.findChild(SessionHeaderWidget)
        assert panel is not None
        return panel

    @property
    def mic_panel(self) -> LiveMicPanel:
        panel = self.window.findChild(LiveMicPanel)
        assert panel is not None
        return panel

    @property
    def toolbar(self) -> CommandToolbarPanel:
        panel = self.window.findChild(CommandToolbarPanel)
        assert panel is not None
        return panel

    @property
    def fmt_panel(self) -> FormattingPanel:
        panel = self.window.findChild(FormattingPanel)
        assert panel is not None
        return panel

    @property
    def preset_panel(self) -> PresetGlossaryPanel:
        panel = self.window.findChild(PresetGlossaryPanel)
        assert panel is not None
        return panel

    def start_listening(self) -> None:
        qtbot = self._qtbot
        qtbot.mouseClick(self.mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: self.container.coordinator.state == SessionState.LISTENING,
            timeout=_WAIT_MS,
        )

    def emit_phrase(self, raw_text: str, *, is_pause_isolated: bool = False) -> None:
        self.seq += 1
        self.asr.queued_texts.append(raw_text)
        self.audio.emit_chunk(_make_chunk(self.seq, is_pause_isolated=is_pause_isolated))
        self._qtbot.waitUntil(
            lambda: self.container.coordinator.queue_depth == 0 and not self.asr.queued_texts,
            timeout=_WAIT_MS,
        )


@contextmanager
def _e2e_harness(
    qtbot: QtBot, tmp_path: Path, opts: _HarnessOpts | None = None
) -> Iterator[_Harness]:
    cfg = opts or _HarnessOpts()
    audio = FakeAudioSource()
    asr = FakeSpeechTranscriber()
    win32 = FakeWin32Backend()
    word_com = FakeWordComClient(doc_id=cfg.doc_id, initial_text=cfg.initial_text)
    bridge = WordComBridge(
        guard=Win32FocusGuard(backend=win32),
        installed_ml_fonts=set(cfg.ml_fonts),
        installed_en_fonts=set(cfg.en_fonts),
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
    container = build_container(env, backup_opener=cfg.backup_opener, factories=factories)
    window = container.window
    assert isinstance(window, StudioMainWindow)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    try:
        yield _Harness(qtbot, container, (audio, asr, win32, word_com))
    finally:
        window.close()
        container.shutdown()


def test_word_com_worker_sta_thread_hooks_and_error_marshaling(qtbot: QtBot) -> None:
    """WordComWorker runs COM hooks on one STA QThread and marshals DomainErrors/timeouts."""
    _ = qtbot
    gui_thread = QThread.currentThread()
    hook_threads: list[tuple[str, QThread | None, int]] = []
    init_done = threading.Event()

    def _com_init() -> None:
        hook_threads.append(("init", QThread.currentThread(), threading.get_ident()))
        init_done.set()

    def _com_uninit() -> None:
        hook_threads.append(("uninit", QThread.currentThread(), threading.get_ident()))

    worker = WordComWorker(
        com_init=_com_init, com_uninit=_com_uninit, invoke_timeout_s=_INVOKE_TIMEOUT_S
    )
    with pytest.raises(WordFocusError, match="not running"):
        worker.invoke(lambda: "nope")

    worker.start()
    try:
        assert init_done.wait(timeout=2.0)
        assert worker.is_running()
        assert worker.invoke(QThread.currentThread) is not gui_thread
        assert (
            worker.invoke(lambda: worker.invoke(lambda: _NESTED_INVOKE_VAL)) == _NESTED_INVOKE_VAL
        )

        def _raise_domain_error() -> None:
            raise WordFocusError("Marshaled across STA thread")

        with pytest.raises(WordFocusError, match="Marshaled across STA thread"):
            worker.invoke(_raise_domain_error)

        with pytest.raises(WordFocusError, match="Timed out"):
            worker.invoke(lambda: time.sleep(_SLOW_INVOKE_SLEEP_S))
        time.sleep(_SLOW_INVOKE_SLEEP_S)
    finally:
        worker.shutdown()

    assert not worker.is_running()
    assert [name for name, _, _ in hook_threads] == ["init", "uninit"]
    assert hook_threads[0][1] is hook_threads[1][1]
    assert hook_threads[0][2] == hook_threads[1][2]
    assert hook_threads[0][1] is not gui_thread


def test_sta_word_proxy_delegates_word_target_port_on_sta_thread(qtbot: QtBot) -> None:
    """StaWordProxy executes every WordTargetPort call on WordComWorker's STA thread."""
    _ = qtbot
    worker = WordComWorker(com_init=lambda: None, com_uninit=lambda: None)
    word_com = FakeWordComClient(doc_id="WorkerDoc.docx::1001")
    bridge = WordComBridge(
        Win32FocusGuard(backend=FakeWin32Backend()),
        {"Noto Sans Malayalam"},
        {"Times New Roman"},
        com_client=word_com,
    )
    proxy = StaWordProxy(bridge, worker)
    worker.start()
    try:
        assert proxy.lock_active_document() == "WorkerDoc.docx::1001"
        proxy.set_whitelisted_hwnds([_WHITELIST_TEST_HWND])
        assert proxy.check_guard() is None
        ref = proxy.insert_spans(
            [TextSpan(text="Test", script=ScriptKind.ENGLISH)],
            FormattingState(),
            attach_to_last=False,
        )
        assert ref is not None
        proxy.insert_command(VoiceCommand.FULL_STOP, FormattingState(), attach_to_last=True)
        assert proxy.can_undo()
        assert proxy.undo_last_insertion()
        assert not proxy.can_undo()
        proxy.clear_undo_ref()

        word_com.doc_open = False
        with pytest.raises(WordFocusError):
            proxy.apply_layout_preset(default_petition_preset())
    finally:
        worker.shutdown()


def test_asr_worker_and_session_timer_off_gui_thread(qtbot: QtBot) -> None:
    """AsrWorker drains queued chunks off the GUI thread and SessionTimerController polls."""
    gui_thread = QThread.currentThread()
    seen: list[tuple[int, QThread | None]] = []
    queue = [1, 2, 3]

    def _process_next() -> bool:
        if not queue:
            return False
        seen.append((queue.pop(0), QThread.currentThread()))
        return bool(queue)

    asr_worker = AsrWorker(_process_next, max_chunks_per_drain=_TWO_ITEMS)
    poll_count = 0
    nudge_count = 0

    def _poll() -> None:
        nonlocal poll_count
        poll_count += 1

    def _nudge() -> None:
        nonlocal nudge_count
        nudge_count += 1

    timer = SessionTimerController(_poll, _nudge, interval_ms=_TIMER_POLL_MS)
    asr_worker.start()
    timer.start()
    try:
        assert asr_worker.is_running()
        asr_worker.notify_chunk_available()
        qtbot.waitUntil(lambda: len(seen) == _THREE_ITEMS, timeout=_WAIT_MS)
        assert [item[0] for item in seen] == [1, 2, 3]
        assert all(thread is not gui_thread for _, thread in seen)
        qtbot.waitUntil(
            lambda: poll_count >= _TWO_ITEMS and nudge_count >= _TWO_ITEMS,
            timeout=_SHORT_WAIT_MS,
        )
    finally:
        timer.shutdown()
        asr_worker.shutdown()
    assert not asr_worker.is_running()


def test_build_container_surfaces_missing_model_safety_alert(qtbot: QtBot, tmp_path: Path) -> None:
    """build_container surfaces ModelLoadError as SafetyAlert without crashing."""
    env = AppEnvSettings(data_dir=tmp_path / "data", models_dir=tmp_path / "missing_models")
    container = build_container(
        env,
        factories=AppFactories(
            audio=FakeAudioSource(),
            asr=_FailingLoadTranscriber(),
            word=WordComBridge(
                Win32FocusGuard(backend=FakeWin32Backend()),
                {"Noto Sans Malayalam"},
                {"Times New Roman"},
                com_client=FakeWordComClient(),
            ),
            com_init=lambda: None,
            com_uninit=lambda: None,
        ),
    )
    window = container.window
    assert isinstance(window, StudioMainWindow)
    qtbot.addWidget(window)
    try:
        assert container.startup_alert is not None
        assert "not found" in container.startup_alert.message
        window.show()
        qtbot.waitExposed(window)
        header = window.findChild(SessionHeaderWidget)
        assert header is not None
        qtbot.waitUntil(header.safety_banner.isVisible, timeout=_WAIT_MS)
        assert "not found" in header.safety_banner.text()
    finally:
        window.close()
        container.shutdown()
        container.shutdown()


def test_build_container_wires_real_modules_and_backup_opener(qtbot: QtBot, tmp_path: Path) -> None:
    """build_container wires Store/NLP/Coordinator/UI, backup_opener, and clean shutdown."""
    backup_calls: list[QWidget] = []
    with _e2e_harness(qtbot, tmp_path, _HarnessOpts(backup_opener=backup_calls.append)) as h:
        assert isinstance(h.container.store, JsonConfigGlossaryStore)
        assert isinstance(h.container.nlp, TextGlossaryProcessor)
        assert h.container.startup_alert is None
        assert h.window.manage_backup_btn.isEnabled()

        qtbot.mouseClick(h.window.manage_backup_btn, Qt.MouseButton.LeftButton)
        assert backup_calls == [h.window]

        h.window.set_backup_opener(None)
        assert not h.window.manage_backup_btn.isEnabled()


def test_studio_window_dialogs_refresh_coordinator_and_sync_whitelisted_hwnds(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """PresetsDialog & GlossaryDialog run in StudioMainWindow, refresh NLP/ASR, and sync HWNDs."""
    with _e2e_harness(qtbot, tmp_path) as h:
        saw_dialog_hwnd: list[bool] = []
        observed_hwnd_updates: list[list[int]] = []
        h.window.whitelisted_hwnds_changed.connect(observed_hwnd_updates.append)

        def _drive_glossary_dialog() -> None:
            dlg = cast(GlossaryDialog | None, QApplication.activeModalWidget())
            assert isinstance(dlg, GlossaryDialog)
            saw_dialog_hwnd.append(int(dlg.winId()) in h.window.get_whitelisted_hwnds())
            qtbot.mouseClick(dlg.new_btn, Qt.MouseButton.LeftButton)
            dlg.canonical_input.setText("locus standi")
            dlg.script_combo.setCurrentIndex(dlg.script_combo.findData("en"))
            dlg.variants_input.setPlainText("ലോകസ് സ്റ്റാൻഡി")
            qtbot.mouseClick(dlg.save_btn, Qt.MouseButton.LeftButton)
            dlg.accept()

        QTimer.singleShot(_DIALOG_ACTION_MS, _drive_glossary_dialog)
        qtbot.mouseClick(h.window.manage_glossary_btn, Qt.MouseButton.LeftButton)
        assert saw_dialog_hwnd == [True]
        assert any(g.canonical == "locus standi" for g in h.asr.bias_glossary)
        assert h.container.nlp.process("ലോകസ് സ്റ്റാൻഡി", False).spans[0].text == "locus standi"

        def _drive_presets_dialog() -> None:
            dlg = cast(PresetsDialog | None, QApplication.activeModalWidget())
            assert isinstance(dlg, PresetsDialog)
            qtbot.mouseClick(dlg.new_btn, Qt.MouseButton.LeftButton)
            dlg.form.name_input.setText("High Court Writ")
            qtbot.mouseClick(dlg.form.save_btn, Qt.MouseButton.LeftButton)
            dlg.accept()

        QTimer.singleShot(_DIALOG_ACTION_MS, _drive_presets_dialog)
        qtbot.mouseClick(h.window.manage_presets_btn, Qt.MouseButton.LeftButton)
        assert h.preset_panel.preset_combo.findText("High Court Writ") >= 0
        assert observed_hwnd_updates


def test_s01_live_mixed_malayalam_english_writ_petition_dictation(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-01: Live mixed ML+EN writ petition dictation with pause-delimited voice commands."""
    with _e2e_harness(qtbot, tmp_path, _HarnessOpts(doc_id="WP_C_Draft.docx::1001")) as h:
        h.start_listening()
        h.emit_phrase(
            "ബഹുമാനപെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന റിട്ട് പെറ്റീഷൻ പ്രകാരം സെക്ഷൻ 482 സി ആർ പി സി അനുസരിച്ച്",
            is_pause_isolated=False,
        )
        h.emit_phrase("comma", is_pause_isolated=True)
        h.emit_phrase(
            " Interim Stay ആവശ്യപ്പെട്ടുകൊണ്ടുള്ള അഫിഡവിറ്റ് ആണിത്",
            is_pause_isolated=False,
        )
        h.emit_phrase("full stop", is_pause_isolated=True)
        h.emit_phrase("puthiya khandika", is_pause_isolated=True)

        qtbot.waitUntil(lambda: h.word_com.buffer.endswith(".\r"), timeout=_WAIT_MS)
        expected = (
            "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന Writ Petition പ്രകാരം "
            "Section 482 CrPC അനുസരിച്ച്,Interim Stay ആവശ്യപ്പെട്ടുകൊണ്ടുള്ള Affidavit ആണിത്.\r"
        )
        assert h.word_com.buffer == expected
        assert h.container.coordinator.state == SessionState.LISTENING
        qtbot.waitUntil(h.toolbar.undo_btn.isEnabled, timeout=_WAIT_MS)


def test_s02_non_pausing_studio_toolbar_clicks_and_popup_whitelist(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-02: Main + popup HWNDs stay whitelisted; toolbar commands extend LastInsertionRef."""
    with _e2e_harness(qtbot, tmp_path, _HarnessOpts(doc_id="Bail_Petition.docx::1001")) as h:
        popup = QWidget(None, Qt.WindowType.Popup)
        qtbot.addWidget(popup)
        popup.show()
        qtbot.waitExposed(popup)

        h.start_listening()
        h.win32.fg_hwnd = int(h.window.winId())
        qtbot.wait(_POPUP_SETTLE_MS)
        assert h.container.coordinator.state == SessionState.LISTENING

        h.win32.fg_hwnd = int(popup.winId())
        qtbot.wait(_POPUP_SETTLE_MS)
        assert h.container.coordinator.state == SessionState.LISTENING

        h.emit_phrase("പ്രതിഭാഗം അഭിഭാഷകൻ ഹാജരായി", is_pause_isolated=False)
        qtbot.waitUntil(lambda: "ഹാജരായി" in h.word_com.buffer, timeout=_WAIT_MS)

        qtbot.mouseClick(h.toolbar.command_buttons[VoiceCommand.COMMA], Qt.MouseButton.LeftButton)
        qtbot.mouseClick(h.fmt_panel.bold_btn, Qt.MouseButton.LeftButton)
        h.emit_phrase(" URGENT INTERIM BAIL", is_pause_isolated=False)
        qtbot.waitUntil(lambda: "URGENT INTERIM BAIL" in h.word_com.buffer, timeout=_WAIT_MS)
        assert h.word_com.inserted_runs[-1].Font.Bold is True

        h.emit_phrase(" Does the prosecution oppose bail", is_pause_isolated=False)
        qtbot.waitUntil(lambda: "oppose bail" in h.word_com.buffer, timeout=_WAIT_MS)
        qtbot.mouseClick(
            h.toolbar.command_buttons[VoiceCommand.QUESTION_MARK], Qt.MouseButton.LeftButton
        )
        qtbot.mouseClick(
            h.toolbar.command_buttons[VoiceCommand.SEMICOLON], Qt.MouseButton.LeftButton
        )
        assert h.word_com.buffer.endswith("?;")
        assert h.container.coordinator.state == SessionState.LISTENING


def test_s03_button_only_undo_and_manual_edit_conflict_alert(qtbot: QtBot, tmp_path: Path) -> None:
    """S-03: Button-only Undo removes phrase + trailing toolbar punct; edit triggers alert."""
    assert parse_isolated_command("undo", is_pause_isolated=True) is None

    with _e2e_harness(qtbot, tmp_path, _HarnessOpts(doc_id="Maintenance_OP.docx::1001")) as h:
        h.start_listening()
        phrase_1 = "ഹർജിക്കാരിക്ക് പ്രതിമാസം പതിനായിരം രൂപ ചെലവിനു നൽകണം"
        h.emit_phrase(phrase_1, is_pause_isolated=False)
        qtbot.waitUntil(lambda: h.word_com.buffer == phrase_1, timeout=_WAIT_MS)

        qtbot.mouseClick(
            h.toolbar.command_buttons[VoiceCommand.FULL_STOP], Qt.MouseButton.LeftButton
        )
        assert h.word_com.buffer == f"{phrase_1}."
        qtbot.waitUntil(h.toolbar.undo_btn.isEnabled, timeout=_WAIT_MS)

        qtbot.mouseClick(h.toolbar.undo_btn, Qt.MouseButton.LeftButton)
        assert h.word_com.buffer == ""
        qtbot.waitUntil(lambda: not h.toolbar.undo_btn.isEnabled(), timeout=_WAIT_MS)

        phrase_2 = "പ്രതിക്ക് സ്ഥിരവരുമാനമുണ്ട്"
        h.emit_phrase(phrase_2, is_pause_isolated=False)
        qtbot.waitUntil(lambda: h.word_com.buffer == phrase_2, timeout=_WAIT_MS)
        qtbot.waitUntil(h.toolbar.undo_btn.isEnabled, timeout=_WAIT_MS)

        h.word_com.simulate_manual_edit(0, "മാറ്റം ")
        qtbot.mouseClick(h.toolbar.undo_btn, Qt.MouseButton.LeftButton)

        qtbot.waitUntil(h.header.safety_banner.isVisible, timeout=_WAIT_MS)
        assert "Use Word Ctrl+Z" in h.header.safety_banner.text()
        assert phrase_2 in h.word_com.buffer
        assert not h.toolbar.undo_btn.isEnabled()


def test_s04_focus_switch_readonly_selection_pause_preserves_undo_and_resumes(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-04: Focus loss, Read-Only, and active selection pause preserving LastInsertionRef."""
    opts = _HarnessOpts(
        doc_id="Plaint_OS_142_2026.docx::1001", initial_text="Existing plaint paragraph. "
    )
    with _e2e_harness(qtbot, tmp_path, opts) as h:
        h.start_listening()
        h.emit_phrase("Important submission", is_pause_isolated=False)
        qtbot.waitUntil(lambda: "Important submission" in h.word_com.buffer, timeout=_WAIT_MS)
        qtbot.waitUntil(h.toolbar.undo_btn.isEnabled, timeout=_WAIT_MS)

        h.win32.fg_hwnd = _WHATSAPP_HWND
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.PAUSED, timeout=_WAIT_MS
        )
        assert h.header.pause_reason == PauseReason.THIRD_PARTY_FOCUS
        assert h.container.word.can_undo()
        assert h.toolbar.undo_btn.isEnabled()

        h.win32.fg_hwnd = _WORD_HWND
        h.start_listening()

        h.word_com.is_read_only = True
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.PAUSED, timeout=_WAIT_MS
        )
        assert h.header.pause_reason == PauseReason.WORD_READ_ONLY
        assert h.container.word.can_undo()

        h.word_com.is_read_only = False
        h.start_listening()

        h.word_com.sel_start = _SEL_HIGHLIGHT_START
        h.word_com.sel_end = _SEL_HIGHLIGHT_END
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.PAUSED, timeout=_WAIT_MS
        )
        assert h.header.pause_reason == PauseReason.WORD_SELECTION_ACTIVE

        h.word_com.sel_start = len(h.word_com.buffer)
        h.word_com.sel_end = len(h.word_com.buffer)
        h.start_listening()


def test_s05_command_collision_legal_normalizer_and_directional_glossary(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-05: Literal 'limitation period' vs isolated 'period', legal normalizer, and glossary."""
    with _e2e_harness(qtbot, tmp_path, _HarnessOpts(doc_id="OS_142_2026.docx::1001")) as h:
        h.container.store.upsert_glossary(
            GlossaryEntry(
                id="builtin-term-crpc",
                canonical="Cr.P.C.",
                spoken_variants=["C R P C", "see are pee see", "സി ആർ പി സി"],
                script="en",
                is_builtin=True,
            )
        )
        h.start_listening()

        h.emit_phrase("The suit is within the limitation period", is_pause_isolated=False)
        h.emit_phrase("period", is_pause_isolated=True)
        h.emit_phrase(
            " സെക്ഷൻ 138 see are pee see Rs. 250000 in W P C No 142/2026 ഹർജ്ജിയിൽ",
            is_pause_isolated=False,
        )
        h.emit_phrase("full stop", is_pause_isolated=True)

        qtbot.waitUntil(lambda: h.word_com.buffer.endswith("ഹർജിയിൽ."), timeout=_WAIT_MS)
        expected = (
            "The suit is within the limitation period."
            "Section 138 Cr.P.C. ₹ 2,50,000/- in W.P.(C) No. 142/2026 ഹർജിയിൽ."
        )
        assert h.word_com.buffer == expected


def test_s07_mid_doc_layout_preset_and_forward_heading_body_text(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-07: Mid-doc preset updates margins/spacing forward-only and preserves cause-title."""
    cause_title = make_cause_title_paragraph()
    existing_text = "IN THE HIGH COURT OF KERALA\rIntroductory paragraph.\r"
    custom_preset = LayoutPreset(
        id="custom-hc-writ",
        name="High Court Writ",
        is_builtin=False,
        formatting=FormattingState(
            malayalam_font="Rachana",
            english_font="Times New Roman",
            font_size_pt=_FONT_SIZE_13,
            alignment=Alignment.JUSTIFY,
        ),
        margin_left_in=1.5,
        margin_right_in=1.0,
        margin_top_in=1.0,
        margin_bottom_in=1.0,
        line_spacing=1.5,
        heading_numbering_enabled=True,
    )
    opts = _HarnessOpts(
        doc_id="Writ_Petition.docx::1001",
        initial_text=existing_text,
        backup_opener=lambda _w: None,
    )
    with _e2e_harness(qtbot, tmp_path, opts) as h:
        h.word_com.existing_paragraphs = [cause_title]
        h.container.store.upsert_preset(custom_preset)
        h.window.open_backup_dialog()

        idx = h.preset_panel.preset_combo.findData("custom-hc-writ")
        assert idx >= 0
        h.preset_panel.preset_combo.setCurrentIndex(idx)
        qtbot.mouseClick(h.preset_panel.apply_btn, Qt.MouseButton.LeftButton)

        qtbot.waitUntil(
            lambda: h.fmt_panel.ml_font_combo.currentText() == "Rachana", timeout=_WAIT_MS
        )
        assert h.word_com.page_setup.LeftMargin == _MARGIN_LEFT_PT
        assert h.word_com.page_setup.RightMargin == _MARGIN_SIDE_PT
        assert h.word_com.forward_ranges[-1].start == len(existing_text)
        assert cause_title[2].SizeBi == _FONT_SIZE_16
        assert cause_title[2].BoldBi is True
        assert cause_title[3].Alignment == 1

        h.start_listening()
        qtbot.mouseClick(
            h.toolbar.command_buttons[VoiceCommand.NUMBERED_HEADING], Qt.MouseButton.LeftButton
        )
        h.emit_phrase("BRIEF FACTS OF THE CASE", is_pause_isolated=False)
        qtbot.mouseClick(
            h.toolbar.command_buttons[VoiceCommand.BODY_TEXT], Qt.MouseButton.LeftButton
        )
        h.emit_phrase("ഹർജിക്കാരൻ ബോധിപ്പിക്കുന്നത്", is_pause_isolated=False)
        h.emit_phrase("numbered heading", is_pause_isolated=True)
        qtbot.waitUntil(lambda: len(h.word_com.heading_calls) == _TWO_ITEMS, timeout=_WAIT_MS)
        assert [call[2] for call in h.word_com.heading_calls] == [True, True]
        assert len(h.word_com.body_calls) == 1


def test_s08_zero_word_doc_alert_and_missing_font_fallback_preserves_settings(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-08: Zero Word doc shows alert keeping Studio settings; missing font falls back cleanly."""
    meera_preset = default_petition_preset().model_copy(
        update={
            "id": "custom-meera-preset",
            "name": "Meera Affidavit",
            "is_builtin": False,
            "formatting": FormattingState(
                malayalam_font="Meera",
                english_font="Times New Roman",
                font_size_pt=_FONT_SIZE_14,
            ),
        }
    )
    opts = _HarnessOpts(
        ml_fonts=frozenset({"Noto Sans Malayalam", "Nirmala UI"}),
        en_fonts=frozenset({"Calibri"}),
        doc_id="Affidavit.docx::1001",
        backup_opener=lambda _w: None,
    )
    with _e2e_harness(qtbot, tmp_path, opts) as h:
        h.container.store.upsert_preset(meera_preset)
        h.window.open_backup_dialog()

        qtbot.mouseClick(h.fmt_panel.bold_btn, Qt.MouseButton.LeftButton)
        assert h.container.coordinator.formatting.bold is True

        h.word_com.doc_open = False
        idx = h.preset_panel.preset_combo.findData("custom-meera-preset")
        assert idx >= 0
        h.preset_panel.preset_combo.setCurrentIndex(idx)
        qtbot.mouseClick(h.preset_panel.apply_btn, Qt.MouseButton.LeftButton)

        qtbot.waitUntil(h.header.safety_banner.isVisible, timeout=_WAIT_MS)
        assert "No open Microsoft Word document" in h.header.safety_banner.text()
        assert h.container.coordinator.formatting.bold is True
        assert h.fmt_panel.bold_btn.isChecked() is True

        h.word_com.doc_open = True
        qtbot.mouseClick(h.preset_panel.apply_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: "Meera" in h.header.safety_banner.text(), timeout=_WAIT_MS)
        assert h.fmt_panel.ml_font_combo.currentText() == "Noto Sans Malayalam"
        assert h.fmt_panel.en_font_combo.currentText() == "Calibri"
        assert "Noto Sans Malayalam" in h.header.safety_banner.text()
        assert "Calibri" in h.header.safety_banner.text()


def test_privacy_zero_dictated_text_on_disk_or_in_logs(
    qtbot: QtBot, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    """Zero dictated text, transcripts, or client names appear in data_dir files or logs."""
    caplog.set_level(logging.DEBUG)
    secret_phrases = [
        "Mathew Joseph",
        "Crime No. 88/2026",
        "അതീവ രഹസ്യമായ വിവരങ്ങൾ",
        "Confidential Divorce Facts",
    ]
    with _e2e_harness(qtbot, tmp_path, _HarnessOpts(doc_id="Confidential.docx::1001")) as h:
        h.start_listening()
        for phrase in secret_phrases:
            h.emit_phrase(phrase, is_pause_isolated=False)
        qtbot.waitUntil(lambda: "Confidential Divorce Facts" in h.word_com.buffer, timeout=_WAIT_MS)
        qtbot.mouseClick(h.mic_panel.stop_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: h.container.coordinator.state == SessionState.STOPPED, timeout=_WAIT_MS
        )

    data_dir = tmp_path / "data"
    disk_contents = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore") for p in data_dir.rglob("*") if p.is_file()
    )
    log_contents = caplog.text + "\n" + "\n".join(rec.getMessage() for rec in caplog.records)
    for secret in secret_phrases:
        assert secret not in disk_contents
        assert secret not in log_contents


def test_word_com_worker_com_init_failure_and_concurrent_shutdown_wake(qtbot: QtBot) -> None:
    """WordComWorker fails fast on com_init error and wakes pending invoke() on shutdown."""
    _ = qtbot
    uninit_calls: list[bool] = []

    def _failing_init() -> None:
        raise OSError("STA init denied")

    failing_worker = WordComWorker(
        com_init=_failing_init,
        com_uninit=lambda: uninit_calls.append(True),
        invoke_timeout_s=_LONG_INVOKE_TIMEOUT_S,
    )
    with pytest.raises(WordFocusError, match="Failed to initialize"):
        failing_worker.start()
    assert not failing_worker.is_running()
    assert uninit_calls == []
    with pytest.raises(WordFocusError, match="not running"):
        failing_worker.invoke(lambda: None)

    worker = WordComWorker(
        com_init=lambda: None,
        com_uninit=lambda: None,
        invoke_timeout_s=_LONG_INVOKE_TIMEOUT_S,
    )
    worker.start()
    entered = threading.Event()
    release = threading.Event()

    def _blocking_call() -> None:
        entered.set()
        release.wait(timeout=5.0)

    def _shutdown_on_entry() -> None:
        assert entered.wait(timeout=2.0)
        worker.shutdown(timeout_ms=_SHUTDOWN_WAIT_MS)

    stopper = threading.Thread(target=_shutdown_on_entry, daemon=True)
    stopper.start()
    started_at = time.monotonic()
    try:
        with pytest.raises(WordFocusError, match="shutting down"):
            worker.invoke(_blocking_call)
        elapsed = time.monotonic() - started_at
    finally:
        release.set()
        stopper.join(timeout=2.0)
        worker.shutdown()
    assert elapsed < _CONCURRENT_SHUTDOWN_MAX_S
    assert not worker.is_running()


def test_build_container_single_asr_load_and_localappdata_models_fallback(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """build_container loads ASR profile once across start and falls back to LOCALAPPDATA."""
    with _e2e_harness(qtbot, tmp_path) as h:
        assert len(h.asr.loaded_profiles) == 1
        stored_settings, _, _, _ = h.container.store.load_all()
        assert h.container.coordinator.formatting == stored_settings.formatting
        h.start_listening()
        assert len(h.asr.loaded_profiles) == 1

    local_app_data = tmp_path / "LocalAppData"
    bundled_dir = tmp_path / "bundled"
    repo_defaults = Path(__file__).resolve().parent.parent.parent / "assets" / "defaults"
    shutil.copytree(repo_defaults, bundled_dir / "assets" / "defaults")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundled_dir / "studio.exe"))
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    bridge = WordComBridge(
        Win32FocusGuard(backend=FakeWin32Backend()),
        {"Noto Sans Malayalam"},
        {"Times New Roman"},
        com_client=FakeWordComClient(),
    )
    container = build_container(
        AppEnvSettings(data_dir=tmp_path / "fallback_data"),
        factories=AppFactories(
            audio=FakeAudioSource(),
            word=bridge,
            com_init=lambda: None,
            com_uninit=lambda: None,
        ),
    )
    window = container.window
    assert isinstance(window, StudioMainWindow)
    qtbot.addWidget(window)
    try:
        inner_asr = getattr(container.asr, "_inner", container.asr)
        assert isinstance(inner_asr, OfflineWhisperEngine)
        assert inner_asr.models_dir == local_app_data / "MalayalamLegalDictation" / "models"
        assert container.startup_alert is not None
    finally:
        window.close()
        container.shutdown()


def _drive_save_glossary_dialog(qtbot: QtBot) -> None:
    dlg = cast(GlossaryDialog | None, QApplication.activeModalWidget())
    assert isinstance(dlg, GlossaryDialog)
    qtbot.mouseClick(dlg.new_btn, Qt.MouseButton.LeftButton)
    dlg.canonical_input.setText("res judicata")
    dlg.script_combo.setCurrentIndex(dlg.script_combo.findData("en"))
    dlg.variants_input.setPlainText("റെസ് ജുഡിക്കേറ്റ")
    qtbot.mouseClick(dlg.save_btn, Qt.MouseButton.LeftButton)
    dlg.accept()


def _drive_save_preset_dialog(qtbot: QtBot) -> None:
    dlg = cast(PresetsDialog | None, QApplication.activeModalWidget())
    assert isinstance(dlg, PresetsDialog)
    qtbot.mouseClick(dlg.new_btn, Qt.MouseButton.LeftButton)
    dlg.form.name_input.setText("Missing Model Writ")
    qtbot.mouseClick(dlg.form.save_btn, Qt.MouseButton.LeftButton)
    dlg.accept()


def _assert_dialog_missing_model_banner(
    qtbot: QtBot,
    header: SessionHeaderWidget,
    trigger: Callable[[], None],
) -> None:
    qtbot.mouseClick(header.dismiss_alert_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not header.safety_banner.isVisible(), timeout=_WAIT_MS)
    trigger()
    qtbot.waitUntil(header.safety_banner.isVisible, timeout=_WAIT_MS)
    assert "not found" in header.safety_banner.text()


def test_studio_window_hwnd_propagation_and_missing_model_dialog_warning_banner(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """Popup/dialog HWNDs sync to WordTargetPort and missing-model dialog saves show banner."""
    spy_word = _SpyWordTarget(
        WordComBridge(
            Win32FocusGuard(backend=FakeWin32Backend()),
            {"Noto Sans Malayalam"},
            {"Times New Roman"},
            com_client=FakeWordComClient(),
        )
    )
    container = build_container(
        AppEnvSettings(data_dir=tmp_path / "data", models_dir=tmp_path / "missing_models"),
        backup_opener=lambda _w: None,
        factories=AppFactories(
            audio=FakeAudioSource(),
            asr=_FailingLoadTranscriber(),
            word=spy_word,
            com_init=lambda: None,
            com_uninit=lambda: None,
        ),
    )
    window = container.window
    assert isinstance(window, StudioMainWindow)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    try:
        header = window.findChild(SessionHeaderWidget)
        assert header is not None
        qtbot.waitUntil(header.safety_banner.isVisible, timeout=_WAIT_MS)
        win_hwnd = int(window.winId())
        qtbot.waitUntil(lambda: win_hwnd in spy_word.latest_whitelist(), timeout=_WAIT_MS)

        popup = QWidget(None, Qt.WindowType.Popup)
        qtbot.addWidget(popup)
        popup.show()
        qtbot.waitExposed(popup)
        popup_hwnd = int(popup.winId())
        qtbot.waitUntil(lambda: spy_word.contains_hwnd_in_history(popup_hwnd), timeout=_WAIT_MS)
        assert win_hwnd in spy_word.latest_whitelist()
        popup.close()
        qtbot.waitUntil(lambda: popup_hwnd not in spy_word.latest_whitelist(), timeout=_WAIT_MS)

        def _open_glossary() -> None:
            QTimer.singleShot(_DIALOG_ACTION_MS, lambda: _drive_save_glossary_dialog(qtbot))
            qtbot.mouseClick(window.manage_glossary_btn, Qt.MouseButton.LeftButton)

        def _open_presets() -> None:
            QTimer.singleShot(_DIALOG_ACTION_MS, lambda: _drive_save_preset_dialog(qtbot))
            qtbot.mouseClick(window.manage_presets_btn, Qt.MouseButton.LeftButton)

        _assert_dialog_missing_model_banner(qtbot, header, _open_glossary)
        _assert_dialog_missing_model_banner(qtbot, header, _open_presets)
        _assert_dialog_missing_model_banner(
            qtbot,
            header,
            lambda: qtbot.mouseClick(window.manage_backup_btn, Qt.MouseButton.LeftButton),
        )
    finally:
        window.close()
        container.shutdown()
