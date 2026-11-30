"""Scenario-driven E2E tests for WordComBridge & Win32FocusGuard (S-01..S-04, S-07, S-08)."""

from __future__ import annotations

import pytest

from src.domain.enums import Alignment, PauseReason, ScriptKind, VoiceCommand
from src.domain.errors import (
    UndoConflictError,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
    WordSelectionError,
)
from src.domain.models import FormattingState, TextSpan
from src.word.com_bridge import WordComBridge
from src.word.focus_guard import WORD_WINDOW_CLASS, Win32FocusGuard
from src.word.formatting import POINTS_PER_INCH
from tests.word.conftest import (
    FakeWin32Backend,
    FakeWordComClient,
    default_petition_preset,
    make_cause_title_paragraph,
)

_STUDIO_HWND = 5005
_COMBO_POPUP_HWND = 5006
_WHATSAPP_HWND = 2002
_SECOND_DOC_HWND = 3003
_FONT_SIZE_12 = 12.0
_FONT_SIZE_13 = 13.0
_FONT_SIZE_16 = 16.0
_MARGIN_LEFT_PT = 1.5 * POINTS_PER_INCH
_MARGIN_SIDE_PT = 1.0 * POINTS_PER_INCH
_SEL_HIGHLIGHT_START = 10
_SEL_HIGHLIGHT_END = 45


def test_s01_mixed_malayalam_english_writ_petition_dictation(
    word_bridge: WordComBridge, fake_word_com: FakeWordComClient
) -> None:
    """S-01: Types mixed Malayalam & English runs with NameBi/SizeBi vs Name/Size and commands."""
    fake_word_com.doc_id = "WP_C_Draft.docx::1001"
    assert word_bridge.lock_active_document() == "WP_C_Draft.docx::1001"

    fmt = FormattingState(
        malayalam_font="Noto Sans Malayalam",
        english_font="Times New Roman",
        font_size_pt=_FONT_SIZE_12,
        bold=False,
    )
    spans = [
        TextSpan(text="ബഹുമാനപ്പെട്ട ", script=ScriptKind.MALAYALAM),
        TextSpan(text="High Court", script=ScriptKind.ENGLISH),
        TextSpan(text=" മുമ്പാകെ സമർപ്പിക്കുന്ന ", script=ScriptKind.MALAYALAM),
        TextSpan(text="Writ Petition", script=ScriptKind.ENGLISH),
        TextSpan(text=" പ്രകാരം ", script=ScriptKind.MALAYALAM),
        TextSpan(text="Section 482 CrPC", script=ScriptKind.ENGLISH),
        TextSpan(text=" അനുസരിച്ച്", script=ScriptKind.MALAYALAM),
    ]
    ref = word_bridge.insert_spans(spans, fmt, attach_to_last=False)
    word_bridge.insert_command(VoiceCommand.COMMA, fmt, attach_to_last=True)
    word_bridge.insert_spans(
        [
            TextSpan(text=" Interim Stay", script=ScriptKind.ENGLISH),
            TextSpan(text=" ആവശ്യപ്പെട്ടുകൊണ്ടുള്ള ", script=ScriptKind.MALAYALAM),
            TextSpan(text="Affidavit", script=ScriptKind.ENGLISH),
            TextSpan(text=" ആണിത്", script=ScriptKind.MALAYALAM),
        ],
        fmt,
        attach_to_last=False,
    )
    word_bridge.insert_command(VoiceCommand.FULL_STOP, fmt, attach_to_last=True)
    word_bridge.insert_command(VoiceCommand.NEW_PARAGRAPH, fmt, attach_to_last=True)

    assert ref is not None
    ml_runs = [r for r in fake_word_com.inserted_runs if r.script == ScriptKind.MALAYALAM]
    en_runs = [r for r in fake_word_com.inserted_runs if r.script == ScriptKind.ENGLISH]
    assert ml_runs and all(r.Font.NameBi == "Noto Sans Malayalam" for r in ml_runs)
    assert all(r.Font.SizeBi == _FONT_SIZE_12 for r in ml_runs)
    assert en_runs and all(r.Font.Name == "Times New Roman" for r in en_runs)
    assert all(r.Font.Size == _FONT_SIZE_12 for r in en_runs)
    assert "High Court" in fake_word_com.buffer
    assert "ബഹുമാനപ്പെട്ട" in fake_word_com.buffer
    assert fake_word_com.buffer.endswith(".\r")


