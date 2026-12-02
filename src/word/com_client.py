"""Live pywin32 MS Word COM client and testable WordComClient protocol."""

from __future__ import annotations

import ctypes
import logging
import sys
from collections import deque
from collections.abc import Buffer, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Protocol, cast

import pythoncom
import pywintypes
import win32com.client

from src.domain.enums import ScriptKind
from src.domain.errors import WordDialogError, WordFocusError
from src.domain.models import FormattingState, LayoutPreset
from src.word.formatting import (
    apply_forward_formatting,
    apply_page_margins,
    apply_range_formatting,
)

LOGGER = logging.getLogger(__name__)
RPC_E_CALL_REJECTED = -2147418111
RPC_E_SERVERCALL_RETRYLATER = -2147417946
MK_E_UNAVAILABLE = -2147221021
WD_NO_PROTECTION = -1
MODAL_HRESULTS = frozenset({RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER})
_WORD_WINDOW_CLASS = "OpusApp"
_WORD_DOC_CLASS = "_WwG"
_OBJID_NATIVEOM = -16
_CLASS_NAME_BUF_LEN = 256
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


@dataclass(frozen=True, slots=True)
class WordWindowSnapshot:
    """Point-in-time state of the active MS Word window and selection."""

    hwnd: int
    doc_id: str
    is_read_only: bool
    is_protected_view: bool
    sel_start: int
    sel_end: int
    doc_end: int


class WordComClient(Protocol):
    """Testable abstraction over pywin32 MS Word COM operations."""

    def get_snapshot(self) -> WordWindowSnapshot | None: ...
    def read_range_text(self, start: int, end: int) -> str: ...
    def insert_text_run(
        self, text: str, script: ScriptKind, fmt: FormattingState, line_spacing: float
    ) -> tuple[int, int]: ...
    def delete_range(self, start: int, end: int) -> None: ...
    def apply_preset_to_selection(self, preset: LayoutPreset, fmt: FormattingState) -> None: ...
    def is_current_paragraph_empty(self) -> bool: ...
    def apply_heading_paragraph(
        self, fmt: FormattingState, line_spacing: float, *, numbered: bool
    ) -> None: ...
    def apply_body_paragraph(self, fmt: FormattingState, line_spacing: float) -> None: ...


def _extract_hresult(exc: BaseException) -> int | None:
    hresult = getattr(exc, "hresult", None)
    if isinstance(hresult, int):
        return hresult
    args = getattr(exc, "args", ())
    return int(args[0]) if args and isinstance(args[0], int) else None


@contextmanager
def _com_guard(context: str) -> Iterator[None]:
    try:
        yield
    except (pywintypes.com_error, pythoncom.com_error) as exc:
        hresult = _extract_hresult(exc)
        LOGGER.warning("word_com_error context=%s hresult=%s", context, hresult)
        if hresult in MODAL_HRESULTS:
            raise WordDialogError("Microsoft Word is busy with an open dialog.") from exc
        raise WordFocusError("Microsoft Word window is unavailable or closed.") from exc


