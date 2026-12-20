"""In-RAM live microphone capture via sounddevice with unplug & error translation."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import cast

import numpy as np
import sounddevice as sd
from numpy.typing import NDArray

from src.audio._backend import (
    InputStreamHandle,
    SoundDeviceBackend,
    check_device_present,
    classify_unavailable_message,
    feed_mono_into_segmenter,
    is_overflow_only_status,
    list_input_device_names,
    open_input_stream,
    resolve_input_device,
    safe_close_stream,
)
from src.audio._devices import normalize_device_name, refresh_audio_devices
from src.audio.vad_segmenter import VadSegmenter
from src.domain.constants import AUDIO_SAMPLE_RATE_HZ, MIC_ALIVE_POLL_MS
from src.domain.errors import DomainError, MicDisconnectedError, MicUnavailableError
from src.domain.models import AudioChunk

__all__ = ["InputStreamHandle", "SoundDeviceAudioSource", "SoundDeviceBackend"]

_LOGGER = logging.getLogger(__name__)
_POLL_JOIN_TIMEOUT_S = 1.0
_DISCONNECT_MSG = "Microphone disconnected. Reconnect your headset or mic and click Resume."
_PA_LIFECYCLE_LOCK = threading.Lock()
_Callbacks = tuple[
    Callable[[AudioChunk], None], Callable[[float], None], Callable[[DomainError], None]
]
_ProcessedBatch = tuple[
    list[AudioChunk], Callable[[AudioChunk], None] | None, Callable[[float], None] | None
]


def _compute_mono_rms(indata: NDArray[np.float32]) -> tuple[NDArray[np.float32], float]:
    mono = np.asarray(indata, dtype=np.float32).reshape(-1)
    if mono.size == 0:
        return mono, 0.0
    return mono, float(np.sqrt(np.mean(np.square(mono, dtype=np.float64))))


def _is_device_alive(
    sd_backend: SoundDeviceBackend,
    active_device: tuple[int | None, str | None],
    selected_device: tuple[int | None, str | None],
) -> bool:
    active_index, active_name = active_device
    selected_index, selected_name = selected_device
    if active_name is not None:
        return check_device_present(sd_backend, active_index, active_name)
    if selected_name is not None:
        try:
            resolve_input_device(sd_backend, None, selected_name)
        except MicUnavailableError:
            return False
        return True
    return check_device_present(sd_backend, selected_index, None)


def _spawn_poll_thread(target: Callable[[], None]) -> threading.Thread:
    thread = threading.Thread(target=target, name="mlds-mic-alive-poll", daemon=True)
    thread.start()
    return thread


def _join_poll_thread(thread: threading.Thread | None) -> None:
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=_POLL_JOIN_TIMEOUT_S)


def _close_stream(stream: InputStreamHandle | None) -> None:
    if stream is not None:
        safe_close_stream(stream)


def _emit_processed_batch(batch: _ProcessedBatch, rms: float) -> None:
    chunks, on_chunk, on_level = batch
    if on_level is not None:
        on_level(rms)
    if on_chunk is not None:
        for chunk in chunks:
            on_chunk(chunk)


def _emit_disconnect(reason: str, on_error: Callable[[DomainError], None] | None) -> None:
    _LOGGER.warning("event=mic_disconnected reason=%s error_code=mic_disconnected", reason)
    if on_error is not None:
        on_error(MicDisconnectedError(_DISCONNECT_MSG))


class SoundDeviceAudioSource:
    """AudioSourcePort adapter capturing 16 kHz mono float32 PCM strictly in RAM."""

    def __init__(
        self,
        segmenter: VadSegmenter,
        device_index: int | None = None,
        *,
        device_name: str | None = None,
        sd_backend: SoundDeviceBackend | None = None,
    ) -> None:
        self._segmenter = segmenter
        self._device_index = device_index
        self._device_name = normalize_device_name(device_name)
        self._sd = sd_backend if sd_backend is not None else cast(SoundDeviceBackend, sd)
        self._lifecycle_lock = _PA_LIFECYCLE_LOCK
        self._lock = threading.RLock()
        self._stream: InputStreamHandle | None = None
        self._poll_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._active = False
        self._disconnect_reported = False
        self._pending_disconnect_reason: str | None = None
        self._active_device: tuple[int | None, str | None] = (None, None)
        self._remainder = np.empty(0, dtype=np.float32)
        self._callbacks: _Callbacks | None = None

    def list_input_devices(self) -> list[str]:
        """Re-init PortAudio globally when idle and return deduplicated UI input device names."""
        with self._lifecycle_lock:
            with self._lock:
                is_idle = self._stream is None and not self._active
            if is_idle:
                refresh_audio_devices(self._sd)
            return list_input_device_names(self._sd)

    def select_input_device(self, device_name: str | None) -> None:
        """Select the target OS input device name (None = System Default) for next start()."""
        with self._lock:
            self._device_name = normalize_device_name(device_name)
            self._device_index = None

    def start(
        self,
        on_chunk: Callable[[AudioChunk], None],
        on_level: Callable[[float], None],
        on_error: Callable[[DomainError], None],
    ) -> None:
        """Open a 16 kHz mono float32 RAM stream and begin live VAD segmentation."""
        self._teardown_stream()
        with self._lifecycle_lock:
            with self._lock:
                target_index, target_name = self._device_index, self._device_name
            active_index, active_name = resolve_input_device(self._sd, target_index, target_name)
            stream = open_input_stream(
                self._sd, active_index, self._audio_callback, device_name=target_name
            )
            with self._lock:
                self._callbacks = (on_chunk, on_level, on_error)
                self._active_device = (active_index, active_name)
                self._disconnect_reported = False
                self._pending_disconnect_reason = None
                self._remainder = np.empty(0, dtype=np.float32)
                self._stop_event.clear()
                self._wake_event.clear()
                self._stream = stream
                self._active = True
        self._start_stream_and_monitor(stream, selected_name=target_name)
        _LOGGER.info("event=mic_started sample_rate=%d", AUDIO_SAMPLE_RATE_HZ)

    def stop_and_flush(self) -> AudioChunk | None:
        """Stop capturing and return any buffered partial speech segment."""
        self._teardown_stream()
        with self._lock:
            self._remainder = np.empty(0, dtype=np.float32)
            chunk = self._segmenter.flush()
        _LOGGER.info("event=mic_stopped flushed=%s", chunk is not None)
        return chunk

    def discard_buffers(self) -> None:
        """Stop capturing and immediately discard all buffered RAM audio."""
        self._teardown_stream()
        with self._lock:
            self._remainder = np.empty(0, dtype=np.float32)
            self._segmenter.reset()
        _LOGGER.info("event=mic_buffers_discarded")

    def check_device_alive(self) -> bool:
        """Verify that the active or selected microphone is still present in PortAudio."""
        with self._lock:
            active_device = self._active_device
            selected_device = (self._device_index, self._device_name)
        return _is_device_alive(self._sd, active_device, selected_device)

    def _reset_stream_state_locked(self, *, wake: bool) -> InputStreamHandle | None:
        self._active = False
        self._active_device = (None, None)
        self._pending_disconnect_reason = None
        self._stop_event.set()
        if wake:
            self._wake_event.set()
        stream, self._stream = self._stream, None
        return stream

    def _start_stream_and_monitor(
        self, stream: InputStreamHandle, *, selected_name: str | None = None
    ) -> None:
        try:
            stream.start()
        except Exception as exc:
            with self._lifecycle_lock:
                with self._lock:
                    if self._stream is stream:
                        self._reset_stream_state_locked(wake=True)
                        self._callbacks = None
                safe_close_stream(stream)
            _LOGGER.warning("event=mic_open_failed error_code=mic_unavailable")
            raise MicUnavailableError(classify_unavailable_message(exc, selected_name)) from exc
        with self._lock:
            can_poll = self._stream is stream and not self._stop_event.is_set()
            alive = self._active or self._pending_disconnect_reason is not None
            if can_poll and alive and self._poll_thread is None:
                self._poll_thread = _spawn_poll_thread(self._poll_device_loop)

    def _teardown_stream(self) -> None:
        with self._lock:
            self._stop_event.set()
            self._wake_event.set()
            thread, self._poll_thread = self._poll_thread, None
        _join_poll_thread(thread)
        with self._lifecycle_lock:
            with self._lock:
                stream = self._reset_stream_state_locked(wake=True)
            _close_stream(stream)

    def _poll_device_loop(self) -> None:
        interval_s = MIC_ALIVE_POLL_MS / 1000.0
        while not self._dispatch_pending_disconnect():
            if self._stop_event.is_set():
                return
            self._wake_event.wait(timeout=interval_s)
            self._wake_event.clear()
            if self._dispatch_pending_disconnect() or self._stop_event.is_set():
                return
            if not self.check_device_alive():
                self._request_disconnect("device_not_alive")

    def _audio_callback(
        self, indata: NDArray[np.float32], frames: int, time_info: object, status: object
    ) -> None:
        _ = (frames, time_info)
        if status:
            if not is_overflow_only_status(status):
                self._request_disconnect("stream_status_error")
                return
            self._wake_event.set()
        try:
            mono, rms = _compute_mono_rms(indata)
            if mono.size == 0:
                return
            batch = self._process_samples(mono)
        except (self._sd.PortAudioError, OSError):
            self._request_disconnect("callback_io_error")
            return
        _emit_processed_batch(batch, rms)

    def _process_samples(self, mono: NDArray[np.float32]) -> _ProcessedBatch:
        with self._lock:
            if not self._active or self._callbacks is None:
                return [], None, None
            chunks, self._remainder = feed_mono_into_segmenter(
                self._segmenter, self._remainder, mono
            )
            return chunks, self._callbacks[0], self._callbacks[1]

    def _request_disconnect(self, reason: str) -> None:
        with self._lock:
            if self._disconnect_reported or not self._active:
                return
            self._disconnect_reported = True
            self._active = False
            self._pending_disconnect_reason = reason
            self._wake_event.set()

    def _dispatch_pending_disconnect(self) -> bool:
        with self._lifecycle_lock:
            with self._lock:
                if (reason := self._pending_disconnect_reason) is None:
                    return False
                stream = self._reset_stream_state_locked(wake=False)
                on_error = self._callbacks[2] if self._callbacks is not None else None
            _close_stream(stream)
        _emit_disconnect(reason, on_error)
        return True
