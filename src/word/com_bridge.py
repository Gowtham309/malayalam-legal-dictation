"""MS Word COM bridge implementing WordTargetPort on a single STA thread."""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Sequence

from src.domain.enums import PauseReason, ScriptKind, VoiceCommand
from src.domain.errors import (
    UndoConflictError,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
    WordSelectionError,
)
from src.domain.models import FormattingState, LastInsertionRef, LayoutPreset, TextSpan
from src.word.com_client import PyWin32WordComClient, WordComClient, WordWindowSnapshot
from src.word.focus_guard import Win32FocusGuard
from src.word.formatting import COMMAND_TEXT_MAP, resolve_formatting

LOGGER = logging.getLogger(__name__)
DEFAULT_LINE_SPACING = 1.5

_PAUSE_ERROR_MAP: dict[PauseReason, tuple[type[WordFocusError], str]] = {
    PauseReason.WORD_MODAL_DIALOG: (WordDialogError, "Microsoft Word has an open dialog."),
    PauseReason.WORD_READ_ONLY: (
        WordReadOnlyError,
        "Active Microsoft Word document is Read-Only or in Protected View.",
    ),
    PauseReason.WORD_SELECTION_ACTIVE: (
        WordSelectionError,
        "Text is selected in Microsoft Word; place a single cursor before dictating.",
    ),
    PauseReason.WORD_CLOSED: (WordFocusError, "Microsoft Word document is closed or missing."),
    PauseReason.SECONDARY_WORD_WINDOW: (
        WordFocusError,
        "Focus moved to a secondary Microsoft Word window.",
    ),
    PauseReason.THIRD_PARTY_FOCUS: (
        WordFocusError,
        "Focus moved away from Microsoft Word to another application.",
    ),
}


def _pause_reason_to_error(reason: PauseReason) -> WordFocusError:
    err_cls, msg = _PAUSE_ERROR_MAP.get(reason, (WordFocusError, "Microsoft Word focus lost."))
    return err_cls(msg)


def _check_snapshot_guard(
    snapshot: WordWindowSnapshot, locked_hwnd: int | None, locked_doc_id: str | None
) -> PauseReason | None:
    if snapshot.is_protected_view or snapshot.is_read_only:
        return PauseReason.WORD_READ_ONLY
    if snapshot.hwnd != locked_hwnd or snapshot.doc_id != locked_doc_id:
        return PauseReason.SECONDARY_WORD_WINDOW
    if snapshot.sel_start != snapshot.sel_end:
        return PauseReason.WORD_SELECTION_ACTIVE
    return None


def _is_last_ref_intact(
    com: WordComClient, ref: LastInsertionRef | None, snapshot: WordWindowSnapshot
) -> bool:
    if ref is None or snapshot.doc_id != ref.doc_id:
        return False
    if snapshot.sel_start != ref.end_pos or snapshot.sel_end != ref.end_pos:
        return False
    try:
        return com.read_range_text(ref.start_pos, ref.end_pos) == ref.expected_text
    except WordFocusError:
        return False


def _build_insertion_ref(
    doc_id: str,
    prev_ref: LastInsertionRef | None,
    bounds: tuple[int, int],
    inserted_text: str,
    *,
    attach: bool,
) -> LastInsertionRef:
    ins_start, cur_end = bounds
    if attach and prev_ref is not None:
        return LastInsertionRef(
            doc_id=doc_id,
            start_pos=prev_ref.start_pos,
            end_pos=cur_end,
            expected_text=prev_ref.expected_text + inserted_text,
            has_trailing_toolbar=True,
        )
    return LastInsertionRef(doc_id, ins_start, cur_end, inserted_text, False)


