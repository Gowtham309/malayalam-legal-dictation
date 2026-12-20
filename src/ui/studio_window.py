"""Launchable compact Desktop Studio window implementing StudioViewPort."""

from __future__ import annotations

from collections.abc import Callable

from PySide6 import QtWidgets
from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent, QShowEvent

from src.domain.enums import AlertLevel, SessionState
from src.domain.models import FormattingState, GlossaryEntry, LayoutPreset, SafetyAlert
from src.domain.ports import ConfigStorePort, DictationControllerPort
from src.ui._studio_hwnds import _collect_whitelisted_hwnds, _PopupHwndFilter
from src.ui._studio_layout import (
    _DEF_H,
    _DEF_W,
    StudioPanels,
    apply_input_device_selection,
    build_manage_bar,
    build_studio_panels,
    clear_stale_mic_warning,
    connect_panel_signals,
    persist_engine_profile,
    refresh_devices_from_store,
    refresh_store_and_devices,
    reload_controller_config,
    restore_saved_mic_selection,
    setup_studio_chrome,
    trigger_cpu_fallback,
)
from src.ui.dialogs.glossary_dialog import GlossaryDialog
from src.ui.dialogs.presets_dialog import PresetsDialog
from src.ui.win32_style import apply_noactivate_toolbar

_BACKUP_TIP_ON = "Export or import local presets and glossary backup"
_BACKUP_TIP_OFF = "Backup / Restore is unavailable until configured"


def _apply_formatting_to_panels(
    panels: StudioPanels, fmt: FormattingState, warning: str | None
) -> None:
    panels.fmt.apply_formatting(fmt)
    panels.toolbar.set_heading_active(fmt.heading_mode)
    if warning:
        panels.header.show_banner(warning, AlertLevel.WARNING.value)


def _apply_session_to_panels(
    panels: StudioPanels,
    state: SessionState,
    alert: SafetyAlert | None,
    last_mic_warning: str | None,
) -> tuple[bool, str | None]:
    has_alert = alert is not None
    if alert is not None:
        last_mic_warning = alert.message if alert.code == "mic_unavailable" else None
    panels.header.set_session_state(state, alert)
    if state is SessionState.IDLE and alert is None and last_mic_warning is not None:
        panels.header.show_banner(last_mic_warning, AlertLevel.WARNING.value)
    panels.mic.set_session_state(state)
    return has_alert, last_mic_warning


def _run_modal_dialog(dialog: QtWidgets.QDialog, popup_filter: _PopupHwndFilter) -> None:
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
        popup_filter.schedule_flush()


def _refresh_panels_from_store(
    targets: tuple[ConfigStorePort, DictationControllerPort, StudioPanels],
    last_mic_warning: str | None,
    *,
    apply_formatting: bool = False,
    presets_override: list[LayoutPreset] | None = None,
) -> str | None:
    store, controller, panels = targets
    loaded = refresh_store_and_devices(
        store, controller, panels, last_mic_warning, presets_override
    )
    if loaded is None:
        return last_mic_warning
    settings, warnings, updated_warning = loaded
    if apply_formatting:
        _apply_formatting_to_panels(panels, settings.formatting, warnings[0] if warnings else None)
    elif warnings:
        panels.header.show_banner(warnings[0], AlertLevel.WARNING.value)
    return updated_warning


