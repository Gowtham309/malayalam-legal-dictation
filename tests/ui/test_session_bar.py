"""Pytest-qt tests for SessionBar lifecycle buttons, signals, RMS meter, lag & alerts."""

from __future__ import annotations

import math

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QLabel, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from src.domain.constants import OFFLINE_BADGE_TEXT
from src.domain.enums import AlertLevel, EngineProfile, PauseReason, SessionState
from src.domain.models import SafetyAlert
from src.ui.widgets.session_bar import SessionBar

_FORBIDDEN_ONLINE_TERMS = ("online", "cloud", "login", "sign in", "api key", "internet")
_MID_RMS = 0.42
_MID_RMS_PCT = 42
_HIGH_RMS_PCT = 75
_LAG_QUEUE_DEPTH = 3
_LAG_LATENCY_MS = 3500
_FULL_PCT = 100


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
