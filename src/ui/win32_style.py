"""Windows-specific non-activating floating toolbar styling helpers."""

import ctypes
import os
import sys
from ctypes import wintypes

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


def apply_noactivate_toolbar(hwnd: int, always_on_top: bool = True) -> None:
    """Apply WS_EX_NOACTIVATE (and optional topmost) to a live Win32 window handle."""
    if hwnd <= 0 or sys.platform != "win32" or _is_offscreen_qt():
        return
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return
    user32 = windll.user32
    hwnd_arg = wintypes.HWND(hwnd)
    if not user32.IsWindow(hwnd_arg):
        return

    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_long.restype = ctypes.c_ssize_t

    ex_style = int(get_long(hwnd_arg, GWL_EXSTYLE))
    set_long(hwnd_arg, GWL_EXSTYLE, ex_style | WS_EX_NOACTIVATE)

    insert_after = wintypes.HWND(HWND_TOPMOST if always_on_top else HWND_NOTOPMOST)
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED
    user32.SetWindowPos(hwnd_arg, insert_after, 0, 0, 0, 0, flags)
