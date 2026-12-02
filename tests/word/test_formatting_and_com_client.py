"""Unit tests for Word formatting helpers and PyWin32WordComClient."""

from __future__ import annotations

import ctypes

import pytest
import pythoncom
import pywintypes
import win32com.client

from src.domain.enums import Alignment, ScriptKind
from src.domain.errors import WordDialogError, WordFocusError
from src.domain.models import FormattingState, LayoutPreset
from src.word.com_client import (
    MK_E_UNAVAILABLE,
    RPC_E_CALL_REJECTED,
    WD_NO_PROTECTION,
    PyWin32WordComClient,
    _find_word_app_via_window,
)
from src.word.formatting import (
    POINTS_PER_INCH,
    POINTS_PER_LINE,
    WD_LINE_SPACE_MULTIPLE,
    WD_UNDERLINE_NONE,
    WD_UNDERLINE_SINGLE,
    apply_forward_formatting,
    apply_page_margins,
    apply_paragraph_format,
    apply_range_formatting,
    apply_span_font,
    resolve_formatting,
)
from tests.word.conftest import FakeFont, FakePageSetup, FakeParagraphFormat, FakeRangeRecord

_FONT_SIZE_13 = 13.0
_LINE_SPACING_1_5 = 1.5
_MARGIN_LEFT = 1.5
_MARGIN_SIDE = 1.0
_TWO_WARNINGS = 2
_JUSTIFY_ALIGN_CODE = 3
_OTHER_HWND = 4444
_PV_HWND = 5555
_NON_MODAL_COM_ERROR = -2147352567


def test_resolve_formatting_exact_case_insensitive_and_fallbacks() -> None:
    """Missing Malayalam/English fonts fall back in priority order with plain warnings."""
    exact_fmt = FormattingState(malayalam_font="meera", english_font="times new roman")
    resolved, warnings = resolve_formatting(
        exact_fmt,
        installed_ml_fonts={"Meera", "Noto Sans Malayalam"},
        installed_en_fonts={"Times New Roman", "Calibri"},
    )
    assert resolved.malayalam_font == "Meera"
    assert resolved.english_font == "Times New Roman"
    assert warnings == []

    missing_both = FormattingState(malayalam_font="Meera", english_font="Times New Roman")
    fallback_1, warns_1 = resolve_formatting(
        missing_both,
        installed_ml_fonts={"Noto Sans Malayalam", "Nirmala UI"},
        installed_en_fonts={"Calibri"},
    )
    assert fallback_1.malayalam_font == "Noto Sans Malayalam"
    assert fallback_1.english_font == "Calibri"
    assert len(warns_1) == _TWO_WARNINGS
    assert "Meera" in warns_1[0] and "Noto Sans Malayalam" in warns_1[0]
    assert "Times New Roman" in warns_1[1] and "Calibri" in warns_1[1]

    fallback_2, warns_2 = resolve_formatting(
        FormattingState(malayalam_font="Rachana", english_font="Georgia"),
        installed_ml_fonts={"Nirmala UI"},
        installed_en_fonts=set(),
    )
    assert fallback_2.malayalam_font == "Nirmala UI"
    assert fallback_2.english_font == "Calibri"
    assert len(warns_2) == _TWO_WARNINGS


