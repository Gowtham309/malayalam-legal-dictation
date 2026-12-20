"""Header status bar, live microphone panel, and unified SessionBar widget."""

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.domain.constants import APP_DISPLAY_NAME, OFFLINE_BADGE_TEXT
from src.domain.enums import EngineProfile, PauseReason, SessionState
from src.domain.models import SafetyAlert
from src.ui.theme import make_badge, make_button, set_variant
from src.ui.widgets._session_parts import (
    _PAUSE_REASON_TEXT,
    _SESSION_DISPLAY,
    LiveMicPanel,
)

__all__ = ["LiveMicPanel", "SessionBar", "SessionHeaderWidget"]
_SUBTITLE_CPU = "Malayalam + English Legal Dictation · CPU-only · Zero Disk Transcripts"
_SUBTITLE_GPU = "Malayalam + English Legal Dictation · Local GPU · Zero Disk Transcripts"


class SessionHeaderWidget(QFrame):
    """Top Studio header with verified runtime badge, session status, and safety banner."""

    alert_dismissed = Signal()
    cpu_fallback_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("studio_header")
        self._state = SessionState.IDLE
        self._pause_reason: PauseReason | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        self.offline_badge = self._build_top_row(layout)
        self.word_badge, self.session_badge, self.cpu_lag_badge = self._build_status_row(layout)
        bp = self._build_banner_area(layout)
        self._banner_container, self.safety_banner, self.dismiss_alert_btn = bp[0], bp[1], bp[2]
        self.alert_guidance_label, self.cpu_fallback_btn = bp[3], bp[4]

    def _build_top_row(self, layout: QVBoxLayout) -> QLabel:
        top_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(APP_DISPLAY_NAME)
        title_lbl.setObjectName("app_title")
        self._subtitle_lbl = QLabel(_SUBTITLE_CPU)
        self._subtitle_lbl.setObjectName("app_subtitle")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self._subtitle_lbl)
        top_row.addLayout(title_col, 1)

        offline_badge = make_badge(OFFLINE_BADGE_TEXT, "offline_badge", "offline")
        top_row.addWidget(offline_badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top_row)
        return offline_badge

    def _build_status_row(self, layout: QVBoxLayout) -> tuple[QLabel, QLabel, QLabel]:
        status_row = QHBoxLayout()
        word_badge = make_badge("MS Word: Ready on Start", "word_status_badge", "solid")
        session_badge = make_badge("Session: Idle", "session_status_badge", "outline")
        cpu_lag_badge = make_badge("CPU: Normal", "cpu_lag_badge", "outline")
        cpu_lag_badge.hide()
        for badge in (word_badge, session_badge, cpu_lag_badge):
            badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            status_row.addWidget(badge)
        status_row.addStretch(1)
        layout.addLayout(status_row)
        return word_badge, session_badge, cpu_lag_badge

    def _build_banner_area(
        self, layout: QVBoxLayout
    ) -> tuple[QWidget, QLabel, QPushButton, QLabel, QPushButton]:
        container = QWidget()
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.setSpacing(4)
        banner_row = QHBoxLayout()
        banner_row.setSpacing(6)
        safety_banner = QLabel("")
        safety_banner.setObjectName("safety_banner")
        safety_banner.setWordWrap(True)
        cpu_fallback_btn = make_button("Use CPU Fallback", "cpu_fallback_button", "secondary")
        cpu_fallback_btn.clicked.connect(self.cpu_fallback_requested.emit)
        cpu_fallback_btn.hide()
        dismiss_btn = make_button("Dismiss", "dismiss_alert_button", "default")
        dismiss_btn.clicked.connect(self._handle_dismiss_clicked)
        banner_row.addWidget(safety_banner, 1)
        banner_row.addWidget(cpu_fallback_btn, 0, Qt.AlignmentFlag.AlignTop)
        banner_row.addWidget(dismiss_btn, 0, Qt.AlignmentFlag.AlignTop)
        c_layout.addLayout(banner_row)
        guidance_label = QLabel("")
        guidance_label.setObjectName("muted_note")
        guidance_label.setWordWrap(True)
        guidance_label.hide()
        c_layout.addWidget(guidance_label)
        container.hide()
        layout.addWidget(container)
        return container, safety_banner, dismiss_btn, guidance_label, cpu_fallback_btn

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def pause_reason(self) -> PauseReason | None:
        return self._pause_reason

    def set_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None:
        """Update status badges and safety banner for the current session state."""
        self._state = state
        self._pause_reason = (
            alert.pause_reason if (state is SessionState.PAUSED and alert is not None) else None
        )
        session_text, badge_variant, word_text = _SESSION_DISPLAY[state]
        if self._pause_reason is not None:
            session_text = f"{session_text} · {_PAUSE_REASON_TEXT[self._pause_reason][0]}"
        self.session_badge.setText(session_text)
        set_variant(self.session_badge, badge_variant)
        self.word_badge.setText(word_text)
        set_variant(self.word_badge, "warning" if state is SessionState.PAUSED else "solid")
        if alert is not None:
            self.on_safety_alert(alert)
        else:
            self._hide_banner()

    def set_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None:
        """Show or hide the CPU queue lag warning badge."""
        if not active:
            self.cpu_lag_badge.hide()
            return
        safe_depth = max(0, queue_depth)
        safe_latency = max(0, latency_ms)
        self.cpu_lag_badge.setText(f"CPU Lag · Queue {safe_depth} · {safe_latency} ms")
        set_variant(self.cpu_lag_badge, "warning")
        self.cpu_lag_badge.show()

    def set_engine_status(self, status: str) -> None:
        """Update the runtime accelerator badge (verified GPU active or local CPU)."""
        text = status.strip() or OFFLINE_BADGE_TEXT
        is_gpu = text.startswith("GPU ACTIVE")
        self.offline_badge.setText(text)
        set_variant(self.offline_badge, "listening" if is_gpu else "offline")
        self._subtitle_lbl.setText(_SUBTITLE_GPU if is_gpu else _SUBTITLE_CPU)

    def on_safety_alert(self, alert: SafetyAlert) -> None:
        """Display a non-blocking SafetyAlert banner with severity styling and guidance."""
        if self._state is SessionState.PAUSED and alert.pause_reason is not None:
            self._pause_reason = alert.pause_reason
            short_reason = _PAUSE_REASON_TEXT[alert.pause_reason][0]
            paused_prefix = _SESSION_DISPLAY[SessionState.PAUSED][0]
            self.session_badge.setText(f"{paused_prefix} · {short_reason}")
        guidance = _PAUSE_REASON_TEXT[alert.pause_reason][1] if alert.pause_reason else ""
        self.show_banner(
            alert.message,
            alert.level.value,
            guidance,
            show_cpu_fallback=(alert.code == "gpu_inference_failed"),
        )

    def show_banner(
        self, message: str, level: str, guidance: str = "", *, show_cpu_fallback: bool = False
    ) -> None:
        """Display a non-blocking alert banner with the requested severity style."""
        self.safety_banner.setText(message)
        set_variant(self.safety_banner, level)
        self.alert_guidance_label.setText(guidance)
        self.alert_guidance_label.setVisible(bool(guidance))
        self.cpu_fallback_btn.setVisible(show_cpu_fallback)
        self.safety_banner.show()
        self._banner_container.show()

    def _hide_banner(self) -> None:
        self.cpu_fallback_btn.hide()
        self.alert_guidance_label.hide()
        self.safety_banner.hide()
        self._banner_container.hide()

    def clear_safety_alert(self) -> None:
        """Hide the active safety alert banner and clear its text and guidance."""
        self.safety_banner.clear()
        self.alert_guidance_label.clear()
        self._hide_banner()

    def _handle_dismiss_clicked(self) -> None:
        self.clear_safety_alert()
        self.alert_dismissed.emit()


