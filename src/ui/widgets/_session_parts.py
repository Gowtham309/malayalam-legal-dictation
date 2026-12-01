"""Shared display mappings and live microphone panel for SessionBar."""

import math

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QWidget

from src.domain.enums import PauseReason, SessionState
from src.ui.theme import init_panel, make_button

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

_PAUSE_REASON_TEXT: dict[PauseReason, tuple[str, str]] = {
    PauseReason.USER_CLICK: ("Paused by user", "Click Resume when ready to continue."),
    PauseReason.THIRD_PARTY_FOCUS: ("Word focus lost", "Click inside Word, then click Resume."),
    PauseReason.SECONDARY_WORD_WINDOW: (
        "Another Word window active",
        "Switch to the locked Word document, then click Resume.",
    ),
    PauseReason.WORD_CLOSED: ("Word closed", "Open Word and place the cursor, then click Resume."),
    PauseReason.WORD_MODAL_DIALOG: (
        "Word dialog open",
        "Close the open dialog in Word, then click Resume.",
    ),
    PauseReason.WORD_READ_ONLY: (
        "Document Read-Only",
        "Make the Word document editable, then click Resume.",
    ),
    PauseReason.WORD_SELECTION_ACTIVE: (
        "Text selected in Word",
        "Clear the text selection in Word, then click Resume.",
    ),
    PauseReason.MIC_DISCONNECTED: ("Mic disconnected", "Reconnect your mic, then click Resume."),
    PauseReason.MIC_UNAVAILABLE: (
        "Mic unavailable",
        "Check your microphone in Windows Settings and try again.",
    ),
}


def _clamp_rms_pct(rms: float) -> int:
    value = float(rms)
    if not math.isfinite(value):
        return 0
    return round(max(0.0, min(1.0, value)) * _MIC_BAR_MAX)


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
        self.set_session_state(SessionState.IDLE)

    def set_session_state(self, state: SessionState) -> None:
        """Update lifecycle button labels and enabled states."""
        self.start_btn.setText("Resume" if state is SessionState.PAUSED else "Start Dictation")
        self.start_btn.setEnabled(state is not SessionState.LISTENING)
        self.pause_btn.setEnabled(state is SessionState.LISTENING)
        self.stop_btn.setEnabled(state in (SessionState.LISTENING, SessionState.PAUSED))
        if state is not SessionState.LISTENING:
            self.set_mic_level(0.0)

    def set_mic_level(self, rms: float) -> None:
        """Update the live microphone level meter percentage."""
        pct = _clamp_rms_pct(rms)
        self.mic_bar.setValue(pct)
        self.mic_level_label.setText(f"{pct}%")