def test_apply_span_font_paragraph_margins_and_forward_formatting() -> None:
    """Complex-script Bi fonts, Latin fonts, underline, alignment, and margins map cleanly."""
    fmt = FormattingState(
        malayalam_font="Rachana",
        english_font="Times New Roman",
        font_size_pt=_FONT_SIZE_13,
        bold=True,
        italic=True,
        underline=True,
        alignment=Alignment.CENTER,
    )
    ml_font = FakeFont()
    apply_span_font(ml_font, ScriptKind.MALAYALAM, fmt)
    assert ml_font.NameBi == "Rachana"
    assert ml_font.SizeBi == _FONT_SIZE_13
    assert ml_font.BoldBi is True
    assert ml_font.ItalicBi is True
    assert ml_font.Underline == WD_UNDERLINE_SINGLE
    assert ml_font.Bold is False

    en_font = FakeFont()
    apply_span_font(en_font, ScriptKind.ENGLISH, fmt.model_copy(update={"underline": False}))
    assert en_font.Name == "Times New Roman"
    assert en_font.Size == _FONT_SIZE_13
    assert en_font.Bold is True
    assert en_font.Underline == WD_UNDERLINE_NONE

    punct_rng = FakeRangeRecord(0, 1, ".", ScriptKind.PUNCTUATION)
    apply_range_formatting(punct_rng, ScriptKind.PUNCTUATION, fmt, _LINE_SPACING_1_5)
    assert punct_rng.Font.NameBi == "Rachana"
    assert punct_rng.Font.Name == "Times New Roman"
    assert punct_rng.ParagraphFormat.Alignment == 1
    assert punct_rng.ParagraphFormat.LineSpacingRule == WD_LINE_SPACE_MULTIPLE
    assert punct_rng.ParagraphFormat.LineSpacing == _LINE_SPACING_1_5 * POINTS_PER_LINE

    para = FakeParagraphFormat()
    apply_paragraph_format(para, Alignment.JUSTIFY, _LINE_SPACING_1_5)
    assert para.Alignment == _JUSTIFY_ALIGN_CODE

    page_setup = FakePageSetup()
    preset = LayoutPreset(
        id="p1",
        name="Legal",
        formatting=fmt,
        margin_left_in=_MARGIN_LEFT,
        margin_right_in=_MARGIN_SIDE,
        margin_top_in=_MARGIN_SIDE,
        margin_bottom_in=_MARGIN_SIDE,
    )
    apply_page_margins(page_setup, preset)
    assert page_setup.LeftMargin == _MARGIN_LEFT * POINTS_PER_INCH
    assert page_setup.RightMargin == _MARGIN_SIDE * POINTS_PER_INCH

    fwd_rng = FakeRangeRecord(10, 20, "tail", ScriptKind.MALAYALAM)
    apply_forward_formatting(fwd_rng, fmt, _LINE_SPACING_1_5)
    assert fwd_rng.Font.NameBi == "Rachana"
    assert fwd_rng.Font.Name == "Times New Roman"


class _FakeComRange:
    def __init__(self, doc: _FakeComDocument, start: int, end: int) -> None:
        self._doc = doc
        self._start = start
        self._end = end
        self.Font = FakeFont()
        self.ParagraphFormat = FakeParagraphFormat()
        self.list_actions: list[str] = []

    @property
    def Text(self) -> str:  # noqa: N802
        return self._doc.text[self._start : self._end]

    @Text.setter
    def Text(self, value: str) -> None:  # noqa: N802
        self._doc.text = self._doc.text[: self._start] + value + self._doc.text[self._end :]
        self._end = self._start + len(value)

    @property
    def End(self) -> int:  # noqa: N802
        return self._end

    @property
    def ListFormat(self) -> _FakeComRange:  # noqa: N802
        return self

    def ApplyNumberDefault(self) -> None:  # noqa: N802
        self._doc.list_actions.append("ApplyNumberDefault")

    def RemoveNumbers(self) -> None:  # noqa: N802
        self._doc.list_actions.append("RemoveNumbers")

    def Delete(self) -> None:  # noqa: N802
        self._doc.text = self._doc.text[: self._start] + self._doc.text[self._end :]
        self._end = self._start

    def Paragraphs(self, _index: int) -> _FakeComRange:  # noqa: N802
        return _FakeComRange(self._doc, self._doc.para_start, self._doc.para_end)

    @property
    def Range(self) -> _FakeComRange:  # noqa: N802
        return self


class _FakeComDocument:
    def __init__(self, text: str = "Title\r") -> None:
        self.text = text
        self.FullName = r"C:\Docs\Writ_Petition.docx"
        self.ReadOnly = False
        self.ProtectionType = WD_NO_PROTECTION
        self.para_start = 0
        self.para_end = len(text)
        self.list_actions: list[str] = []
        self.applied_ranges: list[tuple[int, int, _FakeComRange]] = []
        self.page_setup = FakePageSetup()

    @property
    def Content(self) -> _FakeComRange:  # noqa: N802
        return _FakeComRange(self, 0, len(self.text))

    def Range(self, start: int, end: int) -> _FakeComRange:  # noqa: N802
        rng = _FakeComRange(self, start, end)
        self.applied_ranges.append((start, end, rng))
        return rng


class _FakeComSelection:
    def __init__(self, doc: _FakeComDocument, pos: int = 0) -> None:
        self._doc = doc
        self.Start = pos
        self.End = pos

    def SetRange(self, start: int, end: int) -> None:  # noqa: N802
        self.Start = start
        self.End = end

    @property
    def Range(self) -> _FakeComRange:  # noqa: N802
        return self._doc.Range(self.Start, self.End)

    def Sections(self, _idx: int) -> object:  # noqa: N802
        doc = self._doc

        class _Section:
            PageSetup = doc.page_setup

        return _Section()


