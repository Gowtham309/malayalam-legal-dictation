"""Unit tests for Win32FocusGuard and CtypesWin32Backend."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from types import SimpleNamespace

import pytest

from src.domain.enums import PauseReason
from src.word.focus_guard import (
    DIALOG_CLASS_NAME,
    GUI_MODAL_MENU_FLAGS,
    WORD_WINDOW_CLASS,
    CtypesWin32Backend,
    Win32FocusGuard,
)
from tests.word.conftest import FakeWin32Backend

_WORD_HWND = 1001
_WORD_PID = 4242
_STUDIO_HWND = 5005
_POPUP_HWND = 5006
_OTHER_APP_HWND = 2002
_OTHER_WORD_HWND = 1002
_OTHER_WORD_CLASS_HWND = 1003
_DIALOG_HWND = 9001
_WORD_TID = 88


def test_focus_guard_allows_locked_word_and_whitelisted_studio_hwnds(
    focus_guard: Win32FocusGuard, fake_win32_backend: FakeWin32Backend
) -> None:
    """Locked Word HWND and whitelisted Studio/popup HWNDs never pause dictation."""
    whitelisted = {_STUDIO_HWND, _POPUP_HWND}

    fake_win32_backend.fg_hwnd = _WORD_HWND
    assert focus_guard.check(_WORD_HWND, _WORD_PID, whitelisted) is None

    fake_win32_backend.fg_hwnd = _STUDIO_HWND
    assert focus_guard.check(_WORD_HWND, _WORD_PID, whitelisted) is None

    fake_win32_backend.fg_hwnd = _POPUP_HWND
    assert focus_guard.check(_WORD_HWND, _WORD_PID, whitelisted) is None
    assert focus_guard.get_window_pid(_WORD_HWND) == _WORD_PID


def test_focus_guard_pauses_on_closed_word_and_invalid_hwnd(
    focus_guard: Win32FocusGuard, fake_win32_backend: FakeWin32Backend
) -> None:
    """Missing or closed Word HWND returns WORD_CLOSED."""
    assert focus_guard.check(0, _WORD_PID, set()) == PauseReason.WORD_CLOSED
    fake_win32_backend.valid_hwnds.discard(_WORD_HWND)
    assert focus_guard.check(_WORD_HWND, _WORD_PID, set()) == PauseReason.WORD_CLOSED


def test_focus_guard_pauses_on_modal_disabled_dialog_and_gui_thread_flags(
    focus_guard: Win32FocusGuard, fake_win32_backend: FakeWin32Backend
) -> None:
    """Disabled Word HWND, #32770 modal on Word PID, or modal thread returns WORD_MODAL_DIALOG."""
    fake_win32_backend.disabled_hwnds.add(_WORD_HWND)
    assert focus_guard.check(_WORD_HWND, _WORD_PID, {_STUDIO_HWND}) == PauseReason.WORD_MODAL_DIALOG

    fake_win32_backend.disabled_hwnds.clear()
    fake_win32_backend.modal_pids.add(_WORD_PID)
    assert focus_guard.check(_WORD_HWND, _WORD_PID, {_STUDIO_HWND}) == PauseReason.WORD_MODAL_DIALOG

    fake_win32_backend.modal_pids.clear()
    fake_win32_backend.modal_thread_hwnds.add(_WORD_HWND)
    assert focus_guard.check(_WORD_HWND, _WORD_PID, {_STUDIO_HWND}) == PauseReason.WORD_MODAL_DIALOG


def test_focus_guard_distinguishes_secondary_word_vs_third_party_focus(
    focus_guard: Win32FocusGuard, fake_win32_backend: FakeWin32Backend
) -> None:
    """Second Word window yields SECONDARY_WORD_WINDOW; other apps yield THIRD_PARTY_FOCUS."""
    fake_win32_backend.fg_hwnd = _OTHER_WORD_HWND
    fake_win32_backend.hwnd_pids[_OTHER_WORD_HWND] = _WORD_PID
    fake_win32_backend.hwnd_classes[_OTHER_WORD_HWND] = "SomeOtherClass"
    assert focus_guard.check(_WORD_HWND, _WORD_PID, set()) == PauseReason.SECONDARY_WORD_WINDOW

    fake_win32_backend.fg_hwnd = _OTHER_WORD_CLASS_HWND
    fake_win32_backend.hwnd_pids[_OTHER_WORD_CLASS_HWND] = 9999
    fake_win32_backend.hwnd_classes[_OTHER_WORD_CLASS_HWND] = WORD_WINDOW_CLASS
    assert focus_guard.check(_WORD_HWND, _WORD_PID, set()) == PauseReason.SECONDARY_WORD_WINDOW

    fake_win32_backend.fg_hwnd = _OTHER_APP_HWND
    assert focus_guard.check(_WORD_HWND, _WORD_PID, set()) == PauseReason.THIRD_PARTY_FOCUS

    fake_win32_backend.fg_hwnd = 0
    assert focus_guard.check(_WORD_HWND, _WORD_PID, set()) == PauseReason.THIRD_PARTY_FOCUS


