"""Windows-specific non-activating floating toolbar styling helpers."""

import ctypes
import os
import sys
from ctypes import wintypes
from typing import Any

from PySide6.QtGui import QGuiApplication

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020


def _is_offscreen_qt() -> bool:
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
        return True
    app = QGuiApplication.instance()
    return isinstance(app, QGuiApplication) and app.platformName().strip().lower() == "offscreen"


def _configure_user32_fn(fn: Any, argtypes: list[Any], restype: Any) -> None:
    """Attach explicit ctypes argtypes and restype when supported by the callable."""
    if fn is not None and hasattr(fn, "argtypes"):
        fn.argtypes = argtypes
        fn.restype = restype


def apply_noactivate_toolbar(hwnd: int, always_on_top: bool = True) -> None:
    """Apply WS_EX_NOACTIVATE (and optional topmost) to a live Win32 window handle."""
    if hwnd <= 0 or sys.platform != "win32" or _is_offscreen_qt():
        return
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return
    user32 = windll.user32
    hwnd_arg = wintypes.HWND(hwnd)
    is_window = user32.IsWindow
    _configure_user32_fn(is_window, [wintypes.HWND], wintypes.BOOL)
    if not is_window(hwnd_arg):
        return

    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    _configure_user32_fn(get_long, [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t)
    _configure_user32_fn(
        set_long,
        [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t],
        ctypes.c_ssize_t,
    )

    ex_style = int(get_long(hwnd_arg, GWL_EXSTYLE))
    set_long(hwnd_arg, GWL_EXSTYLE, ex_style | WS_EX_NOACTIVATE)

    insert_after = wintypes.HWND(HWND_TOPMOST if always_on_top else HWND_NOTOPMOST)
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED
    set_window_pos = user32.SetWindowPos
    _configure_user32_fn(
        set_window_pos,
        [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ],
        wintypes.BOOL,
    )
    set_window_pos(hwnd_arg, insert_after, 0, 0, 0, 0, flags)
