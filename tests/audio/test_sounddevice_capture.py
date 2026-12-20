"""Unit and scenario tests for SoundDeviceAudioSource (G-01, S-06)."""

from __future__ import annotations

import ast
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

    def __init__(self, devices: list[dict[str, Any]] | None = None) -> None:
        self.devices: list[dict[str, Any]] = (
            [{"name": "USB Legal Mic", "max_input_channels": 1}] if devices is None else devices
        )
        self.query_error: Exception | None = None
        self.open_error: Exception | None = None
        self.start_error: Exception | None = None
        self.on_start: Callable[[FakeInputStream], None] | None = None
        self.query_tids: list[int] = []
        self.stream: FakeInputStream | None = None

    def query_devices(self, device: int | None = None, kind: str | None = None) -> Any:
        self.query_tids.append(threading.get_ident())
        if self.query_error is not None:
            raise self.query_error
        if device is not None:
            if device < 0 or device >= len(self.devices):
                raise FakePortAudioError("Invalid device index")
            return self.devices[device]
        if kind == "input":
            for dev in self.devices:
                if int(dev.get("max_input_channels", 0)) > 0:
                    return dev
            raise FakePortAudioError("No default input device")
        return list(self.devices)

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
