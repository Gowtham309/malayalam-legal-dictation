"""Tests for BoundedChunkQueue, CPU-lag transitions, and DomainError -> SafetyAlert mapping."""

from __future__ import annotations

import threading

import numpy as np
import pytest

from src.dictation.alerts import (
    alert_for_error,
    alert_for_pause_reason,
    pause_reason_for_error,
    resolve_error_pause,
)
from src.dictation.chunk_queue import BoundedChunkQueue
from src.domain.constants import CHUNK_QUEUE_MAX_SIZE, CPU_LAG_CLEAR_LATENCY_MS
from src.domain.enums import AlertLevel, PauseReason
from src.domain.errors import (
    AudioError,
    BackupError,
    DomainError,
    MicDisconnectedError,
    MicUnavailableError,
    ModelLoadError,
    UndoConflictError,
    ValidationError,
    WordDialogError,
    WordFocusError,
    WordReadOnlyError,
    WordSelectionError,
)
from src.domain.models import AudioChunk

_SAMPLE_COUNT = 80
_DURATION_MS = 1500
_LATENCY_BELOW_CLEAR = 3199
_LATENCY_AT_CLEAR = CPU_LAG_CLEAR_LATENCY_MS
_EXPECTED_WAIT_MS = 4000
_QUEUE_CAP = CHUNK_QUEUE_MAX_SIZE
_TWO_CHUNKS = 2
_T1 = 1.0
_T2 = 2.0
_T3 = 3.0
_T_UNKNOWN = 7.5


def _chunk(seq_id: int) -> AudioChunk:
    return AudioChunk(
        pcm=np.zeros(_SAMPLE_COUNT, dtype=np.float32),
        duration_ms=_DURATION_MS,
        is_pause_isolated=False,
        is_forced_split=False,
        seq_id=seq_id,
    )


def test_bounded_chunk_queue_enforces_cap_and_triggers_lag_badge() -> None:
    """Queue accepts up to 3 RAM chunks and drops 4th with lag_triggered=True."""
    queue = BoundedChunkQueue()
    c1, c2, c3, c4 = _chunk(1), _chunk(2), _chunk(3), _chunk(4)

    r1 = queue.enqueue(c1, 10.0)
    r2 = queue.enqueue(c2, 10.5)
    r3 = queue.enqueue(c3, 11.0)
    assert (r1.enqueued, r1.queue_depth, r1.lag_triggered) == (True, 1, False)
    assert (r2.enqueued, r2.queue_depth, r2.lag_triggered) == (True, 2, False)
    assert (r3.enqueued, r3.queue_depth, r3.lag_triggered) == (True, _QUEUE_CAP, False)
    assert queue.depth == _QUEUE_CAP
    assert queue.lag_active is False

    # 4th chunk exceeds max_size=3 -> dropped, CPU lag activated
    r4 = queue.enqueue(c4, 14.0)
    assert r4.enqueued is False
    assert r4.queue_depth == _QUEUE_CAP
    assert r4.lag_triggered is True
    assert r4.latency_ms >= _EXPECTED_WAIT_MS
    assert queue.lag_active is True
    assert [c.seq_id for c in queue.snapshot_chunks()] == [1, 2, 3]
    assert queue.peek_oldest() is c1


def test_bounded_chunk_queue_clears_lag_only_when_latency_below_3200_and_depth_le_1() -> None:
    """Lag badge stays active until both latency < 3200 ms AND queue_depth <= 1."""
    queue = BoundedChunkQueue()
    c1, c2, c3, c4 = _chunk(1), _chunk(2), _chunk(3), _chunk(4)
    queue.enqueue(c1, _T1)
    queue.enqueue(c2, _T2)
    queue.enqueue(c3, _T3)
    queue.enqueue(c4, 5.0)
    assert queue.lag_active is True

    # Pop 1st -> depth is 2 (> 1): even low latency does NOT clear lag badge
    assert queue.pop_timestamp(c1, 5.1) == _T1
    res_depth_2 = queue.record_completion(500)
    assert res_depth_2.cleared is False
    assert res_depth_2.queue_depth == _TWO_CHUNKS
    assert queue.lag_active is True

    # Pop 2nd -> depth is 1 (<= 1), but latency >= 3200 ms -> still active
    assert queue.pop_timestamp(c2, 6.0) == _T2
    res_slow = queue.record_completion(_LATENCY_AT_CLEAR)
    assert res_slow.cleared is False
    assert res_slow.queue_depth == 1
    assert queue.lag_active is True

    # Pop 3rd -> depth is 0 (<= 1) and latency < 3200 ms -> cleared!
    assert queue.pop_timestamp(c3, 6.5) == _T3
    res_clear = queue.record_completion(_LATENCY_BELOW_CLEAR)
    assert res_clear.cleared is True
    assert res_clear.queue_depth == 0
    assert queue.lag_active is False

    # Popping unknown chunk returns provided `now` and clear() returns False when inactive
    assert queue.pop_timestamp(_chunk(99), _T_UNKNOWN) == _T_UNKNOWN
    assert queue.peek_oldest() is None
    assert queue.clear() is False


