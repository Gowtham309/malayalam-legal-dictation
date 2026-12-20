"""QThread workers, STA COM proxy, and 150 ms Word guard timer controller."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot

from src.app._word_worker import (
    StaWordProxy,
    WordComWorker,
    _InvokeRequest,
    _StaComThread,
    default_com_init,
    default_com_uninit,
)
from src.domain import constants, errors, models, ports

__all__ = [
    "AsrWorker",
    "AudioWorker",
    "SessionTimerController",
    "StaWordProxy",
    "WordComWorker",
    "_InvokeRequest",
    "_StaComThread",
    "default_com_init",
    "default_com_uninit",
]

_LOGGER = logging.getLogger(__name__)
_THREAD_STOP_TIMEOUT_MS = 5000
_MAX_CHUNKS_PER_DRAIN = 16


class AsrWorker(QObject):
    """Dedicated QThread worker serializing bounded ASR/NLP chunk processing."""

    _drain_requested = Signal()

    def __init__(
        self,
        process_next_chunk: Callable[[], bool],
        max_chunks_per_drain: int = _MAX_CHUNKS_PER_DRAIN,
    ) -> None:
        super().__init__(None)
        self._process_next_chunk = process_next_chunk
        self._max_chunks = max(1, max_chunks_per_drain)
        self._lock = threading.Lock()
        self._drain_scheduled, self._stopped = False, False
        self._thread = QThread()
        self.moveToThread(self._thread)
        self._drain_requested.connect(self._drain_queue, Qt.ConnectionType.QueuedConnection)

    def start(self) -> None:
        if not self._thread.isRunning():
            with self._lock:
                self._stopped, self._drain_scheduled = False, False
            self._thread.start()

    def is_running(self) -> bool:
        return self._thread.isRunning()

    def notify_chunk_available(self) -> None:
        with self._lock:
            if self._stopped or self._drain_scheduled or not self._thread.isRunning():
                return
            self._drain_scheduled = True
        self._drain_requested.emit()

    def shutdown(self, timeout_ms: int = _THREAD_STOP_TIMEOUT_MS) -> None:
        with self._lock:
            self._stopped = True
        if self._thread.isRunning():
            self._thread.quit()
            if not self._thread.wait(timeout_ms):
                _LOGGER.warning("event=worker_stop_timeout worker=asr")

    @Slot()
    def _drain_queue(self) -> None:
        with self._lock:
            self._drain_scheduled = False
        for idx in range(self._max_chunks):
            with self._lock:
                if self._stopped:
                    return
            try:
                if not self._process_next_chunk():
                    return
            except Exception as exc:
                _LOGGER.error("event=asr_worker_failed error_type=%s", type(exc).__name__)
                return
            if idx == self._max_chunks - 1:
                self.notify_chunk_available()


class AudioWorker(QObject):
    """AudioSourcePort adapter forwarding chunk arrival notifications to AsrWorker."""

    def __init__(
        self, source: ports.AudioSourcePort, on_chunk_enqueued: Callable[[], None]
    ) -> None:
        super().__init__(None)
        self._source, self._on_chunk_enqueued, self._closed = source, on_chunk_enqueued, False

    def list_input_devices(self) -> list[str]:
        return self._source.list_input_devices()

    def select_input_device(self, device_name: str | None) -> None:
        self._source.select_input_device(device_name)

    def start(
        self,
        on_chunk: Callable[[models.AudioChunk], None],
        on_level: Callable[[float], None],
        on_error: Callable[[errors.DomainError], None],
    ) -> None:
        self._closed = False

        def _handle_chunk(chunk: models.AudioChunk) -> None:
            on_chunk(chunk)
            if not self._closed:
                self._on_chunk_enqueued()

        self._source.start(_handle_chunk, on_level, on_error)

    def stop_and_flush(self) -> models.AudioChunk | None:
        return self._source.stop_and_flush()

    def discard_buffers(self) -> None:
        self._source.discard_buffers()

    def stop(self) -> None:
        for event, action in (
            ("audio_stop_warning", self._source.stop_and_flush),
            ("audio_discard_warning", self._source.discard_buffers),
        ):
            try:
                action()
            except errors.DomainError as exc:
                _LOGGER.warning("event=%s error_code=%s", event, exc.code)

    def shutdown(self) -> None:
        self._closed = True
        self.stop()


class SessionTimerController(QObject):
    """GUI-thread 150 ms QTimer polling Word guard and nudging pending ASR chunks."""

    def __init__(
        self,
        poll_word_guard: Callable[[], None],
        refresh_pending_chunks: Callable[[], None] | None = None,
        interval_ms: int = constants.WORD_GUARD_POLL_MS,
    ) -> None:
        super().__init__(None)
        self._poll_word_guard = poll_word_guard
        self._refresh_pending_chunks = refresh_pending_chunks
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._on_timeout)

    def start(self) -> None:
        if not self._closed and not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def shutdown(self) -> None:
        self._closed = True
        self.stop()

    @Slot()
    def _on_timeout(self) -> None:
        if not self._closed:
            self._poll_word_guard()
            if self._refresh_pending_chunks is not None:
                self._refresh_pending_chunks()
