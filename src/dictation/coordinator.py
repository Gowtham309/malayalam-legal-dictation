"""Dictation session coordinator implementing DictationControllerPort."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from src.dictation.alerts import (
    alert_for_error,
    alert_for_pause_reason,
    config_warning_alert,
    log_event,
    log_state_change,
    resolve_error_pause,
)
from src.dictation.config_sync import ConfigFormattingSync
from src.dictation.pipeline import (
    ChunkPipeline,
    PipelineCallbacks,
    PipelinePorts,
    finalize_pause_audio,
    safe_stop_and_flush,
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
        self._last_engine_status = self._config.engine_status
        self._word_actions = WordActionHandler(word, view)
        self._pipeline = ChunkPipeline(
            PipelinePorts(asr=asr, nlp=nlp, word=word, view=view),
            PipelineCallbacks(
                get_formatting=lambda: self.formatting,
                on_error=self._handle_action_error,
                on_guard=self._on_guard_hit,
            ),
            clock=clock,
        )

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
        self._sync_engine_status()
        return warnings

    def fallback_to_cpu(self) -> None:
        """Switch BALANCED (large-v3-turbo-ct2) to CPU int8, clear alert, and keep queued audio."""
        if self.state == SessionState.LISTENING:
            self.pause()
        self._config.fallback_to_cpu()
        self._sync_engine_status(force=True)
        self._view.on_session_state(self.state, None)

    def list_input_devices(self) -> list[str]:
        """Return deduplicated OS input microphone names from AudioSourcePort."""
        return self._audio.list_input_devices()

    def select_input_device(self, device_name: str | None) -> None:
        """Persist and select input microphone; refuse mid-session changes while LISTENING."""
        if self.state == SessionState.LISTENING:
            self._emit_state_alert(_LISTENING_MIC_SWITCH_ALERT)
            return
        self._config.update_input_device(
            device_name, self._audio, lambda exc: self._emit_state_alert(alert_for_error(exc))
        )

    def start_or_resume(self) -> None:
        """Start or resume dictation after locking Word and refreshing glossary/presets."""
        if self.state == SessionState.LISTENING:
            return
        prev_state = self.state
        transitioned = False
        try:
            warnings = self.reload_config()
            if not self._word_actions.lock_and_check(self._on_guard_hit):
                return
            with self._lock:
                if self._state == SessionState.LISTENING:
                    return
                prev_state, self._state = self._state, SessionState.LISTENING
                transitioned = True
            self._audio.start(self.on_audio_chunk, self._on_audio_level, self._on_audio_error)
        except DomainError as exc:
            if transitioned:
                with self._lock:
                    self._state = prev_state
            self._emit_state_alert(alert_for_error(exc))
            return
        log_state_change(prev_state.value, SessionState.LISTENING.value)
        self._view.on_session_state(SessionState.LISTENING, config_warning_alert(warnings))
        self._view.on_undo_available(self._word.can_undo())

    def pause(self) -> None:
        """Pause dictation, flush in-flight audio into Word, and preserve LastInsertionRef."""
        if self.state != SessionState.LISTENING:
            return
        self._pause_with_reason(
            PauseReason.USER_CLICK, alert_for_pause_reason(PauseReason.USER_CLICK)
        )

    def stop(self) -> None:
        """Stop session, flush in-flight audio, then clear buffers and LastInsertionRef."""
        with self._lock:
            prev_state = self._state
            if prev_state == SessionState.STOPPED:
                return
            self._state = SessionState.STOPPED
        stop_and_clear_session(self._audio, self._pipeline, self._word, self._view, prev_state)
        log_state_change(prev_state.value, SessionState.STOPPED.value)
        self._view.on_session_state(SessionState.STOPPED, None)
        self._view.on_undo_available(False)

    def poll_word_guard(self) -> None:
        """Check Word focus/dialog/read-only/selection guard while LISTENING."""
        if self.state != SessionState.LISTENING:
            return
        try:
            if (reason := self._word_actions.check_guard()) is not None:
                self._pause_with_reason(reason, alert_for_pause_reason(reason))
        except DomainError as exc:
            reason, alert = resolve_error_pause(exc, PauseReason.WORD_CLOSED)
            if reason is not None:
                self._pause_with_reason(reason, alert)

    def on_audio_chunk(self, chunk: AudioChunk) -> None:
        """Enqueue captured RAM chunk up to cap=3 or drop and trigger CPU-lag badge."""
        if self.state != SessionState.LISTENING:
            log_event(logging.DEBUG, "chunk_ignored", state=self.state.value, seq_id=chunk.seq_id)
            return
        self._pipeline.enqueue(chunk)

    def process_next_chunk(self) -> bool:
        """Pop oldest queued chunk and run ASR -> NLP -> Word; return False if empty."""
        ran = self._pipeline.process_next()
        if ran:
            self._sync_engine_status()
        return ran

    def process_queued_chunk(self, chunk: AudioChunk) -> None:
        """Transcribe one RAM chunk, normalize/parse commands, and insert into Word."""
        self._pipeline.process_chunk(chunk)
        self._sync_engine_status()

    def trigger_command(self, cmd: VoiceCommand) -> None:
        """Insert a Studio toolbar punctuation/break/heading command without pausing."""
        self._word_actions.trigger_command(
            cmd, self.formatting, self._on_guard_hit, self._handle_action_error
        )

    def undo_last_phrase(self) -> None:
        """Undo the most recent spoken phrase plus any attached trailing toolbar commands."""
        self._word_actions.undo_last_phrase(
            self._on_guard_hit, self._handle_action_error, self._emit_state_alert
        )

    def update_formatting(self, fmt: FormattingState) -> None:
        """Update active Studio formatting state and persist preference."""
        self._config.update_formatting(fmt, lambda e: self._emit_state_alert(alert_for_error(e)))

    def apply_preset(self, preset_id: str) -> None:
        """Apply a layout preset forward in Word and update active Studio formatting."""
        self._config.apply_preset(
            preset_id, self._word, self._emit_state_alert, self._handle_action_error
        )

    def _enter_paused_state(self, reason: PauseReason | None = None) -> SessionState | None:
        with self._lock:
            prev_state = self._state
            if prev_state != SessionState.LISTENING:
                reason_val = reason.value if reason is not None else "asr_error"
                log_event(logging.DEBUG, "pause_ignored", state=prev_state.value, reason=reason_val)
                return None
            self._state = SessionState.PAUSED
            return prev_state

    def _pause_with_reason(self, reason: PauseReason, alert: SafetyAlert) -> None:
        if (prev_state := self._enter_paused_state(reason)) is None:
            return
        finalize_pause_audio(self._audio, self._pipeline, self._view, reason)
        log_state_change(prev_state.value, SessionState.PAUSED.value, reason)
        self._view.on_session_state(SessionState.PAUSED, alert)
        self._view.on_undo_available(self._word.can_undo())

    def _emit_state_alert(self, alert: SafetyAlert) -> None:
        log_event(logging.WARNING, "session_alert", state=self.state.value, error_code=alert.code)
        self._view.on_session_state(self.state, alert)

    def _pause_or_alert(self, reason: PauseReason | None, alert: SafetyAlert) -> None:
        if self.state == SessionState.LISTENING and reason is not None:
            self._pause_with_reason(reason, alert)
        else:
            self._emit_state_alert(alert)

    def _on_guard_hit(self, reason: PauseReason) -> None:
        self._pause_or_alert(reason, alert_for_pause_reason(reason))

    def _sync_engine_status(self, *, force: bool = False) -> None:
        current = self.engine_status
        if not force and current == self._last_engine_status:
            return
        self._last_engine_status = current
        if callable(on_status := getattr(self._view, "on_engine_status", None)):
            on_status(current)

    def _pause_for_asr_error(self, alert: SafetyAlert) -> None:
        if (prev_state := self._enter_paused_state()) is None:
            self._emit_state_alert(alert)
            return
        if (flushed := safe_stop_and_flush(self._audio)) is not None:
            self._pipeline.enqueue(flushed)
        log_state_change(prev_state.value, SessionState.PAUSED.value)
        self._sync_engine_status(force=True)
        self._view.on_session_state(SessionState.PAUSED, alert)
        self._view.on_undo_available(self._word.can_undo())

    def _handle_action_error(self, exc: DomainError) -> None:
        if isinstance(exc, ModelLoadError):
            self._pause_for_asr_error(alert_for_error(exc))
            return
        self._pause_or_alert(*resolve_error_pause(exc))

    def _on_audio_level(self, rms: float) -> None:
        if self.state == SessionState.LISTENING:
            self._view.on_mic_level(rms)

    def _on_audio_error(self, error: DomainError) -> None:
        log_event(logging.ERROR, "audio_error", error_code=error.code)
        self._pause_or_alert(*resolve_error_pause(error, PauseReason.MIC_UNAVAILABLE))
