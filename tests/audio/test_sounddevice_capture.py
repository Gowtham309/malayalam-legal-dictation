"""Unit and scenario tests for SoundDeviceAudioSource (G-01, S-06)."""

from __future__ import annotations

import ast
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from src.app._adapters import _UnavailableAudioSource
from src.app.workers import AudioWorker
from src.audio.capture import SoundDeviceAudioSource
from src.audio.vad_segmenter import VadSegmenter
from src.domain.constants import AUDIO_SAMPLE_RATE_HZ, VAD_FRAME_SAMPLES
from src.domain.errors import DomainError, MicDisconnectedError, MicUnavailableError, ModelLoadError
from src.domain.models import AudioChunk
from src.domain.ports import AudioSourcePort

_AUDIO_DIR = Path(__file__).resolve().parents[2] / "src" / "audio"
_TOTAL_PUSHED_FRAMES = 40
_WAIT_TIMEOUT_S = 1.5
_PREFERRED_USB_INDEX = 2
_MME_DEFAULT_MIC_INDEX = 1
_DIRECTSOUND_DEFAULT_MAPPER_INDEX = 7
_DIRECTSOUND_MIC_ARRAY_INDEX = 8
_DIRECTSOUND_EARPODS_INDEX = 9
_WASAPI_MIC_ARRAY_INDEX = 18


class FakePortAudioError(Exception):
    """Simulated PortAudioError raised by the fake sounddevice backend."""


@dataclass
class FakeInputStream:
    """Controllable in-RAM stream handle mimicking sounddevice.InputStream."""

    samplerate: int
    blocksize: int
    device: int | None
    channels: int
    dtype: str
    callback: Callable[[NDArray[np.float32], int, object, object], None]
    started: bool = False
    stopped: bool = False
    closed: bool = False
    start_error: Exception | None = None
    on_start: Callable[[FakeInputStream], None] | None = None
    stop_tids: list[int] = field(default_factory=list)
    close_tids: list[int] = field(default_factory=list)

    def start(self) -> None:
        if self.on_start is not None:
            self.on_start(self)
        if self.start_error is not None:
            raise self.start_error
        self.started = True

    def stop(self) -> None:
        self.stopped = True
        self.stop_tids.append(threading.get_ident())

    def close(self) -> None:
        self.closed = True
        self.close_tids.append(threading.get_ident())

    def push(self, samples: NDArray[np.float32], status: object = None) -> None:
        self.callback(samples, samples.shape[0], None, status)


class FakeSoundDeviceBackend:
    """In-memory SoundDeviceBackend fake with controllable devices and stream."""

    PortAudioError = FakePortAudioError

    def __init__(
        self,
        devices: list[dict[str, Any]] | None = None,
        *,
        hostapis: list[dict[str, Any]] | None = None,
        default_input_index: int | None = None,
        rejected_16k_devices: set[int] | None = None,
    ) -> None:
        self.devices: list[dict[str, Any]] = (
            [{"name": "USB Legal Mic", "max_input_channels": 1}] if devices is None else devices
        )
        self.hostapis: list[dict[str, Any]] = [] if hostapis is None else hostapis
        self.default_input_index = default_input_index
        self.rejected_16k_devices: set[int] = (
            set() if rejected_16k_devices is None else set(rejected_16k_devices)
        )
        self.query_error: Exception | None = None
        self.open_error: Exception | None = None
        self.start_error: Exception | None = None
        self.on_start: Callable[[FakeInputStream], None] | None = None
        self.query_tids: list[int] = []
        self.stream: FakeInputStream | None = None

    def query_hostapis(self, index: int | None = None) -> Any:
        if self.query_error is not None:
            raise self.query_error
        if index is not None:
            if index < 0 or index >= len(self.hostapis):
                raise FakePortAudioError("Invalid hostapi index")
            return self.hostapis[index]
        return list(self.hostapis)

    def query_devices(self, device: int | None = None, kind: str | None = None) -> Any:
        self.query_tids.append(threading.get_ident())
        if self.query_error is not None:
            raise self.query_error
        if device is not None:
            for dev in self.devices:
                if dev.get("index") == device:
                    return dev
            if device < 0 or device >= len(self.devices):
                raise FakePortAudioError("Invalid device index")
            return self.devices[device]
        if kind == "input":
            if self.default_input_index is not None:
                return self.query_devices(device=self.default_input_index)
            for dev in self.devices:
                if int(dev.get("max_input_channels", 0)) > 0:
                    return dev
            raise FakePortAudioError("No default input device")
        return list(self.devices)

    def check_input_settings(
        self,
        device: int | None = None,
        channels: int | None = None,
        dtype: str | None = None,
        samplerate: float | None = None,
    ) -> None:
        _ = (channels, dtype)
        if (
            device is not None
            and device in self.rejected_16k_devices
            and samplerate == AUDIO_SAMPLE_RATE_HZ
        ):
            raise FakePortAudioError("Invalid sample rate [PaErrorCode -9997]")

    def InputStream(  # noqa: N802
        self,
        *,
        samplerate: int,
        blocksize: int,
        device: int | None,
        callback: Callable[[NDArray[np.float32], int, object, object], None],
        **options: Any,
    ) -> FakeInputStream:
        if self.open_error is not None:
            raise self.open_error
        if (
            device is not None
            and device in self.rejected_16k_devices
            and samplerate == AUDIO_SAMPLE_RATE_HZ
        ):
            raise FakePortAudioError("Invalid sample rate [PaErrorCode -9997]")
        self.stream = FakeInputStream(
            samplerate=samplerate,
            blocksize=blocksize,
            device=device,
            channels=int(options.get("channels", 1)),
            dtype=str(options.get("dtype", "float32")),
            callback=callback,
            start_error=self.start_error,
            on_start=self.on_start,
        )
        return self.stream