class SessionBar(QWidget):
    """Combined offline session status, safety banner, lifecycle controls, and RMS meter."""

    start_requested = Signal()
    pause_requested = Signal()
    stop_requested = Signal()
    engine_profile_changed = Signal(object)
    input_device_changed = Signal(object)
    refresh_devices_requested = Signal()
    alert_dismissed = Signal()
    cpu_fallback_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.header = SessionHeaderWidget(self)
        self.mic_panel = LiveMicPanel(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.header)
        layout.addWidget(self.mic_panel)
        layout.addStretch(1)

        self.mic_panel.start_clicked.connect(self.start_requested.emit)
        self.mic_panel.pause_clicked.connect(self.pause_requested.emit)
        self.mic_panel.stop_clicked.connect(self.stop_requested.emit)
        self.mic_panel.engine_profile_changed.connect(self.engine_profile_changed.emit)
        self.mic_panel.input_device_changed.connect(self.input_device_changed.emit)
        self.mic_panel.refresh_devices_clicked.connect(self.refresh_devices_requested.emit)
        self.header.alert_dismissed.connect(self.alert_dismissed.emit)
        self.header.cpu_fallback_requested.connect(self.cpu_fallback_requested.emit)

        self.offline_badge = self.header.offline_badge
        self.word_badge = self.header.word_badge
        self.session_badge = self.header.session_badge
        self.cpu_lag_badge = self.header.cpu_lag_badge
        self.safety_banner = self.header.safety_banner
        self.alert_guidance_label = self.header.alert_guidance_label
        self.dismiss_alert_btn = self.header.dismiss_alert_btn
        self.cpu_fallback_btn = self.header.cpu_fallback_btn
        self.start_btn = self.mic_panel.start_btn
        self.pause_btn = self.mic_panel.pause_btn
        self.stop_btn = self.mic_panel.stop_btn
        self.input_device_combo = self.mic_panel.input_device_combo
        self.refresh_devices_btn = self.mic_panel.refresh_devices_btn
        self.engine_profile_combo = self.mic_panel.engine_profile_combo
        self.mic_bar = self.mic_panel.mic_bar
        self.mic_level_label = self.mic_panel.mic_level_label

    def set_input_devices(self, devices: Sequence[str], selected_name: str | None) -> None:
        """Sync the input microphone dropdown with detected devices and saved selection."""
        self.mic_panel.set_input_devices(devices, selected_name)

    def selected_input_device(self) -> str | None:
        """Return the currently selected input microphone name, or None for System Default."""
        return self.mic_panel.selected_input_device()

    def set_engine_profile(self, profile: EngineProfile) -> None:
        """Sync the offline speech engine profile selector."""
        self.mic_panel.set_engine_profile(profile)

    @property
    def state(self) -> SessionState:
        return self.header.state

    @property
    def pause_reason(self) -> PauseReason | None:
        return self.header.pause_reason

    def on_session_state(self, state: SessionState, alert: SafetyAlert | None = None) -> None:
        """Update status, lifecycle controls, and optional SafetyAlert banner."""
        self.header.set_session_state(state, alert)
        self.mic_panel.set_session_state(state)

    def on_mic_level(self, rms: float) -> None:
        """Update the clamped live microphone RMS level meter."""
        self.mic_panel.set_mic_level(rms)

    def on_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None:
        """Show or hide the non-blocking CPU lag warning badge."""
        self.header.set_cpu_lag(active, queue_depth, latency_ms)

    def on_engine_status(self, status: str) -> None:
        """Update the verified runtime accelerator badge."""
        self.header.set_engine_status(status)

    def on_safety_alert(self, alert: SafetyAlert) -> None:
        """Show a non-blocking SafetyAlert banner without stealing focus."""
        self.header.on_safety_alert(alert)

    def clear_safety_alert(self) -> None:
        """Hide and clear the active SafetyAlert banner."""
        self.header.clear_safety_alert()
