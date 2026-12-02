"""Win32 focus, window-lifecycle, and modal-dialog guard for MS Word."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any, Protocol

from src.domain.enums import PauseReason

WORD_WINDOW_CLASS = "OpusApp"
DIALOG_CLASS_NAME = "#32770"
GUI_MODAL_MENU_FLAGS = 0x0004 | 0x0008 | 0x0010
CLASS_NAME_BUF_LEN = 256


class Win32Backend(Protocol):
    """Testable abstraction over Win32 user32 window and thread queries."""

    def is_window(self, hwnd: int) -> bool: ...

    def is_window_enabled(self, hwnd: int) -> bool: ...

    def get_foreground_window(self) -> int: ...

    def get_window_pid(self, hwnd: int) -> int: ...

    def get_window_class(self, hwnd: int) -> str: ...

    def has_modal_dialog(self, pid: int) -> bool: ...

    def is_thread_in_modal(self, hwnd: int) -> bool: ...


class _GuiThreadInfo(ctypes.Structure):
    """Win32 GUITHREADINFO structure for GetGUIThreadInfo."""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _configure_user32(user32: Any) -> None:
    """Attach explicit ctypes argtypes and restype to Win32 user32 functions."""
    specs: tuple[tuple[str, list[Any], Any], ...] = (
        ("IsWindow", [wintypes.HWND], wintypes.BOOL),
        ("IsWindowEnabled", [wintypes.HWND], wintypes.BOOL),
        ("IsWindowVisible", [wintypes.HWND], wintypes.BOOL),
        ("GetForegroundWindow", [], wintypes.HWND),
        (
            "GetWindowThreadProcessId",
            [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
            wintypes.DWORD,
        ),
        ("GetClassNameW", [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        ("EnumWindows", [_WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
        ("GetGUIThreadInfo", [wintypes.DWORD, ctypes.POINTER(_GuiThreadInfo)], wintypes.BOOL),
    )
    for name, argtypes, restype in specs:
        fn = getattr(user32, name, None)
        if fn is not None and hasattr(fn, "argtypes"):
            fn.argtypes = argtypes
            fn.restype = restype


class CtypesWin32Backend:
    """Live Windows user32 implementation of Win32Backend."""

    def __init__(self) -> None:
        windll: Any = getattr(ctypes, "windll", None)
        if windll is None:
            raise RuntimeError("Win32 user32 APIs are only available on Windows")
        self._user32: Any = windll.user32
        _configure_user32(self._user32)

    def is_window(self, hwnd: int) -> bool:
        return bool(self._user32.IsWindow(wintypes.HWND(hwnd)))

    def is_window_enabled(self, hwnd: int) -> bool:
        return bool(self._user32.IsWindowEnabled(wintypes.HWND(hwnd)))

    def get_foreground_window(self) -> int:
        return int(self._user32.GetForegroundWindow() or 0)

    def get_window_pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        return int(pid.value)

    def get_window_class(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(CLASS_NAME_BUF_LEN)
        length = int(self._user32.GetClassNameW(wintypes.HWND(hwnd), buf, CLASS_NAME_BUF_LEN))
        return buf.value[:length] if length > 0 else ""

    def has_modal_dialog(self, pid: int) -> bool:
        if pid <= 0:
            return False
        found = False

        def _enum_proc(hwnd: int, _lparam: int) -> bool:
            nonlocal found
            hwnd_int = int(hwnd or 0)
            if not self._user32.IsWindowVisible(wintypes.HWND(hwnd_int)):
                return True
            if (
                self.get_window_pid(hwnd_int) == pid
                and self.get_window_class(hwnd_int) == DIALOG_CLASS_NAME
            ):
                found = True
                return False
            return True

        callback = _WNDENUMPROC(_enum_proc)
        self._user32.EnumWindows(callback, 0)
        return found

    def is_thread_in_modal(self, hwnd: int) -> bool:
        tid = int(self._user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None))
        if tid <= 0:
            return False
        info = _GuiThreadInfo()
        info.cbSize = ctypes.sizeof(_GuiThreadInfo)
        if not self._user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return False
        return bool(int(info.flags) & GUI_MODAL_MENU_FLAGS) or bool(info.hwndMenuOwner)


class Win32FocusGuard:
    """Checks Win32 window state so dictation never types outside the locked Word window."""

    def __init__(self, backend: Win32Backend | None = None) -> None:
        self._backend: Win32Backend = backend if backend is not None else CtypesWin32Backend()

    def get_window_pid(self, hwnd: int) -> int:
        """Return OS process ID owning the given window handle."""
        return self._backend.get_window_pid(hwnd)

    def check(self, word_hwnd: int, word_pid: int, whitelisted: set[int]) -> PauseReason | None:
        """Return a PauseReason when Word is closed, modal-blocked, or unfocused."""
        if word_hwnd <= 0 or not self._backend.is_window(word_hwnd):
            return PauseReason.WORD_CLOSED
        if self._is_modal_active(word_hwnd, word_pid):
            return PauseReason.WORD_MODAL_DIALOG
        fg_hwnd = self._backend.get_foreground_window()
        if fg_hwnd in whitelisted or fg_hwnd == word_hwnd:
            return None
        if fg_hwnd <= 0:
            return PauseReason.THIRD_PARTY_FOCUS
        fg_pid = self._backend.get_window_pid(fg_hwnd)
        fg_class = self._backend.get_window_class(fg_hwnd)
        if (word_pid > 0 and fg_pid == word_pid) or fg_class == WORD_WINDOW_CLASS:
            return PauseReason.SECONDARY_WORD_WINDOW
        return PauseReason.THIRD_PARTY_FOCUS

    def _is_modal_active(self, word_hwnd: int, word_pid: int) -> bool:
        if not self._backend.is_window_enabled(word_hwnd):
            return True
        if word_pid > 0 and self._backend.has_modal_dialog(word_pid):
            return True
        return self._backend.is_thread_in_modal(word_hwnd)