def _wait_for_errors(errors: list[DomainError], timeout_s: float = _WAIT_TIMEOUT_S) -> None:
    deadline = time.monotonic() + timeout_s
    while not errors and time.monotonic() < deadline:
        time.sleep(0.02)


class ConstantVadRunner:
    """Simple VAD runner driven by RMS amplitude threshold for capture tests."""

    def __init__(self, threshold: float = 0.05) -> None:
        self._threshold = threshold

    def prob(self, frame_512: NDArray[np.float32], sample_rate: int) -> float:
        _ = sample_rate
        rms = float(np.sqrt(np.mean(np.square(frame_512, dtype=np.float64))))
        return 0.9 if rms >= self._threshold else 0.05

    def reset(self) -> None:
        return None


def test_sounddevice_source_satisfies_audio_source_port() -> None:
    """SoundDeviceAudioSource adheres to the AudioSourcePort Protocol."""
    source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=FakeSoundDeviceBackend()
    )
    assert isinstance(source, AudioSourcePort)
    assert source.list_input_devices() == ["USB Legal Mic"]


def test_list_input_devices_filters_output_only_and_handles_errors() -> None:
    """list_input_devices returns only input-capable names and [] on backend error."""
    backend = FakeSoundDeviceBackend(
        [
            {"name": "Speakers", "max_input_channels": 0},
            {"name": "Headset Mic", "max_input_channels": 2},
        ]
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    assert source.list_input_devices() == ["Headset Mic"]

    backend.query_error = FakePortAudioError("PortAudio not initialized")
    assert source.list_input_devices() == []


def test_list_input_devices_deduplicates_preserving_order() -> None:
    """list_input_devices deduplicates host-API duplicates while preserving first-seen order."""
    backend = FakeSoundDeviceBackend(
        [
            {"name": "Speakers", "max_input_channels": 0, "hostapi": 0},
            {"name": "Built-in Mic", "max_input_channels": 2, "hostapi": 0},
            {"name": "USB Headset Mic", "max_input_channels": 1, "hostapi": 0},
            {"name": "Built-in Mic", "max_input_channels": 2, "hostapi": 1},
            {"name": "   ", "max_input_channels": 1, "hostapi": 0},
        ]
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    assert source.list_input_devices() == ["Built-in Mic", "USB Headset Mic"]


def test_select_input_device_normalizes_unicode_nfc_when_resolving() -> None:
    """Unicode NFD/NFC variants and whitespace match PortAudio device names consistently."""
    backend = FakeSoundDeviceBackend(
        [{"name": "Micro\u0301phone USB", "max_input_channels": 1, "hostapi": 0, "index": 0}]
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    assert source.list_input_devices() == ["Micr\u00f3phone USB"]
    source.select_input_device("  Micr\u00f3phone USB  ")
    assert source.check_device_alive() is True
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == 0
    finally:
        source.discard_buffers()


def test_select_input_device_resolves_default_hostapi_checks_alive_and_detects_unplug() -> None:
    """Selected mic resolves preferred hostapi index, tracks alive, and alerts on unplug."""
    backend = FakeSoundDeviceBackend(
        [
            {"name": "Built-in Mic", "max_input_channels": 2, "hostapi": 0, "index": 0},
            {"name": "USB Headset Mic", "max_input_channels": 1, "hostapi": 1, "index": 1},
            {"name": "USB Headset Mic", "max_input_channels": 1, "hostapi": 0, "index": 2},
        ]
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    errors: list[DomainError] = []

    source.select_input_device("USB Headset Mic")
    assert source.check_device_alive() is True
    source.start(lambda _: None, lambda _: None, errors.append)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _PREFERRED_USB_INDEX
        assert source.check_device_alive() is True

        backend.devices[_PREFERRED_USB_INDEX] = {
            "name": "Replacement Mic",
            "max_input_channels": 1,
            "hostapi": 0,
            "index": _PREFERRED_USB_INDEX,
        }
        assert source.check_device_alive() is False
        _wait_for_errors(errors)
        assert len(errors) == 1
        assert isinstance(errors[0], MicDisconnectedError)
    finally:
        source.discard_buffers()

    source.select_input_device("   ")
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device is None
    finally:
        source.discard_buffers()


def test_selected_missing_mic_raises_mic_unavailable_without_fallback() -> None:
    """Missing selected mic raises plain-word MicUnavailableError naming it with no fallback."""
    backend = FakeSoundDeviceBackend([{"name": "Built-in Mic", "max_input_channels": 2}])
    source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()),
        device_name="USB Headset Mic",
        sd_backend=backend,
    )
    assert source.check_device_alive() is False
    with pytest.raises(MicUnavailableError, match="USB Headset Mic"):
        source.start(lambda _: None, lambda _: None, lambda _: None)
    assert backend.stream is None


def test_audio_worker_and_unavailable_source_implement_updated_audio_port() -> None:
    """AudioWorker forwards select_input_device and _UnavailableAudioSource implements port."""
    backend = FakeSoundDeviceBackend(
        [
            {"name": "Built-in Mic", "max_input_channels": 2},
            {"name": "USB Headset Mic", "max_input_channels": 1},
        ]
    )
    inner = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    worker = AudioWorker(inner, lambda: None)
    assert isinstance(worker, AudioSourcePort)
    assert worker.list_input_devices() == ["Built-in Mic", "USB Headset Mic"]
    worker.select_input_device("USB Headset Mic")
    worker.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == 1
    finally:
        worker.shutdown()

    unavailable = _UnavailableAudioSource(ModelLoadError("VAD model missing"))
    assert isinstance(unavailable, AudioSourcePort)
    assert unavailable.list_input_devices() == []
    unavailable.select_input_device("USB Headset Mic")
    with pytest.raises(ModelLoadError, match="VAD model missing"):
        unavailable.start(lambda _: None, lambda _: None, lambda _: None)


def test_g01_missing_mic_and_permission_denied_raise_plain_mic_unavailable_error() -> None:
    """Missing mic and OS permission denial translate into plain-word MicUnavailableError."""
    no_mic_backend = FakeSoundDeviceBackend([])
    no_mic_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=no_mic_backend
    )
    with pytest.raises(MicUnavailableError, match="Connect or enable a microphone"):
        no_mic_source.start(lambda _: None, lambda _: None, lambda _: None)

    denied_backend = FakeSoundDeviceBackend()
    denied_backend.open_error = PermissionError("Access denied by Windows privacy policy")
    denied_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=denied_backend
    )
    with pytest.raises(MicUnavailableError, match="Windows Privacy Settings"):
        denied_source.start(lambda _: None, lambda _: None, lambda _: None)