class StudioMainWindow(QtWidgets.QMainWindow):
    """Non-activating compact Desktop Studio window implementing StudioViewPort."""

    _session_state_sig = Signal(object, object)
    _mic_level_sig = Signal(float)
    _cpu_lag_sig = Signal(bool, int, int)
    _undo_available_sig = Signal(bool)
    _formatting_changed_sig = Signal(object, object)
    _engine_status_sig = Signal(str)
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
        self._last_mic_warning: str | None = None
        self._alert_seq = 0
        p = self._panels = build_studio_panels()
        self._header, self._mic_panel, self._toolbar_panel = p.header, p.mic, p.toolbar
        self._fmt_panel, self._preset_panel = p.fmt, p.preset
        bar, btns = build_manage_bar(
            self.open_presets_dialog, self.open_glossary_dialog, self.open_backup_dialog
        )
        self.manage_presets_btn, self.manage_glossary_btn, self.manage_backup_btn = btns
        setup_studio_chrome(self, p.header, ((p.mic, p.toolbar), (p.fmt, p.preset)), bar)
        self._connect_signals()
        self._apply_session_state(SessionState.IDLE, None)
        self._refresh_from_store(apply_formatting=True)
        self.set_backup_opener(on_open_backup)
        hint = self.sizeHint().expandedTo(self.minimumSizeHint())
        self.resize(max(_DEF_W, hint.width()), max(_DEF_H, hint.height()))
        self._popup_filter = _PopupHwndFilter(self, self._notify_whitelisted_hwnds)
        self._popup_filter.attach()

    def _connect_signals(self) -> None:
        connect_panel_signals(
            self._panels,
            self._controller,
            lambda p: persist_engine_profile(self._store, self._controller, self._header, p),
            self._on_input_device_changed,
            self._on_refresh_devices_clicked,
        )
        self._header.alert_dismissed.connect(self._on_alert_dismissed)
        self._header.cpu_fallback_requested.connect(
            lambda: trigger_cpu_fallback(self._controller, self._header)
        )
        self._session_state_sig.connect(self._apply_session_state)
        self._mic_level_sig.connect(self._mic_panel.set_mic_level)
        self._cpu_lag_sig.connect(self._header.set_cpu_lag)
        self._undo_available_sig.connect(self._toolbar_panel.set_undo_available)
        self._formatting_changed_sig.connect(self._apply_formatting_changed)
        self._engine_status_sig.connect(self._header.set_engine_status)

    def _refresh_from_store(
        self, *, apply_formatting: bool = False, presets_override: list[LayoutPreset] | None = None
    ) -> None:
        self._last_mic_warning = _refresh_panels_from_store(
            (self._store, self._controller, self._panels),
            self._last_mic_warning,
            apply_formatting=apply_formatting,
            presets_override=presets_override,
        )

    def set_backup_opener(self, opener: Callable[[QtWidgets.QWidget], None] | None) -> None:
        """Attach or clear the Backup / Restore dialog opener callback."""
        self._on_open_backup = opener
        self.manage_backup_btn.setEnabled(opener is not None)
        self.manage_backup_btn.setToolTip(_BACKUP_TIP_ON if opener is not None else _BACKUP_TIP_OFF)

    def open_presets_dialog(self) -> None:
        """Open the modal legal layout presets management dialog."""
        dialog = PresetsDialog(self._store, self)
        dialog.presets_changed.connect(self._on_presets_changed)
        _run_modal_dialog(dialog, self._popup_filter)

    def open_glossary_dialog(self) -> None:
        """Open the modal bilingual legal glossary management dialog."""
        dialog = GlossaryDialog(self._store, self)
        dialog.glossary_changed.connect(self._on_glossary_changed)
        _run_modal_dialog(dialog, self._popup_filter)

    def open_backup_dialog(self) -> None:
        """Open the Backup / Restore dialog if an opener callback is wired."""
        if self._on_open_backup is not None:
            self._on_open_backup(self)
            self._refresh_from_store(apply_formatting=False)
            reload_controller_config(self._controller, self._header)
            self._popup_filter.schedule_flush()

    def _on_presets_changed(self, presets: list[LayoutPreset]) -> None:
        self._refresh_from_store(apply_formatting=False, presets_override=presets)
        reload_controller_config(self._controller, self._header)

    def _on_glossary_changed(self, glossary: list[GlossaryEntry]) -> None:
        self._preset_panel.set_glossary(glossary)
        reload_controller_config(self._controller, self._header)

    def _on_input_device_changed(self, device_name: object) -> None:
        seq_before = self._alert_seq
        ok = apply_input_device_selection(self._store, self._controller, self._panels, device_name)
        if not ok or self._alert_seq != seq_before:
            if ok:
                restore_saved_mic_selection(self._store, self._mic_panel, self._header)
            return
        self._last_mic_warning = clear_stale_mic_warning(self._header, self._last_mic_warning)

    def _on_refresh_devices_clicked(self) -> None:
        self._last_mic_warning = refresh_devices_from_store(
            self._store, self._controller, self._panels, self._last_mic_warning
        )

    def _on_alert_dismissed(self) -> None:
        self._last_mic_warning = None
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

    def on_engine_status(self, status: str) -> None:
        """Update the verified runtime accelerator badge cleanly on the UI thread."""
        self._engine_status_sig.emit(status)

    def _apply_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None:
        has_alert, self._last_mic_warning = _apply_session_to_panels(
            self._panels, state, alert, self._last_mic_warning
        )
        if has_alert:
            self._alert_seq += 1

    def _apply_formatting_changed(self, fmt: FormattingState, warning: str | None) -> None:
        _apply_formatting_to_panels(self._panels, fmt, warning)
