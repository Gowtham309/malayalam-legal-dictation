"""Top-level HWND whitelist collection and weakref-safe deferred popup event filter."""

from __future__ import annotations

import weakref
from collections.abc import Callable

import shiboken6
from PySide6 import QtWidgets
from PySide6.QtCore import QEvent, QObject, Qt, QTimer

_WATCHED_EVENTS = (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Close)
_POPUP_TYPES = (Qt.WindowType.Popup, Qt.WindowType.Dialog, Qt.WindowType.Tool)


def _is_valid_top_level(widget: QtWidgets.QWidget | None) -> bool:
    return (
        widget is not None
        and shiboken6.isValid(widget)
        and widget.isWindow()
        and widget.isVisible()
    )


def _collect_whitelisted_hwnds(main_window: QtWidgets.QWidget) -> list[int]:
    """Return HWNDs for visible valid top-level studio windows, dialogs, and popups."""
    app = QtWidgets.QApplication
    if app.closingDown():
        return []
    candidates: tuple[QtWidgets.QWidget | None, ...] = (
        main_window,
        *app.topLevelWidgets(),
        app.activePopupWidget(),
        app.activeModalWidget(),
    )
    hwnds: list[int] = []
    for w in candidates:
        if (
            w is not None
            and _is_valid_top_level(w)
            and (wid := int(w.winId())) > 0
            and wid not in hwnds
        ):
            hwnds.append(wid)
    return hwnds


def _is_watched_widget(watched: QObject) -> bool:
    return (
        isinstance(watched, QtWidgets.QWidget)
        and shiboken6.isValid(watched)
        and (watched.isWindow() or watched.windowType() in _POPUP_TYPES)
    )


class _PopupHwndFilter(QObject):
    """Weakref-guarded app event filter that defers and coalesces HWND whitelist syncs."""

    def __init__(self, owner: QtWidgets.QWidget, on_flush: Callable[[], None]) -> None:
        super().__init__(None)
        self._owner_ref: weakref.ref[QtWidgets.QWidget] = weakref.ref(owner)
        self._flush_ref: weakref.WeakMethod[Callable[[], None]] = weakref.WeakMethod(on_flush)
        self._attached = self._pending = self._owner_deleting = False
        self._finalizer = weakref.finalize(owner, self.mark_deleting)
        self._finalizer.atexit = False
        owner.destroyed.connect(self.mark_deleting)

    def _live_owner(self) -> QtWidgets.QWidget | None:
        if self._owner_deleting or QtWidgets.QApplication.closingDown():
            return None
        owner = self._owner_ref()
        return owner if owner is not None and shiboken6.isValid(owner) else None

    def attach(self) -> None:
        """Install the filter on the QApplication if the owner is still alive."""
        if (
            not self._attached
            and self._live_owner() is not None
            and (app := QtWidgets.QApplication.instance()) is not None
        ):
            app.installEventFilter(self)
            self._attached = True

    def detach(self) -> None:
        """Remove the filter from the QApplication safely."""
        if not self._attached:
            return
        self._attached = False
        app = QtWidgets.QApplication.instance()
        if shiboken6.isValid(self) and app is not None and shiboken6.isValid(app):
            app.removeEventFilter(self)

    def mark_deleting(self, *_args: object) -> None:
        """Mark the owner as tearing down and detach the application filter."""
        self._owner_deleting = True
        self.detach()

    def schedule_flush(self) -> None:
        """Queue at most one next-tick HWND refresh outside synchronous event teardown."""
        if not self._pending and self._live_owner() is not None:
            self._pending = True
            QTimer.singleShot(0, self._flush)

    def _flush(self) -> None:
        self._pending = False
        if not shiboken6.isValid(self) or not self._attached:
            return
        owner = self._live_owner()
        if owner is not None and owner.isVisible() and (cb := self._flush_ref()) is not None:
            cb()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        """Coalesce top-level show/hide/close events without touching mid-teardown children."""
        owner = self._live_owner()
        if owner is None:
            self.detach()
            return False
        etype = event.type()
        if etype == QEvent.Type.DeferredDelete and watched is owner:
            self.mark_deleting()
        elif etype in _WATCHED_EVENTS and _is_watched_widget(watched):
            self.schedule_flush()
        return False
