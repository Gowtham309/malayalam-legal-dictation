"""Shared display mappings and live microphone panel for SessionBar."""

import math
import unicodedata
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QWidget,
)

from src.domain.enums import EngineProfile, PauseReason, SessionState
from src.ui.theme import init_panel, make_button

_MIC_BAR_MAX = 100
_MIN_MIC_COMBO_CHARS = 18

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


def normalize_device_name(device_name: str | None) -> str | None:
    """Normalize an input device name to Unicode NFC and convert blank strings to None."""
    if device_name is None:
        return None
    return unicodedata.normalize("NFC", device_name).strip() or None


def _clamp_rms_pct(rms: float) -> int:
    value = float(rms)
    if not math.isfinite(value):
        return 0
    return round(max(0.0, min(1.0, value)) * _MIC_BAR_MAX)


class LiveMicPanel(QFrame):
    """Session lifecycle controls, input microphone selector, speech profile, and mic RMS meter."""

    start_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    engine_profile_changed = Signal(object)
    input_device_changed = Signal(object)
    refresh_devices_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing_profile = False
        self._syncing_device = False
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

        mic_row, self.input_device_combo, self.refresh_devices_btn = self._build_mic_row()
        layout.addLayout(mic_row)

        profile_row, self.engine_profile_combo = self._build_profile_row()
        layout.addLayout(profile_row)

        meter_row, self.mic_level_label, self.mic_bar = self._build_meter_widgets()
        layout.addLayout(meter_row)
        layout.addWidget(self.mic_bar)

        note = QLabel("RAM-only phrase buffer · No built-in transcript editor")
        note.setObjectName("muted_note")
        layout.addWidget(note)
        self.set_input_devices([], None)
        self.set_engine_profile(EngineProfile.BALANCED)
        self.set_session_state(SessionState.IDLE)

    def _build_mic_row(self) -> tuple[QHBoxLayout, QComboBox, QPushButton]:
        row = QHBoxLayout()
        combo = QComboBox()
        combo.setObjectName("input_device_combo")
        combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(_MIN_MIC_COMBO_CHARS)
        combo.currentIndexChanged.connect(self._on_device_selected)
        refresh_btn = make_button("Refresh", "refresh_devices_button", "default")
        refresh_btn.setToolTip("Refresh available input microphones")
        refresh_btn.clicked.connect(self.refresh_devices_clicked.emit)
        row.addWidget(QLabel("Input Microphone"))
        row.addWidget(combo, 1)
        row.addWidget(refresh_btn)
        return row, combo, refresh_btn

    def _build_profile_row(self) -> tuple[QHBoxLayout, QComboBox]:
        row = QHBoxLayout()
        combo = QComboBox()
        combo.setObjectName("engine_profile_combo")
        combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        combo.addItem("Fast · Live CPU (~1.3s)", EngineProfile.FAST_LOW_RAM.value)
        combo.addItem("Balanced · Accurate (~5.5s)", EngineProfile.BALANCED.value)
        combo.currentIndexChanged.connect(self._on_profile_selected)
        row.addWidget(QLabel("Speech Engine"))
        row.addWidget(combo, 1)
        return row, combo

    @staticmethod
    def _build_meter_widgets() -> tuple[QHBoxLayout, QLabel, QProgressBar]:
        row = QHBoxLayout()
        level_label = QLabel("0%")
        level_label.setObjectName("muted_note")
        row.addWidget(QLabel("Audio Input Level"))
        row.addStretch(1)
        row.addWidget(level_label)

        bar = QProgressBar()
        bar.setObjectName("mic_level_bar")
        bar.setRange(0, _MIC_BAR_MAX)
        bar.setValue(0)
        bar.setTextVisible(False)
        return row, level_label, bar

    def set_input_devices(self, devices: Sequence[str], selected_name: str | None) -> None:
        """Populate OS input microphones plus System Default without emitting change signals."""
        selected = normalize_device_name(selected_name)
        unique_devices: list[str] = []
        seen: set[str] = set()
        for dev in devices:
            cleaned = normalize_device_name(dev)
            if cleaned is not None and cleaned not in seen:
                seen.add(cleaned)
                unique_devices.append(cleaned)

        self._syncing_device = True
        try:
            self.input_device_combo.clear()
            self.input_device_combo.addItem("System Default", None)
            for dev in unique_devices:
                self.input_device_combo.addItem(dev, dev)
            if selected is not None and selected not in seen:
                self.input_device_combo.addItem(f"{selected} (Unavailable)", selected)
            target_idx = 0 if selected is None else self.input_device_combo.findData(selected)
            self.input_device_combo.setCurrentIndex(max(0, target_idx))
        finally:
            self._syncing_device = False

    def set_selected_input_device(self, device_name: str | None) -> None:
        """Select a microphone item in the combo box without emitting change signals."""
        selected = normalize_device_name(device_name)
        self._syncing_device = True
        try:
            if selected is None:
                self.input_device_combo.setCurrentIndex(0)
                return
            target_idx = self.input_device_combo.findData(selected)
            if target_idx < 0:
                self.input_device_combo.addItem(f"{selected} (Unavailable)", selected)
                target_idx = self.input_device_combo.findData(selected)
            self.input_device_combo.setCurrentIndex(max(0, target_idx))
        finally:
            self._syncing_device = False

    def selected_input_device(self) -> str | None:
        """Return the currently selected input microphone name, or None for System Default."""
        raw = self.input_device_combo.currentData()
        return raw if isinstance(raw, str) else None

    def _on_device_selected(self) -> None:
        if self._syncing_device:
            return
        raw = self.input_device_combo.currentData()
        if raw is None or isinstance(raw, str):
            self.input_device_changed.emit(raw)

    def set_engine_profile(self, profile: EngineProfile) -> None:
        """Sync the offline speech engine dropdown without emitting change signals."""
        idx = self.engine_profile_combo.findData(profile.value)
        if idx < 0:
            return
        self._syncing_profile = True
        try:
            self.engine_profile_combo.setCurrentIndex(idx)
        finally:
            self._syncing_profile = False

    def _on_profile_selected(self) -> None:
        if self._syncing_profile:
            return
        raw = self.engine_profile_combo.currentData()
        if isinstance(raw, str):
            self.engine_profile_changed.emit(EngineProfile(raw))

    def set_session_state(self, state: SessionState) -> None:
        """Update lifecycle button labels and enabled states."""
        is_listening = state is SessionState.LISTENING
        self.start_btn.setText("Resume" if state is SessionState.PAUSED else "Start Dictation")
        self.start_btn.setEnabled(not is_listening)
        self.pause_btn.setEnabled(is_listening)
        self.stop_btn.setEnabled(state in (SessionState.LISTENING, SessionState.PAUSED))
        self.engine_profile_combo.setEnabled(not is_listening)
        self.input_device_combo.setEnabled(not is_listening)
        self.refresh_devices_btn.setEnabled(not is_listening)
        if not is_listening:
            self.set_mic_level(0.0)

    def set_mic_level(self, rms: float) -> None:
        """Update the live microphone level meter percentage."""
        pct = _clamp_rms_pct(rms)
        self.mic_bar.setValue(pct)
        self.mic_level_label.setText(f"{pct}%")
