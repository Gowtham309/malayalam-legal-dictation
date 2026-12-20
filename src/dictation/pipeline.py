"""In-RAM audio chunk queue draining, ASR->NLP->Word execution, and lag tracking."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from src.dictation.alerts import UNSAFE_WORD_PAUSE_REASONS, log_event, log_state_change
from src.dictation.chunk_queue import BoundedChunkQueue
from src.domain.enums import PauseReason, SessionState
from src.domain.errors import DomainError, ModelLoadError
from src.domain.models import AudioChunk, FormattingState, ProcessedOutput, SafetyAlert
from src.domain.ports import (
    AudioSourcePort,
    SpeechTranscriberPort,
    StudioViewPort,
    TextProcessorPort,
    WordTargetPort,
)


@dataclass(frozen=True, slots=True)
class PipelineCallbacks:
    """Callbacks provided by DictationCoordinator to ChunkPipeline."""

    get_formatting: Callable[[], FormattingState]
    on_error: Callable[[DomainError], None]
    on_guard: Callable[[PauseReason], None]


@dataclass(frozen=True, slots=True)
class PipelinePorts:
    """Ports consumed by ChunkPipeline."""

    asr: SpeechTranscriberPort
    nlp: TextProcessorPort
    word: WordTargetPort
    view: StudioViewPort


class ChunkPipeline:
    """Thread-safe RAM chunk queue router executing ASR -> NLP -> Word."""

    def __init__(
        self,
        ports: PipelinePorts,
        callbacks: PipelineCallbacks,
        *,
        clock: Callable[[], float],
    ) -> None:
        self._ports = ports
        self._callbacks = callbacks
        self._clock = clock
        self._queue = BoundedChunkQueue()
        self._pipeline_lock = threading.RLock()

    @property
    def queue_depth(self) -> int:
        return self._queue.depth

    @property
    def lag_active(self) -> bool:
        return self._queue.lag_active

    def enqueue(self, chunk: AudioChunk) -> None:
        """Enqueue RAM chunk up to cap=3 or drop and activate CPU-lag badge."""
        res = self._queue.enqueue(chunk, self._clock())
        if res.lag_triggered:
            log_event(
                logging.WARNING,
                "chunk_dropped",
                queue_depth=res.queue_depth,
                latency_ms=res.latency_ms,
            )
            self._ports.view.on_cpu_lag(True, res.queue_depth, res.latency_ms)
            return
        log_event(logging.DEBUG, "chunk_queued", seq_id=chunk.seq_id, queue_depth=res.queue_depth)

    def process_next(self) -> bool:
        """Pop oldest queued chunk and run ASR -> NLP -> Word; return False if empty or failed."""
        with self._pipeline_lock:
            if (item := self._queue.pop_oldest()) is None:
                return False
            chunk, enqueued_at = item
            return self._run_chunk(chunk, enqueued_at)

    def process_chunk(self, chunk: AudioChunk) -> None:
        """Transcribe one RAM chunk, normalize/parse commands, and insert into Word."""
        with self._pipeline_lock:
            enqueued_at = self._queue.pop_timestamp(chunk, self._clock())
            self._run_chunk(chunk, enqueued_at)

    def _run_chunk(self, chunk: AudioChunk, enqueued_at: float) -> bool:
        t0 = self._clock()
        try:
            raw_text = self._ports.asr.transcribe(chunk)
            asr_ms = max(0, int((self._clock() - t0) * 1000))
            if raw_text.strip():
                processed = self._ports.nlp.process(raw_text, chunk.is_pause_isolated)
                self._insert_processed(processed)
        except ModelLoadError as exc:
            self._queue.requeue_front(chunk, enqueued_at)
            log_event(logging.ERROR, "chunk_error", seq_id=chunk.seq_id, error_code=exc.code)
            self._callbacks.on_error(exc)
            return False
        except DomainError as exc:
            log_event(logging.ERROR, "chunk_error", seq_id=chunk.seq_id, error_code=exc.code)
            self._callbacks.on_error(exc)
            return False
        latency_ms = max(0, int((self._clock() - enqueued_at) * 1000))
        clear = self._queue.record_completion(latency_ms)
        if clear.cleared:
            log_event(
                logging.INFO,
                "cpu_lag_cleared",
                queue_depth=clear.queue_depth,
                latency_ms=clear.latency_ms,
            )
            self._ports.view.on_cpu_lag(False, clear.queue_depth, clear.latency_ms)
        log_event(
            logging.INFO,
            "chunk_processed",
            seq_id=chunk.seq_id,
            asr_ms=asr_ms,
            latency_ms=latency_ms,
            queue_depth=clear.queue_depth,
        )
        return True

    def drain(self, flushed: AudioChunk | None) -> None:
        """Flush all pending queued chunks and optional final audio chunk into Word."""
        with self._pipeline_lock:
            while self._queue.peek_oldest() is not None:
                if not self._guard_allows_drain():
                    return
                if (item := self._queue.pop_oldest()) is None:
                    break
                chunk, enqueued_at = item
                if not self._run_chunk(chunk, enqueued_at):
                    return
            if flushed is not None and self._guard_allows_drain():
                self._run_chunk(flushed, self._clock())

    def _guard_allows_drain(self) -> bool:
        try:
            reason = self._ports.word.check_guard()
        except DomainError as exc:
            log_event(logging.ERROR, "drain_guard_error", error_code=exc.code)
            self._callbacks.on_error(exc)
            return False
        if reason is not None:
            log_event(logging.INFO, "drain_guard_blocked", reason=reason.value)
            return False
        return True

    def clear(self) -> bool:
        """Clear queued chunks in RAM and return True if CPU-lag badge was active."""
        return self._queue.clear()

    def _insert_processed(self, processed: ProcessedOutput) -> None:
        if (reason := self._ports.word.check_guard()) is not None:
            self._callbacks.on_guard(reason)
            return
        fmt = self._callbacks.get_formatting()
        has_spans = bool(processed.spans)
        if has_spans:
            self._ports.word.insert_spans(processed.spans, fmt, attach_to_last=False)
        for cmd in processed.commands:
            self._ports.word.insert_command(cmd, fmt, attach_to_last=has_spans)
        self._ports.view.on_undo_available(self._ports.word.can_undo())


def safe_stop_and_flush(audio: AudioSourcePort) -> AudioChunk | None:
    """Stop microphone capture safely and return any flushed in-flight audio chunk."""
    try:
        return audio.stop_and_flush()
    except DomainError as exc:
        log_event(logging.WARNING, "audio_flush_error", error_code=exc.code)
        return None


def finalize_pause_audio(
    audio: AudioSourcePort,
    pipeline: ChunkPipeline,
    view: StudioViewPort,
    reason: PauseReason | None,
) -> None:
    """Flush, requeue, or discard queued audio on pause depending on pause reason."""
    flushed = safe_stop_and_flush(audio)
    if reason is None:
        if flushed is not None:
            pipeline.enqueue(flushed)
    elif reason in UNSAFE_WORD_PAUSE_REASONS:
        if pipeline.clear():
            view.on_cpu_lag(False, 0, 0)
        audio.discard_buffers()
    else:
        pipeline.drain(flushed)


def complete_pause_transition(
    ports: tuple[AudioSourcePort, ChunkPipeline, WordTargetPort, StudioViewPort],
    prev_state: SessionState,
    reason: PauseReason | None,
    alert: SafetyAlert,
) -> None:
    """Finish PAUSED transition: flush/discard audio, log state change, and update view."""
    audio, pipeline, word, view = ports
    finalize_pause_audio(audio, pipeline, view, reason)
    log_state_change(prev_state.value, SessionState.PAUSED.value, reason)
    view.on_session_state(SessionState.PAUSED, alert)
    view.on_undo_available(word.can_undo())


def stop_and_clear_session(
    audio: AudioSourcePort,
    pipeline: ChunkPipeline,
    word: WordTargetPort,
    view: StudioViewPort,
    prev_state: SessionState,
) -> None:
    """Flush remaining audio on stop, then clear buffers, lag badge, and undo ref."""
    flushed = safe_stop_and_flush(audio) if prev_state == SessionState.LISTENING else None
    pipeline.drain(flushed)
    audio.discard_buffers()
    word.clear_undo_ref()
    if pipeline.clear():
        view.on_cpu_lag(False, 0, 0)
