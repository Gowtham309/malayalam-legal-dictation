"""Tests for DictationCoordinator lifecycle, Word guard, presets, and scenarios (S-04, S-06)."""

from __future__ import annotations

import numpy as np
import pytest

from src.dictation.alerts import UNSAFE_WORD_PAUSE_REASONS
from src.dictation.coordinator import DictationCoordinator
from src.domain.constants import CHUNK_QUEUE_MAX_SIZE, WORD_GUARD_POLL_MS
from src.domain.enums import (
    AlertLevel,
    EngineProfile,
    PauseReason,
    ScriptKind,
    SessionState,
    VoiceCommand,
)
from src.domain.errors import (
    BackupError,
    DomainError,
    MicDisconnectedError,
    MicUnavailableError,
    ModelLoadError,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
)
from src.domain.models import (
    AppSettings,
    AudioChunk,
    FormattingState,
    GlossaryEntry,
    LayoutPreset,
    ProcessedOutput,
    TextSpan,
)
from src.domain.ports import DictationControllerPort
from tests.fakes_pipeline import (
    FakeAudioSource,
    FakeSpeechTranscriber,
    FakeTextProcessor,
    FakeWordTarget,
)
from tests.fakes_studio import FakeConfigStore, FakeStudioView

_SAMPLE_COUNT = 160
_CHUNK_DURATION_MS = 2000
_FAKE_RMS = 0.42
_PRESET_FONT_SIZE = 13.0
_UPDATED_FONT_SIZE = 14.5
_ALT_FONT_SIZE = 16.0
_TWO_LOCKS = 2
_QUEUE_CAP = CHUNK_QUEUE_MAX_SIZE
_PAUSE_REASONS_ALL = tuple(PauseReason)
_UNSAFE_PAUSE_REASONS_SORTED = tuple(sorted(UNSAFE_WORD_PAUSE_REASONS, key=lambda r: r.value))


def _make_chunk(seq_id: int = 1, *, isolated: bool = False) -> AudioChunk:
    return AudioChunk(
        pcm=np.zeros(_SAMPLE_COUNT, dtype=np.float32),
        duration_ms=_CHUNK_DURATION_MS,
        is_pause_isolated=isolated,
        is_forced_split=False,
        seq_id=seq_id,
    )


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FailingWordTarget(FakeWordTarget):
    def __init__(self) -> None:
        super().__init__()
        self.lock_error: DomainError | None = None
        self.guard_error: DomainError | None = None
        self.command_error: DomainError | None = None
        self.undo_error: DomainError | None = None
        self.preset_error: DomainError | None = None
        self.preset_warnings: list[str] = []
        self.lock_calls = 0
        self.clear_calls = 0

    def lock_active_document(self) -> str:
        self.lock_calls += 1
        if self.lock_error is not None:
            raise self.lock_error
        return super().lock_active_document()

    def check_guard(self) -> PauseReason | None:
        if self.guard_error is not None:
            raise self.guard_error
        return super().check_guard()

    def insert_command(
        self, cmd: VoiceCommand, fmt: FormattingState, *, attach_to_last: bool
    ) -> object:
        if self.command_error is not None:
            raise self.command_error
        return super().insert_command(cmd, fmt, attach_to_last=attach_to_last)

    def undo_last_insertion(self) -> bool:
        if self.undo_error is not None:
            raise self.undo_error
        return super().undo_last_insertion()

    def apply_layout_preset(self, preset: LayoutPreset) -> tuple[FormattingState, list[str]]:
        if self.preset_error is not None:
            raise self.preset_error
        fmt, _ = super().apply_layout_preset(preset)
        return fmt, list(self.preset_warnings)

    def clear_undo_ref(self) -> None:
        self.clear_calls += 1
        super().clear_undo_ref()


