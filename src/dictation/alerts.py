"""Structured telemetry logging and safety alert mapping for dictation."""

from __future__ import annotations

import logging

from src.domain.enums import AlertLevel, PauseReason, SessionState
from src.domain.errors import (
    AudioError,
    DomainError,
    MicDisconnectedError,
    MicUnavailableError,
    ModelLoadError,
    UndoConflictError,
    ValidationError,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
    WordSelectionError,
)
from src.domain.models import SafetyAlert
from src.domain.ports import StudioViewPort, WordTargetPort

logger = logging.getLogger("src.dictation.coordinator")

PAUSE_ALERTS: dict[PauseReason, tuple[AlertLevel, str]] = {
    PauseReason.USER_CLICK: (AlertLevel.INFO, "Dictation paused."),
    PauseReason.THIRD_PARTY_FOCUS: (
        AlertLevel.WARNING,
        "Dictation paused because another window is active. Click back into Word and Resume.",
    ),
    PauseReason.SECONDARY_WORD_WINDOW: (
        AlertLevel.WARNING,
        "Dictation paused because another Word window is active. Return to the locked document.",
    ),
    PauseReason.WORD_CLOSED: (
        AlertLevel.WARNING,
        "Dictation paused because Microsoft Word is closed or has no open document.",
    ),
    PauseReason.WORD_MODAL_DIALOG: (
        AlertLevel.WARNING,
        "Dictation paused because a dialog is open in Microsoft Word. Close it and Resume.",
    ),
    PauseReason.WORD_READ_ONLY: (
        AlertLevel.WARNING,
        "Dictation paused because the Word document is Read-Only or in Protected View.",
    ),
    PauseReason.WORD_SELECTION_ACTIVE: (
        AlertLevel.WARNING,
        "Dictation paused because text is selected in Word. Place the cursor and Resume.",
    ),
    PauseReason.MIC_DISCONNECTED: (
        AlertLevel.ERROR,
        "Microphone disconnected. Reconnect your microphone and press Resume.",
    ),
    PauseReason.MIC_UNAVAILABLE: (
        AlertLevel.ERROR,
        "No usable microphone is available. Check your microphone and try again.",
    ),
}

UNSAFE_WORD_PAUSE_REASONS: frozenset[PauseReason] = frozenset(
    {
        PauseReason.THIRD_PARTY_FOCUS,
        PauseReason.SECONDARY_WORD_WINDOW,
        PauseReason.WORD_CLOSED,
        PauseReason.WORD_MODAL_DIALOG,
        PauseReason.WORD_READ_ONLY,
        PauseReason.WORD_SELECTION_ACTIVE,
    }
)

_ERROR_PAUSE_REASONS: tuple[tuple[type[DomainError], PauseReason], ...] = (
    (MicDisconnectedError, PauseReason.MIC_DISCONNECTED),
    (MicUnavailableError, PauseReason.MIC_UNAVAILABLE),
    (WordReadOnlyError, PauseReason.WORD_READ_ONLY),
    (WordDialogError, PauseReason.WORD_MODAL_DIALOG),
    (WordSelectionError, PauseReason.WORD_SELECTION_ACTIVE),
    (WordFocusError, PauseReason.WORD_CLOSED),
)


def log_event(level: int, event: str, **fields: object) -> None:
    """Emit structured key=value telemetry without dictated text or audio."""
    parts = [f"event={event}", *(f"{key}={value}" for key, value in fields.items())]
    logger.log(level, " ".join(parts))


def log_state_change(prev_state: str, next_state: str, reason: PauseReason | None = None) -> None:
    """Emit a structured state transition log line."""
    extra = {"reason": reason.value} if reason is not None else {}
    log_event(logging.INFO, "state_change", prev_state=prev_state, next_state=next_state, **extra)


def alert_for_pause_reason(reason: PauseReason) -> SafetyAlert:
    """Build a user-facing SafetyAlert for an explicit PauseReason."""
    level, message = PAUSE_ALERTS[reason]
    return SafetyAlert(level=level, code=reason.value, message=message, pause_reason=reason)


