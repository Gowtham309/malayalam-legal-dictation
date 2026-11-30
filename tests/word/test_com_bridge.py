"""Unit tests for WordComBridge contracts, edge cases, and error paths."""

from __future__ import annotations

import pytest

from src.domain.enums import PauseReason, ScriptKind, VoiceCommand
from src.domain.errors import (
    UndoConflictError,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
    WordSelectionError,
)
from src.domain.models import FormattingState, LayoutPreset, TextSpan
from src.domain.ports import WordTargetPort
from src.word.com_bridge import WordComBridge
from tests.word.conftest import FakeWin32Backend, FakeWordComClient

_SEL_START = 2
_SEL_END = 8
_SECOND_HWND = 2001


def test_word_bridge_implements_port_and_lock_error_paths(
    word_bridge: WordComBridge,
    fake_word_com: FakeWordComClient,
    fake_win32_backend: FakeWin32Backend,
) -> None:
    """lock_active_document rejects missing, Read-Only, Protected View, and selected docs."""
    assert isinstance(word_bridge, WordTargetPort)
    assert word_bridge.check_guard() == PauseReason.WORD_CLOSED

    fake_word_com.doc_open = False
    with pytest.raises(WordFocusError):
        word_bridge.lock_active_document()

    fake_word_com.doc_open = True
    fake_word_com.is_read_only = True
    with pytest.raises(WordReadOnlyError):
        word_bridge.lock_active_document()

    fake_word_com.is_read_only = False
    fake_word_com.is_protected_view = True
    with pytest.raises(WordReadOnlyError):
        word_bridge.lock_active_document()

    fake_word_com.is_protected_view = False
    fake_word_com.sel_start = _SEL_START
    fake_word_com.sel_end = _SEL_END
    with pytest.raises(WordSelectionError):
        word_bridge.lock_active_document()

    fake_word_com.sel_start = 0
    fake_word_com.sel_end = 0
    fake_win32_backend.disabled_hwnds.add(fake_word_com.hwnd)
    with pytest.raises(WordDialogError):
        word_bridge.lock_active_document()


def test_word_bridge_insert_spans_nfc_and_empty_span_edges(
    word_bridge: WordComBridge, fake_word_com: FakeWordComClient
) -> None:
    """insert_spans normalizes NFD Malayalam to NFC and skips empty spans cleanly."""
    word_bridge.lock_active_document()
    fmt = FormattingState()

    assert word_bridge.insert_spans([], fmt, attach_to_last=False) is None
    assert fake_word_com.inserted_runs == []

    # NFD decomposed Malayalam letter + chillu/virama sequence normalizes to NFC
    nfd_text = "\u0d28\u0d46\u0d32\u0d4d"
    ref = word_bridge.insert_spans(
        [
            TextSpan(text="", script=ScriptKind.ENGLISH),
            TextSpan(text=nfd_text, script=ScriptKind.MALAYALAM),
        ],
        fmt,
        attach_to_last=False,
    )
    assert ref is not None
    assert word_bridge.can_undo() is True
    assert word_bridge.insert_spans([], fmt, attach_to_last=True) == ref

    word_bridge.clear_undo_ref()
    assert word_bridge.can_undo() is False
    assert word_bridge.undo_last_insertion() is False


