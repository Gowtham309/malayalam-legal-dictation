"""Word focus guard, toolbar command insertion, and single-phrase undo helper."""

from __future__ import annotations

import logging
from collections.abc import Callable

from src.dictation.alerts import (
    alert_for_error,
    alert_for_pause_reason,
    log_event,
    resolve_error_pause,
)
from src.domain.enums import PauseReason, VoiceCommand
from src.domain.errors import DomainError, UndoConflictError
from src.domain.models import FormattingState, SafetyAlert
from src.domain.ports import StudioViewPort, WordTargetPort


class WordActionHandler:
    """Executes guarded MS Word lock, toolbar command, and undo actions."""

    def __init__(self, word: WordTargetPort, view: StudioViewPort) -> None:
        self._word = word
        self._view = view

    def lock_and_check(self, on_guard: Callable[[PauseReason], None]) -> bool:
        """Lock active Word doc and verify guard; return False if blocked."""
        self._word.set_whitelisted_hwnds(self._view.get_whitelisted_hwnds())
        self._word.lock_active_document()
        if (reason := self._word.check_guard()) is not None:
            on_guard(reason)
            return False
        return True

    def check_guard(self) -> PauseReason | None:
        """Sync whitelisted HWNDs and check Word guard."""
        self._word.set_whitelisted_hwnds(self._view.get_whitelisted_hwnds())
        return self._word.check_guard()

    def poll_guard(self, on_pause: Callable[[PauseReason, SafetyAlert], None]) -> None:
        """Check Word guard while listening and invoke on_pause on block or Word error."""
        try:
            if (reason := self.check_guard()) is not None:
                on_pause(reason, alert_for_pause_reason(reason))
        except DomainError as exc:
            reason, alert = resolve_error_pause(exc, PauseReason.WORD_CLOSED)
            if reason is not None:
                on_pause(reason, alert)

    def trigger_command(
        self,
        cmd: VoiceCommand,
        fmt: FormattingState,
        on_guard: Callable[[PauseReason], None],
        on_error: Callable[[DomainError], None],
    ) -> None:
        """Insert a Studio toolbar command into Word if guard passes."""
        try:
            if (reason := self.check_guard()) is not None:
                on_guard(reason)
                return
            self._word.insert_command(cmd, fmt, attach_to_last=True)
            self._view.on_undo_available(self._word.can_undo())
            log_event(logging.INFO, "toolbar_command", cmd=cmd.value)
        except DomainError as exc:
            on_error(exc)

    def undo_last_phrase(
        self,
        on_guard: Callable[[PauseReason], None],
        on_error: Callable[[DomainError], None],
        on_alert: Callable[[SafetyAlert], None],
    ) -> None:
        """Undo the most recent spoken phrase plus trailing toolbar commands."""
        try:
            if (reason := self.check_guard()) is not None:
                on_guard(reason)
                return
            undone = self._word.undo_last_insertion()
            can_undo = self._word.can_undo()
            self._view.on_undo_available(can_undo)
            log_event(logging.INFO, "undo_last_phrase", undone=undone, can_undo=can_undo)
        except UndoConflictError as exc:
            self._view.on_undo_available(self._word.can_undo())
            log_event(logging.WARNING, "undo_conflict", error_code=exc.code)
            on_alert(alert_for_error(exc))
        except DomainError as exc:
            on_error(exc)
