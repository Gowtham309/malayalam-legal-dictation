"""Launchable compact Desktop Studio window implementing StudioViewPort."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QVBoxLayout, QWidget

from src.domain.constants import APP_DISPLAY_NAME
from src.domain.enums import AlertLevel, SessionState
from src.domain.models import FormattingState, SafetyAlert
from src.domain.ports import ConfigStorePort, DictationControllerPort
from src.ui.theme import apply_studio_theme
from src.ui.widgets.formatting_bar import FormattingPanel, PresetGlossaryPanel
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.ui.widgets.toolbar_panel import CommandToolbarPanel
from src.ui.win32_style import apply_noactivate_toolbar

_MIN_WINDOW_WIDTH = 780
_MIN_WINDOW_HEIGHT = 440
_DEFAULT_WINDOW_WIDTH = 960
_DEFAULT_WINDOW_HEIGHT = 480


class StudioMainWindow(QMainWindow):
    """Non-activating compact Desktop Studio window implementing StudioViewPort."""

    _session_state_sig = Signal(object, object)
    _mic_level_sig = Signal(float)
    _cpu_lag_sig = Signal(bool, int, int)
    _undo_available_sig = Signal(bool)
    _formatting_changed_sig = Signal(object, object)

    def __init__(
        self,
        controller: DictationControllerPort,
        store: ConfigStorePort,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._store = store
        self._noactivate_applied = False

        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setMinimumSize(_MIN_WINDOW_WIDTH, _MIN_WINDOW_HEIGHT)
        self.resize(_DEFAULT_WINDOW_WIDTH, _DEFAULT_WINDOW_HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        apply_studio_theme(self)

        self._header = SessionHeaderWidget()
        self._mic_panel = LiveMicPanel()
        self._toolbar_panel = CommandToolbarPanel()
        self._formatting_panel = FormattingPanel()
        self._preset_panel = PresetGlossaryPanel()

        self._assemble_layout()
        self._connect_signals()
        self._load_initial_store_state()

    def _assemble_layout(self) -> None:
        central = QWidget()
        central.setObjectName("studio_central")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)
        root.addWidget(self._header)

        columns = QHBoxLayout()
        columns.setSpacing(10)
        left_col, right_col = QVBoxLayout(), QVBoxLayout()
        left_col.setSpacing(10)
        right_col.setSpacing(10)

        left_col.addWidget(self._mic_panel)
        left_col.addWidget(self._toolbar_panel)
        left_col.addStretch(1)

        right_col.addWidget(self._formatting_panel)
        right_col.addWidget(self._preset_panel)
        right_col.addStretch(1)

        columns.addLayout(left_col, 1)
        columns.addLayout(right_col, 1)
        root.addLayout(columns, 1)

    def _connect_signals(self) -> None:
        self._mic_panel.start_clicked.connect(self._controller.start_or_resume)
        self._mic_panel.pause_clicked.connect(self._controller.pause)
        self._mic_panel.stop_clicked.connect(self._controller.stop)
        self._toolbar_panel.command_triggered.connect(self._controller.trigger_command)
        self._toolbar_panel.undo_clicked.connect(self._controller.undo_last_phrase)
        self._formatting_panel.formatting_changed.connect(self._controller.update_formatting)
        self._preset_panel.apply_preset_requested.connect(self._controller.apply_preset)

        self._session_state_sig.connect(self._apply_session_state)
        self._mic_level_sig.connect(self._mic_panel.set_mic_level)
        self._cpu_lag_sig.connect(self._header.set_cpu_lag)
        self._undo_available_sig.connect(self._toolbar_panel.set_undo_available)
        self._formatting_changed_sig.connect(self._apply_formatting_changed)

    def _load_initial_store_state(self) -> None:
        settings, presets, glossary, warnings = self._store.load_all()
        self._preset_panel.set_presets(presets, settings.active_preset_id)
        self._preset_panel.set_glossary(glossary)
        self._apply_formatting_changed(settings.formatting, warnings[0] if warnings else None)
        self._apply_session_state(SessionState.IDLE, None)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        """Apply WS_EX_NOACTIVATE once the native window handle exists."""
        super().showEvent(event)
        if not self._noactivate_applied:
            apply_noactivate_toolbar(int(self.winId()), always_on_top=True)
            self._noactivate_applied = True

    def get_whitelisted_hwnds(self) -> list[int]:
        """Return HWNDs of main window and visible top-level popups/dialogs."""
        hwnds: list[int] = []
        seen: set[int] = set()
        main_hwnd = int(self.winId())
        if main_hwnd > 0:
            hwnds.append(main_hwnd)
            seen.add(main_hwnd)
        candidates = list(QApplication.topLevelWidgets())
        active_popup = QApplication.activePopupWidget()
        if active_popup is not None:
            candidates.append(active_popup)
        for widget in candidates:
            if widget.isVisible():
                wid = int(widget.winId())
                if wid > 0 and wid not in seen:
                    seen.add(wid)
                    hwnds.append(wid)
        return hwnds

    def on_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None:
        """StudioViewPort callback: update session state and optional alert banner."""
        self._session_state_sig.emit(state, alert)

    def on_mic_level(self, rms: float) -> None:
        """StudioViewPort callback: update live audio input level indicator."""
        self._mic_level_sig.emit(rms)

    def on_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None:
        """StudioViewPort callback: show/hide CPU queue lag warning badge."""
        self._cpu_lag_sig.emit(active, queue_depth, latency_ms)

    def on_undo_available(self, available: bool) -> None:
        """StudioViewPort callback: toggle Undo last phrase button availability."""
        self._undo_available_sig.emit(available)

    def on_formatting_changed(self, fmt: FormattingState, warning: str | None = None) -> None:
        """StudioViewPort callback: sync formatting controls and show optional warning."""
        self._formatting_changed_sig.emit(fmt, warning)

    def _apply_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None:
        self._header.set_session_state(state, alert)
        self._mic_panel.set_session_state(state)

    def _apply_formatting_changed(self, fmt: FormattingState, warning: str | None) -> None:
        self._formatting_panel.apply_formatting(fmt)
        self._toolbar_panel.set_heading_active(fmt.heading_mode)
        if warning:
            self._header.show_banner(warning, AlertLevel.WARNING.value)