class _FailingAudioSource(FakeAudioSource):
    def __init__(self) -> None:
        super().__init__(devices=["Built-in Mic", "USB Headset Mic"])
        self.start_error: DomainError | None = None
        self.flush_error: DomainError | None = None
        self.stop_flush_calls = 0
        self.selected_device: str | None = None
        self.selected_history: list[str | None] = []

    def select_input_device(self, device_name: str | None) -> None:
        self.selected_device = device_name
        self.selected_history.append(device_name)

    def start(self, on_chunk: object, on_level: object, on_error: object) -> None:
        if self.start_error is not None:
            raise self.start_error
        super().start(on_chunk, on_level, on_error)  # type: ignore[arg-type]

    def stop_and_flush(self) -> AudioChunk | None:
        self.stop_flush_calls += 1
        if self.flush_error is not None:
            raise self.flush_error
        return super().stop_and_flush()


class _FailingConfigStore(FakeConfigStore):
    def __init__(
        self,
        presets: list[LayoutPreset] | None = None,
        glossary: list[GlossaryEntry] | None = None,
    ) -> None:
        super().__init__(presets=presets, glossary=glossary)
        self.save_error: DomainError | None = None
        self.load_error: DomainError | None = None

    def load_all(self) -> tuple[AppSettings, list[LayoutPreset], list[GlossaryEntry], list[str]]:
        if self.load_error is not None:
            raise self.load_error
        return super().load_all()

    def save_settings(self, settings: AppSettings) -> None:
        if self.save_error is not None:
            raise self.save_error
        super().save_settings(settings)


def _make_coordinator(
    presets: list[LayoutPreset],
    glossary: list[GlossaryEntry],
    *,
    clock: _FakeClock | None = None,
) -> tuple[
    DictationCoordinator,
    _FailingAudioSource,
    FakeSpeechTranscriber,
    FakeTextProcessor,
    _FailingWordTarget,
    _FailingConfigStore,
    FakeStudioView,
]:
    audio = _FailingAudioSource()
    asr = FakeSpeechTranscriber()
    nlp = FakeTextProcessor()
    word = _FailingWordTarget()
    store = _FailingConfigStore(presets=presets, glossary=glossary)
    view = FakeStudioView(hwnds=[101, 202])
    coord = DictationCoordinator(audio, asr, nlp, word, store, view, clock=clock or _FakeClock())
    return coord, audio, asr, nlp, word, store, view


def _fill_queue_to_lag(coord: DictationCoordinator, clock: _FakeClock, start_seq: int = 1) -> None:
    for offset in range(_QUEUE_CAP):
        clock.advance(0.5)
        coord.on_audio_chunk(_make_chunk(start_seq + offset))
    clock.advance(3.5)
    coord.on_audio_chunk(_make_chunk(start_seq + _QUEUE_CAP))


def _assert_guard_pause(
    coord: DictationCoordinator,
    word: _FailingWordTarget,
    view: FakeStudioView,
    reason: PauseReason,
) -> None:
    word.guard_reason = reason
    coord.poll_word_guard()
    assert coord.state is SessionState.PAUSED
    alert = view.state_events[-1][1]
    assert alert is not None
    assert alert.pause_reason is reason


