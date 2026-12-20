"""Pytest-qt tests for SessionBar lifecycle buttons, signals, RMS meter, lag & alerts."""

from __future__ import annotations

import math

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QLabel, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from src.domain.constants import OFFLINE_BADGE_TEXT
from src.domain.enums import AlertLevel, EngineProfile, PauseReason, SessionState, VoiceCommand
from src.domain.errors import AudioError, MicUnavailableError, ModelLoadError
from src.domain.models import AppSettings, FormattingState, SafetyAlert
from src.ui.studio_window import StudioMainWindow
from src.ui.widgets.session_bar import LiveMicPanel, SessionBar, SessionHeaderWidget
from tests.fakes_studio import FakeConfigStore

_FORBIDDEN_ONLINE_TERMS = ("online", "cloud", "login", "sign in", "api key", "internet")
_MID_RMS = 0.42
_MID_RMS_PCT = 42
_HIGH_RMS_PCT = 75
_LAG_QUEUE_DEPTH = 3
_LAG_LATENCY_MS = 3500
_FULL_PCT = 100
_EXPECTED_FALLBACK_CALLS = 2


def _build_session_bar(qtbot: QtBot) -> SessionBar:
    bar = SessionBar()
    qtbot.addWidget(bar)
    bar.show()
    qtbot.waitExposed(bar)
    return bar


def test_session_bar_button_enabling_across_all_lifecycle_states(qtbot: QtBot) -> None:
    """Start/Pause/Stop buttons enable/disable and relabel properly across all 4 SessionStates."""
    bar = _build_session_bar(qtbot)

    # Initial IDLE state
    assert bar.state is SessionState.IDLE
    assert bar.pause_reason is None
    assert bar.start_btn.isEnabled()
    assert bar.start_btn.text() == "Start Dictation"
    assert not bar.pause_btn.isEnabled()
    assert not bar.stop_btn.isEnabled()

    # LISTENING
    bar.on_session_state(SessionState.LISTENING)
    assert bar.state is SessionState.LISTENING
    assert not bar.start_btn.isEnabled()
    assert bar.pause_btn.isEnabled()
    assert bar.stop_btn.isEnabled()
    assert "Listening" in bar.session_badge.text()

    # PAUSED
    pause_alert = SafetyAlert(
        level=AlertLevel.INFO,
        code="user_click",
        message="Dictation paused.",
        pause_reason=PauseReason.USER_CLICK,
    )
    bar.on_session_state(SessionState.PAUSED, pause_alert)
    assert bar.state is SessionState.PAUSED
    assert bar.pause_reason is PauseReason.USER_CLICK
    assert bar.start_btn.isEnabled()
    assert bar.start_btn.text() == "Resume"
    assert not bar.pause_btn.isEnabled()
    assert bar.stop_btn.isEnabled()
    assert "Paused" in bar.session_badge.text()

    # STOPPED
    bar.on_session_state(SessionState.STOPPED)
    assert bar.state is SessionState.STOPPED
    assert bar.pause_reason is None
    assert bar.start_btn.isEnabled()
    assert bar.start_btn.text() == "Start Dictation"
    assert not bar.pause_btn.isEnabled()
    assert not bar.stop_btn.isEnabled()


def test_session_bar_emits_lifecycle_and_dismiss_signals_with_nofocus(qtbot: QtBot) -> None:
    """Lifecycle and Dismiss buttons use NoFocus policy and emit expected Qt signals."""
    bar = _build_session_bar(qtbot)

    for button in (bar.start_btn, bar.pause_btn, bar.stop_btn, bar.dismiss_alert_btn):
        assert button.focusPolicy() == Qt.FocusPolicy.NoFocus

    with qtbot.waitSignal(bar.start_requested, timeout=1000):
        qtbot.mouseClick(bar.start_btn, Qt.MouseButton.LeftButton)

    bar.on_session_state(SessionState.LISTENING)
    with qtbot.waitSignal(bar.pause_requested, timeout=1000):
        qtbot.mouseClick(bar.pause_btn, Qt.MouseButton.LeftButton)

    with qtbot.waitSignal(bar.stop_requested, timeout=1000):
        qtbot.mouseClick(bar.stop_btn, Qt.MouseButton.LeftButton)

    bar.on_safety_alert(
        SafetyAlert(level=AlertLevel.WARNING, code="warn", message="Check Word cursor")
    )
    assert bar.safety_banner.isVisible()
    with qtbot.waitSignal(bar.alert_dismissed, timeout=1000):
        qtbot.mouseClick(bar.dismiss_alert_btn, Qt.MouseButton.LeftButton)
    assert not bar.safety_banner.isVisible()
    assert bar.safety_banner.text() == ""