def test_capture_streams_16khz_mono_float32_in_ram_and_emits_levels_and_chunks() -> None:
    """Capture emits RMS levels and segmented AudioChunks strictly in RAM."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    chunks: list[AudioChunk] = []
    levels: list[float] = []
    errors: list[DomainError] = []

    source.start(chunks.append, levels.append, errors.append)
    try:
        assert backend.stream is not None
        assert backend.stream.samplerate == AUDIO_SAMPLE_RATE_HZ
        assert backend.stream.blocksize == VAD_FRAME_SAMPLES
        assert backend.stream.channels == 1
        assert backend.stream.dtype == "float32"

        # 400ms pre-silence + 400ms speech + 450ms post-silence -> 1 pause-isolated chunk
        for _ in range(13):
            backend.stream.push(np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32))
        for _ in range(13):
            backend.stream.push(np.full((VAD_FRAME_SAMPLES, 1), 0.2, dtype=np.float32))
        for _ in range(14):
            backend.stream.push(np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32))

        assert errors == []
        assert len(levels) == _TOTAL_PUSHED_FRAMES
        assert max(levels) == pytest.approx(0.2, abs=1e-5)
        assert len(chunks) == 1
        assert chunks[0].is_pause_isolated is True
        assert chunks[0].pcm.dtype == np.float32
        assert chunks[0].pcm.ndim == 1
    finally:
        source.discard_buffers()


def test_s06_unplug_via_status_flags_triggers_disconnect() -> None:
    """Stream status input_underflow triggers MicDisconnectedError off callback thread."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    errors: list[DomainError] = []
    source.start(lambda _: None, lambda _: None, errors.append)
    try:
        assert backend.stream is not None
        backend.stream.push(
            np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32),
            status=SimpleNamespace(input_underflow=True, input_overflow=False),
        )
        _wait_for_errors(errors)
        assert len(errors) == 1
        assert isinstance(errors[0], MicDisconnectedError)
        assert backend.stream.stopped and backend.stream.closed
    finally:
        source.discard_buffers()


def test_s06_overflow_only_while_alive_keeps_listening() -> None:
    """Transient input_overflow while device remains alive does not falsely disconnect."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    errors: list[DomainError] = []
    source.start(lambda _: None, lambda _: None, errors.append)
    try:
        assert backend.stream is not None
        backend.query_tids.clear()
        callback_tid = threading.get_ident()
        backend.stream.push(
            np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32),
            status=SimpleNamespace(input_underflow=False, input_overflow=True),
        )
        assert callback_tid not in backend.query_tids
        assert errors == []
    finally:
        source.discard_buffers()


def test_s06_unplug_via_callback_portaudio_error_triggers_disconnect() -> None:
    """PortAudioError during callback processing triggers MicDisconnectedError."""

    class _FailingVad(ConstantVadRunner):
        def prob(self, frame_512: NDArray[np.float32], sample_rate: int) -> float:
            _ = (frame_512, sample_rate)
            raise FakePortAudioError("Device lost")

    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(_FailingVad()), device_index=0, sd_backend=backend)
    errors: list[DomainError] = []
    source.start(lambda _: None, lambda _: None, errors.append)
    try:
        assert backend.stream is not None
        assert source.check_device_alive() is True
        backend.stream.push(np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32))
        _wait_for_errors(errors)
        assert len(errors) == 1
        assert isinstance(errors[0], MicDisconnectedError)
        assert backend.stream.stopped and backend.stream.closed
    finally:
        source.discard_buffers()


def test_s06_unplug_via_device_alive_poll_triggers_disconnect() -> None:
    """check_device_alive() detects unplug during the 500 ms polling loop."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    errors: list[DomainError] = []
    source.start(lambda _: None, lambda _: None, errors.append)
    try:
        assert source.check_device_alive() is True
        backend.devices.clear()
        assert source.check_device_alive() is False
        _wait_for_errors(errors)
        assert len(errors) == 1
        assert isinstance(errors[0], MicDisconnectedError)
    finally:
        source.discard_buffers()


