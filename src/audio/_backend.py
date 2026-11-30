"""PortAudio / sounddevice Protocols and stateless device/stream helpers."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from src.audio.vad_segmenter import VadSegmenter
from src.domain.constants import AUDIO_SAMPLE_RATE_HZ, VAD_FRAME_SAMPLES
from src.domain.errors import MicUnavailableError
from src.domain.models import AudioChunk

_LOGGER = logging.getLogger(__name__)
_NO_MIC_MSG = "No usable microphone was detected. Connect or enable a microphone and try again."


@runtime_checkable
class InputStreamHandle(Protocol):
    """Minimal handle interface for an active PortAudio input stream."""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...


@runtime_checkable
class SoundDeviceBackend(Protocol):
    """Injectable PortAudio / sounddevice backend protocol."""

    PortAudioError: type[Exception]

    def query_devices(self, device: int | None = None, kind: str | None = None) -> Any: ...

    def InputStream(  # noqa: N802
        self,
        *,
        samplerate: int,
        blocksize: int,
        device: int | None,
        callback: Callable[[NDArray[np.float32], int, object, object], None],
        **options: Any,
    ) -> InputStreamHandle: ...


def classify_unavailable_message(exc: Exception) -> str:
    """Translate OS/PortAudio open failures into a plain-word alert message."""
    detail = str(exc).lower()
    if isinstance(exc, PermissionError) or any(
        token in detail for token in ("permission", "denied", "access")
    ):
        return (
            "Microphone access was denied. Enable microphone permission in Windows "
            "Privacy Settings and try again."
        )
    return _NO_MIC_MSG


def extract_device_name(info: object) -> str | None:
    """Extract input device name if info describes an input-capable PortAudio device."""
    if not isinstance(info, dict):
        return None
    name = info.get("name")
    channels = info.get("max_input_channels", 0)
    if not isinstance(name, str) or channels is None:
        return None
    try:
        return name if int(channels) > 0 else None
    except (TypeError, ValueError):
        return None


def safe_close_stream(stream: InputStreamHandle) -> None:
    """Stop and close a PortAudio input stream handle without raising."""
    with contextlib.suppress(Exception):
        stream.stop()
    with contextlib.suppress(Exception):
        stream.close()


def query_device_info(sd_backend: SoundDeviceBackend, device_index: int | None) -> object:
    """Query either the explicit device index or default OS input device."""
    if device_index is not None:
        return sd_backend.query_devices(device=device_index)
    return sd_backend.query_devices(kind="input")


def list_input_device_names(sd_backend: SoundDeviceBackend) -> list[str]:
    """Return available OS input microphone names without opening a stream."""
    try:
        devices = sd_backend.query_devices()
    except Exception as exc:
        _LOGGER.warning("event=list_devices_failed error_type=%s", type(exc).__name__)
        return []
    if not hasattr(devices, "__iter__"):
        return []
    return [name for dev in devices if (name := extract_device_name(dev)) is not None]


def resolve_device_name(sd_backend: SoundDeviceBackend, device_index: int | None) -> str:
    """Resolve and validate the target input microphone before opening a stream."""
    try:
        info = query_device_info(sd_backend, device_index)
    except Exception as exc:
        _LOGGER.warning("event=mic_probe_failed error_code=mic_unavailable")
        raise MicUnavailableError(classify_unavailable_message(exc)) from exc
    name = extract_device_name(info)
    if name is None:
        _LOGGER.warning("event=mic_missing error_code=mic_unavailable")
        raise MicUnavailableError(_NO_MIC_MSG)
    return name


def open_input_stream(
    sd_backend: SoundDeviceBackend,
    device_index: int | None,
    callback: Callable[[NDArray[np.float32], int, object, object], None],
) -> InputStreamHandle:
    """Open a 16 kHz mono float32 PortAudio stream without starting it yet."""
    try:
        return sd_backend.InputStream(
            samplerate=AUDIO_SAMPLE_RATE_HZ,
            blocksize=VAD_FRAME_SAMPLES,
            device=device_index,
            channels=1,
            dtype="float32",
            callback=callback,
        )
    except Exception as exc:
        _LOGGER.warning("event=mic_open_failed error_code=mic_unavailable")
        raise MicUnavailableError(classify_unavailable_message(exc)) from exc


def check_device_present(
    sd_backend: SoundDeviceBackend, device_index: int | None, active_device_name: str | None
) -> bool:
    """Verify that the active microphone is still present in PortAudio."""
    try:
        name = extract_device_name(query_device_info(sd_backend, device_index))
        if name is None:
            return False
        if device_index is not None:
            return active_device_name is None or name == active_device_name
        return active_device_name is None or active_device_name in list_input_device_names(
            sd_backend
        )
    except Exception:
        return False


def is_overflow_only_status(status: object) -> bool:
    """Return True if PortAudio status reflects transient input overflow only."""
    return bool(getattr(status, "input_overflow", False)) and not bool(
        getattr(status, "input_underflow", False)
    )


def feed_mono_into_segmenter(
    segmenter: VadSegmenter,
    remainder: NDArray[np.float32],
    mono: NDArray[np.float32],
) -> tuple[list[AudioChunk], NDArray[np.float32]]:
    """Slice buffered mono PCM into exact 512-sample VAD frames in RAM."""
    chunks: list[AudioChunk] = []
    combined = np.concatenate((remainder, mono)) if remainder.size else mono
    offset = 0
    while offset + VAD_FRAME_SAMPLES <= combined.shape[0]:
        chunk = segmenter.feed_frame(combined[offset : offset + VAD_FRAME_SAMPLES])
        if chunk is not None:
            chunks.append(chunk)
        offset += VAD_FRAME_SAMPLES
    return chunks, np.array(combined[offset:], dtype=np.float32, copy=True)
