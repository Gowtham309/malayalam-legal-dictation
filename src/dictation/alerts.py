"""Structured telemetry logging and safety alert mapping for dictation."""

from __future__ import annotations

import logging

from src.domain.enums import AlertLevel, PauseReason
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