class WordComBridge:
    """WordTargetPort implementation enforcing focus guard, fonts, presets, and Undo."""

    def __init__(
        self,
        guard: Win32FocusGuard,
        installed_ml_fonts: set[str],
        installed_en_fonts: set[str],
        com_client: WordComClient | None = None,
    ) -> None:
        self._guard = guard
        self._installed_ml_fonts = set(installed_ml_fonts)
        self._installed_en_fonts = set(installed_en_fonts)
        self._com: WordComClient = com_client if com_client is not None else PyWin32WordComClient()
        self._whitelisted_hwnds: set[int] = set()
        self._locked_doc_id: str | None = None
        self._locked_hwnd: int | None = None
        self._locked_pid: int = 0
        self._last_ref: LastInsertionRef | None = None
        self._active_line_spacing: float = DEFAULT_LINE_SPACING
        self._heading_numbering_enabled: bool = True

    def set_whitelisted_hwnds(self, hwnds: Sequence[int]) -> None:
        self._whitelisted_hwnds = {int(h) for h in hwnds if h > 0}

    def lock_active_document(self) -> str:
        snapshot, pid = self._validate_editable_target(
            "Active Word document is Read-Only or in Protected View."
        )
        if snapshot.sel_start != snapshot.sel_end:
            raise WordSelectionError("Clear highlighted selection in Word before dictating.")
        if self._last_ref is not None and self._last_ref.doc_id != snapshot.doc_id:
            self._last_ref = None
        self._locked_doc_id = snapshot.doc_id
        self._locked_hwnd = snapshot.hwnd
        self._locked_pid = pid
        LOGGER.info("word_doc_locked hwnd=%s", snapshot.hwnd)
        return snapshot.doc_id

    def check_guard(self) -> PauseReason | None:
        reason, _ = self._check_guard_with_snapshot()
        return reason

    def insert_spans(
        self, spans: Sequence[TextSpan], fmt: FormattingState, *, attach_to_last: bool
    ) -> LastInsertionRef | None:
        snapshot, resolved_fmt, attach = self._prepare_insertion(fmt, attach_to_last=attach_to_last)
        ins_start, cur_end, inserted_any = snapshot.sel_start, snapshot.sel_start, False
        for span in spans:
            norm = unicodedata.normalize("NFC", span.text)
            if not norm:
                continue
            _, cur_end = self._com.insert_text_run(
                norm, span.script, resolved_fmt, self._active_line_spacing
            )
            inserted_any = True
        if not inserted_any:
            return self._last_ref if attach else None
        inserted_text = self._com.read_range_text(ins_start, cur_end)
        return self._record_ref(ins_start, cur_end, inserted_text, attach=attach)

    def insert_command(
        self, cmd: VoiceCommand, fmt: FormattingState, *, attach_to_last: bool
    ) -> LastInsertionRef | None:
        _, resolved_fmt, attach = self._prepare_insertion(fmt, attach_to_last=attach_to_last)
        if cmd in COMMAND_TEXT_MAP:
            return self._insert_symbol_command(
                COMMAND_TEXT_MAP[cmd], resolved_fmt, attach_to_last=attach_to_last, attach=attach
            )
        return self._insert_paragraph_command(
            cmd, resolved_fmt, attach_to_last=attach_to_last, attach=attach
        )

    def apply_layout_preset(self, preset: LayoutPreset) -> tuple[FormattingState, list[str]]:
        self._validate_editable_target("Cannot apply layout preset to a Read-Only document.")
        resolved_fmt, warnings = resolve_formatting(
            preset.formatting, self._installed_ml_fonts, self._installed_en_fonts
        )
        self._com.apply_preset_to_selection(preset, resolved_fmt)
        self._active_line_spacing = preset.line_spacing
        self._heading_numbering_enabled = preset.heading_numbering_enabled
        LOGGER.info("word_preset_applied warnings=%d", len(warnings))
        return resolved_fmt, warnings

    def undo_last_insertion(self) -> bool:
        if self._last_ref is None:
            return False
        reason, snapshot = self._check_guard_with_snapshot()
        if reason is not None and reason != PauseReason.WORD_SELECTION_ACTIVE:
            raise _pause_reason_to_error(reason)
        if snapshot is None:
            snapshot = self._require_snapshot()
        ref = self._last_ref
        if not _is_last_ref_intact(self._com, ref, snapshot):
            self._last_ref = None
            raise UndoConflictError("Manual edits or cursor movement detected. Use Word Ctrl+Z.")
        self._com.delete_range(ref.start_pos, ref.end_pos)
        self._last_ref = None
        LOGGER.info("word_undo_applied")
        return True

    def can_undo(self) -> bool:
        return self._last_ref is not None

    def clear_undo_ref(self) -> None:
        self._last_ref = None

    def _validate_editable_target(self, read_only_msg: str) -> tuple[WordWindowSnapshot, int]:
        snapshot = self._com.get_snapshot()
        if snapshot is None:
            raise WordFocusError("No open Microsoft Word document found.")
        if snapshot.is_protected_view or snapshot.is_read_only:
            raise WordReadOnlyError(read_only_msg)
        pid = self._guard.get_window_pid(snapshot.hwnd)
        allowed = self._whitelisted_hwnds | {snapshot.hwnd}
        win_reason = self._guard.check(snapshot.hwnd, pid, allowed)
        if win_reason is not None:
            raise _pause_reason_to_error(win_reason)
        return snapshot, pid

    def _prepare_insertion(
        self, fmt: FormattingState, *, attach_to_last: bool
    ) -> tuple[WordWindowSnapshot, FormattingState, bool]:
        reason, snapshot = self._check_guard_with_snapshot()
        if reason is not None:
            raise _pause_reason_to_error(reason)
        if snapshot is None:
            snapshot = self._require_snapshot()
        resolved_fmt, _ = resolve_formatting(
            fmt, self._installed_ml_fonts, self._installed_en_fonts
        )
        attach = attach_to_last and _is_last_ref_intact(self._com, self._last_ref, snapshot)
        if attach_to_last and not attach:
            self._last_ref = None
        return snapshot, resolved_fmt, attach

    def _check_guard_with_snapshot(
        self,
    ) -> tuple[PauseReason | None, WordWindowSnapshot | None]:
        if self._locked_hwnd is None or self._locked_doc_id is None:
            return PauseReason.WORD_CLOSED, None
        win_reason = self._guard.check(self._locked_hwnd, self._locked_pid, self._whitelisted_hwnds)
        if win_reason is not None:
            return win_reason, None
        snapshot = self._safe_snapshot()
        if isinstance(snapshot, PauseReason):
            return snapshot, None
        return _check_snapshot_guard(snapshot, self._locked_hwnd, self._locked_doc_id), snapshot

    def _safe_snapshot(self) -> WordWindowSnapshot | PauseReason:
        try:
            snap = self._com.get_snapshot()
        except WordDialogError:
            return PauseReason.WORD_MODAL_DIALOG
        except WordFocusError:
            return PauseReason.WORD_CLOSED
        return PauseReason.WORD_CLOSED if snap is None else snap

    def _require_snapshot(self) -> WordWindowSnapshot:
        snap = self._com.get_snapshot()
        if snap is None:
            raise WordFocusError("No open Microsoft Word document found.")
        return snap

    def _record_ref(
        self, ins_start: int, cur_end: int, inserted_text: str, *, attach: bool
    ) -> LastInsertionRef:
        doc_id = self._locked_doc_id or "unknown-doc"
        self._last_ref = _build_insertion_ref(
            doc_id, self._last_ref, (ins_start, cur_end), inserted_text, attach=attach
        )
        return self._last_ref

    def _insert_symbol_command(
        self, symbol: str, fmt: FormattingState, *, attach_to_last: bool, attach: bool
    ) -> LastInsertionRef | None:
        ins_start, cur_end = self._com.insert_text_run(
            symbol, ScriptKind.PUNCTUATION, fmt, self._active_line_spacing
        )
        text = self._com.read_range_text(ins_start, cur_end)
        if attach_to_last and not attach:
            return self._last_ref
        return self._record_ref(ins_start, cur_end, text, attach=attach)

    def _insert_paragraph_command(
        self, cmd: VoiceCommand, fmt: FormattingState, *, attach_to_last: bool, attach: bool
    ) -> LastInsertionRef | None:
        if not self._com.is_current_paragraph_empty():
            ins_start, cur_end = self._com.insert_text_run(
                "\r", ScriptKind.PUNCTUATION, fmt, self._active_line_spacing
            )
            if not attach_to_last or attach:
                self._record_ref(ins_start, cur_end, "\r", attach=attach)
        if cmd == VoiceCommand.NUMBERED_HEADING:
            self._com.apply_heading_paragraph(
                fmt, self._active_line_spacing, numbered=self._heading_numbering_enabled
            )
        else:
            self._com.apply_body_paragraph(fmt, self._active_line_spacing)
        return self._last_ref
