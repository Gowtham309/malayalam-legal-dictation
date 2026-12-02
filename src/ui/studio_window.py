"""Launchable compact Desktop Studio window implementing StudioViewPort."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6 import QtWidgets
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent, QShowEvent

from src.domain.constants import APP_DISPLAY_NAME
from src.domain.enums import AlertLevel, EngineProfile, SessionState
from src.domain.errors import DomainError
from src.domain.models import FormattingState, GlossaryEntry, LayoutPreset, SafetyAlert
from src.domain.ports import ConfigStorePort, DictationControllerPort
from src.ui._studio_hwnds import _collect_whitelisted_hwnds, _PopupHwndFilter
from src.ui.dialogs.glossary_dialog import GlossaryDialog
from src.ui.dialogs.presets_dialog import PresetsDialog
from src.ui.theme import apply_studio_theme, make_button
from src.ui.widgets.formatting_bar import FormattingPanel, PresetGlossaryPanel
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.ui.widgets.toolbar_panel import CommandToolbarPanel
from src.ui.win32_style import apply_noactivate_toolbar

_MIN_W, _MIN_H, _DEF_W, _DEF_H = 880, 620, 1020, 670
_BACKUP_TIP_ON = "Export or import local presets and glossary backup"
_BACKUP_TIP_OFF = "Backup / Restore is unavailable until configured"


def _build_manage_bar(
    on_presets: Callable[[], None], on_glossary: Callable[[], None], on_backup: Callable[[], None]
) -> tuple[QtWidgets.QFrame, list[QtWidgets.QPushButton]]:
    bar = QtWidgets.QFrame()
    bar.setObjectName("studio_panel")
    row = QtWidgets.QHBoxLayout(bar)
    row.setContentsMargins(10, 8, 10, 8)
    row.setSpacing(8)
    note = QtWidgets.QLabel("Local Configuration · Presets, Glossary & Portable Backup")
    note.setObjectName("panel_subtitle")
    row.addWidget(note, 1)
    btns: list[QtWidgets.QPushButton] = []
    for text, name, variant, tip, cb in (
        ("Manage Presets...", "manage_presets_button", "secondary", "Edit presets", on_presets),
        ("Manage Glossary...", "manage_glossary_button", "secondary", "Edit glossary", on_glossary),
        ("Backup / Restore...", "manage_backup_button", "default", "", on_backup),
    ):
        btn = make_button(text, name, variant)
        btn.setToolTip(tip)
        btn.clicked.connect(lambda _checked=False, fn=cb: fn())
        row.addWidget(btn)
        btns.append(btn)
    return bar, btns


def _setup_chrome(
    window: QtWidgets.QMainWindow,
    header: QtWidgets.QWidget,
    cols: tuple[Sequence[QtWidgets.QWidget], ...],
    manage_bar: QtWidgets.QWidget,
) -> None:
    window.setWindowTitle(APP_DISPLAY_NAME)
    window.setMinimumSize(_MIN_W, _MIN_H)
    window.resize(_DEF_W, _DEF_H)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    apply_studio_theme(window)
    central = QtWidgets.QWidget()
    central.setObjectName("studio_central")
    root = QtWidgets.QVBoxLayout(central)
    root.setContentsMargins(10, 10, 10, 10)
    root.setSpacing(10)
    root.addWidget(header)
    columns = QtWidgets.QHBoxLayout()
    columns.setSpacing(10)
    for col_widgets in cols:
        col = QtWidgets.QVBoxLayout()
        col.setSpacing(10)
        for widget in col_widgets:
            col.addWidget(widget)
        col.addStretch(1)
        columns.addLayout(col, 1)
    root.addLayout(columns, 1)
    root.addWidget(manage_bar)
    window.setCentralWidget(central)


class StudioMainWindow(QtWidgets.QMainWindow):
    """Non-activating compact Desktop Studio window implementing StudioViewPort."""

    _session_state_sig = Signal(object, object)
    _mic_level_sig = Signal(float)
    _cpu_lag_sig = Signal(bool, int, int)
    _undo_available_sig = Signal(bool)
    _formatting_changed_sig = Signal(object, object)
    whitelisted_hwnds_changed = Signal(list)
    alert_dismissed = Signal()

    def __init__(
        self,
        controller: DictationControllerPort,
        store: ConfigStorePort,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_open_backup: Callable[[QtWidgets.QWidget], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller, self._store = controller, store
        self._noactivate_applied = self._emitting_hwnds = False
        self._on_open_backup: Callable[[QtWidgets.QWidget], None] | None = None
        self._last_emitted_hwnds: list[int] | None = None
        self._header = SessionHeaderWidget()
        self._mic_panel = LiveMicPanel()
        self._toolbar_panel = CommandToolbarPanel()
        self._fmt_panel = FormattingPanel()
        self._preset_panel = PresetGlossaryPanel()
        bar, btns = _build_manage_bar(
            self.open_presets_dialog, self.open_glossary_dialog, self.open_backup_dialog
        )
        self.manage_presets_btn, self.manage_glossary_btn, self.manage_backup_btn = btns
        cols = ((self._mic_panel, self._toolbar_panel), (self._fmt_panel, self._preset_panel))
        _setup_chrome(self, self._header, cols, bar)
        self._connect_signals()
        self._apply_session_state(SessionState.IDLE, None)
        self._refresh_from_store(apply_formatting=True)
        self.set_backup_opener(on_open_backup)
        hint = self.sizeHint().expandedTo(self.minimumSizeHint())
        self.resize(max(_DEF_W, hint.width()), max(_DEF_H, hint.height()))
        self._popup_filter = _PopupHwndFilter(self, self._notify_whitelisted_hwnds)
        self._popup_filter.attach()

    def _connect_signals(self) -> None:
        self._mic_panel.start_clicked.connect(self._controller.start_or_resume)
        self._mic_panel.pause_clicked.connect(self._controller.pause)
        self._mic_panel.stop_clicked.connect(self._controller.stop)
        self._mic_panel.engine_profile_changed.connect(self._on_engine_profile_changed)
        self._toolbar_panel.command_triggered.connect(self._controller.trigger_command)
        self._toolbar_panel.undo_clicked.connect(self._controller.undo_last_phrase)
        self._fmt_panel.formatting_changed.connect(self._controller.update_formatting)
        self._preset_panel.apply_preset_requested.connect(self._controller.apply_preset)
        self._header.alert_dismissed.connect(self._on_alert_dismissed)
        self._session_state_sig.connect(self._apply_session_state)
        self._mic_level_sig.connect(self._mic_panel.set_mic_level)
        self._cpu_lag_sig.connect(self._header.set_cpu_lag)
        self._undo_available_sig.connect(self._toolbar_panel.set_undo_available)
        self._formatting_changed_sig.connect(self._apply_formatting_changed)

    def _refresh_from_store(
        self, *, apply_formatting: bool = False, presets_override: list[LayoutPreset] | None = None
    ) -> None:
        try:
            settings, loaded_presets, glossary, warnings = self._store.load_all()
        except DomainError as exc:
            self._header.show_banner(exc.user_message, AlertLevel.WARNING.value)
            return
        presets = loaded_presets if presets_override is None else presets_override
        cur = self._preset_panel.preset_combo.currentData()
        valid = isinstance(cur, str) and any(p.id == cur for p in presets)
        self._preset_panel.set_presets(presets, cur if valid else settings.active_preset_id)
        self._preset_panel.set_glossary(glossary)
        self._mic_panel.set_engine_profile(settings.engine_profile)
        if apply_formatting:
            self._apply_formatting_changed(settings.formatting, warnings[0] if warnings else None)
        elif warnings:
            self._header.show_banner(warnings[0], AlertLevel.WARNING.value)

    def set_backup_opener(self, opener: Callable[[QtWidgets.QWidget], None] | None) -> None:
        """Attach or clear the Backup / Restore dialog opener callback."""
        self._on_open_backup = opener
        self.manage_backup_btn.setEnabled(opener is not None)
        self.manage_backup_btn.setToolTip(_BACKUP_TIP_ON if opener is not None else _BACKUP_TIP_OFF)

    def open_presets_dialog(self) -> None:
        """Open the modal legal layout presets management dialog."""
        dialog = PresetsDialog(self._store, self)
        dialog.presets_changed.connect(self._on_presets_changed)
        self._run_dialog(dialog)

    def open_glossary_dialog(self) -> None:
        """Open the modal bilingual legal glossary management dialog."""
        dialog = GlossaryDialog(self._store, self)
        dialog.glossary_changed.connect(self._on_glossary_changed)
        self._run_dialog(dialog)

    def open_backup_dialog(self) -> None:
        """Open the Backup / Restore dialog if an opener callback is wired."""
        if self._on_open_backup is not None:
            self._on_open_backup(self)
            self._refresh_from_store(apply_formatting=False)
            self._reload_controller()
            self._popup_filter.schedule_flush()

    def _run_dialog(self, dialog: QtWidgets.QDialog) -> None:
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
            self._popup_filter.schedule_flush()

    def _reload_controller(self) -> None:
        reload_fn = getattr(self._controller, "reload_config", None)
        if not callable(reload_fn):
            return
        try:
            warnings = reload_fn()
        except DomainError as exc:
            self._header.show_banner(exc.user_message, AlertLevel.WARNING.value)
            return
        if isinstance(warnings, list) and warnings and isinstance(warnings[0], str):
            self._header.show_banner(warnings[0], AlertLevel.WARNING.value)

    def _on_presets_changed(self, presets: list[LayoutPreset]) -> None:
        self._refresh_from_store(apply_formatting=False, presets_override=presets)
        self._reload_controller()

    def _on_glossary_changed(self, glossary: list[GlossaryEntry]) -> None:
        self._preset_panel.set_glossary(glossary)
        self._reload_controller()

    def _on_engine_profile_changed(self, profile: EngineProfile) -> None:
        try:
            settings, _, _, _ = self._store.load_all()
            if settings.engine_profile != profile:
                self._store.save_settings(settings.model_copy(update={"engine_profile": profile}))
        except DomainError as exc:
            self._header.show_banner(exc.user_message, AlertLevel.WARNING.value)
            return
        self._reload_controller()

    def _on_alert_dismissed(self) -> None:
        self.alert_dismissed.emit()
        if callable(dismiss_fn := getattr(self._controller, "dismiss_alert", None)):
            dismiss_fn()

    def _notify_whitelisted_hwnds(self) -> None:
        if self._emitting_hwnds or QtWidgets.QApplication.closingDown():
            return
        self._emitting_hwnds = True
        try:
            if (hwnds := self.get_whitelisted_hwnds()) != self._last_emitted_hwnds:
                self._last_emitted_hwnds = hwnds
                self.whitelisted_hwnds_changed.emit(list(hwnds))
        finally:
            self._emitting_hwnds = False

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        """Apply WS_EX_NOACTIVATE once the native window handle exists."""
        super().showEvent(event)
        self._popup_filter.attach()
        if not self._noactivate_applied:
            apply_noactivate_toolbar(int(self.winId()), always_on_top=True)
            self._noactivate_applied = True
        self._notify_whitelisted_hwnds()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Detach app-level popup filter cleanly on window close."""
        self._popup_filter.detach()
        super().closeEvent(event)

    def get_whitelisted_hwnds(self) -> list[int]:
        """Return HWNDs of main window, visible child dialogs, and popups."""
        return _collect_whitelisted_hwnds(self)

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
        self._fmt_panel.apply_formatting(fmt)
        self._toolbar_panel.set_heading_active(fmt.heading_mode)
        if warning:
            self._header.show_banner(warning, AlertLevel.WARNING.value)