def test_s02_g01_studio_toolbar_clicks_stay_listening_with_whitelisted_hwnds(
    word_bridge: WordComBridge,
    fake_word_com: FakeWordComClient,
    fake_win32_backend: FakeWin32Backend,
) -> None:
    """S-02 / G-01: Whitelisted Studio & Qt popup HWNDs stay LISTENING while typing commands."""
    fake_word_com.doc_id = "Bail_Petition.docx::1001"
    word_bridge.lock_active_document()
    word_bridge.set_whitelisted_hwnds([_STUDIO_HWND, _COMBO_POPUP_HWND])

    fmt = FormattingState(malayalam_font="Noto Sans Malayalam", english_font="Times New Roman")
    word_bridge.insert_spans(
        [TextSpan(text="പ്രതിഭാഗം അഭിഭാഷകൻ ഹാജരായി", script=ScriptKind.MALAYALAM)],
        fmt,
        attach_to_last=False,
    )

    # Clicking Studio toolbar Comma moves Windows foreground to Studio HWND
    fake_win32_backend.fg_hwnd = _STUDIO_HWND
    assert word_bridge.check_guard() is None
    word_bridge.insert_command(VoiceCommand.COMMA, fmt, attach_to_last=True)

    # Clicking Bold + font/preset QComboBox popup moves focus to Qt popup HWND
    fake_win32_backend.fg_hwnd = _COMBO_POPUP_HWND
    assert word_bridge.check_guard() is None
    bold_fmt = fmt.model_copy(update={"bold": True})
    word_bridge.insert_spans(
        [TextSpan(text=" URGENT INTERIM BAIL", script=ScriptKind.ENGLISH)],
        bold_fmt,
        attach_to_last=False,
    )
    assert fake_word_com.inserted_runs[-1].Font.Bold is True

    word_bridge.insert_spans(
        [TextSpan(text=" Does the prosecution oppose bail", script=ScriptKind.ENGLISH)],
        fmt,
        attach_to_last=False,
    )
    word_bridge.insert_command(VoiceCommand.QUESTION_MARK, fmt, attach_to_last=True)
    word_bridge.insert_command(VoiceCommand.SEMICOLON, fmt, attach_to_last=True)
    assert fake_word_com.buffer.endswith("?;")


def test_s03_g03_undo_with_trailing_toolbar_punct_and_manual_edit_conflict(
    word_bridge: WordComBridge, fake_word_com: FakeWordComClient
) -> None:
    """S-03 / G-03: Undo removes phrase + trailing toolbar punct, or raises UndoConflictError."""
    fake_word_com.doc_id = "Maintenance_OP.docx::1001"
    word_bridge.lock_active_document()
    fmt = FormattingState()

    phrase_1 = "ഹർജിക്കാരിക്ക് പ്രതിമാസം പതിനായിരം രൂപ ചെലവിനു നൽകണം"
    word_bridge.insert_spans(
        [TextSpan(text=phrase_1, script=ScriptKind.MALAYALAM)], fmt, attach_to_last=False
    )
    extended = word_bridge.insert_command(VoiceCommand.FULL_STOP, fmt, attach_to_last=True)
    assert extended is not None
    assert extended.has_trailing_toolbar is True
    assert extended.expected_text == f"{phrase_1}."
    assert fake_word_com.buffer == f"{phrase_1}."

    assert word_bridge.undo_last_insertion() is True
    assert fake_word_com.buffer == ""
    assert word_bridge.can_undo() is False
    assert word_bridge.undo_last_insertion() is False

    # Second phrase: manual edit in Word triggers UndoConflictError without deleting
    phrase_2 = "പ്രതിക്ക് സ്ഥിരവരുമാനമുണ്ട്"
    word_bridge.insert_spans(
        [TextSpan(text=phrase_2, script=ScriptKind.MALAYALAM)], fmt, attach_to_last=False
    )
    fake_word_com.simulate_manual_edit(0, "മാറ്റം")
    with pytest.raises(UndoConflictError, match="Use Word Ctrl\\+Z"):
        word_bridge.undo_last_insertion()
    assert fake_word_com.delete_calls == [(0, len(f"{phrase_1}."))]
    assert "സ്ഥിരവരുമാനമുണ്ട്" in fake_word_com.buffer
    assert word_bridge.can_undo() is False