def test_stop_and_flush_returns_partial_speech_and_discard_drops_it() -> None:
    """stop_and_flush() emits buffered speech; discard_buffers() drops it."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    source.start(lambda _: None, lambda _: None, lambda _: None)
    assert backend.stream is not None
    for _ in range(10):
        backend.stream.push(np.full((VAD_FRAME_SAMPLES, 1), 0.25, dtype=np.float32))

    flushed = source.stop_and_flush()
    assert flushed is not None
    assert flushed.is_pause_isolated is False
    assert backend.stream.stopped and backend.stream.closed

    source.start(lambda _: None, lambda _: None, lambda _: None)
    assert backend.stream is not None
    for _ in range(10):
        backend.stream.push(np.full((VAD_FRAME_SAMPLES, 1), 0.25, dtype=np.float32))
    source.discard_buffers()
    assert source.stop_and_flush() is None


def test_start_error_closes_opened_stream_and_raises_mic_unavailable_error() -> None:
    """If stream.start() raises, the opened stream handle is closed and never leaked."""
    backend = FakeSoundDeviceBackend()
    backend.start_error = FakePortAudioError("Device busy")
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    with pytest.raises(MicUnavailableError, match="Connect or enable a microphone"):
        source.start(lambda _: None, lambda _: None, lambda _: None)
    assert backend.stream is not None
    assert backend.stream.stopped and backend.stream.closed
    assert source.stop_and_flush() is None


def test_partial_frames_buffered_across_callbacks_until_complete_512_frame() -> None:
    """Arbitrary callback sample counts buffer in RAM into exact 512-sample VAD frames."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    chunks: list[AudioChunk] = []
    levels: list[float] = []
    source.start(chunks.append, levels.append, lambda _: None)
    try:
        assert backend.stream is not None
        # Push 13*512 silence, 13*512 speech, 14*512 silence split into uneven callback sizes.
        stream_samples = np.concatenate(
            [
                np.zeros(13 * VAD_FRAME_SAMPLES, dtype=np.float32),
                np.full(13 * VAD_FRAME_SAMPLES, 0.2, dtype=np.float32),
                np.zeros(14 * VAD_FRAME_SAMPLES, dtype=np.float32),
            ]
        )
        pos = 0
        for step in (300, 212, 700, 111, 900, 1024):
            while pos < stream_samples.shape[0]:
                end = min(pos + step, stream_samples.shape[0])
                backend.stream.push(stream_samples[pos:end].reshape(-1, 1))
                pos = end
                break
        while pos < stream_samples.shape[0]:
            end = min(pos + 333, stream_samples.shape[0])
            backend.stream.push(stream_samples[pos:end].reshape(-1, 1))
            pos = end

        assert len(levels) > _TOTAL_PUSHED_FRAMES
        assert len(chunks) == 1
        assert chunks[0].is_pause_isolated is True
        assert chunks[0].pcm.dtype == np.float32
    finally:
        source.discard_buffers()


def test_callback_disconnect_offloads_close_query_and_error_off_callback_thread() -> None:
    """PortAudio stop/close, query_devices, and on_error must never run on callback thread."""
    backend = FakeSoundDeviceBackend()
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    errors: list[DomainError] = []
    error_tids: list[int] = []

    def _on_error(err: DomainError) -> None:
        error_tids.append(threading.get_ident())
        errors.append(err)

    source.start(lambda _: None, lambda _: None, _on_error)
    try:
        assert backend.stream is not None
        backend.query_tids.clear()
        callback_tid = threading.get_ident()
        backend.stream.push(
            np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32),
            status=SimpleNamespace(input_underflow=True, input_overflow=False),
        )
        _wait_for_errors(errors)
        assert len(errors) == 1
        assert backend.stream.stop_tids and callback_tid not in backend.stream.stop_tids
        assert backend.stream.close_tids and callback_tid not in backend.stream.close_tids
        assert callback_tid not in backend.query_tids
        assert error_tids and callback_tid not in error_tids
    finally:
        source.discard_buffers()


def test_start_race_preserves_early_frames_and_handles_early_disconnect() -> None:
    """Early callbacks during stream.start() are processed and early disconnects are honored."""
    backend = FakeSoundDeviceBackend()
    backend.on_start = lambda s: s.push(np.full((VAD_FRAME_SAMPLES, 1), 0.3, dtype=np.float32))
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    source.start(lambda _: None, lambda _: None, lambda _: None)
    flushed = source.stop_and_flush()
    assert flushed is not None
    assert flushed.pcm.shape[0] == VAD_FRAME_SAMPLES

    err_backend = FakeSoundDeviceBackend()
    err_backend.on_start = lambda s: s.push(
        np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32),
        status=SimpleNamespace(input_underflow=True, input_overflow=False),
    )
    errors: list[DomainError] = []
    err_source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=err_backend)
    err_source.start(lambda _: None, lambda _: None, errors.append)
    try:
        _wait_for_errors(errors)
        assert len(errors) == 1
        assert isinstance(errors[0], MicDisconnectedError)
        assert err_backend.stream is not None and err_backend.stream.closed
    finally:
        err_source.discard_buffers()


def test_audio_package_writes_zero_files_to_disk() -> None:
    """Privacy invariant: src/audio/ contains zero file/temp write calls."""
    forbidden_calls = {"open", "write_text", "write_bytes", "NamedTemporaryFile", "mkstemp"}
    forbidden_imports = {"tempfile", "wave"}

    for py_file in _AUDIO_DIR.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_imports
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in forbidden_calls