def test_session_bar_mic_rms_clamping_and_reset_on_non_listening(qtbot: QtBot) -> None:
    """Mic RMS meter clamps [0, 1] and non-finite inputs, and resets to 0% outside LISTENING."""
    bar = _build_session_bar(qtbot)
    bar.on_session_state(SessionState.LISTENING)

    bar.on_mic_level(_MID_RMS)
    assert bar.mic_bar.value() == _MID_RMS_PCT
    assert bar.mic_level_label.text() == f"{_MID_RMS_PCT}%"

    bar.on_mic_level(1.85)
    assert bar.mic_bar.value() == _FULL_PCT
    assert bar.mic_level_label.text() == "100%"

    bar.on_mic_level(-0.4)
    assert bar.mic_bar.value() == 0
    assert bar.mic_level_label.text() == "0%"

    for bad_rms in (math.nan, math.inf, -math.inf):
        bar.on_mic_level(bad_rms)
        assert bar.mic_bar.value() == 0
        assert bar.mic_level_label.text() == "0%"

    for next_state in (SessionState.PAUSED, SessionState.STOPPED, SessionState.IDLE):
        bar.on_session_state(SessionState.LISTENING)
        bar.on_mic_level(_HIGH_RMS_PCT / _FULL_PCT)
        assert bar.mic_bar.value() == _HIGH_RMS_PCT
        bar.on_session_state(next_state)
        assert bar.mic_bar.value() == 0
        assert bar.mic_level_label.text() == "0%"


def test_session_bar_static_offline_badge_and_zero_online_or_login_ui(qtbot: QtBot) -> None:
    """SessionBar shows static Offline badge and contains zero online toggles or login UI."""
    bar = _build_session_bar(qtbot)
    assert bar.offline_badge.text() == OFFLINE_BADGE_TEXT
    assert bar.offline_badge.property("variant") == "offline"

    for child in bar.findChildren(QWidget):
        if isinstance(child, QAbstractButton):
            assert not child.isCheckable()
        if isinstance(child, QPushButton | QLabel):
            lowered = child.text().lower()
            for term in _FORBIDDEN_ONLINE_TERMS:
                if term == "online":
                    assert "offline" in lowered or term not in lowered
                else:
                    assert term not in lowered


def test_session_bar_cpu_lag_badge_visibility_and_clamping(qtbot: QtBot) -> None:
    """CPU-lag badge toggles visibility cleanly and clamps negative queue/latency to 0."""
    bar = _build_session_bar(qtbot)
    assert not bar.cpu_lag_badge.isVisible()

    bar.on_cpu_lag(True, _LAG_QUEUE_DEPTH, _LAG_LATENCY_MS)
    assert bar.cpu_lag_badge.isVisible()
    assert f"Queue {_LAG_QUEUE_DEPTH}" in bar.cpu_lag_badge.text()
    assert f"{_LAG_LATENCY_MS} ms" in bar.cpu_lag_badge.text()
    assert bar.cpu_lag_badge.property("variant") == "warning"

    bar.on_cpu_lag(True, -2, -100)
    assert "Queue 0" in bar.cpu_lag_badge.text()
    assert "0 ms" in bar.cpu_lag_badge.text()

    bar.on_cpu_lag(False, 0, 0)
    assert not bar.cpu_lag_badge.isVisible()


