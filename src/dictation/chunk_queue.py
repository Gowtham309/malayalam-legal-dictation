"""Bounded in-RAM audio chunk queue and CPU-lag state tracking."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

from src.domain.constants import (
    CHUNK_QUEUE_MAX_SIZE,
    CPU_LAG_CLEAR_LATENCY_MS,
    CPU_LAG_CLEAR_QUEUE_DEPTH,
)
from src.domain.models import AudioChunk


@dataclass(frozen=True, slots=True)
class EnqueueResult:
    """Outcome of attempting to enqueue a RAM audio chunk."""

    enqueued: bool
    queue_depth: int
    latency_ms: int
    lag_triggered: bool


@dataclass(frozen=True, slots=True)
class LagClearResult:
    """Outcome of evaluating CPU-lag clear conditions after chunk completion."""

    cleared: bool
    queue_depth: int
    latency_ms: int


class BoundedChunkQueue:
    """Thread-safe RAM-only chunk queue capped at CHUNK_QUEUE_MAX_SIZE."""

    def __init__(self, max_size: int = CHUNK_QUEUE_MAX_SIZE) -> None:
        self._max_size = max_size
        self._lock = threading.Lock()
        self._items: deque[tuple[AudioChunk, float]] = deque()
        self._lag_active = False
        self._last_latency_ms = 0

    @property
    def depth(self) -> int:
        with self._lock:
            return len(self._items)

    @property
    def lag_active(self) -> bool:
        with self._lock:
            return self._lag_active

    def enqueue(self, chunk: AudioChunk, now: float) -> EnqueueResult:
        """Append chunk when below cap; otherwise drop chunk and activate lag badge."""
        with self._lock:
            if len(self._items) >= self._max_size:
                wait_ms = max(0, int((now - self._items[0][1]) * 1000))
                latency_ms = max(wait_ms, self._last_latency_ms)
                self._lag_active = True
                return EnqueueResult(
                    enqueued=False,
                    queue_depth=self._max_size,
                    latency_ms=latency_ms,
                    lag_triggered=True,
                )
            self._items.append((chunk, now))
            return EnqueueResult(
                enqueued=True,
                queue_depth=len(self._items),
                latency_ms=self._last_latency_ms,
                lag_triggered=False,
            )

    def peek_oldest(self) -> AudioChunk | None:
        with self._lock:
            return self._items[0][0] if self._items else None

    def pop_oldest(self) -> tuple[AudioChunk, float] | None:
        """Pop and return the oldest (chunk, enqueued_at) pair, or None if empty."""
        with self._lock:
            return self._items.popleft() if self._items else None

    def requeue_front(self, chunk: AudioChunk, enqueued_at: float) -> None:
        """Restore an uncompleted chunk to the front of the RAM queue."""
        with self._lock:
            self._items.appendleft((chunk, enqueued_at))

    def snapshot_chunks(self) -> list[AudioChunk]:
        with self._lock:
            return [chunk for chunk, _ in self._items]

    def pop_timestamp(self, chunk: AudioChunk, now: float) -> float:
        with self._lock:
            for idx, (queued, enqueued_at) in enumerate(self._items):
                if queued is chunk or queued.seq_id == chunk.seq_id:
                    del self._items[idx]
                    return enqueued_at
        return now

    def record_completion(self, latency_ms: int) -> LagClearResult:
        """Update latency and clear CPU-lag badge when latency < 3200 ms and queue <= 1."""
        with self._lock:
            self._last_latency_ms = latency_ms
            depth = len(self._items)
            should_clear = (
                self._lag_active
                and latency_ms < CPU_LAG_CLEAR_LATENCY_MS
                and depth <= CPU_LAG_CLEAR_QUEUE_DEPTH
            )
            if should_clear:
                self._lag_active = False
            return LagClearResult(cleared=should_clear, queue_depth=depth, latency_ms=latency_ms)

    def clear(self) -> bool:
        """Discard queued chunks in RAM and return True if CPU-lag badge was active."""
        with self._lock:
            self._items.clear()
            was_active = self._lag_active
            self._lag_active = False
            return was_active