def test_s04_multiple_word_docs_focus_switch_modal_readonly_and_selection(
    word_bridge: WordComBridge,
    fake_word_com: FakeWordComClient,
    fake_win32_backend: FakeWin32Backend,
) -> None:
    """S-04: Pauses immediately with 0 stray chars on doc switch, 3rd-party, modal, RO, select."""
    fake_word_com.doc_id = "Plaint_OS_142_2026.docx::1001"
    fake_word_com.buffer = "Initial plaint paragraph text that must stay safe."
    fake_word_com.sel_start = len(fake_word_com.buffer)
    fake_word_com.sel_end = len(fake_word_com.buffer)
    word_bridge.lock_active_document()
    fmt = FormattingState()

    # 1. Switch to secondary Word window
    fake_win32_backend.valid_hwnds.add(_SECOND_DOC_HWND)
    fake_win32_backend.hwnd_pids[_SECOND_DOC_HWND] = fake_win32_backend.hwnd_pids[1001]
    fake_win32_backend.hwnd_classes[_SECOND_DOC_HWND] = WORD_WINDOW_CLASS
    fake_win32_backend.fg_hwnd = _SECOND_DOC_HWND
    assert word_bridge.check_guard() == PauseReason.SECONDARY_WORD_WINDOW
    with pytest.raises(WordFocusError):
        word_bridge.insert_spans(
            [TextSpan(text="STRAY", script=ScriptKind.ENGLISH)], fmt, attach_to_last=False
        )

    # 2. Switch to WhatsApp Desktop
    fake_win32_backend.fg_hwnd = _WHATSAPP_HWND
    assert word_bridge.check_guard() == PauseReason.THIRD_PARTY_FOCUS
    with pytest.raises(WordFocusError):
        word_bridge.insert_spans(
            [TextSpan(text="STRAY", script=ScriptKind.ENGLISH)], fmt, attach_to_last=False
        )

    # 3. Word Save As modal dialog (#32770 / IsWindowEnabled=False / RPC_E_CALL_REJECTED)
    fake_win32_backend.fg_hwnd = 1001
    fake_win32_backend.modal_pids.add(fake_win32_backend.hwnd_pids[1001])
    assert word_bridge.check_guard() == PauseReason.WORD_MODAL_DIALOG
    with pytest.raises(WordDialogError):
        word_bridge.insert_command(VoiceCommand.COMMA, fmt, attach_to_last=False)
    fake_win32_backend.modal_pids.clear()

    # 4. Highlighted 4-line paragraph selection
    fake_word_com.sel_start = _SEL_HIGHLIGHT_START
    fake_word_com.sel_end = _SEL_HIGHLIGHT_END
    assert word_bridge.check_guard() == PauseReason.WORD_SELECTION_ACTIVE
    with pytest.raises(WordSelectionError):
        word_bridge.insert_spans(
            [TextSpan(text="STRAY", script=ScriptKind.ENGLISH)], fmt, attach_to_last=False
        )
    assert "STRAY" not in fake_word_com.buffer
    assert fake_word_com.inserted_runs == []

    # 5. Starting on a Read-Only / Protected View doc fails safely
    ro_com = FakeWordComClient(doc_id="Reference_HC_Judgment_ReadOnly.docx::1001")
    ro_com.is_read_only = True
    ro_bridge = WordComBridge(
        guard=Win32FocusGuard(backend=fake_win32_backend),
        installed_ml_fonts={"Noto Sans Malayalam"},
        installed_en_fonts={"Times New Roman"},
        com_client=ro_com,
    )
    with pytest.raises(WordReadOnlyError):
        ro_bridge.lock_active_document()