def _windows_portaudio_backend(*, default_input_index: int = 1) -> FakeSoundDeviceBackend:
    """Build a FakeSoundDeviceBackend mirroring live Windows multi-hostapi PortAudio output."""
    hostapis = [
        {
            "name": "MME",
            "devices": [0, 1, 2, 3],
            "default_input_device": 1,
            "default_output_device": 3,
        },
        {
            "name": "Windows DirectSound",
            "devices": [7, 8, 9],
            "default_input_device": 7,
            "default_output_device": 10,
        },
        {
            "name": "Windows WASAPI",
            "devices": [18, 19],
            "default_input_device": 18,
            "default_output_device": 17,
        },
        {
            "name": "Windows WDM-KS",
            "devices": [20, 21, 24, 25, 29, 30, 31],
            "default_input_device": 29,
            "default_output_device": 28,
        },
    ]
    devices: list[dict[str, Any]] = [
        {
            "name": "Microsoft Sound Mapper - Input",
            "index": 0,
            "hostapi": 0,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Microphone Array (Intel® Smart ",
            "index": 1,
            "hostapi": 0,
            "max_input_channels": 4,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Headset (EarPods Hands-Free AG ",
            "index": 2,
            "hostapi": 0,
            "max_input_channels": 1,
            "default_samplerate": 16000.0,
        },
        {
            "name": "Microsoft Sound Mapper - Output",
            "index": 3,
            "hostapi": 0,
            "max_input_channels": 0,
            "max_output_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Primary Sound Capture Driver",
            "index": 7,
            "hostapi": 1,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)",
            "index": 8,
            "hostapi": 1,
            "max_input_channels": 4,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Headset (EarPods Hands-Free AG Audio)",
            "index": 9,
            "hostapi": 1,
            "max_input_channels": 1,
            "default_samplerate": 16000.0,
        },
        {
            "name": "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)",
            "index": 18,
            "hostapi": 2,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        },
        {
            "name": "Headset (EarPods Hands-Free AG Audio)",
            "index": 19,
            "hostapi": 2,
            "max_input_channels": 1,
            "default_samplerate": 48000.0,
        },
        {
            "name": "Input ()",
            "index": 20,
            "hostapi": 3,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Input ()",
            "index": 21,
            "hostapi": 3,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Stereo Mix (Realtek HD Audio Stereo input)",
            "index": 24,
            "hostapi": 3,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Microphone (Realtek HD Audio Mic input)",
            "index": 25,
            "hostapi": 3,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        },
        {
            "name": "Microphone Array 1 ()",
            "index": 29,
            "hostapi": 3,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        },
        {
            "name": "Microphone Array 2 ()",
            "index": 30,
            "hostapi": 3,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        },
        {
            "name": "Microphone Array 3 ()",
            "index": 31,
            "hostapi": 3,
            "max_input_channels": 4,
            "default_samplerate": 16000.0,
        },
    ]
    return FakeSoundDeviceBackend(
        devices,
        hostapis=hostapis,
        default_input_index=default_input_index,
        rejected_16k_devices={18, 19, 25},
    )


def test_fix1_windows_list_input_devices_excludes_clutter_and_keeps_connected_earpods() -> None:
    """Windows PortAudio list excludes mappers, MME truncations, Stereo Mix, and WDM-KS pins."""
    backend = _windows_portaudio_backend(default_input_index=1)
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    assert source.list_input_devices() == [
        "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)",
        "Headset (EarPods Hands-Free AG Audio)",
    ]


def test_fix1_stream_resolution_prefers_16khz_capable_directsound_over_wasapi() -> None:
    """Selecting a mic resolves to 16 kHz-capable DirectSound instead of rejecting WASAPI."""
    backend = _windows_portaudio_backend(default_input_index=18)
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)

    source.select_input_device(
        "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)"
    )
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _DIRECTSOUND_MIC_ARRAY_INDEX
    finally:
        source.discard_buffers()

    source.select_input_device("Headset (EarPods Hands-Free AG Audio)")
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _DIRECTSOUND_EARPODS_INDEX
    finally:
        source.discard_buffers()


def test_fix1_system_default_falls_back_from_wasapi_16khz_rejection_to_directsound() -> None:
    """System Default resolves to 16 kHz-capable DirectSound when OS default rejects 16 kHz."""
    backend = _windows_portaudio_backend(default_input_index=18)
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _DIRECTSOUND_MIC_ARRAY_INDEX
    finally:
        source.discard_buffers()


def test_fix1_hostapi_ranking_and_malformed_hostapi_queries() -> None:
    """Host-API ranking prefers MME over WDM-KS and tolerates malformed/failing query_hostapis."""
    _mme_index = 1
    _wdm_index = 2
    backend = FakeSoundDeviceBackend(
        [
            {
                "name": "USB Mic",
                "index": _wdm_index,
                "hostapi": 1,
                "max_input_channels": 1,
            },
            {
                "name": "USB Mic",
                "index": _mme_index,
                "hostapi": 0,
                "max_input_channels": 1,
            },
            {
                "name": "Fallback Mic",
                "index": 3,
                "hostapi": None,
                "max_input_channels": 1,
            },
        ],
        hostapis=[{"name": "MME"}, {"name": "Windows WDM-KS"}],
        default_input_index=0,
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    # Without DirectSound/WASAPI present, MME remains listed while WDM-KS is excluded.
    assert source.list_input_devices() == ["USB Mic", "Fallback Mic"]

    source.select_input_device("USB Mic")
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _mme_index
    finally:
        source.discard_buffers()

    source.select_input_device("Fallback Mic")
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == 3  # noqa: PLR2004
    finally:
        source.discard_buffers()

    # Failing or non-iterable query_hostapis degrades gracefully instead of breaking listing.
    backend.query_hostapis = lambda *_a, **_kw: (_ for _ in ()).throw(FakePortAudioError("boom"))  # type: ignore[method-assign]
    assert source.list_input_devices() == ["USB Mic", "Fallback Mic"]
    backend.query_hostapis = lambda *_a, **_kw: 42  # type: ignore[method-assign]
    assert source.list_input_devices() == ["USB Mic", "Fallback Mic"]


def test_check_device_alive_system_default_mme_mapper_wasapi_returns_true() -> None:
    """select_input_device(None) + check_device_alive() stays True across MME, mapper, WASAPI."""
    for default_idx in (
        _MME_DEFAULT_MIC_INDEX,
        _DIRECTSOUND_DEFAULT_MAPPER_INDEX,
        _WASAPI_MIC_ARRAY_INDEX,
    ):
        backend = _windows_portaudio_backend(default_input_index=default_idx)
        backend.rejected_16k_devices.clear()
        source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
        source.select_input_device(None)
        assert source.check_device_alive() is True
        source.start(lambda _: None, lambda _: None, lambda _: None)
        try:
            assert backend.stream is not None
            assert backend.stream.device is None
            assert source.check_device_alive() is True
        finally:
            source.discard_buffers()

    unplug_backend = _windows_portaudio_backend(default_input_index=_MME_DEFAULT_MIC_INDEX)
    unplug_backend.rejected_16k_devices.clear()
    unplug_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=unplug_backend
    )
    unplug_source.select_input_device(None)
    unplug_source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert unplug_source.check_device_alive() is True
        unplug_backend.devices = [
            dev for dev in unplug_backend.devices if dev["index"] != _MME_DEFAULT_MIC_INDEX
        ]
        assert unplug_source.check_device_alive() is False
    finally:
        unplug_source.discard_buffers()