def _configure_word_user32(user32: Any) -> None:
    specs: tuple[tuple[str, list[Any], Any], ...] = (
        ("IsWindowVisible", [wintypes.HWND], wintypes.BOOL),
        ("GetClassNameW", [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        ("EnumWindows", [_WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
        (
            "FindWindowExW",
            [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR],
            wintypes.HWND,
        ),
    )
    for name, argtypes, restype in specs:
        fn = getattr(user32, name, None)
        if fn is not None and hasattr(fn, "argtypes"):
            fn.argtypes = argtypes
            fn.restype = restype


def _enum_visible_opus_windows(user32: Any) -> list[int]:
    hwnds: list[int] = []
    buf = ctypes.create_unicode_buffer(_CLASS_NAME_BUF_LEN)

    def _proc(hwnd: int, _lparam: int) -> bool:
        hwnd_int = int(hwnd or 0)
        if user32.IsWindowVisible(wintypes.HWND(hwnd_int)):
            length = int(user32.GetClassNameW(wintypes.HWND(hwnd_int), buf, _CLASS_NAME_BUF_LEN))
            if length > 0 and buf.value[:length] == _WORD_WINDOW_CLASS:
                hwnds.append(hwnd_int)
        return True

    user32.EnumWindows(_WNDENUMPROC(_proc), 0)
    return hwnds


def _find_child_wwg(user32: Any, root_hwnd: int) -> int:
    direct = int(user32.FindWindowExW(wintypes.HWND(root_hwnd), None, _WORD_DOC_CLASS, None) or 0)
    if direct:
        return direct
    queue: deque[int] = deque([root_hwnd])
    buf = ctypes.create_unicode_buffer(_CLASS_NAME_BUF_LEN)
    while queue:
        parent, child = queue.popleft(), 0
        while child := int(
            user32.FindWindowExW(wintypes.HWND(parent), wintypes.HWND(child), None, None) or 0
        ):
            length = int(user32.GetClassNameW(wintypes.HWND(child), buf, _CLASS_NAME_BUF_LEN))
            if length > 0 and buf.value[:length] == _WORD_DOC_CLASS:
                return child
            queue.append(child)
    return 0


def _dispatch_app_from_wwg(oleacc: Any, wwg_hwnd: int) -> Any:
    iid_bytes = bytes(memoryview(cast(Buffer, pythoncom.IID_IDispatch)))
    iid_buf = ctypes.create_string_buffer(iid_bytes, len(iid_bytes))
    disp_ptr = ctypes.c_void_p()
    try:
        oleacc.AccessibleObjectFromWindow(
            wintypes.HWND(wwg_hwnd),
            wintypes.DWORD(_OBJID_NATIVEOM & 0xFFFFFFFF),
            iid_buf,
            ctypes.byref(disp_ptr),
        )
        if not disp_ptr.value:
            return None
        raw_disp = pythoncom.ObjectFromAddress(int(disp_ptr.value), pythoncom.IID_IDispatch)
        om_obj: Any = win32com.client.Dispatch(raw_disp)
        return om_obj.Application
    except (OSError, pywintypes.com_error, pythoncom.com_error):
        return None


def _find_word_app_via_window() -> Any:
    """Fallback ROT lookup: locate Word.Application via visible OpusApp/_WwG window."""
    windll: Any = getattr(ctypes, "windll", None)
    oledll: Any = getattr(ctypes, "oledll", None)
    if windll is None or oledll is None:
        return None
    try:
        user32 = windll.user32
        oleacc = oledll.oleacc
        _configure_word_user32(user32)
        for opus_hwnd in _enum_visible_opus_windows(user32):
            wwg_hwnd = _find_child_wwg(user32, opus_hwnd)
            if wwg_hwnd:
                app = _dispatch_app_from_wwg(oleacc, wwg_hwnd)
                if app is not None:
                    return app
    except (OSError, pywintypes.com_error, pythoncom.com_error) as exc:
        LOGGER.debug("word_window_fallback_failed error_type=%s", type(exc).__name__)
    return None


class PyWin32WordComClient:
    """Live pywin32 COM client (all win32com/pywintypes calls isolated here)."""

    def _get_app(self) -> Any:
        try:
            return win32com.client.GetActiveObject("Word.Application")
        except (pywintypes.com_error, pythoncom.com_error) as exc:
            if _extract_hresult(exc) == MK_E_UNAVAILABLE:
                return _find_word_app_via_window() if sys.platform == "win32" else None
            with _com_guard("get_active_object"):
                raise

    def _require_doc(self) -> tuple[Any, Any]:
        app = self._get_app()
        if app is None or int(app.Documents.Count) == 0:
            raise WordFocusError("No open Microsoft Word document found.")
        return app.ActiveDocument, app.Selection

    def get_snapshot(self) -> WordWindowSnapshot | None:
        app = self._get_app()
        if app is None:
            return None
        with _com_guard("get_snapshot"):
            pv = self._try_protected_view_snapshot(app)
            if pv is not None:
                return pv
            if int(app.Documents.Count) == 0:
                return None
            win, doc, sel = app.ActiveWindow, app.ActiveDocument, app.Selection
            hwnd = int(getattr(win, "Hwnd", 0) or getattr(app, "Hwnd", 0))
            doc_name = str(getattr(doc, "FullName", "") or getattr(doc, "Name", "Document"))
            ro = bool(doc.ReadOnly) or int(doc.ProtectionType) != WD_NO_PROTECTION
            return WordWindowSnapshot(
                hwnd=hwnd,
                doc_id=f"{doc_name}::{hwnd}",
                is_read_only=ro,
                is_protected_view=False,
                sel_start=int(sel.Start),
                sel_end=int(sel.End),
                doc_end=int(doc.Content.End),
            )

    def _try_protected_view_snapshot(self, app: Any) -> WordWindowSnapshot | None:
        if int(app.ProtectedViewWindows.Count) <= 0:
            return None
        try:
            pv_win = app.ActiveProtectedViewWindow
        except (pywintypes.com_error, pythoncom.com_error) as exc:
            if _extract_hresult(exc) in MODAL_HRESULTS:
                raise
            pv_win = app.ProtectedViewWindows(1) if int(app.Documents.Count) == 0 else None
        if pv_win is None:
            return None
        hwnd = int(getattr(pv_win, "Hwnd", 0) or getattr(app, "Hwnd", 0))
        caption = str(getattr(pv_win, "Caption", "ProtectedView"))
        return WordWindowSnapshot(hwnd, f"pv:{caption}::{hwnd}", True, True, 0, 0, 0)

    def read_range_text(self, start: int, end: int) -> str:
        with _com_guard("read_range"):
            doc, _ = self._require_doc()
            return str(doc.Range(start, end).Text)

    def insert_text_run(
        self, text: str, script: ScriptKind, fmt: FormattingState, line_spacing: float
    ) -> tuple[int, int]:
        with _com_guard("insert_text_run"):
            doc, sel = self._require_doc()
            start = int(sel.Start)
            rng = doc.Range(start, start)
            rng.Text = text
            apply_range_formatting(rng, script, fmt, line_spacing)
            end = int(rng.End)
            sel.SetRange(end, end)
            return start, end

    def delete_range(self, start: int, end: int) -> None:
        with _com_guard("delete_range"):
            doc, sel = self._require_doc()
            doc.Range(start, end).Delete()
            sel.SetRange(start, start)

    def apply_preset_to_selection(self, preset: LayoutPreset, fmt: FormattingState) -> None:
        with _com_guard("apply_preset"):
            doc, sel = self._require_doc()
            apply_page_margins(sel.Sections(1).PageSetup, preset)
            apply_forward_formatting(sel.Range, fmt, preset.line_spacing)
            tail_end = max(int(sel.Start), int(doc.Content.End) - 1)
            if tail_end > int(sel.Start):
                apply_forward_formatting(
                    doc.Range(int(sel.Start), tail_end), fmt, preset.line_spacing
                )

    def is_current_paragraph_empty(self) -> bool:
        with _com_guard("check_paragraph"):
            _, sel = self._require_doc()
            para_text = str(sel.Range.Paragraphs(1).Range.Text)
            return para_text.rstrip("\r\x07") == ""

    def apply_heading_paragraph(
        self, fmt: FormattingState, line_spacing: float, *, numbered: bool
    ) -> None:
        with _com_guard("apply_heading"):
            _, sel = self._require_doc()
            if numbered:
                sel.Range.ListFormat.ApplyNumberDefault()
            apply_forward_formatting(sel.Range, fmt, line_spacing)

    def apply_body_paragraph(self, fmt: FormattingState, line_spacing: float) -> None:
        with _com_guard("apply_body"):
            _, sel = self._require_doc()
            sel.Range.ListFormat.RemoveNumbers()
            apply_forward_formatting(sel.Range, fmt, line_spacing)
