"""Dictation session coordinator implementing DictationControllerPort."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from src.dictation.alerts import (
    alert_for_error,
    alert_for_pause_reason,
    emit_state_alert,
    handle_ignored_pause,
    log_event,
    notify_session_started,
    notify_session_stopped,
    resolve_error_pause,
    resolve_pause_alert,
)
from src.dictation.config_sync import ConfigFormattingSync
from src.dictation.pipeline import (
    ChunkPipeline,
    PipelineCallbacks,
    PipelinePorts,
    complete_pause_transition,
    stop_and_clear_session,
)
from src.dictation.word_actions import WordActionHandler
from src.domain.constants import WORD_GUARD_POLL_MS
from src.domain.enums import AlertLevel, PauseReason, SessionState, VoiceCommand
from src.domain.errors import DomainError, ModelLoadError
from src.domain.models import AudioChunk, FormattingState, SafetyAlert
from src.domain.ports import (
    AudioSourcePort,
    ConfigStorePort,
    SpeechTranscriberPort,
    StudioViewPort,
    TextProcessorPort,
    WordTargetPort,
)

_LISTENING_MIC_SWITCH_ALERT = SafetyAlert(
    level=AlertLevel.WARNING,
    code="mic_switch_while_listening",
    message="Pause or stop dictation before switching the input microphone.",
)


class DictationCoordinator:
    """Session state machine, Word guard polling, and controller actions."""

    guard_poll_interval_ms: int = WORD_GUARD_POLL_MS

    def __init__(  # noqa: PLR0913, PLR0917 - matches LLD §3.1 6-port constructor contract
        self,
        audio: AudioSourcePort,
        asr: SpeechTranscriberPort,
        nlp: TextProcessorPort,
        word: WordTargetPort,
        store: ConfigStorePort,
        view: StudioViewPort,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._audio, self._word, self._view = audio, word, view
        self._lock = threading.RLock()
        self._state = SessionState.IDLE
        self._config = ConfigFormattingSync(store, asr, nlp, view)
        self._word_actions = WordActionHandler(word, view)
        self._pipeline = ChunkPipeline(
            PipelinePorts(asr=asr, nlp=nlp, word=word, view=view),
            PipelineCallbacks(lambda: self.formatting, self._handle_error, self._pause_or_alert),
            clock=clock,
        )
        self._pause_ports = (audio, self._pipeline, word, view)

    @property
    def state(self) -> SessionState:
        with self._lock:
            return self._state

    @property
    def queue_depth(self) -> int:
        return self._pipeline.queue_depth

    @property
    def formatting(self) -> FormattingState:
        return self._config.formatting

    @property
    def cpu_lag_active(self) -> bool:
        return self._pipeline.lag_active

    @property
    def engine_status(self) -> str:
        """Return verified runtime ASR accelerator status."""
        return self._config.engine_status

    def reload_config(self) -> list[str]:
        """Reload settings, presets, and glossary from store and sync ASR/NLP/audio."""
        warnings = self._config.reload(self.state, self._audio)
        self._config.sync_engine_status()
        return warnings

    def fallback_to_cpu(self) -> None:
        """Switch BALANCED (large-v3-turbo-ct2) to CPU int8, clear alert, and keep queued audio."""
        if self.state == SessionState.LISTENING:
            self.pause()
        self._config.fallback_to_cpu()
        self._config.sync_engine_status(force=True)
        self._view.on_session_state(self.state, None)

    def list_input_devices(self) -> list[str]:
        """Return deduplicated OS input microphone names from AudioSourcePort."""
        return self._audio.list_input_devices()

    def select_input_device(self, device_name: str | None) -> None:
        """Persist and select input microphone; refuse mid-session changes while LISTENING."""
        if self.state == SessionState.LISTENING:
            self._emit_alert(_LISTENING_MIC_SWITCH_ALERT)
            return
        self._config.update_input_device(device_name, self._audio, self._emit_alert)

    def start_or_resume(self) -> None:
        """Start or resume dictation after locking Word and refreshing glossary/presets."""
        if self.state == SessionState.LISTENING:
            return
        prev_state, transitioned = self.state, False
        try:
            warnings = self.reload_config()
            if not self._word_actions.lock_and_check(self._pause_or_alert):
                return
            with self._lock:
                if self._state == SessionState.LISTENING:
                    return
                prev_state, self._state, transitioned = self._state, SessionState.LISTENING, True
            self._audio.start(self.on_audio_chunk, self._on_audio_level, self._on_audio_error)
        except DomainError as exc:
            if transitioned:
                with self._lock:
                    self._state = prev_state
            self._emit_alert(exc)
            return
        notify_session_started(self._view, self._word, prev_state, warnings)

    def pause(self) -> None:
        """Pause dictation, flush in-flight audio into Word, and preserve LastInsertionRef."""
        if self.state == SessionState.LISTENING:
            self._pause_with_reason(PauseReason.USER_CLICK)

    def stop(self) -> None:
        """Stop session, flush in-flight audio, then clear buffers and LastInsertionRef."""
        with self._lock:
            prev_state = self._state
            if prev_state == SessionState.STOPPED:
                return
            self._state = SessionState.STOPPED
        stop_and_clear_session(self._audio, self._pipeline, self._word, self._view, prev_state)
        notify_session_stopped(self._view, prev_state)

    def poll_word_guard(self) -> None:
        """Check Word focus/dialog/read-only/selection guard while LISTENING."""
        if self.state == SessionState.LISTENING:
            self._word_actions.poll_guard(self._pause_with_reason)

    def on_audio_chunk(self, chunk: AudioChunk) -> None:
        """Enqueue captured RAM chunk up to cap=3 or drop and trigger CPU-lag badge."""
        if self.state != SessionState.LISTENING:
            log_event(logging.DEBUG, "chunk_ignored", state=self.state.value, seq_id=chunk.seq_id)
            return
        self._pipeline.enqueue(chunk)

    def process_next_chunk(self) -> bool:
        """Pop oldest queued chunk and run ASR -> NLP -> Word; return False if empty/paused."""
        if self.state == SessionState.LISTENING and self._pipeline.process_next():
            self._config.sync_engine_status()
            return True
        return False

    def process_queued_chunk(self, chunk: AudioChunk) -> None:
        """Transcribe one RAM chunk, normalize/parse commands, and insert into Word."""
        self._pipeline.process_chunk(chunk)
        self._config.sync_engine_status()

    def trigger_command(self, cmd: VoiceCommand) -> None:
        """Insert a Studio toolbar punctuation/break/heading command without pausing."""
        self._word_actions.trigger_command(
            cmd, self.formatting, self._pause_or_alert, self._handle_error
        )

    def undo_last_phrase(self) -> None:
        """Undo the most recent spoken phrase plus any attached trailing toolbar commands."""
        self._word_actions.undo_last_phrase(
            self._pause_or_alert, self._handle_error, self._emit_alert
        )

    def update_formatting(self, fmt: FormattingState) -> None:
        """Update active Studio formatting state and persist preference."""
        self._config.update_formatting(fmt, self._emit_alert)

    def apply_preset(self, preset_id: str) -> None:
        """Apply a layout preset forward in Word and update active Studio formatting."""
        self._config.apply_preset(preset_id, self._word, self._emit_alert, self._handle_error)

    def _pause_with_reason(
        self, reason: PauseReason | None, alert: SafetyAlert | None = None
    ) -> None:
        resolved = resolve_pause_alert(reason, alert)
        with self._lock:
            if self._state != SessionState.LISTENING:
                handle_ignored_pause(self._view, self._state, reason, resolved)
                return
            prev_state, self._state = self._state, SessionState.PAUSED
        if reason is None:
            self._config.sync_engine_status(force=True)
        complete_pause_transition(self._pause_ports, prev_state, reason, resolved)

    def _emit_alert(self, item: SafetyAlert | DomainError) -> None:
        alert = alert_for_error(item) if isinstance(item, DomainError) else item
        emit_state_alert(self._view, self.state, alert)

    def _pause_or_alert(self, reason: PauseReason | None, alert: SafetyAlert | None = None) -> None:
        if self.state == SessionState.LISTENING and reason is not None:
            self._pause_with_reason(reason, alert)
        elif (
            resolved := alert or (alert_for_pause_reason(reason) if reason else None)
        ) is not None:
            self._emit_alert(resolved)

    def _handle_error(self, exc: DomainError, fallback: PauseReason | None = None) -> None:
        if isinstance(exc, ModelLoadError):
            self._pause_with_reason(None, alert_for_error(exc))
        else:
            self._pause_or_alert(*resolve_error_pause(exc, fallback))

    def _on_audio_level(self, rms: float) -> None:
        if self.state == SessionState.LISTENING:
            self._view.on_mic_level(rms)

    def _on_audio_error(self, error: DomainError) -> None:
        log_event(logging.ERROR, "audio_error", error_code=error.code)
        self._handle_error(error, PauseReason.MIC_UNAVAILABLE)