def test_select_input_device_none_truncated_mme_default_falls_back_to_directsound() -> None:
    """31-char truncated MME default rejecting 16 kHz resolves once to 16 kHz DirectSound."""
    backend = _windows_portaudio_backend(default_input_index=_MME_DEFAULT_MIC_INDEX)
    backend.rejected_16k_devices.add(_MME_DEFAULT_MIC_INDEX)
    probed_indices: list[int | None] = []
    orig_check = backend.check_input_settings

    def _recording_check(
        device: int | None = None,
        channels: int | None = None,
        dtype: str | None = None,
        samplerate: float | None = None,
    ) -> None:
        probed_indices.append(device)
        orig_check(device=device, channels=channels, dtype=dtype, samplerate=samplerate)

    backend.check_input_settings = _recording_check  # type: ignore[method-assign]
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    source.select_input_device(None)
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _DIRECTSOUND_MIC_ARRAY_INDEX
        assert probed_indices.count(_MME_DEFAULT_MIC_INDEX) == 1
        assert probed_indices.count(_DIRECTSOUND_MIC_ARRAY_INDEX) == 1
        assert source.check_device_alive() is True
    finally:
        source.discard_buffers()


def test_select_input_device_none_virtual_mapper_and_ambiguous_prefix_fallback() -> None:
    """Virtual mapper and ambiguous 31-char prefix fall back to DirectSound default if 16 kHz."""
    mapper_backend = _windows_portaudio_backend(default_input_index=0)
    mapper_backend.rejected_16k_devices.add(0)
    mapper_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=mapper_backend
    )
    mapper_source.select_input_device(None)
    mapper_source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert mapper_backend.stream is not None
        assert mapper_backend.stream.device == _DIRECTSOUND_DEFAULT_MAPPER_INDEX
        assert mapper_source.check_device_alive() is True
    finally:
        mapper_source.discard_buffers()

    ambiguous_backend = _windows_portaudio_backend(default_input_index=_MME_DEFAULT_MIC_INDEX)
    ambiguous_backend.rejected_16k_devices.add(_MME_DEFAULT_MIC_INDEX)
    ambiguous_backend.devices.append(
        {
            "name": "Microphone Array (Intel® Smart Studio Variant)",
            "index": 12,
            "hostapi": 1,
            "max_input_channels": 2,
            "default_samplerate": 16000.0,
        }
    )
    ambiguous_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=ambiguous_backend
    )
    ambiguous_source.select_input_device(None)
    ambiguous_source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert ambiguous_backend.stream is not None
        assert ambiguous_backend.stream.device == _DIRECTSOUND_DEFAULT_MAPPER_INDEX
    finally:
        ambiguous_source.discard_buffers()

    no_ds_backend = _windows_portaudio_backend(default_input_index=0)
    no_ds_backend.rejected_16k_devices.update({0, _DIRECTSOUND_DEFAULT_MAPPER_INDEX})
    no_ds_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=no_ds_backend
    )
    no_ds_source.select_input_device(None)
    no_ds_source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert no_ds_backend.stream is not None
        assert no_ds_backend.stream.device is None
    finally:
        no_ds_source.discard_buffers()


def test_hostapi_guard_boolean_hostapi_ignored_for_exclusion_and_ranking() -> None:
    """Boolean hostapi values are ignored instead of matching MME (0) or WDM-KS (1)."""
    _ds_ranked_index = 3
    backend = FakeSoundDeviceBackend(
        [
            {"name": "Bool False Mic", "index": 0, "hostapi": False, "max_input_channels": 1},
            {"name": "Bool True Mic", "index": 1, "hostapi": True, "max_input_channels": 1},
            {"name": "Ranked Mic", "index": 2, "hostapi": True, "max_input_channels": 1},
            {
                "name": "Ranked Mic",
                "index": _ds_ranked_index,
                "hostapi": 2,
                "max_input_channels": 1,
            },
        ],
        hostapis=[
            {"name": "MME", "default_input_device": False},
            {"name": "Windows WDM-KS", "default_input_device": True},
            {"name": "Windows DirectSound", "default_input_device": True},
        ],
        default_input_index=0,
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    assert source.list_input_devices() == ["Bool False Mic", "Bool True Mic", "Ranked Mic"]

    source.select_input_device("Ranked Mic")
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device == _ds_ranked_index
    finally:
        source.discard_buffers()


def test_classify_unavailable_message_sample_rate_error_explains_16khz() -> None:
    """Sample-rate (-9997) open errors and query failures yield clear 16 kHz / named alerts."""
    named_backend = FakeSoundDeviceBackend(
        [{"name": "USB Headset Mic", "index": 0, "hostapi": 0, "max_input_channels": 1}]
    )
    named_backend.open_error = FakePortAudioError("Invalid sample rate [PaErrorCode -9997]")
    named_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), device_name="USB Headset Mic", sd_backend=named_backend
    )
    with pytest.raises(MicUnavailableError, match=r"USB Headset Mic.*does not support 16 kHz"):
        named_source.start(lambda _: None, lambda _: None, lambda _: None)

    default_backend = FakeSoundDeviceBackend()
    default_backend.open_error = FakePortAudioError("Invalid sample rate [PaErrorCode -9997]")
    default_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=default_backend
    )
    with pytest.raises(MicUnavailableError, match="default microphone does not support 16 kHz"):
        default_source.start(lambda _: None, lambda _: None, lambda _: None)

    query_err_backend = FakeSoundDeviceBackend()
    query_err_backend.query_error = FakePortAudioError("Host API failure")
    query_err_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()),
        device_name="USB Headset Mic",
        sd_backend=query_err_backend,
    )
    with pytest.raises(MicUnavailableError, match="USB Headset Mic"):
        query_err_source.start(lambda _: None, lambda _: None, lambda _: None)