def test_s07_mid_document_font_switch_and_legal_preset_forward_only(
    word_bridge: WordComBridge, fake_word_com: FakeWordComClient
) -> None:
    """S-07: Preset sets margins at section level and styles forward-only, keeping cause-title."""
    cause_title = make_cause_title_paragraph()
    existing_text = "IN THE HIGH COURT OF KERALA\rIntroductory paragraph.\r"
    fake_word_com.doc_id = "Writ_Petition.docx::1001"
    fake_word_com.buffer = existing_text
    fake_word_com.existing_paragraphs = [cause_title]
    fake_word_com.sel_start = len(existing_text)
    fake_word_com.sel_end = len(existing_text)
    word_bridge.lock_active_document()

    preset = default_petition_preset()
    resolved_fmt, warnings = word_bridge.apply_layout_preset(preset)
    assert warnings == []
    assert resolved_fmt.malayalam_font == "Rachana"
    assert resolved_fmt.font_size_pt == _FONT_SIZE_13

    assert fake_word_com.page_setup.LeftMargin == _MARGIN_LEFT_PT
    assert fake_word_com.page_setup.RightMargin == _MARGIN_SIDE_PT
    assert fake_word_com.page_setup.TopMargin == _MARGIN_SIDE_PT
    assert fake_word_com.page_setup.BottomMargin == _MARGIN_SIDE_PT
    assert fake_word_com.forward_ranges[-1].start == len(existing_text)

    # Pre-existing 16pt centered bold cause-title stays untouched
    _, _, orig_font, orig_para = cause_title
    assert orig_font.SizeBi == _FONT_SIZE_16
    assert orig_font.BoldBi is True
    assert orig_para.Alignment == 1

    # Dictate numbered heading -> body paragraphs -> next numbered heading
    word_bridge.insert_command(VoiceCommand.NUMBERED_HEADING, resolved_fmt, attach_to_last=False)
    word_bridge.insert_spans(
        [TextSpan(text="BRIEF FACTS OF THE CASE", script=ScriptKind.ENGLISH)],
        resolved_fmt,
        attach_to_last=False,
    )
    word_bridge.insert_command(VoiceCommand.BODY_TEXT, resolved_fmt, attach_to_last=True)
    word_bridge.insert_spans(
        [TextSpan(text="ഹർജിക്കാരൻ ബോധിപ്പിക്കുന്നത്", script=ScriptKind.MALAYALAM)],
        resolved_fmt,
        attach_to_last=False,
    )
    word_bridge.insert_command(VoiceCommand.NUMBERED_HEADING, resolved_fmt, attach_to_last=False)
    assert [c[2] for c in fake_word_com.heading_calls] == [True, True]
    assert len(fake_word_com.body_calls) == 1


def test_s08_zero_word_docs_and_uninstalled_font_fallback(
    focus_guard: Win32FocusGuard, fake_word_com: FakeWordComClient
) -> None:
    """S-08: Zero open Word docs alert without discarding state; missing Meera/TNR fall back."""
    bridge = WordComBridge(
        guard=focus_guard,
        installed_ml_fonts={"Noto Sans Malayalam", "Nirmala UI"},
        installed_en_fonts={"Calibri"},
        com_client=fake_word_com,
    )
    preset = default_petition_preset().model_copy(
        update={
            "id": "builtin-affidavit",
            "name": "Affidavit",
            "line_spacing": 2.0,
            "formatting": FormattingState(
                malayalam_font="Meera",
                english_font="Times New Roman",
                alignment=Alignment.LEFT,
            ),
        }
    )

    # 1. Zero open Word documents -> raises WordFocusError without changing active settings
    fake_word_com.doc_open = False
    with pytest.raises(WordFocusError, match="No open Microsoft Word document"):
        bridge.apply_layout_preset(preset)
    assert fake_word_com.applied_presets == []

    # 2. Open Affidavit.docx without Meera/Times New Roman -> clean fallback + warnings
    fake_word_com.doc_open = True
    fake_word_com.doc_id = "Affidavit.docx::1001"
    bridge.lock_active_document()
    resolved, warnings = bridge.apply_layout_preset(preset)
    assert resolved.malayalam_font == "Noto Sans Malayalam"
    assert resolved.english_font == "Calibri"
    assert any("Meera" in w and "Noto Sans Malayalam" in w for w in warnings)
    assert any("Times New Roman" in w and "Calibri" in w for w in warnings)