@pytest.mark.parametrize(
    ("level", "reason", "expected_guidance_fragment"),
    [
        (AlertLevel.INFO, PauseReason.USER_CLICK, "Resume"),
        (AlertLevel.WARNING, PauseReason.THIRD_PARTY_FOCUS, "Click inside Word"),
        (AlertLevel.WARNING, PauseReason.WORD_MODAL_DIALOG, "Close the open dialog"),
        (AlertLevel.ERROR, PauseReason.MIC_DISCONNECTED, "Reconnect your mic"),
        (AlertLevel.ERROR, None, ""),
    ],
)
def test_session_bar_safety_alert_severity_banners_and_guidance(
    qtbot: QtBot,
    level: AlertLevel,
    reason: PauseReason | None,
    expected_guidance_fragment: str,
) -> None:
    """SafetyAlert displays severity banner, pause guidance, and clears via clear_safety_alert."""
    bar = _build_session_bar(qtbot)
    alert = SafetyAlert(
        level=level,
        code=reason.value if reason else "generic_error",
        message=f"Banner message for {level.value}",
        pause_reason=reason,
    )
    if reason is not None:
        bar.on_session_state(SessionState.PAUSED, alert)
    else:
        bar.on_safety_alert(alert)

    assert bar.safety_banner.isVisible()
    assert bar.safety_banner.text() == alert.message
    assert bar.safety_banner.property("variant") == level.value
    if expected_guidance_fragment:
        assert bar.alert_guidance_label.isVisible()
        assert expected_guidance_fragment in bar.alert_guidance_label.text()
    else:
        assert not bar.alert_guidance_label.isVisible()

    bar.clear_safety_alert()
    assert not bar.safety_banner.isVisible()
    assert not bar.alert_guidance_label.isVisible()
    assert bar.safety_banner.text() == ""


def test_session_bar_engine_profile_selector_sync_and_lock(qtbot: QtBot) -> None:
    """Speech Engine selector emits changes cleanly and disables during LISTENING."""
    bar = _build_session_bar(qtbot)
    assert bar.engine_profile_combo.isEnabled()
    assert bar.engine_profile_combo.focusPolicy() == Qt.FocusPolicy.NoFocus

    emitted: list[EngineProfile] = []
    bar.engine_profile_changed.connect(emitted.append)
    bar.set_engine_profile(EngineProfile.FAST_LOW_RAM)
    assert emitted == []

    balanced_idx = bar.engine_profile_combo.findData(EngineProfile.BALANCED.value)
    assert balanced_idx >= 0
    bar.engine_profile_combo.setCurrentIndex(balanced_idx)
    assert emitted == [EngineProfile.BALANCED]

    bar.on_session_state(SessionState.LISTENING)
    assert not bar.engine_profile_combo.isEnabled()
    bar.on_session_state(SessionState.PAUSED)
    assert bar.engine_profile_combo.isEnabled()


class _FakeMicController:
    def __init__(self, store: FakeConfigStore, devices: list[str] | None = None) -> None:
        self._store = store
        self.devices: list[str] = ["Built-in Mic", "USB Headset"] if devices is None else devices
        self.selected_calls: list[str | None] = []
        self.list_error: AudioError | None = None
        self.select_error: MicUnavailableError | AudioError | None = None
        self.select_alert_window: StudioMainWindow | None = None

    def start_or_resume(self) -> None: ...
    def pause(self) -> None: ...
    def stop(self) -> None: ...

    def list_input_devices(self) -> list[str]:
        if self.list_error is not None:
            raise self.list_error
        return list(self.devices)

    def select_input_device(self, device_name: str | None) -> None:
        self.selected_calls.append(device_name)
        if self.select_error is not None:
            raise self.select_error
        if self.select_alert_window is not None:
            self.select_alert_window.on_session_state(
                SessionState.LISTENING,
                SafetyAlert(
                    level=AlertLevel.WARNING,
                    code="mic_switch_while_listening",
                    message="Pause or stop dictation before switching microphones.",
                ),
            )
            return
        self._store.save_settings(
            self._store.settings.model_copy(update={"input_device_name": device_name})
        )

    def trigger_command(self, cmd: VoiceCommand) -> None: ...
    def undo_last_phrase(self) -> None: ...
    def update_formatting(self, fmt: FormattingState) -> None: ...
    def apply_preset(self, preset_id: str) -> None: ...