class _RefreshableBackend(FakeSoundDeviceBackend):
    """FakeSoundDeviceBackend exposing PortAudio _terminate/_initialize lifecycle hooks."""

    def __init__(
        self,
        devices: list[dict[str, Any]],
        *,
        on_initialize: Callable[[], None] | None = None,
        terminate_error: Exception | None = None,
        initialize_error: Exception | None = None,
    ) -> None:
        super().__init__(devices)
        self.lifecycle_calls: list[str] = []
        self._on_initialize = on_initialize
        self._terminate_error = terminate_error
        self._initialize_error = initialize_error

    def _terminate(self) -> None:
        self.lifecycle_calls.append("_terminate")
        if self._terminate_error is not None:
            raise self._terminate_error

    def _initialize(self) -> None:
        self.lifecycle_calls.append("_initialize")
        if self._initialize_error is not None:
            raise self._initialize_error
        if self._on_initialize is not None:
            self._on_initialize()


def test_fix1_list_input_devices_refreshes_portaudio_when_idle() -> None:
    """Idle list_input_devices() calls _terminate/_initialize so hot-plugged mics appear."""
    initial_devices = [{"name": "Built-in Mic", "index": 0, "max_input_channels": 1}]
    backend = _RefreshableBackend(initial_devices)

    def _plug_earpods() -> None:
        backend.devices = [
            {"name": "Built-in Mic", "index": 0, "max_input_channels": 1},
            {"name": "Headset (EarPods Hands-Free AG Audio)", "index": 1, "max_input_channels": 1},
        ]

    backend._on_initialize = _plug_earpods
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)

    devices = source.list_input_devices()
    assert backend.lifecycle_calls == ["_terminate", "_initialize"]
    assert devices == ["Built-in Mic", "Headset (EarPods Hands-Free AG Audio)"]


def test_fix1_list_input_devices_skips_portaudio_refresh_while_stream_active() -> None:
    """Active capture stream skips _terminate/_initialize to avoid killing the live stream."""
    backend = _RefreshableBackend([{"name": "Built-in Mic", "index": 0, "max_input_channels": 1}])
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        backend.lifecycle_calls.clear()
        assert source.list_input_devices() == ["Built-in Mic"]
        assert backend.lifecycle_calls == []
    finally:
        source.discard_buffers()

    assert source.list_input_devices() == ["Built-in Mic"]
    assert backend.lifecycle_calls == ["_terminate", "_initialize"]


def test_fix1_list_input_devices_logs_and_continues_when_refresh_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Failures in _terminate or _initialize log phase and still attempt _initialize()."""
    init_err_backend = _RefreshableBackend(
        [{"name": "Built-in Mic", "index": 0, "max_input_channels": 1}],
        initialize_error=FakePortAudioError("reinit failed"),
    )
    init_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=init_err_backend
    )
    with caplog.at_level(logging.WARNING, logger="src.audio._devices"):
        assert init_source.list_input_devices() == ["Built-in Mic"]
    assert init_err_backend.lifecycle_calls == ["_terminate", "_initialize"]
    assert (
        "event=audio_device_refresh_failed phase=initialize error_type=FakePortAudioError"
        in caplog.text
    )

    caplog.clear()
    term_err_backend = _RefreshableBackend(
        [{"name": "USB Mic", "index": 0, "max_input_channels": 1}],
        terminate_error=RuntimeError("terminate failed"),
    )
    term_source = SoundDeviceAudioSource(
        VadSegmenter(ConstantVadRunner()), sd_backend=term_err_backend
    )
    with caplog.at_level(logging.WARNING, logger="src.audio._devices"):
        assert term_source.list_input_devices() == ["USB Mic"]
    assert term_err_backend.lifecycle_calls == ["_terminate", "_initialize"]
    assert (
        "event=audio_device_refresh_failed phase=terminate error_type=RuntimeError" in caplog.text
    )


def test_fix1_list_input_devices_and_start_serialized_by_lifecycle_lock() -> None:
    """PortAudio refresh in list_input_devices() and stream open in start() never overlap."""
    events: list[str] = []
    refresh_entered = threading.Event()
    allow_refresh_finish = threading.Event()

    def _slow_initialize() -> None:
        refresh_entered.set()
        assert allow_refresh_finish.wait(timeout=_WAIT_TIMEOUT_S)
        events.append("refresh_done")

    backend = _RefreshableBackend(
        [{"name": "Built-in Mic", "index": 0, "max_input_channels": 1}],
        on_initialize=_slow_initialize,
    )
    orig_input_stream = backend.InputStream

    def _recording_input_stream(**kwargs: Any) -> FakeInputStream:
        events.append("open_stream")
        return orig_input_stream(**kwargs)

    backend.InputStream = _recording_input_stream  # type: ignore[method-assign]
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)

    list_thread = threading.Thread(target=source.list_input_devices, daemon=True)
    start_thread = threading.Thread(
        target=source.start, args=(lambda _: None, lambda _: None, lambda _: None), daemon=True
    )
    list_thread.start()
    assert refresh_entered.wait(timeout=_WAIT_TIMEOUT_S)
    start_thread.start()
    time.sleep(0.05)
    assert events == []

    allow_refresh_finish.set()
    list_thread.join(timeout=_WAIT_TIMEOUT_S)
    start_thread.join(timeout=_WAIT_TIMEOUT_S)
    try:
        assert not list_thread.is_alive()
        assert not start_thread.is_alive()
        assert events == ["refresh_done", "open_stream"]
    finally:
        source.discard_buffers()


def test_fix1_extract_device_name_ignores_boolean_max_input_channels() -> None:
    """Devices with boolean max_input_channels (e.g. True) are ignored as invalid."""
    backend = FakeSoundDeviceBackend(
        [
            {"name": "Bool Mic", "max_input_channels": True},
            {"name": "Real Mic", "max_input_channels": 1},
        ]
    )
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    assert source.list_input_devices() == ["Real Mic"]


def test_fix1_default_fallback_failure_logs_warning_and_uses_default_none(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unexpected fallback enumeration errors log warning and fall back to device=None."""
    backend = _windows_portaudio_backend(default_input_index=_MME_DEFAULT_MIC_INDEX)
    backend.rejected_16k_devices.add(_MME_DEFAULT_MIC_INDEX)
    orig_query = backend.query_devices

    def _failing_full_query(device: int | None = None, kind: str | None = None) -> Any:
        if device is None and kind is None:
            raise FakePortAudioError("enumeration failed")
        return orig_query(device=device, kind=kind)

    backend.query_devices = _failing_full_query  # type: ignore[method-assign]
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)
    with caplog.at_level(logging.WARNING, logger="src.audio._backend"):
        source.start(lambda _: None, lambda _: None, lambda _: None)
    try:
        assert backend.stream is not None
        assert backend.stream.device is None
        assert "event=default_fallback_failed error_type=FakePortAudioError" in caplog.text
    finally:
        source.discard_buffers()