class _FakeCollection:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    @property
    def Count(self) -> int:  # noqa: N802
        return len(self._items)

    def __call__(self, index: int) -> object:
        return self._items[index - 1]


class _FakeWordApp:
    ActiveProtectedViewWindow: object = None

    def __init__(self, doc: _FakeComDocument | None = None) -> None:
        self.Hwnd = _OTHER_HWND
        self.ActiveWindow = type("Win", (), {"Hwnd": _OTHER_HWND})()
        self.ActiveDocument = doc
        self.Selection = _FakeComSelection(doc, len(doc.text) if doc else 0) if doc else None
        self.Documents = _FakeCollection([doc] if doc else [])
        self.ProtectedViewWindows = _FakeCollection([])


def test_pywin32_client_snapshots_errors_and_protected_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PyWin32WordComClient maps COM availability, Protected View, and HRESULT errors."""
    client = PyWin32WordComClient()

    def _raise_unavailable(_prog_id: str) -> object:
        raise pywintypes.com_error(MK_E_UNAVAILABLE, "Unavailable", None, None)

    monkeypatch.setattr(win32com.client, "GetActiveObject", _raise_unavailable)
    assert client.get_snapshot() is None
    with pytest.raises(WordFocusError):
        client.read_range_text(0, 1)

    def _raise_modal(_prog_id: str) -> object:
        raise pywintypes.com_error(RPC_E_CALL_REJECTED, "Busy", None, None)

    monkeypatch.setattr(win32com.client, "GetActiveObject", _raise_modal)
    with pytest.raises(WordDialogError):
        client.get_snapshot()

    app = _FakeWordApp(doc=None)
    pv_win = type("PV", (), {"Hwnd": _PV_HWND, "Caption": "eCourts_Judgment.docx"})()
    app.ProtectedViewWindows = _FakeCollection([pv_win])

    class _BadPvApp(_FakeWordApp):
        def __init__(self, hresult: int) -> None:
            super().__init__(doc=None)
            self._pv_hresult = hresult

        @property
        def ActiveProtectedViewWindow(self) -> object:  # noqa: N802
            raise pywintypes.com_error(self._pv_hresult, "PV error", None, None)

    bad_pv_app = _BadPvApp(_NON_MODAL_COM_ERROR)
    bad_pv_app.ProtectedViewWindows = _FakeCollection([pv_win])
    monkeypatch.setattr(win32com.client, "GetActiveObject", lambda _p: bad_pv_app)
    pv_snap = client.get_snapshot()
    assert pv_snap is not None
    assert pv_snap.is_protected_view is True
    assert pv_snap.is_read_only is True
    assert "eCourts_Judgment.docx" in pv_snap.doc_id

    modal_pv_app = _BadPvApp(RPC_E_CALL_REJECTED)
    modal_pv_app.ProtectedViewWindows = _FakeCollection([pv_win])
    monkeypatch.setattr(win32com.client, "GetActiveObject", lambda _p: modal_pv_app)
    with pytest.raises(WordDialogError):
        client.get_snapshot()

    empty_app = _FakeWordApp(doc=None)
    monkeypatch.setattr(win32com.client, "GetActiveObject", lambda _p: empty_app)
    assert client.get_snapshot() is None


def test_pywin32_client_insert_delete_preset_heading_and_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PyWin32WordComClient inserts runs, applies forward-only presets, and deletes ranges."""
    doc = _FakeComDocument("CAUSE TITLE\rBody ")
    app = _FakeWordApp(doc=doc)
    assert app.Selection is not None
    cursor_start = len("CAUSE TITLE\r")
    app.Selection.SetRange(cursor_start, cursor_start)
    monkeypatch.setattr(win32com.client, "GetActiveObject", lambda _p: app)

    client = PyWin32WordComClient()
    snap = client.get_snapshot()
    assert snap is not None
    assert snap.is_read_only is False

    fmt = FormattingState(malayalam_font="Rachana", font_size_pt=_FONT_SIZE_13, bold=True)
    preset = LayoutPreset(id="p", name="Legal", formatting=fmt, margin_left_in=_MARGIN_LEFT)
    client.apply_preset_to_selection(preset, fmt)
    assert doc.page_setup.LeftMargin == _MARGIN_LEFT * POINTS_PER_INCH
    assert all(start >= cursor_start for start, _end, _rng in doc.applied_ranges)

    app.Selection.SetRange(len(doc.text), len(doc.text))
    s_pos, e_pos = client.insert_text_run("ഹർജി", ScriptKind.MALAYALAM, fmt, _LINE_SPACING_1_5)
    assert client.read_range_text(s_pos, e_pos) == "ഹർജി"
    assert client.is_current_paragraph_empty() is False

    client.apply_heading_paragraph(fmt, _LINE_SPACING_1_5, numbered=True)
    client.apply_heading_paragraph(fmt, _LINE_SPACING_1_5, numbered=False)
    client.apply_body_paragraph(fmt, _LINE_SPACING_1_5)
    assert doc.list_actions == ["ApplyNumberDefault", "RemoveNumbers"]

    client.delete_range(s_pos, e_pos)
    assert "ഹർജി" not in doc.text
    doc.para_start = len(doc.text)
    doc.para_end = len(doc.text)
    assert client.is_current_paragraph_empty() is True