def test_session_bar_input_mic_selector_unavailable_and_listening_lock(qtbot: QtBot) -> None:
    """Input Microphone combo & Refresh button render choices, NoFocus, and lock in LISTENING."""
    bar = _build_session_bar(qtbot)
    assert bar.input_device_combo.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert bar.refresh_devices_btn.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert bar.refresh_devices_btn.text() == "Refresh"
    assert any(lbl.text() == "Input Microphone" for lbl in bar.findChildren(QLabel))

    changes: list[str | None] = []
    bar.input_device_changed.connect(changes.append)
    bar.set_input_devices(["Built-in Mic", "USB Headset", "Built-in Mic"], "Offline USB")
    assert changes == []
    items = [bar.input_device_combo.itemText(i) for i in range(bar.input_device_combo.count())]
    assert items == ["System Default", "Built-in Mic", "USB Headset", "Offline USB (Unavailable)"]
    assert bar.selected_input_device() == "Offline USB"

    bar.input_device_combo.setCurrentIndex(0)
    bar.input_device_combo.setCurrentIndex(2)
    assert changes == [None, "USB Headset"]

    with qtbot.waitSignal(bar.refresh_devices_requested, timeout=1000):
        qtbot.mouseClick(bar.refresh_devices_btn, Qt.MouseButton.LeftButton)

    bar.on_session_state(SessionState.LISTENING)
    assert not bar.input_device_combo.isEnabled()
    assert not bar.refresh_devices_btn.isEnabled()
    bar.on_session_state(SessionState.PAUSED)
    assert bar.input_device_combo.isEnabled()
    assert bar.refresh_devices_btn.isEnabled()