def pause_reason_for_error(exc: DomainError) -> PauseReason | None:
    """Map a DomainError code or subclass to a PauseReason if applicable."""
    try:
        return PauseReason(exc.code)
    except ValueError:
        for err_type, reason in _ERROR_PAUSE_REASONS:
            if isinstance(exc, err_type):
                return reason
    return None


def alert_for_error(exc: DomainError, pause_reason: PauseReason | None = None) -> SafetyAlert:
    """Translate a DomainError into a non-crashing SafetyAlert."""
    resolved_reason = pause_reason if pause_reason is not None else pause_reason_for_error(exc)
    if isinstance(exc, (AudioError, ModelLoadError)):
        level = AlertLevel.ERROR
    elif isinstance(exc, (WordFocusError, UndoConflictError, ValidationError)):
        level = AlertLevel.WARNING
    else:
        level = AlertLevel.ERROR
    return SafetyAlert(
        level=level,
        code=exc.code,
        message=exc.user_message,
        pause_reason=resolved_reason,
    )


def config_warning_alert(warnings: list[str]) -> SafetyAlert | None:
    """Translate config/store recovery warnings into a non-blocking SafetyAlert."""
    if not warnings:
        return None
    log_event(logging.WARNING, "config_recovery_warning", warning_count=len(warnings))
    return SafetyAlert(
        level=AlertLevel.WARNING,
        code="config_recovery_warning",
        message="; ".join(warnings),
    )


def resolve_error_pause(
    exc: DomainError, fallback_reason: PauseReason | None = None
) -> tuple[PauseReason | None, SafetyAlert]:
    """Return (pause_reason, SafetyAlert) for a DomainError with optional fallback."""
    reason = pause_reason_for_error(exc) or fallback_reason
    return reason, alert_for_error(exc, reason)


def emit_state_alert(view: StudioViewPort, state: SessionState, alert: SafetyAlert) -> None:
    """Log and forward a non-crashing SafetyAlert for the current session state."""
    log_event(logging.WARNING, "session_alert", state=state.value, error_code=alert.code)
    view.on_session_state(state, alert)


def resolve_pause_alert(reason: PauseReason | None, alert: SafetyAlert | None) -> SafetyAlert:
    """Return explicit SafetyAlert or derive one from a PauseReason."""
    if alert is not None:
        return alert
    assert reason is not None
    return alert_for_pause_reason(reason)


def handle_ignored_pause(
    view: StudioViewPort, state: SessionState, reason: PauseReason | None, alert: SafetyAlert
) -> None:
    """Log ignored pause transition and forward alert if triggered by ASR error."""
    r_val = reason.value if reason is not None else "asr_error"
    log_event(logging.DEBUG, "pause_ignored", state=state.value, reason=r_val)
    if reason is None:
        emit_state_alert(view, state, alert)


def notify_engine_status(
    view: StudioViewPort, current: str, last: str, *, force: bool = False
) -> str:
    """Notify view.on_engine_status when accelerator status changes or force=True."""
    if (force or current != last) and callable(
        on_status := getattr(view, "on_engine_status", None)
    ):
        on_status(current)
    return current


def notify_session_started(
    view: StudioViewPort, word: WordTargetPort, prev_state: SessionState, warnings: list[str]
) -> None:
    """Emit state transition telemetry and UI updates on entering LISTENING."""
    log_state_change(prev_state.value, SessionState.LISTENING.value)
    view.on_session_state(SessionState.LISTENING, config_warning_alert(warnings))
    view.on_undo_available(word.can_undo())


def notify_session_stopped(view: StudioViewPort, prev_state: SessionState) -> None:
    """Emit state transition telemetry and UI updates on entering STOPPED."""
    log_state_change(prev_state.value, SessionState.STOPPED.value)
    view.on_session_state(SessionState.STOPPED, None)
    view.on_undo_available(False)
