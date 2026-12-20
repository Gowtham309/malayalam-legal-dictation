"""PortAudio / sounddevice Protocols and stateless device/stream helpers."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from src.audio._devices import (
    CandidateContext,
    collect_exact_matches,
    device_index_of,
    excluded_listing_hostapis,
    extract_device_name,
    hostapi_names_from,
    hostapi_of,
    is_clutter_device_name,
    normalize_device_name,
    pick_best_candidate,
    query_hostapis,
    resolve_default_fallback,
    supports_16khz_mono,
)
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
    if "sample rate" in detail or "-9997" in detail:
        if target_name is not None:
            return (
                f"Microphone '{target_name}' does not support 16 kHz audio capture. "
                "Choose another microphone or switch to System Default."
            )
        return (
            "The default microphone does not support 16 kHz audio capture. "
            "Choose another microphone or check Windows Sound settings."
        )
    if target_name is not None:
        return missing_selected_mic_message(target_name)
    return _NO_MIC_MSG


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


def _collect_input_device_names(
    devices: object,
    excluded_hostapis: set[int] | None = None,
    *,
    exclude_clutter: bool = False,
) -> list[str]:
    """Collect deduplicated input device names from an iterable of PortAudio device dicts."""
    if not hasattr(devices, "__iter__"):
        return []
    seen: set[str] = set()
    names: list[str] = []
    for dev in devices:
        if excluded_hostapis and (h := hostapi_of(dev)) is not None and h in excluded_hostapis:
            continue
        name = extract_device_name(dev)
        if name is None or (exclude_clutter and is_clutter_device_name(name)):
            continue
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _query_input_names(sd_backend: SoundDeviceBackend, *, filter_ui: bool) -> list[str]:
    try:
        devices = sd_backend.query_devices()
    except Exception as exc:
        _LOGGER.warning("event=list_devices_failed error_type=%s", type(exc).__name__)
        return []
    excluded = (
        excluded_listing_hostapis(hostapi_names_from(query_hostapis(sd_backend)))
        if filter_ui
        else None
    )
    return _collect_input_device_names(devices, excluded, exclude_clutter=filter_ui)


def list_input_device_names(sd_backend: SoundDeviceBackend) -> list[str]:
    """Return deduplicated UI microphone names in order without opening a stream."""
    return _query_input_names(sd_backend, filter_ui=True)


def list_all_input_device_names(sd_backend: SoundDeviceBackend) -> list[str]:
    """Return all deduplicated raw PortAudio input names, including mappers and MME."""
    return _query_input_names(sd_backend, filter_ui=False)


def _default_input_hostapi(sd_backend: SoundDeviceBackend) -> int | None:
    try:
        info = sd_backend.query_devices(kind="input")
    except Exception:
        return None
    return hostapi_of(info)


def _resolve_default_input(
    sd_backend: SoundDeviceBackend, device_index: int | None
) -> tuple[int | None, str]:
    if device_index is not None:
        return device_index, resolve_device_name(sd_backend, device_index)
    try:
        info = query_device_info(sd_backend, None)
    except Exception as exc:
        _LOGGER.warning("event=mic_probe_failed error_code=mic_unavailable")
        raise MicUnavailableError(classify_unavailable_message(exc)) from exc
    name = extract_device_name(info)
    if name is None:
        _LOGGER.warning("event=mic_missing error_code=mic_unavailable")
        raise MicUnavailableError(_NO_MIC_MSG)
    default_idx = device_index_of(info, -1)
    probe_cache: dict[int, bool] = {}
    if default_idx >= 0 and not supports_16khz_mono(sd_backend, default_idx, probe_cache):
        try:
            fallback = resolve_default_fallback(sd_backend, info, probe_cache)
        except Exception as exc:
            _LOGGER.warning("event=default_fallback_failed error_type=%s", type(exc).__name__)
        else:
            if fallback is not None:
                return fallback
    return None, name


def resolve_input_device(
    sd_backend: SoundDeviceBackend,
    device_index: int | None,
    device_name: str | None = None,
) -> tuple[int | None, str]:
    """Resolve explicit device_name or fallback device_index/default to (index, name)."""
    target_name = normalize_device_name(device_name)
    if target_name is None:
        return _resolve_default_input(sd_backend, device_index)
    try:
        devices = sd_backend.query_devices()
    except Exception as exc:
        _LOGGER.warning("event=mic_probe_failed error_code=mic_unavailable")
        raise MicUnavailableError(classify_unavailable_message(exc, target_name)) from exc
    matches = collect_exact_matches(devices, target_name)
    if not matches:
        _LOGGER.warning("event=selected_mic_missing error_code=mic_unavailable")
        raise MicUnavailableError(missing_selected_mic_message(target_name))
    if len(matches) == 1:
        return matches[0][0], matches[0][1]
    ctx = CandidateContext(
        api_names=hostapi_names_from(query_hostapis(sd_backend)),
        default_hostapi=_default_input_hostapi(sd_backend),
        probe_cache={},
    )
    return pick_best_candidate(sd_backend, matches, ctx)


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
        return active_name is None or active_name in list_all_input_device_names(sd_backend)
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