def test_pywin32_client_get_app_falls_back_to_window_on_mk_e_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When GetActiveObject raises MK_E_UNAVAILABLE, _get_app falls back to window lookup."""
    doc = _FakeComDocument("Fresh Word Doc\r")
    fallback_app = _FakeWordApp(doc=doc)
    fallback_calls: list[int] = []

    def _raise_unavailable(_prog_id: str) -> object:
        raise pywintypes.com_error(MK_E_UNAVAILABLE, "Unavailable", None, None)

    def _fake_window_lookup() -> object:
        fallback_calls.append(1)
        return fallback_app

    monkeypatch.setattr(win32com.client, "GetActiveObject", _raise_unavailable)
    monkeypatch.setattr("src.word.com_client._find_word_app_via_window", _fake_window_lookup)

    client = PyWin32WordComClient()
    snap = client.get_snapshot()

    assert fallback_calls == [1]
    assert snap is not None
    assert snap.hwnd == _OTHER_HWND
    assert "Writ_Petition.docx" in snap.doc_id


def test_find_word_app_via_window_enumerates_opusapp_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_find_word_app_via_window locates _WwG under OpusApp and returns None on OS/COM errors."""
    opus_hwnd = 101
    wwg_hwnd = 202
    fake_app = _FakeWordApp(doc=_FakeComDocument("Body\r"))
    fake_om = type("OM", (), {"Application": fake_app})()

    class _FakeUser32:
        def IsWindowVisible(self, hwnd: object) -> int:  # noqa: N802
            return 1 if int(getattr(hwnd, "value", hwnd)) == opus_hwnd else 0

        def GetClassNameW(self, hwnd: object, buf: object, _size: int) -> int:  # noqa: N802
            hwnd_val = int(getattr(hwnd, "value", hwnd))
            name = "OpusApp" if hwnd_val == opus_hwnd else "_WwG"
            buf.value = name  # type: ignore[attr-defined]
            return len(name)

        def EnumWindows(self, proc: object, lparam: int) -> int:  # noqa: N802
            proc(opus_hwnd, lparam)  # type: ignore[operator]
            return 1

        def FindWindowExW(  # noqa: N802
            self, parent: object, _after: object, cls: object, _win: object
        ) -> int:
            parent_val = int(getattr(parent, "value", parent))
            if parent_val == opus_hwnd and cls == "_WwG":
                return wwg_hwnd
            return 0

    class _FakeOleacc:
        def __init__(self, *, fail: bool = False) -> None:
            self._fail = fail

        def AccessibleObjectFromWindow(  # noqa: N802
            self, _hwnd: object, _obj_id: object, _iid: object, ppv: object
        ) -> int:
            if self._fail:
                raise OSError("oleacc unavailable")
            ctypes.cast(ppv, ctypes.POINTER(ctypes.c_void_p)).contents.value = 9999  # type: ignore[arg-type]
            return 0

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": _FakeUser32()})())
    monkeypatch.setattr(ctypes, "oledll", type("O", (), {"oleacc": _FakeOleacc()})())
    monkeypatch.setattr(pythoncom, "ObjectFromAddress", lambda _addr, _iid: object())
    monkeypatch.setattr(win32com.client, "Dispatch", lambda _raw: fake_om)

    assert _find_word_app_via_window() is fake_app

    monkeypatch.setattr(ctypes, "oledll", type("O", (), {"oleacc": _FakeOleacc(fail=True)})())
    assert _find_word_app_via_window() is None