def test_word_bridge_all_symbol_and_paragraph_commands(
    word_bridge: WordComBridge, fake_word_com: FakeWordComClient
) -> None:
    """insert_command inserts all 9 symbols, handles orphan attach, and toggles Heading/Body."""
    word_bridge.lock_active_document()
    fmt = FormattingState()

    # Orphan toolbar punctuation with attach_to_last=True creates no new undo ref
    orphan = word_bridge.insert_command(VoiceCommand.COMMA, fmt, attach_to_last=True)
    assert orphan is None
    assert word_bridge.can_undo() is False

    symbol_cmds = [
        (VoiceCommand.COMMA, ","),
        (VoiceCommand.FULL_STOP, "."),
        (VoiceCommand.QUESTION_MARK, "?"),
        (VoiceCommand.COLON, ":"),
        (VoiceCommand.SEMICOLON, ";"),
        (VoiceCommand.OPEN_BRACKET, "("),
        (VoiceCommand.CLOSE_BRACKET, ")"),
        (VoiceCommand.NEW_LINE, "\x0b"),
        (VoiceCommand.NEW_PARAGRAPH, "\r"),
    ]
    for cmd, expected_char in symbol_cmds:
        ref = word_bridge.insert_command(cmd, fmt, attach_to_last=False)
        assert ref is not None
        assert ref.expected_text == expected_char

    # Empty paragraph: NUMBERED_HEADING should not insert an extra \r
    runs_before = len(fake_word_com.inserted_runs)
    word_bridge.insert_command(VoiceCommand.NUMBERED_HEADING, fmt, attach_to_last=False)
    assert len(fake_word_com.inserted_runs) == runs_before
    assert fake_word_com.heading_calls[-1][2] is True

    # Non-empty paragraph: BODY_TEXT inserts \r before switching style
    word_bridge.insert_spans(
        [TextSpan(text="Heading", script=ScriptKind.ENGLISH)], fmt, attach_to_last=False
    )
    word_bridge.insert_command(VoiceCommand.BODY_TEXT, fmt, attach_to_last=True)
    assert fake_word_com.buffer.endswith("\r")
    assert len(fake_word_com.body_calls) == 1

    # Preset with heading_numbering_enabled=False passes numbered=False
    no_num_preset = LayoutPreset(
        id="p-nonum", name="Plain", formatting=fmt, heading_numbering_enabled=False
    )
    word_bridge.apply_layout_preset(no_num_preset)
    word_bridge.insert_command(VoiceCommand.NUMBERED_HEADING, fmt, attach_to_last=False)
    assert fake_word_com.heading_calls[-1][2] is False


def test_word_bridge_check_guard_and_undo_error_paths(
    word_bridge: WordComBridge,
    fake_word_com: FakeWordComClient,
) -> None:
    """Guard detects COM modal/closed/doc-switch and undo rejects conflicts or missing focus."""
    word_bridge.lock_active_document()
    fmt = FormattingState()
    word_bridge.insert_spans(
        [TextSpan(text="Petition", script=ScriptKind.ENGLISH)], fmt, attach_to_last=False
    )

    # Secondary doc switch via COM snapshot while locked HWND remains foreground
    fake_word_com.doc_id = "Second.docx::2001"
    fake_word_com.hwnd = _SECOND_HWND
    assert word_bridge.check_guard() == PauseReason.SECONDARY_WORD_WINDOW

    # Restore locked doc, test snapshot Read-Only & COM errors
    fake_word_com.doc_id = "Draft.docx::1001"
    fake_word_com.hwnd = 1001
    fake_word_com.is_read_only = True
    assert word_bridge.check_guard() == PauseReason.WORD_READ_ONLY
    fake_word_com.is_read_only = False

    fake_word_com.simulate_modal_rpc_error()
    assert word_bridge.check_guard() == PauseReason.WORD_MODAL_DIALOG
    with pytest.raises(WordDialogError):
        word_bridge.undo_last_insertion()

    fake_word_com.simulate_com_unavailable()
    assert word_bridge.check_guard() == PauseReason.WORD_CLOSED

    # Highlighted selection during undo triggers UndoConflictError without deleting
    fake_word_com.snapshot_error = None
    fake_word_com.sel_start = 0
    fake_word_com.sel_end = 4
    with pytest.raises(UndoConflictError, match="Use Word Ctrl\\+Z"):
        word_bridge.undo_last_insertion()
    assert fake_word_com.delete_calls == []
    assert word_bridge.can_undo() is False

    # Re-locking a different doc clears previous _last_ref
    fake_word_com.sel_start = len(fake_word_com.buffer)
    fake_word_com.sel_end = len(fake_word_com.buffer)
    word_bridge.insert_spans(
        [TextSpan(text="One", script=ScriptKind.ENGLISH)], fmt, attach_to_last=False
    )
    assert word_bridge.can_undo() is True
    fake_word_com.doc_id = "Other.docx::1001"
    word_bridge.lock_active_document()
    assert word_bridge.can_undo() is False
