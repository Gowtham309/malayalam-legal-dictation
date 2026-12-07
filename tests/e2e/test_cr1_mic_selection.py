"""CR-1 / US-06 end-to-end tests for input microphone selection, persistence, and error handling."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from src.app.container import AppContainer, AppFactories, build_container
from src.audio.capture import SoundDeviceAudioSource
from src.audio.vad_segmenter import VadSegmenter
from src.domain.constants import VAD_FRAME_SAMPLES
from src.domain.enums import PauseReason, SessionState
from src.domain.models import AppEnvSettings, AppSettings
from src.store import JsonConfigGlossaryStore
from src.store.json_store import STORE_FILENAME
from src.ui.studio_window import StudioMainWindow
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.word import Win32FocusGuard, WordComBridge
from tests.fakes_pipeline import FakeSpeechTranscriber
from tests.word.conftest import FakeWin32Backend, FakeWordComClient

_WAIT_MS = 4000
_POPUP_SETTLE_MS = 120
_PREFERRED_USB_INDEX = 3
_RECONNECTED_USB_INDEX = 1
_SPEECH_FRAMES = 14
_SILENCE_FRAMES = 14
_SPEECH_AMPLITUDE = 0.25


class _FakePortAudioError(Exception):
    """Simulated PortAudioError raised by the E2E fake sounddevice backend."""


@dataclass
class _FakeInputStream:
    """In-RAM input stream handle mimicking sounddevice.InputStream."""

    device: int | None
    callback: Callable[[NDArray[np.float32], int, object, object], None]
    started: bool = False
    stopped: bool = False
    closed: bool = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True

    def push(self, samples: NDArray[np.float32], status: object = None) -> None:
        self.callback(samples, samples.shape[0], None, status)


class _FakePortAudioBackend:
    """Controllable SoundDeviceBackend fake with device indices and hostapi metadata."""

    PortAudioError = _FakePortAudioError

    def __init__(self, devices: list[dict[str, Any]]) -> None:
        self.devices = list(devices)
        self.stream: _FakeInputStream | None = None
        self.opened_devices: list[int | None] = []

    def query_devices(self, device: int | None = None, kind: str | None = None) -> Any:
        if device is not None:
            for idx, dev in enumerate(self.devices):
                if dev.get("index", idx) == device:
                    return dev
            raise _FakePortAudioError(f"Unknown device index: {device}")
        if kind == "input":
            for dev in self.devices:
                if int(dev.get("max_input_channels", 0)) > 0:
                    return dev
            raise _FakePortAudioError("No default input device")
        return list(self.devices)

    def InputStream(  # noqa: N802
        self,
        *,
        samplerate: int,
        blocksize: int,
        device: int | None,
        callback: Callable[[NDArray[np.float32], int, object, object], None],
        **options: Any,
    ) -> _FakeInputStream:
        _ = (samplerate, blocksize, options)
        self.opened_devices.append(device)
        self.stream = _FakeInputStream(device=device, callback=callback)
        return self.stream


class _ThresholdVadRunner:
    """Simple amplitude-driven VAD runner for E2E audio capture segmentation."""

    def prob(self, frame_512: NDArray[np.float32], sample_rate: int) -> float:
        _ = sample_rate
        rms = float(np.sqrt(np.mean(np.square(frame_512, dtype=np.float64))))
        return 0.9 if rms >= 0.05 else 0.05  # noqa: PLR2004

    def reset(self) -> None:
        return None


@contextmanager
def _cr1_harness(
    qtbot: QtBot,
    data_dir: Path,
    models_dir: Path,
    sd_backend: _FakePortAudioBackend,
) -> Iterator[
    tuple[
        AppContainer,
        StudioMainWindow,
        LiveMicPanel,
        SessionHeaderWidget,
        FakeSpeechTranscriber,
        FakeWin32Backend,
        FakeWordComClient,
    ]
]:
    audio = SoundDeviceAudioSource(VadSegmenter(_ThresholdVadRunner()), sd_backend=sd_backend)
    asr = FakeSpeechTranscriber()
    win32 = FakeWin32Backend()
    word_com = FakeWordComClient(doc_id="CR1_Draft.docx::1001")
    bridge = WordComBridge(
        guard=Win32FocusGuard(backend=win32),
        installed_ml_fonts={"Noto Sans Malayalam", "Nirmala UI"},
        installed_en_fonts={"Times New Roman", "Calibri"},
        com_client=word_com,
    )
    container = build_container(
        AppEnvSettings(data_dir=data_dir, models_dir=models_dir),
        backup_opener=lambda _w: None,
        factories=AppFactories(
            audio=audio,
            asr=asr,
            word=bridge,
            com_init=lambda: None,
            com_uninit=lambda: None,
        ),
    )
    window = container.window
    assert isinstance(window, StudioMainWindow)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    mic_panel = window.findChild(LiveMicPanel)
    header = window.findChild(SessionHeaderWidget)
    assert mic_panel is not None
    assert header is not None
    try:
        yield container, window, mic_panel, header, asr, win32, word_com
    finally:
        window.close()
        container.shutdown()


def _make_multi_mic_backend() -> _FakePortAudioBackend:
    return _FakePortAudioBackend(
        [
            {
                "name": "Speakers (Realtek)",
                "max_input_channels": 0,
                "max_output_channels": 2,
                "hostapi": 0,
                "index": 0,
            },
            {
                "name": "Microphone Array (Realtek)",
                "max_input_channels": 2,
                "hostapi": 0,
                "index": 1,
            },
            {"name": "USB Headset Mic", "max_input_channels": 1, "hostapi": 1, "index": 2},
            {
                "name": "USB Headset Mic",
                "max_input_channels": 1,
                "hostapi": 0,
                "index": _PREFERRED_USB_INDEX,
            },
        ]
    )


def _assert_popup_whitelisted_during_listening(
    qtbot: QtBot,
    window: StudioMainWindow,
    mic_panel: LiveMicPanel,
    win32: FakeWin32Backend,
    container: AppContainer,
) -> None:
    combo = mic_panel.input_device_combo
    combo.showPopup()
    popup_win = combo.view().window()
    qtbot.waitUntil(popup_win.isVisible, timeout=_WAIT_MS)
    popup_hwnd = int(popup_win.winId())
    qtbot.waitUntil(lambda: popup_hwnd in window.get_whitelisted_hwnds(), timeout=_WAIT_MS)
    win32.fg_hwnd = popup_hwnd
    qtbot.wait(_POPUP_SETTLE_MS)
    assert container.coordinator.state == SessionState.LISTENING
    combo.hidePopup()


def _assert_backup_excludes_mic(container: AppContainer, tmp_path: Path, mic_name: str) -> None:
    backup_path = tmp_path / "legal-studio-backup.json"
    container.store.export_backup(backup_path)
    backup_text = backup_path.read_text(encoding="utf-8")
    assert "input_device_name" not in backup_text
    assert mic_name not in backup_text


def _push_speech_phrase(stream: _FakeInputStream) -> None:
    for _ in range(_SILENCE_FRAMES):
        stream.push(np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32))
    for _ in range(_SPEECH_FRAMES):
        stream.push(np.full((VAD_FRAME_SAMPLES, 1), _SPEECH_AMPLITUDE, np.float32))
    for _ in range(_SILENCE_FRAMES):
        stream.push(np.zeros((VAD_FRAME_SAMPLES, 1), dtype=np.float32))


def test_us06_cr1_mic_selection_persistence_backup_exclusion_and_capture(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """US-06: Select USB mic, exclude from backup, lock while LISTENING, capture, and persist."""
    data_dir = tmp_path / "data"
    models_dir = tmp_path / "models"
    sd_backend = _make_multi_mic_backend()

    with _cr1_harness(qtbot, data_dir, models_dir, sd_backend) as (
        container,
        window,
        mic_panel,
        header,
        asr,
        win32,
        word_com,
    ):
        combo = mic_panel.input_device_combo
        assert combo.focusPolicy() == Qt.FocusPolicy.NoFocus
        assert mic_panel.refresh_devices_btn.focusPolicy() == Qt.FocusPolicy.NoFocus
        assert [combo.itemText(i) for i in range(combo.count())] == [
            "System Default",
            "Microphone Array (Realtek)",
            "USB Headset Mic",
        ]
        combo.setCurrentIndex(combo.findData("USB Headset Mic"))
        stored = json.loads((data_dir / STORE_FILENAME).read_text(encoding="utf-8"))
        assert stored["settings"]["input_device_name"] == "USB Headset Mic"

        _assert_backup_excludes_mic(container, tmp_path, "USB Headset Mic")

        qtbot.mouseClick(mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: container.coordinator.state == SessionState.LISTENING, timeout=_WAIT_MS
        )
        assert sd_backend.stream is not None
        assert sd_backend.stream.device == _PREFERRED_USB_INDEX
        assert not combo.isEnabled()
        assert not mic_panel.refresh_devices_btn.isEnabled()
        _assert_popup_whitelisted_during_listening(qtbot, window, mic_panel, win32, container)

        container.coordinator.select_input_device("Microphone Array (Realtek)")
        qtbot.waitUntil(header.safety_banner.isVisible, timeout=_WAIT_MS)
        assert "Pause or stop dictation" in header.safety_banner.text()

        asr.queued_texts.append("ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ")
        _push_speech_phrase(sd_backend.stream)
        qtbot.waitUntil(lambda: "ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ" in word_com.buffer, timeout=_WAIT_MS)

        qtbot.mouseClick(mic_panel.stop_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: container.coordinator.state == SessionState.STOPPED, timeout=_WAIT_MS
        )
        assert combo.isEnabled()
        assert mic_panel.refresh_devices_btn.isEnabled()

    # Simulate app restart: saved USB mic restores automatically and opens on next Start.
    sd_backend.stream = None
    with _cr1_harness(qtbot, data_dir, models_dir, sd_backend) as (
        restarted_container,
        _window2,
        mic_panel2,
        _header2,
        _asr2,
        _win32_2,
        _word2,
    ):
        assert mic_panel2.input_device_combo.currentText() == "USB Headset Mic"
        qtbot.mouseClick(mic_panel2.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: restarted_container.coordinator.state == SessionState.LISTENING,
            timeout=_WAIT_MS,
        )
        assert sd_backend.stream is not None
        assert sd_backend.stream.device == _PREFERRED_USB_INDEX


def test_us06_cr1_missing_unplugged_mic_alerts_refresh_recovery_and_system_default(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """US-06: Missing saved mic warns without fallback, recovers via Refresh, handles unplug."""
    data_dir = tmp_path / "data"
    models_dir = tmp_path / "models"
    defaults_dir = Path(__file__).resolve().parent.parent.parent / "assets" / "defaults"
    seed_store = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=defaults_dir)
    seed_store.load_all()
    seed_store.save_settings(AppSettings(input_device_name="USB Headset Mic"))

    sd_backend = _FakePortAudioBackend(
        [{"name": "Microphone Array (Realtek)", "max_input_channels": 2, "hostapi": 0, "index": 0}]
    )

    with _cr1_harness(qtbot, data_dir, models_dir, sd_backend) as (
        container,
        _window,
        mic_panel,
        header,
        _asr,
        _win32,
        _word_com,
    ):
        assert mic_panel.input_device_combo.currentText() == "USB Headset Mic (Unavailable)"
        assert header.safety_banner.isVisible()
        assert "USB Headset Mic" in header.safety_banner.text()

        # Starting while saved USB mic is missing must alert without falling back to built-in mic.
        qtbot.mouseClick(mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: "unavailable" in header.safety_banner.text().lower(), timeout=_WAIT_MS
        )
        assert "USB Headset Mic" in header.safety_banner.text()
        assert container.coordinator.state == SessionState.IDLE
        assert sd_backend.stream is None

        # Plug USB mic back in and click Refresh -> restores selection and clears stale warning.
        sd_backend.devices.append(
            {
                "name": "USB Headset Mic",
                "max_input_channels": 1,
                "hostapi": 0,
                "index": _RECONNECTED_USB_INDEX,
            }
        )
        qtbot.mouseClick(mic_panel.refresh_devices_btn, Qt.MouseButton.LeftButton)
        assert mic_panel.input_device_combo.currentText() == "USB Headset Mic"
        assert not header.safety_banner.isVisible()

        qtbot.mouseClick(mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: container.coordinator.state == SessionState.LISTENING, timeout=_WAIT_MS
        )
        assert sd_backend.stream is not None
        assert sd_backend.stream.device == _RECONNECTED_USB_INDEX

        # Mid-session USB unplug triggers MicDisconnectedError -> PAUSED cleanly.
        sd_backend.devices.pop()
        qtbot.waitUntil(
            lambda: (
                container.coordinator.state == SessionState.PAUSED
                and header.pause_reason == PauseReason.MIC_DISCONNECTED
            ),
            timeout=_WAIT_MS,
        )
        assert header.pause_reason == PauseReason.MIC_DISCONNECTED

        # Switch to System Default while PAUSED -> persists null and opens default device=None.
        mic_panel.input_device_combo.setCurrentIndex(0)
        stored = json.loads((data_dir / STORE_FILENAME).read_text(encoding="utf-8"))
        assert stored["settings"]["input_device_name"] is None
        qtbot.mouseClick(mic_panel.start_btn, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: container.coordinator.state == SessionState.LISTENING, timeout=_WAIT_MS
        )
        assert sd_backend.stream is not None
        assert sd_backend.stream.device is None