def test_bounded_chunk_queue_clear_returns_true_when_lag_was_active() -> None:
    """clear() discards queued chunks and reports whether lag badge was active."""
    queue = BoundedChunkQueue()
    for seq in (1, 2, 3, 4):
        queue.enqueue(_chunk(seq), float(seq))
    assert queue.lag_active is True
    assert queue.clear() is True
    assert queue.depth == 0
    assert queue.lag_active is False


def test_bounded_chunk_queue_pop_oldest_is_atomic_and_fifo() -> None:
    """pop_oldest() pops (chunk, enqueued_at) atomically in FIFO order with no duplicates."""
    queue = BoundedChunkQueue()
    assert queue.pop_oldest() is None

    c1, c2 = _chunk(1), _chunk(2)
    queue.enqueue(c1, _T1)
    queue.enqueue(c2, _T2)
    assert queue.pop_oldest() == (c1, _T1)
    assert queue.pop_oldest() == (c2, _T2)
    assert queue.pop_oldest() is None
    assert queue.depth == 0

    for seq, ts in ((1, _T1), (2, _T2), (3, _T3)):
        queue.enqueue(_chunk(seq), ts)

    popped_lock = threading.Lock()
    popped: list[tuple[int, float]] = []
    barrier = threading.Barrier(2)

    def _worker() -> None:
        barrier.wait(timeout=2.0)
        while (item := queue.pop_oldest()) is not None:
            chunk, ts = item
            with popped_lock:
                popped.append((chunk.seq_id, ts))

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)

    assert sorted(popped) == [(1, _T1), (_TWO_CHUNKS, _T2), (_QUEUE_CAP, _T3)]
    assert queue.depth == 0


@pytest.mark.parametrize("reason", tuple(PauseReason))
def test_alert_for_pause_reason_covers_all_reasons(reason: PauseReason) -> None:
    """Every PauseReason produces a non-empty plain-word SafetyAlert."""
    alert = alert_for_pause_reason(reason)
    assert alert.code == reason.value
    assert alert.pause_reason is reason
    assert alert.message.strip() != ""


@pytest.mark.parametrize(
    ("exc", "expected_level", "expected_reason"),
    [
        (MicDisconnectedError("Mic unplugged"), AlertLevel.ERROR, PauseReason.MIC_DISCONNECTED),
        (MicUnavailableError("No mic found"), AlertLevel.ERROR, PauseReason.MIC_UNAVAILABLE),
        (AudioError("Stream stalled"), AlertLevel.ERROR, None),
        (ModelLoadError("Local Whisper weights missing"), AlertLevel.ERROR, None),
        (DomainError("ASR transcription failed", code="asr_failure"), AlertLevel.ERROR, None),
        (
            WordReadOnlyError("Document is Read-Only"),
            AlertLevel.WARNING,
            PauseReason.WORD_READ_ONLY,
        ),
        (WordDialogError("Close Word dialog"), AlertLevel.WARNING, PauseReason.WORD_MODAL_DIALOG),
        (
            WordFocusError("Word closed"),
            AlertLevel.WARNING,
            PauseReason.WORD_CLOSED,
        ),
        (
            WordFocusError("Switched app", code="third_party_focus"),
            AlertLevel.WARNING,
            PauseReason.THIRD_PARTY_FOCUS,
        ),
        (
            UndoConflictError("Edited manually; use Word Ctrl+Z"),
            AlertLevel.WARNING,
            None,
        ),
        (ValidationError("Blank term"), AlertLevel.WARNING, None),
        (BackupError("USB read-only"), AlertLevel.ERROR, None),
    ],
)
def test_alert_for_error_maps_domain_errors_to_plain_safety_alerts(
    exc: DomainError,
    expected_level: AlertLevel,
    expected_reason: PauseReason | None,
) -> None:
    """DomainErrors map to plain-word SafetyAlerts with correct severity and pause_reason."""
    alert = alert_for_error(exc)
    assert alert.level is expected_level
    assert alert.code == exc.code
    assert alert.message == exc.user_message
    assert alert.pause_reason is expected_reason


def test_pause_reason_for_error_and_resolve_error_pause_fallback() -> None:
    """pause_reason_for_error checks exact code then subclass, and fallback applies when None."""
    assert pause_reason_for_error(WordSelectionError("Selection active")) is (
        PauseReason.WORD_SELECTION_ACTIVE
    )
    assert pause_reason_for_error(WordFocusError("Custom code", code="unmapped_word")) is (
        PauseReason.WORD_CLOSED
    )
    reason, alert = resolve_error_pause(
        DomainError("ASR engine failed", code="asr_failure"),
        PauseReason.WORD_CLOSED,
    )
    assert reason is PauseReason.WORD_CLOSED
    assert alert.level is AlertLevel.ERROR
    assert alert.pause_reason is PauseReason.WORD_CLOSED
