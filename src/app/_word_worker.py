"""Dedicated STA COM QThread worker and thread-safe WordTargetPort proxy."""

from __future__ import annotations

import importlib
import logging
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar, cast

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

from src.domain import enums, errors, models, ports

_LOGGER = logging.getLogger(__name__)
_THREAD_STOP_TIMEOUT_MS = 5000
_INVOKE_TIMEOUT_S = 30.0
_T = TypeVar("_T")


def default_com_init() -> None:
    if sys.platform == "win32":
        importlib.import_module("pythoncom").CoInitialize()


def default_com_uninit() -> None:
    if sys.platform == "win32":
        importlib.import_module("pythoncom").CoUninitialize()


@dataclass(slots=True, eq=False)
class _InvokeRequest:
    fn: Callable[[], object]
    done: threading.Event
    result: object = None
    error: BaseException | None = None
    cancelled: bool = False


class _StaComThread(QThread):
    def __init__(self, com_init: Callable[[], None], com_uninit: Callable[[], None]) -> None:
        super().__init__(None)
        self._com_init, self._com_uninit = com_init, com_uninit
        self.ready_event = threading.Event()
        self.init_error: BaseException | None = None

    def reset_ready(self) -> None:
        self.ready_event.clear()
        self.init_error = None

    def run(self) -> None:
        try:
            self._com_init()
        except BaseException as exc:
            self.init_error = exc
            self.ready_event.set()
            return
        self.ready_event.set()
        try:
            self.exec()
        finally:
            self._com_uninit()


class WordComWorker(QObject):
    """QObject marshaling synchronous calls onto a dedicated STA COM QThread."""

    _invoke_sig = Signal(object)

    def __init__(
        self,
        com_init: Callable[[], None] = default_com_init,
        com_uninit: Callable[[], None] = default_com_uninit,
        invoke_timeout_s: float = _INVOKE_TIMEOUT_S,
    ) -> None:
        super().__init__(None)
        self._invoke_timeout_s = invoke_timeout_s
        self._lock = threading.Lock()
        self._closed = False
        self._pending: set[_InvokeRequest] = set()
        self._thread = _StaComThread(com_init, com_uninit)
        self.moveToThread(self._thread)
        self._invoke_sig.connect(self._on_invoke, Qt.ConnectionType.QueuedConnection)

    def start(self) -> None:
        with self._lock:
            if self._thread.isRunning():
                return
            self._closed = False
            self._thread.reset_ready()
            self._thread.start()
        if not self._thread.ready_event.wait(timeout=self._invoke_timeout_s):
            self.shutdown()
            raise errors.WordFocusError("Timed out starting Microsoft Word COM worker.")
        if self._thread.init_error is not None:
            self.shutdown()
            self._thread.wait(_THREAD_STOP_TIMEOUT_MS)
            raise errors.WordFocusError(
                "Failed to initialize Microsoft Word COM thread."
            ) from self._thread.init_error

    def is_running(self) -> bool:
        return self._thread.isRunning()

    def shutdown(self, timeout_ms: int = _THREAD_STOP_TIMEOUT_MS) -> None:
        with self._lock:
            self._closed = True
            for req in self._pending:
                req.cancelled = True
                if not req.done.is_set():
                    req.error = errors.WordFocusError("Microsoft Word COM worker is shutting down.")
                    req.done.set()
            self._pending.clear()
        if self._thread.isRunning():
            self._thread.quit()
            if not self._thread.wait(timeout_ms):
                _LOGGER.warning("event=worker_stop_timeout worker=word_com")

    def invoke(self, fn: Callable[[], _T]) -> _T:
        if QThread.currentThread() is self._thread:
            return fn()
        req = _InvokeRequest(fn=cast(Callable[[], object], fn), done=threading.Event())
        with self._lock:
            if self._closed or self._thread.init_error is not None or not self._thread.isRunning():
                raise errors.WordFocusError("Microsoft Word COM worker is not running.")
            self._pending.add(req)
        self._invoke_sig.emit(req)
        completed = req.done.wait(timeout=self._invoke_timeout_s)
        with self._lock:
            self._pending.discard(req)
            if not completed and not req.done.is_set():
                req.cancelled = True
                raise errors.WordFocusError("Timed out waiting for Microsoft Word COM worker.")
        if req.error is not None:
            raise req.error
        return cast(_T, req.result)

    @Slot(object)
    def _on_invoke(self, req_obj: object) -> None:
        req = cast(_InvokeRequest, req_obj)
        with self._lock:
            if self._closed or req.cancelled:
                self._pending.discard(req)
                req.done.set()
                return
        result: object = None
        err: BaseException | None = None
        try:
            result = req.fn()
        except BaseException as exc:
            err = exc
        with self._lock:
            self._pending.discard(req)
            if not req.done.is_set():
                req.result, req.error = result, err
                req.done.set()


class StaWordProxy:
    """Thread-safe WordTargetPort proxy dispatching all calls to WordComWorker."""

    def __init__(self, target: ports.WordTargetPort, worker: WordComWorker) -> None:
        self._target, self._worker = target, worker

    def set_whitelisted_hwnds(self, hwnds: Sequence[int]) -> None:
        ids = tuple(int(h) for h in hwnds)
        self._worker.invoke(lambda: self._target.set_whitelisted_hwnds(ids))

    def lock_active_document(self) -> str:
        return self._worker.invoke(self._target.lock_active_document)

    def check_guard(self) -> enums.PauseReason | None:
        return self._worker.invoke(self._target.check_guard)

    def insert_spans(
        self, spans: Sequence[models.TextSpan], fmt: models.FormattingState, *, attach_to_last: bool
    ) -> models.LastInsertionRef | None:
        items = tuple(spans)
        return self._worker.invoke(
            lambda: self._target.insert_spans(items, fmt, attach_to_last=attach_to_last)
        )

    def insert_command(
        self, cmd: enums.VoiceCommand, fmt: models.FormattingState, *, attach_to_last: bool
    ) -> models.LastInsertionRef | None:
        return self._worker.invoke(
            lambda: self._target.insert_command(cmd, fmt, attach_to_last=attach_to_last)
        )

    def apply_layout_preset(
        self, preset: models.LayoutPreset
    ) -> tuple[models.FormattingState, list[str]]:
        return self._worker.invoke(lambda: self._target.apply_layout_preset(preset))

    def undo_last_insertion(self) -> bool:
        return self._worker.invoke(self._target.undo_last_insertion)

    def can_undo(self) -> bool:
        return self._worker.invoke(self._target.can_undo)

    def clear_undo_ref(self) -> None:
        self._worker.invoke(self._target.clear_undo_ref)
