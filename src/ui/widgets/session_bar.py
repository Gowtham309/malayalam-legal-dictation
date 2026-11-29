"""Header status bar and live microphone dictation panel widgets."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from src.domain.constants import APP_DISPLAY_NAME, OFFLINE_BADGE_TEXT
from src.domain.enums import SessionState
from src.domain.models import SafetyAlert
from src.ui.theme import init_panel, make_badge, make_button, set_variant

_MIC_BAR_MAX = 100

_SESSION_DISPLAY: dict[SessionState, tuple[str, str, str]] = {
    SessionState.IDLE: ("Session: Idle", "outline", "MS Word: Ready on Start"),
    SessionState.LISTENING: (
        "Session: Listening (Offline)",
        "listening",
        "MS Word: Focused & Listening",
    ),
    SessionState.PAUSED: ("Session: Paused", "warning", "MS Word: Paused (Protected)"),
    SessionState.STOPPED: ("Session: Stopped", "outline", "MS Word: Session Stopped"),
}


class SessionHeaderWidget(QFrame):
    """Top Studio header with static Offline badge, session status, and safety banner."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("studio_header")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(APP_DISPLAY_NAME)
        title_lbl.setObjectName("app_title")
        sub_lbl = QLabel("Malayalam + English Legal Dictation · CPU-only · Zero Disk Transcripts")
        sub_lbl.setObjectName("app_subtitle")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        top_row.addLayout(title_col, 1)

        self.offline_badge = make_badge(OFFLINE_BADGE_TEXT, "offline_badge", "offline")
        top_row.addWidget(self.offline_badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top_row)

        status_row = QHBoxLayout()
        self.word_badge = make_badge("MS Word: Ready on Start", "word_status_badge", "solid")
        self.session_badge = make_badge("Session: Idle", "session_status_badge", "outline")
        self.cpu_lag_badge = make_badge("CPU: Normal", "cpu_lag_badge", "outline")
        self.cpu_lag_badge.hide()
        status_row.addWidget(self.word_badge)
        status_row.addWidget(self.session_badge)
        status_row.addWidget(self.cpu_lag_badge)
        status_row.addStretch(1)
        layout.addLayout(status_row)

        self.safety_banner = QLabel("")
        self.safety_banner.setObjectName("safety_banner")
        self.safety_banner.setWordWrap(True)
        self.safety_banner.hide()
        layout.addWidget(self.safety_banner)

    def set_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None:
        """Update status badges and safety banner for the current session state."""
        session_text, badge_variant, word_text = _SESSION_DISPLAY[state]
        self.session_badge.setText(session_text)
        set_variant(self.session_badge, badge_variant)
        self.word_badge.setText(word_text)
        set_variant(self.word_badge, "warning" if state is SessionState.PAUSED else "solid")
        if alert is not None:
            self.show_banner(alert.message, alert.level.value)
        else:
            self.safety_banner.hide()

    def set_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None:
        """Show or hide the CPU queue lag warning badge."""
        if not active:
            self.cpu_lag_badge.hide()
            return
        self.cpu_lag_badge.setText(f"CPU Lag · Queue {queue_depth} · {latency_ms} ms")
        set_variant(self.cpu_lag_badge, "warning")
        self.cpu_lag_badge.show()

    def show_banner(self, message: str, level: str) -> None:
        """Display a non-blocking alert banner with the requested severity style."""
        self.safety_banner.setText(message)
        set_variant(self.safety_banner, level)
        self.safety_banner.show()


class LiveMicPanel(QFrame):
    """Session lifecycle controls and real-time microphone RMS meter."""

    start_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = init_panel(self, "1. Live Microphone Dictation", "Direct MS Word typing")

        btn_row = QHBoxLayout()
        self.start_btn = make_button("Start Dictation", "start_button", "primary")
        self.pause_btn = make_button("Pause", "pause_button", "secondary")
        self.stop_btn = make_button("Stop", "stop_button", "default")
        self.start_btn.clicked.connect(self.start_clicked.emit)
        self.pause_btn.clicked.connect(self.pause_clicked.emit)
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.pause_btn)
        btn_row.addWidget(self.stop_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        meter_row = QHBoxLayout()
        self.mic_level_label = QLabel("0%")
        self.mic_level_label.setObjectName("muted_note")
        meter_row.addWidget(QLabel("Audio Input Level"))
        meter_row.addStretch(1)
        meter_row.addWidget(self.mic_level_label)
        layout.addLayout(meter_row)

        self.mic_bar = QProgressBar()
        self.mic_bar.setObjectName("mic_level_bar")
        self.mic_bar.setRange(0, _MIC_BAR_MAX)
        self.mic_bar.setValue(0)
        self.mic_bar.setTextVisible(False)
        layout.addWidget(self.mic_bar)

        note = QLabel("RAM-only phrase buffer · No built-in transcript editor")
        note.setObjectName("muted_note")
        layout.addWidget(note)

    def set_session_state(self, state: SessionState) -> None:
        """Update lifecycle button labels and enabled states."""
        self.start_btn.setText("Resume" if state is SessionState.PAUSED else "Start Dictation")
        self.start_btn.setEnabled(state is not SessionState.LISTENING)
        self.pause_btn.setEnabled(state is SessionState.LISTENING)
        self.stop_btn.setEnabled(state in (SessionState.LISTENING, SessionState.PAUSED))

    def set_mic_level(self, rms: float) -> None:
        """Update the live microphone level meter percentage."""
        clamped = max(0.0, min(1.0, float(rms)))
        pct = round(clamped * _MIC_BAR_MAX)
        self.mic_bar.setValue(pct)
        self.mic_level_label.setText(f"{pct}%")