def test_coordinator_start_pause_resume_locks_word_flushes_and_refreshes_glossary(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """IDLE->LISTENING->PAUSED->LISTENING locks Word, flushes audio, and refreshes glossary."""
    coord, audio, asr, nlp, word, store, view = _make_coordinator(starter_presets, starter_glossary)
    assert isinstance(coord, DictationControllerPort)
    assert coord.state is SessionState.IDLE
    assert coord.guard_poll_interval_ms == WORD_GUARD_POLL_MS

    coord.pause()
    coord.poll_word_guard()
    assert coord.state is SessionState.IDLE

    coord.start_or_resume()
    assert coord.state is SessionState.LISTENING
    assert word.lock_calls == 1
    assert word.whitelisted_hwnds == [101, 202]
    assert audio.started is True
    assert asr.loaded_profiles == [(EngineProfile.BALANCED, 4)]
    assert asr.bias_glossary == starter_glossary
    assert nlp.glossary == starter_glossary

    # Duplicate start_or_resume while LISTENING is ignored; mic RMS forwarded only while LISTENING
    coord.start_or_resume()
    assert word.lock_calls == 1
    audio.emit_level(_FAKE_RMS)
    assert view.mic_levels == [_FAKE_RMS]

    asr.queued_texts = ["ഹർജി", "അനുബന്ധം"]
    coord.on_audio_chunk(_make_chunk(1))
    audio.flush_chunk = _make_chunk(2)
    coord.pause()

    assert coord.state is SessionState.PAUSED
    assert audio.stop_flush_calls == 1
    assert coord.queue_depth == 0
    assert word.inserted_spans == [
        [TextSpan(text="ഹർജി", script=ScriptKind.MALAYALAM)],
        [TextSpan(text="അനുബന്ധം", script=ScriptKind.MALAYALAM)],
    ]
    assert word.last_ref is not None
    assert word.clear_calls == 0
    assert view.undo_states[-1] is True

    audio.emit_level(0.9)
    assert view.mic_levels == [_FAKE_RMS]

    store.upsert_glossary(GlossaryEntry(id="g-custom", canonical="Vakil", script="en"))
    coord.start_or_resume()
    assert coord.state is SessionState.LISTENING
    assert word.lock_calls == _TWO_LOCKS
    assert len(asr.loaded_profiles) == 1
    assert any(entry.id == "g-custom" for entry in asr.bias_glossary)
    assert any(entry.id == "g-custom" for entry in nlp.glossary)


def test_coordinator_stop_flushes_then_clears_buffers_and_last_ref(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """Stop flushes in-flight audio into Word, then clears buffers and LastInsertionRef."""
    coord, audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()

    asr.queued_texts = ["അവസാന വാചകം"]
    audio.flush_chunk = _make_chunk(3)
    coord.stop()

    assert coord.state is SessionState.STOPPED
    assert audio.discarded is True
    assert word.clear_calls == 1
    assert word.last_ref is None
    assert view.undo_states[-1] is False
    assert view.state_events[-1] == (SessionState.STOPPED, None)
    assert word.inserted_spans == [[TextSpan(text="അവസാന വാചകം", script=ScriptKind.MALAYALAM)]]

    coord.stop()
    assert word.clear_calls == 1


@pytest.mark.parametrize("reason", _PAUSE_REASONS_ALL)
def test_coordinator_poll_word_guard_pauses_cleanly_for_every_pause_reason(
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
    reason: PauseReason,
) -> None:
    """Every PauseReason from poll_word_guard pauses cleanly and preserves LastInsertionRef."""
    coord, audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()

    asr.queued_texts = ["പ്രാരംഭ വാചകം"]
    coord.on_audio_chunk(_make_chunk(1))
    assert coord.process_next_chunk() is True
    assert word.last_ref is not None
    saved_ref = word.last_ref

    _assert_guard_pause(coord, word, view, reason)
    assert audio.started is False
    assert word.last_ref == saved_ref
    assert word.clear_calls == 0
    last_state, last_alert = view.state_events[-1]
    assert last_state is SessionState.PAUSED
    assert last_alert is not None
    assert last_alert.code == reason.value


def test_coordinator_start_failures_stay_idle_and_emit_alerts(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """Word lock/guard/audio start errors prevent LISTENING and emit SafetyAlerts."""
    coord, audio, _asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )

    word.guard_reason = PauseReason.WORD_READ_ONLY
    coord.start_or_resume()
    assert coord.state is SessionState.IDLE
    assert audio.started is False
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.WORD_READ_ONLY

    word.guard_reason = None
    word.lock_error = WordFocusError("No Word window open.")
    coord.start_or_resume()
    assert coord.state is SessionState.IDLE
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "word_focus_error"

    word.lock_error = None
    audio.start_error = MicUnavailableError("No microphone found.")
    coord.start_or_resume()
    assert coord.state is SessionState.IDLE
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].level is AlertLevel.ERROR
    assert view.state_events[-1][1].code == "mic_unavailable"


def test_coordinator_audio_disconnect_flush_error_and_guard_exception_paths(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """MicDisconnectedError, flush errors, and guard exceptions pause cleanly without crashing."""
    coord, audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()
    asr.queued_texts = ["വാചകം ഒന്ന്"]
    coord.on_audio_chunk(_make_chunk(1))
    assert coord.process_next_chunk() is True

    asr.queued_texts = ["കട്ട് ആയ വാചകം"]
    audio.flush_chunk = _make_chunk(2)
    audio.emit_error(MicDisconnectedError("USB mic unplugged"))
    assert coord.state is SessionState.PAUSED
    assert word.last_ref is not None
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.MIC_DISCONNECTED
    assert any(s[0].text == "കട്ട് ആയ വാചകം" for s in word.inserted_spans)

    coord.start_or_resume()
    word.guard_error = DomainError("COM failure", code="com_failure")
    coord.poll_word_guard()
    assert coord.state is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.WORD_CLOSED

    word.guard_error = None
    coord.start_or_resume()
    audio.flush_error = MicDisconnectedError("Flush failed")
    coord.pause()
    assert coord.state is SessionState.PAUSED


def test_coordinator_toolbar_commands_and_undo_keep_listening(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """Toolbar commands and clean undo execute against Word while keeping LISTENING active."""
    coord, _audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()
    asr.queued_texts = ["പ്രതിഭാഗം"]
    coord.on_audio_chunk(_make_chunk(1))
    coord.process_next_chunk()

    coord.trigger_command(VoiceCommand.COMMA)
    assert coord.state is SessionState.LISTENING
    assert word.inserted_commands == [VoiceCommand.COMMA]
    assert word.last_ref is not None
    assert word.last_ref.has_trailing_toolbar is True

    coord.undo_last_phrase()
    assert coord.state is SessionState.LISTENING
    assert word.last_ref is None
    assert view.undo_states[-1] is False


def test_coordinator_undo_conflict_and_guard_errors_on_actions(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """UndoConflictError warns without pausing; guard/Word errors on actions pause cleanly."""
    coord, _audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()
    asr.queued_texts = ["പുതിയ വാചകം"]
    coord.on_audio_chunk(_make_chunk(2))
    coord.process_next_chunk()

    word.undo_conflict = True
    coord.undo_last_phrase()
    assert coord.state is SessionState.LISTENING
    assert view.state_events[-1][0] is SessionState.LISTENING
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].level is AlertLevel.WARNING
    assert view.state_events[-1][1].code == "undo_conflict"

    word.guard_reason = PauseReason.WORD_MODAL_DIALOG
    coord.trigger_command(VoiceCommand.FULL_STOP)
    assert coord.state is SessionState.PAUSED

    word.guard_reason = None
    coord.start_or_resume()
    word.guard_reason = PauseReason.WORD_SELECTION_ACTIVE
    coord.undo_last_phrase()
    assert coord.state is SessionState.PAUSED

    word.guard_reason = None
    coord.start_or_resume()
    word.command_error = WordDialogError("Dialog open")
    coord.trigger_command(VoiceCommand.COLON)
    assert coord.state is SessionState.PAUSED

    word.command_error = None
    coord.start_or_resume()
    word.undo_error = WordFocusError("Lost focus")
    coord.undo_last_phrase()
    assert coord.state is SessionState.PAUSED


def test_coordinator_formatting_and_preset_updates_and_error_paths(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """update_formatting and apply_preset persist settings, notify view, and handle errors."""
    coord, _audio, _asr, _nlp, word, store, view = _make_coordinator(
        starter_presets, starter_glossary
    )

    new_fmt = FormattingState(
        malayalam_font="Rachana",
        english_font="Times New Roman",
        font_size_pt=_UPDATED_FONT_SIZE,
        bold=True,
    )
    coord.update_formatting(new_fmt)
    assert coord.formatting == new_fmt
    assert store.settings.formatting == new_fmt
    assert view.formatting_events[-1] == (new_fmt, None)

    store.save_error = BackupError("Disk full")
    coord.update_formatting(FormattingState(font_size_pt=12.0))
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "backup_error"
    store.save_error = None

    word.preset_warnings = ["Fallback font used"]
    coord.apply_preset("builtin-affidavit")
    assert word.applied_presets[-1].id == "builtin-affidavit"
    assert store.settings.active_preset_id == "builtin-affidavit"
    assert view.formatting_events[-1][1] == "Fallback font used"

    coord.apply_preset("missing-preset")
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "preset_not_found"

    store.load_error = BackupError("Cannot read store")
    coord.apply_preset("another-missing")
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "preset_not_found"
    store.load_error = None

    coord.start_or_resume()
    word.preset_error = WordReadOnlyError("Document is Read-Only.")
    coord.apply_preset("builtin-legal-petition")
    assert coord.state is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.WORD_READ_ONLY


def test_s04_multiple_word_docs_focus_switch_selection_readonly_and_modal(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """S-04: Secondary Word doc, third-party focus, Save As modal, selection, Read-Only pause."""
    coord, audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )

    word.guard_reason = PauseReason.WORD_READ_ONLY
    coord.start_or_resume()
    assert coord.state is SessionState.IDLE
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.WORD_READ_ONLY

    word.guard_reason = None
    coord.start_or_resume()
    asr.queued_texts = ["വാദി ബോധിപ്പിക്കുന്ന അന്യായം"]
    coord.on_audio_chunk(_make_chunk(1))
    assert coord.process_next_chunk() is True
    assert word.last_ref is not None

    asr.queued_texts = ["should-not-type-into-secondary"]
    coord.on_audio_chunk(_make_chunk(2))
    _assert_guard_pause(coord, word, view, PauseReason.SECONDARY_WORD_WINDOW)
    assert audio.discarded is True
    assert coord.queue_depth == 0
    assert word.last_ref is not None
    assert len(word.inserted_spans) == 1

    for reason in (
        PauseReason.THIRD_PARTY_FOCUS,
        PauseReason.WORD_MODAL_DIALOG,
        PauseReason.WORD_SELECTION_ACTIVE,
    ):
        word.guard_reason = None
        coord.start_or_resume()
        _assert_guard_pause(coord, word, view, reason)


def test_s06_long_session_pause_stop_cpu_lag_and_mic_unplug(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """S-06: CPU lag spike/recovery, Pause flush keeping Undo, mic unplug, and Stop cleanup."""
    clock = _FakeClock(start=10.0)
    coord, audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary, clock=clock
    )
    coord.start_or_resume()

    _fill_queue_to_lag(coord, clock, start_seq=1)
    assert coord.queue_depth == _QUEUE_CAP
    assert coord.cpu_lag_active is True
    assert view.cpu_lags[-1][0] is True
    assert view.cpu_lags[-1][1] == _QUEUE_CAP

    asr.queued_texts = ["കിഴക്ക് രാജൻ വക വസ്തു", "തെക്ക് പഞ്ചായത്ത് റോഡ്", "പടിഞ്ഞാറ് തോട്ടുവരമ്പ്"]
    assert coord.process_next_chunk() is True
    assert coord.cpu_lag_active is True
    assert coord.process_next_chunk() is True
    clock.advance(0.1)
    coord.on_audio_chunk(_make_chunk(5))
    asr.queued_texts = ["വടക്ക് സർക്കാർ പുറമ്പോക്ക്"]
    assert coord.process_next_chunk() is True
    assert coord.process_next_chunk() is True
    assert coord.cpu_lag_active is False
    assert view.cpu_lags[-1][0] is False

    asr.queued_texts = ["അവസാന പദം"]
    audio.flush_chunk = _make_chunk(6)
    coord.pause()
    assert coord.state is SessionState.PAUSED
    assert word.last_ref is not None

    coord.start_or_resume()
    audio.emit_error(MicDisconnectedError("USB headset unplugged"))
    assert coord.state is SessionState.PAUSED
    assert word.last_ref is not None

    coord.start_or_resume()
    _fill_queue_to_lag(coord, clock, start_seq=7)
    coord.stop()
    assert coord.state is SessionState.STOPPED
    assert coord.cpu_lag_active is False
    assert view.cpu_lags[-1] == (False, 0, 0)
    assert word.last_ref is None
    assert audio.discarded is True


def test_coordinator_direct_process_queued_chunk_and_reload_config(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """process_queued_chunk executes ASR->NLP->Word and reload_config returns store warnings."""
    coord, _audio, asr, _nlp, word, store, _view = _make_coordinator(
        starter_presets, starter_glossary
    )
    store.warnings = ["Recovered default settings"]
    assert coord.reload_config() == ["Recovered default settings"]

    asr.queued_texts = ["ഹർജി"]
    coord.process_queued_chunk(_make_chunk(99))
    assert word.inserted_spans == [[TextSpan(text="ഹർജി", script=ScriptKind.MALAYALAM)]]
    assert coord.process_next_chunk() is False


def test_coordinator_update_formatting_only_syncs_idle_on_reload(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """reload_config preserves active LISTENING formatting instead of overwriting from store."""
    coord, _audio, _asr, _nlp, _word, store, _view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()
    active_fmt = FormattingState(font_size_pt=_PRESET_FONT_SIZE, bold=True)
    coord.update_formatting(active_fmt)

    store.settings = AppSettings(formatting=FormattingState(font_size_pt=11.0, bold=False))
    coord.reload_config()
    assert coord.formatting == active_fmt

    coord_idle, _a2, _asr2, _nlp2, _w2, store_idle, _v2 = _make_coordinator(
        starter_presets, starter_glossary
    )
    store_idle.save_settings(AppSettings(formatting=FormattingState(font_size_pt=_ALT_FONT_SIZE)))
    coord_idle.reload_config()
    assert coord_idle.formatting.font_size_pt == _ALT_FONT_SIZE


def test_coordinator_ignores_non_listening_and_guard_on_insert(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """Pipeline ignores chunks when IDLE and pauses if Word guard triggers on insert."""
    coord, _audio, asr, _nlp, word, _store, _view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.on_audio_chunk(_make_chunk(1))
    assert coord.queue_depth == 0

    class _ErrorAsr(FakeSpeechTranscriber):
        def transcribe(self, chunk: AudioChunk) -> str:
            _ = chunk
            raise ModelLoadError("Offline model missing")

    audio = _FailingAudioSource()
    nlp = FakeTextProcessor()
    store = _FailingConfigStore(presets=starter_presets, glossary=starter_glossary)
    view = FakeStudioView()
    err_coord = DictationCoordinator(audio, _ErrorAsr(), nlp, word, store, view)
    err_coord.start_or_resume()
    err_coord.on_audio_chunk(_make_chunk(2))
    assert err_coord.process_next_chunk() is False
    assert err_coord.state is SessionState.PAUSED
    assert err_coord.queue_depth == 1
    assert view.state_events[-1][0] is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "model_load_error"

    asr.queued_texts = ["ടെക്സ്റ്റ്"]
    coord.start_or_resume()
    coord.on_audio_chunk(_make_chunk(3))
    word.guard_reason = PauseReason.THIRD_PARTY_FOCUS
    coord.process_next_chunk()
    assert coord.state is SessionState.PAUSED
    assert word.inserted_spans == []


def test_coordinator_trigger_command_when_idle_alerts_without_pausing(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """Action error while IDLE emits SafetyAlert without transitioning into PAUSED."""
    coord, _audio, _asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    word.guard_reason = PauseReason.WORD_CLOSED
    coord.trigger_command(VoiceCommand.FULL_STOP)
    assert coord.state is SessionState.IDLE
    assert view.state_events[-1][0] is SessionState.IDLE
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.WORD_CLOSED


def test_coordinator_processes_combined_spans_and_commands_with_attach(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """ProcessedOutput with spans and commands attaches commands to the inserted span."""
    coord, _audio, asr, nlp, word, _store, _view = _make_coordinator(
        starter_presets, starter_glossary
    )
    coord.start_or_resume()
    asr.queued_texts = ["ഹർജി,"]
    nlp.next_output = ProcessedOutput(
        spans=[TextSpan(text="ഹർജി", script=ScriptKind.MALAYALAM)],
        commands=[VoiceCommand.COMMA],
    )
    coord.on_audio_chunk(_make_chunk(10))
    assert coord.process_next_chunk() is True
    assert word.inserted_spans == [[TextSpan(text="ഹർജി", script=ScriptKind.MALAYALAM)]]
    assert word.inserted_commands == [VoiceCommand.COMMA]
    assert word.last_ref is not None
    assert word.last_ref.has_trailing_toolbar is True


@pytest.mark.parametrize("reason", _UNSAFE_PAUSE_REASONS_SORTED)
def test_coordinator_unsafe_word_pause_clears_active_cpu_lag(
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
    reason: PauseReason,
) -> None:
    """Unsafe-Word pauses clear active CPU lag badge via view.on_cpu_lag(False, 0, 0)."""
    clock = _FakeClock(start=20.0)
    coord, audio, _asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary, clock=clock
    )
    coord.start_or_resume()
    _fill_queue_to_lag(coord, clock, start_seq=1)
    assert coord.cpu_lag_active is True
    assert view.cpu_lags[-1][0] is True

    _assert_guard_pause(coord, word, view, reason)
    assert coord.cpu_lag_active is False
    assert coord.queue_depth == 0
    assert view.cpu_lags[-1] == (False, 0, 0)
    assert audio.discarded is True


def test_coordinator_start_or_resume_reverts_state_on_audio_start_error(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """start_or_resume() reverts _state to prev_state (IDLE or PAUSED) on audio.start error."""
    observed_states_in_start: list[SessionState] = []

    class _ObservingAudio(_FailingAudioSource):
        def start(self, on_chunk: object, on_level: object, on_error: object) -> None:
            observed_states_in_start.append(coord.state)
            super().start(on_chunk, on_level, on_error)

    audio = _ObservingAudio()
    word = _FailingWordTarget()
    store = _FailingConfigStore(presets=starter_presets, glossary=starter_glossary)
    view = FakeStudioView()
    coord = DictationCoordinator(
        audio, FakeSpeechTranscriber(), FakeTextProcessor(), word, store, view
    )

    audio.start_error = MicUnavailableError("No mic found.")
    coord.start_or_resume()
    assert observed_states_in_start[-1] is SessionState.LISTENING
    assert coord.state is SessionState.IDLE
    assert view.state_events[-1][0] is SessionState.IDLE
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "mic_unavailable"

    audio.start_error = None
    coord.start_or_resume()
    assert coord.state is SessionState.LISTENING
    coord.pause()
    assert coord.state is SessionState.PAUSED

    audio.start_error = MicDisconnectedError("Mic unplugged during resume.")
    coord.start_or_resume()
    assert observed_states_in_start[-1] is SessionState.LISTENING
    assert coord.state is SessionState.PAUSED
    assert view.state_events[-1][0] is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "mic_disconnected"


def test_coordinator_pause_and_atomic_stop_before_draining(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """pause() uses _pause_with_reason; stop() sets STOPPED before draining queued audio."""
    observed_state_during_drain: list[SessionState] = []

    class _SpyAsr(FakeSpeechTranscriber):
        def transcribe(self, chunk: AudioChunk) -> str:
            observed_state_during_drain.append(coord.state)
            coord.on_audio_chunk(_make_chunk(999))
            return super().transcribe(chunk)

    audio = _FailingAudioSource()
    asr = _SpyAsr()
    word = _FailingWordTarget()
    store = _FailingConfigStore(presets=starter_presets, glossary=starter_glossary)
    view = FakeStudioView()
    coord = DictationCoordinator(audio, asr, FakeTextProcessor(), word, store, view)

    coord.start_or_resume()
    asr.queued_texts = ["ഒന്ന്", "രണ്ട്"]
    coord.on_audio_chunk(_make_chunk(1))
    audio.flush_chunk = _make_chunk(2)
    coord.stop()

    assert observed_state_during_drain == [SessionState.STOPPED, SessionState.STOPPED]
    assert coord.state is SessionState.STOPPED
    assert coord.queue_depth == 0
    assert len(word.inserted_spans) == _TWO_LOCKS

    coord.start_or_resume()
    coord.pause()
    assert coord.state is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.USER_CLICK

    flush_calls_before = audio.stop_flush_calls
    coord.stop()
    assert coord.state is SessionState.STOPPED
    assert audio.stop_flush_calls == flush_calls_before


def test_coordinator_drain_catches_guard_domain_error_on_pause_and_stop(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """ChunkPipeline.drain() catches word.check_guard() DomainError during pause() and stop()."""
    coord, audio, asr, _nlp, word, _store, view = _make_coordinator(
        starter_presets, starter_glossary
    )

    coord.start_or_resume()
    asr.queued_texts = ["പദാവലി"]
    coord.on_audio_chunk(_make_chunk(1))
    audio.flush_chunk = _make_chunk(2)
    word.guard_error = DomainError("COM busy", code="com_busy")
    coord.pause()

    assert coord.state is SessionState.PAUSED
    assert view.state_events[-1][0] is SessionState.PAUSED

    word.guard_error = None
    coord.start_or_resume()
    asr.queued_texts = ["അവസാന പദം"]
    coord.on_audio_chunk(_make_chunk(3))
    word.guard_error = WordFocusError("COM disconnected")
    coord.stop()

    assert coord.state is SessionState.STOPPED
    assert audio.discarded is True
    assert word.last_ref is None
    assert view.undo_states[-1] is False
    assert view.state_events[-1] == (SessionState.STOPPED, None)


def test_coordinator_start_surfaces_config_warnings_and_apply_preset_save_error(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """start_or_resume surfaces reload warnings; apply_preset surfaces save errors cleanly."""
    coord, _audio, _asr, _nlp, _word, store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    store.warnings = ["Settings corrupted; defaults restored", "Glossary recovered"]

    coord.start_or_resume()
    assert coord.state is SessionState.LISTENING
    state, alert = view.state_events[-1]
    assert state is SessionState.LISTENING
    assert alert is not None
    assert alert.level is AlertLevel.WARNING
    assert alert.code == "config_recovery_warning"
    assert "Settings corrupted; defaults restored" in alert.message
    assert "Glossary recovered" in alert.message

    store.save_error = BackupError("Settings file read-only")
    coord.apply_preset("builtin-affidavit")
    assert coord.state is SessionState.LISTENING
    save_state, save_alert = view.state_events[-1]
    assert save_state is SessionState.LISTENING
    assert save_alert is not None
    assert save_alert.level is AlertLevel.ERROR
    assert save_alert.code == "backup_error"
    assert view.formatting_events[-1][0].malayalam_font != ""


def test_coordinator_syncs_input_device_on_reload_and_start_and_alerts_missing_mic(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """Coordinator syncs settings.input_device_name to AudioSourcePort and alerts missing mic."""
    coord, audio, _asr, _nlp, _word, store, view = _make_coordinator(
        starter_presets, starter_glossary
    )
    assert coord.list_input_devices() == ["Built-in Mic", "USB Headset Mic"]

    store.settings = AppSettings(input_device_name="USB Headset Mic")
    coord.reload_config()
    assert audio.selected_device == "USB Headset Mic"

    audio.start_error = MicUnavailableError("Selected microphone 'USB Headset Mic' is unavailable.")
    coord.start_or_resume()
    assert coord.state is SessionState.IDLE
    assert audio.selected_history[-1] == "USB Headset Mic"
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].level is AlertLevel.ERROR
    assert view.state_events[-1][1].code == "mic_unavailable"
    assert "USB Headset Mic" in view.state_events[-1][1].message


def test_coordinator_select_input_device_persists_and_refuses_while_listening(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> None:
    """select_input_device persists valid changes when idle/paused and refuses while LISTENING."""
    coord, audio, _asr, _nlp, _word, store, view = _make_coordinator(
        starter_presets, starter_glossary
    )

    coord.select_input_device("  USB Headset Mic  ")
    assert store.settings.input_device_name == "USB Headset Mic"
    assert audio.selected_device == "USB Headset Mic"

    coord.select_input_device("   ")
    assert store.settings.input_device_name is None
    assert audio.selected_device is None

    coord.start_or_resume()
    assert coord.state is SessionState.LISTENING
    coord.select_input_device("USB Headset Mic")
    assert coord.state is SessionState.LISTENING
    assert store.settings.input_device_name is None
    assert audio.selected_device is None
    last_state, last_alert = view.state_events[-1]
    assert last_state is SessionState.LISTENING
    assert last_alert is not None
    assert last_alert.level is AlertLevel.WARNING
    assert last_alert.code == "mic_switch_while_listening"

    coord.pause()
    assert coord.state is SessionState.PAUSED
    coord.select_input_device("USB Headset Mic")
    assert store.settings.input_device_name == "USB Headset Mic"
    assert audio.selected_device == "USB Headset Mic"

    store.save_error = BackupError("Settings file read-only")
    coord.select_input_device("Built-in Mic")
    assert store.settings.input_device_name == "USB Headset Mic"
    assert audio.selected_device == "USB Headset Mic"
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "backup_error"
