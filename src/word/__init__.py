"""MS Word COM focus guard and formatting bridge module."""

from src.word.com_bridge import WordComBridge
from src.word.com_client import (
    PyWin32WordComClient,
    WordComClient,
    WordWindowSnapshot,
)
from src.word.focus_guard import CtypesWin32Backend, Win32Backend, Win32FocusGuard
from src.word.formatting import (
    apply_forward_formatting,
    apply_page_margins,
    apply_paragraph_format,
    apply_range_formatting,
    apply_span_font,
    resolve_formatting,
)

__all__ = [
    "CtypesWin32Backend",
    "PyWin32WordComClient",
    "Win32Backend",
    "Win32FocusGuard",
    "WordComBridge",
    "WordComClient",
    "WordWindowSnapshot",
    "apply_forward_formatting",
    "apply_page_margins",
    "apply_paragraph_format",
    "apply_range_formatting",
    "apply_span_font",
    "resolve_formatting",
]