def test_fix1_stale_start_failure_preserves_replacing_stream_state() -> None:
    """A failing stale stream.start() closes itself without clobbering a replacing start()."""
    backend = FakeSoundDeviceBackend()
    entered = threading.Event()
    release = threading.Event()
    stale_errors: list[Exception] = []

    def _blocking_on_start(stream: FakeInputStream) -> None:
        entered.set()
        assert release.wait(timeout=_WAIT_TIMEOUT_S)
        stream.start_error = FakePortAudioError("stale start failed")

    backend.on_start = _blocking_on_start
    source = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend)

    def _stale_start() -> None:
        try:
            source.start(lambda _: None, lambda _: None, lambda _: None)
        except MicUnavailableError as exc:
            stale_errors.append(exc)

    stale_thread = threading.Thread(target=_stale_start, daemon=True)
    stale_thread.start()
    assert entered.wait(timeout=_WAIT_TIMEOUT_S)
    stale_stream = backend.stream
    assert stale_stream is not None

    backend.on_start = None
    levels: list[float] = []
    source.start(lambda _: None, levels.append, lambda _: None)
    replacing_stream = backend.stream
    assert replacing_stream is not None and replacing_stream is not stale_stream

    try:
        release.set()
        stale_thread.join(timeout=_WAIT_TIMEOUT_S)
        assert not stale_thread.is_alive()
        assert len(stale_errors) == 1
        assert stale_stream.closed
        assert not replacing_stream.closed

        replacing_stream.push(np.full((VAD_FRAME_SAMPLES, 1), 0.2, dtype=np.float32))
        assert len(levels) == 1
    finally:
        source.discard_buffers()


def test_fix1_cross_instance_lifecycle_lock_and_overflow_channels() -> None:
    """Separate instances share _PA_LIFECYCLE_LOCK and extract_device_name skips inf channels."""
    events: list[str] = []
    refresh_entered = threading.Event()
    allow_refresh_finish = threading.Event()

    def _slow_initialize() -> None:
        refresh_entered.set()
        assert allow_refresh_finish.wait(timeout=_WAIT_TIMEOUT_S)
        events.append("refresh_done")

    backend1 = _RefreshableBackend(
        [
            {"name": "Built-in Mic", "index": 0, "max_input_channels": 1},
            {"name": "Overflow Mic", "index": 1, "max_input_channels": float("inf")},
        ],
        on_initialize=_slow_initialize,
    )
    backend2 = FakeSoundDeviceBackend(
        [{"name": "USB Mic", "index": 0, "max_input_channels": 1}], default_input_index=0
    )
    orig_input_stream = backend2.InputStream

    def _recording_input_stream(**kwargs: Any) -> FakeInputStream:
        events.append("open_stream")
        return orig_input_stream(**kwargs)

    backend2.InputStream = _recording_input_stream  # type: ignore[method-assign]
    source1 = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend1)
    source2 = SoundDeviceAudioSource(VadSegmenter(ConstantVadRunner()), sd_backend=backend2)
    listed: list[list[str]] = []

    list_thread = threading.Thread(
        target=lambda: listed.append(source1.list_input_devices()), daemon=True
    )
    start_thread = threading.Thread(
        target=source2.start, args=(lambda _: None, lambda _: None, lambda _: None), daemon=True
    )
    list_thread.start()
    assert refresh_entered.wait(timeout=_WAIT_TIMEOUT_S)
    start_thread.start()
    time.sleep(0.05)
    assert events == []

    allow_refresh_finish.set()
    list_thread.join(timeout=_WAIT_TIMEOUT_S)
    start_thread.join(timeout=_WAIT_TIMEOUT_S)
    try:
        assert not list_thread.is_alive()
        assert not start_thread.is_alive()
        assert listed == [["Built-in Mic"]]
        assert events == ["refresh_done", "open_stream"]
    finally:
        source2.discard_buffers()