def test_studio_window_mic_selection_refresh_unavailable_and_errors(qtbot: QtBot) -> None:
    """StudioMainWindow syncs saved mic, alerts on missing mic, refreshes, and handles errors."""
    store = FakeConfigStore(settings=AppSettings(input_device_name="USB Headset"))
    controller = _FakeMicController(store, devices=["Built-in Mic"])
    window = StudioMainWindow(controller, store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    mic_panel = window.findChild(LiveMicPanel)
    header = window.findChild(SessionHeaderWidget)
    assert mic_panel is not None
    assert header is not None
    assert mic_panel.input_device_combo.currentText() == "USB Headset (Unavailable)"
    assert header.safety_banner.isVisible()
    assert "USB Headset" in header.safety_banner.text()

    controller.devices = ["Built-in Mic", "USB Headset"]
    qtbot.mouseClick(mic_panel.refresh_devices_btn, Qt.MouseButton.LeftButton)
    assert mic_panel.input_device_combo.currentText() == "USB Headset"
    assert not header.safety_banner.isVisible()

    mic_panel.input_device_combo.setCurrentIndex(0)
    assert controller.selected_calls[-1] is None
    assert store.settings.input_device_name is None

    controller.select_error = MicUnavailableError(
        "Could not switch microphone.", "mic_select_failed"
    )
    mic_panel.input_device_combo.setCurrentIndex(1)
    assert header.safety_banner.isVisible()
    assert "Could not switch microphone." in header.safety_banner.text()
    assert mic_panel.selected_input_device() is None

    controller.select_error = None
    controller.select_alert_window = window
    mic_panel.input_device_combo.setCurrentIndex(1)
    assert "Pause or stop dictation" in header.safety_banner.text()
    assert mic_panel.selected_input_device() is None
    controller.select_alert_window = None

    qtbot.mouseClick(header.dismiss_alert_btn, Qt.MouseButton.LeftButton)
    window.on_session_state(SessionState.IDLE, None)
    assert not header.safety_banner.isVisible()

    controller.list_error = AudioError("Could not list microphones.", "mic_query_failed")
    qtbot.mouseClick(mic_panel.refresh_devices_btn, Qt.MouseButton.LeftButton)
    assert "Could not list microphones." in header.safety_banner.text()


def test_studio_window_input_mic_popup_whitelisted_by_popup_filter(qtbot: QtBot) -> None:
    """Opening Input Microphone dropdown emits whitelisted_hwnds_changed with the popup HWND."""
    store = FakeConfigStore()
    controller = _FakeMicController(store, devices=["Built-in Mic", "USB Headset"])
    window = StudioMainWindow(controller, store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    mic_panel = window.findChild(LiveMicPanel)
    assert mic_panel is not None
    emitted_batches: list[list[int]] = []
    window.whitelisted_hwnds_changed.connect(emitted_batches.append)

    mic_panel.input_device_combo.showPopup()
    popup_win = mic_panel.input_device_combo.view().window()
    qtbot.waitUntil(popup_win.isVisible, timeout=2000)
    popup_hwnd = int(popup_win.winId())
    qtbot.waitUntil(lambda: any(popup_hwnd in batch for batch in emitted_batches), timeout=2000)
    assert popup_hwnd in window.get_whitelisted_hwnds()
    mic_panel.input_device_combo.hidePopup()


class _FakeGpuFallbackController(_FakeMicController):
    def __init__(self, store: FakeConfigStore) -> None:
        super().__init__(store)
        self.fallback_calls = 0
        self.fallback_error: ModelLoadError | None = None

    def fallback_to_cpu(self) -> None:
        self.fallback_calls += 1
        if self.fallback_error is not None:
            raise self.fallback_error


def test_studio_window_displays_gpu_active_badge_and_wires_cpu_fallback_button(
    qtbot: QtBot,
) -> None:
    """StudioMainWindow shows verified GPU badge and wires Use CPU Fallback on GPU error."""
    store = FakeConfigStore()
    controller = _FakeGpuFallbackController(store)
    window = StudioMainWindow(controller, store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    header = window.findChild(SessionHeaderWidget)
    assert header is not None
    assert header.offline_badge.text() == OFFLINE_BADGE_TEXT
    assert not header.cpu_fallback_btn.isVisible()

    window.on_engine_status("GPU ACTIVE - NVIDIA RTX 2050")
    qtbot.waitUntil(lambda: header.offline_badge.text() == "GPU ACTIVE - NVIDIA RTX 2050")

    gpu_alert = SafetyAlert(
        level=AlertLevel.ERROR,
        code="gpu_inference_failed",
        message="CUDA inference failed. Click Use CPU Fallback to continue on CPU.",
    )
    window.on_session_state(SessionState.PAUSED, gpu_alert)
    qtbot.waitUntil(header.cpu_fallback_btn.isVisible)
    assert header.safety_banner.isVisible()
    assert "CUDA inference failed" in header.safety_banner.text()
    assert header.cpu_fallback_btn.text() == "Use CPU Fallback"

    qtbot.mouseClick(header.cpu_fallback_btn, Qt.MouseButton.LeftButton)
    assert controller.fallback_calls == 1

    controller.fallback_error = ModelLoadError("CPU model failed to load.", code="model_corrupt")
    qtbot.mouseClick(header.cpu_fallback_btn, Qt.MouseButton.LeftButton)
    assert controller.fallback_calls == _EXPECTED_FALLBACK_CALLS
    assert "CPU model failed to load." in header.safety_banner.text()

    window.on_engine_status("")
    qtbot.waitUntil(lambda: header.offline_badge.text() == OFFLINE_BADGE_TEXT)
    window.on_session_state(
        SessionState.PAUSED,
        SafetyAlert(level=AlertLevel.WARNING, code="user_click", message="Paused."),
    )
    qtbot.waitUntil(lambda: not header.cpu_fallback_btn.isVisible())
