"""PortAudio / sounddevice Protocols and stateless device/stream helpers."""

from __future__ import annotations

import contextlib
import logging
import unicodedata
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


def normalize_device_name(device_name: str | None) -> str | None:
    """Normalize a microphone device name to NFC and convert blank strings to None."""
    if device_name is None:
        return None
    cleaned = unicodedata.normalize("NFC", device_name).strip()
    return cleaned or None


def missing_selected_mic_message(device_name: str) -> str:
    """Return a plain-word error message naming an unavailable selected microphone."""
    return (
        f"Selected microphone '{device_name}' is unavailable. "
        "Reconnect it and click Refresh, or choose System Default."
    )


def classify_unavailable_message(exc: Exception, device_name: str | None = None) -> str:
    """Translate OS/PortAudio open failures into a plain-word alert message."""
    detail = str(exc).lower()
    if isinstance(exc, PermissionError) or any(
        token in detail for token in ("permission", "denied", "access")
    ):
        return (
            "Microphone access was denied. Enable microphone permission in Windows "
            "Privacy Settings and try again."
        )
    target_name = normalize_device_name(device_name)
    if target_name is not None:
        return missing_selected_mic_message(target_name)
    return _NO_MIC_MSG


def extract_device_name(info: object) -> str | None:
    """Extract normalized input device name if info describes an input-capable PortAudio device."""
    if not isinstance(info, dict):
        return None
    raw_name = info.get("name")
    channels = info.get("max_input_channels", 0)
    cleaned = normalize_device_name(raw_name) if isinstance(raw_name, str) else None
    if cleaned is None or channels is None:
        return None
    try:
        return cleaned if int(channels) > 0 else None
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
    """Return deduplicated OS input microphone names in order without opening a stream."""
    try:
        devices = sd_backend.query_devices()
    except Exception as exc:
        _LOGGER.warning("event=list_devices_failed error_type=%s", type(exc).__name__)
        return []
    if not hasattr(devices, "__iter__"):
        return []
    seen: set[str] = set()
    names: list[str] = []
    for dev in devices:
        name = extract_device_name(dev)
        if name is not None and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _default_input_hostapi(sd_backend: SoundDeviceBackend) -> int | None:
    try:
        info = sd_backend.query_devices(kind="input")
    except Exception:
        return None
    if isinstance(info, dict):
        hostapi = info.get("hostapi")
        if isinstance(hostapi, int) and not isinstance(hostapi, bool):
            return hostapi
    return None


def _device_index_of(info: object, fallback_index: int) -> int:
    if isinstance(info, dict):
        idx = info.get("index")
        if isinstance(idx, int) and not isinstance(idx, bool):
            return idx
    return fallback_index


def _pick_matching_device(
    devices: object, target_name: str, default_hostapi: int | None
) -> tuple[int, str] | None:
    if not hasattr(devices, "__iter__"):
        return None
    matches: list[tuple[int, str, object]] = []
    for idx, dev in enumerate(devices):
        name = extract_device_name(dev)
        if name is not None and normalize_device_name(name) == target_name:
            matches.append((_device_index_of(dev, idx), name, dev))
    if not matches:
        return None
    if default_hostapi is not None:
        for resolved_idx, name, dev in matches:
            if isinstance(dev, dict) and dev.get("hostapi") == default_hostapi:
                return resolved_idx, name
    resolved_idx, name, _ = matches[0]
    return resolved_idx, name


def resolve_input_device(
    sd_backend: SoundDeviceBackend,
    device_index: int | None,
    device_name: str | None = None,
) -> tuple[int | None, str]:
    """Resolve explicit device_name or fallback device_index/default to (index, name)."""
    target_name = normalize_device_name(device_name)
    if target_name is None:
        return device_index, resolve_device_name(sd_backend, device_index)
    try:
        devices = sd_backend.query_devices()
    except Exception as exc:
        _LOGGER.warning("event=mic_probe_failed error_code=mic_unavailable")
        raise MicUnavailableError(classify_unavailable_message(exc, target_name)) from exc
    matched = _pick_matching_device(devices, target_name, _default_input_hostapi(sd_backend))
    if matched is None:
        _LOGGER.warning("event=selected_mic_missing error_code=mic_unavailable")
        raise MicUnavailableError(missing_selected_mic_message(target_name))
    return matched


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
    *,
    device_name: str | None = None,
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
        raise MicUnavailableError(classify_unavailable_message(exc, device_name)) from exc


def check_device_present(
    sd_backend: SoundDeviceBackend, device_index: int | None, active_device_name: str | None
) -> bool:
    """Verify that the active microphone is still present in PortAudio."""
    active_name = normalize_device_name(active_device_name)
    try:
        name = extract_device_name(query_device_info(sd_backend, device_index))
        if name is None:
            return False
        if device_index is not None:
            return active_name is None or name == active_name
        return active_name is None or active_name in list_input_device_names(sd_backend)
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