def test_ctypes_win32_backend_requires_windll(monkeypatch: pytest.MonkeyPatch) -> None:
    """CtypesWin32Backend raises RuntimeError when ctypes.windll is absent."""
    monkeypatch.setattr(ctypes, "windll", None, raising=False)
    with pytest.raises(RuntimeError, match="Windows"):
        CtypesWin32Backend()


class _FakeUser32:
    """Minimal fake user32 DLL for exercising CtypesWin32Backend."""

    def __init__(self) -> None:
        self.visible_windows: set[int] = {_WORD_HWND}
        self.enabled_windows: set[int] = {_WORD_HWND}
        self.fg_hwnd = _WORD_HWND
        self.pids: dict[int, int] = {_WORD_HWND: _WORD_PID}
        self.classes: dict[int, str] = {_WORD_HWND: WORD_WINDOW_CLASS}
        self.enum_hwnds: list[int] = [_WORD_HWND]
        self.gui_info_ok = True
        self.gui_flags = 0
        self.gui_menu_owner = 0
        self.thread_id = _WORD_TID

    def IsWindow(self, hwnd: object) -> int:  # noqa: N802
        return int(int(getattr(hwnd, "value", hwnd)) in self.visible_windows)

    def IsWindowEnabled(self, hwnd: object) -> int:  # noqa: N802
        return int(int(getattr(hwnd, "value", hwnd)) in self.enabled_windows)

    def IsWindowVisible(self, hwnd: object) -> int:  # noqa: N802
        return int(int(getattr(hwnd, "value", hwnd)) in self.visible_windows)

    def GetForegroundWindow(self) -> int:  # noqa: N802
        return self.fg_hwnd

    def GetWindowThreadProcessId(self, hwnd: object, pid_ptr: object) -> int:  # noqa: N802
        raw_hwnd = int(getattr(hwnd, "value", hwnd))
        if pid_ptr is not None:
            pid_obj = ctypes.cast(pid_ptr, ctypes.POINTER(wintypes.DWORD))
            pid_obj.contents.value = self.pids.get(raw_hwnd, 0)
        return self.thread_id

    def GetClassNameW(self, hwnd: object, buf: object, _max_len: int) -> int:  # noqa: N802
        raw_hwnd = int(getattr(hwnd, "value", hwnd))
        name = self.classes.get(raw_hwnd, "")
        ctypes.memmove(buf, ctypes.create_unicode_buffer(name), (len(name) + 1) * 2)  # type: ignore[arg-type]
        return len(name)

    def EnumWindows(self, callback: object, _lparam: int) -> int:  # noqa: N802
        for hwnd in self.enum_hwnds:
            if not callback(hwnd, 0):  # type: ignore[operator]
                break
        return 1

    def GetGUIThreadInfo(self, _tid: int, info_ptr: object) -> int:  # noqa: N802
        if not self.gui_info_ok:
            return 0
        info = ctypes.cast(info_ptr, ctypes.POINTER(ctypes.c_byte))
        _ = info
        struct_obj = info_ptr._obj  # type: ignore[attr-defined]
        struct_obj.flags = self.gui_flags
        struct_obj.hwndMenuOwner = self.gui_menu_owner
        return 1


def test_ctypes_win32_backend_queries_windows_and_modals(monkeypatch: pytest.MonkeyPatch) -> None:
    """CtypesWin32Backend translates Win32 user32 calls into Win32Backend responses."""
    fake_user32 = _FakeUser32()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_user32), raising=False)
    backend = CtypesWin32Backend()

    assert backend.is_window(_WORD_HWND) is True
    assert backend.is_window_enabled(_WORD_HWND) is True
    assert backend.get_foreground_window() == _WORD_HWND
    assert backend.get_window_pid(_WORD_HWND) == _WORD_PID
    assert backend.get_window_class(_WORD_HWND) == WORD_WINDOW_CLASS
    assert backend.get_window_class(_OTHER_APP_HWND) == ""
    assert backend.has_modal_dialog(0) is False
    assert backend.has_modal_dialog(_WORD_PID) is False

    fake_user32.enum_hwnds = [_OTHER_APP_HWND, _DIALOG_HWND]
    fake_user32.visible_windows.add(_DIALOG_HWND)
    fake_user32.pids[_DIALOG_HWND] = _WORD_PID
    fake_user32.classes[_DIALOG_HWND] = DIALOG_CLASS_NAME
    assert backend.has_modal_dialog(_WORD_PID) is True

    assert backend.is_thread_in_modal(_WORD_HWND) is False
    fake_user32.gui_flags = GUI_MODAL_MENU_FLAGS
    assert backend.is_thread_in_modal(_WORD_HWND) is True

    fake_user32.gui_flags = 0
    fake_user32.gui_menu_owner = _DIALOG_HWND
    assert backend.is_thread_in_modal(_WORD_HWND) is True

    fake_user32.gui_info_ok = False
    assert backend.is_thread_in_modal(_WORD_HWND) is False

    fake_user32.thread_id = 0
    assert backend.is_thread_in_modal(_WORD_HWND) is False
