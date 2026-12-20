"""Layout and chrome builders for StudioMainWindow."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6 import QtWidgets
from PySide6.QtCore import Qt

from src.domain.constants import APP_DISPLAY_NAME
from src.domain.enums import AlertLevel, EngineProfile
from src.domain.errors import DomainError
from src.domain.models import AppSettings, LayoutPreset
from src.domain.ports import ConfigStorePort, DictationControllerPort
from src.ui.theme import apply_studio_theme, make_button
from src.ui.widgets._session_parts import normalize_device_name
from src.ui.widgets.formatting_bar import FormattingPanel, PresetGlossaryPanel
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.ui.widgets.toolbar_panel import CommandToolbarPanel

_MIN_W, _MIN_H, _DEF_W, _DEF_H = 880, 620, 1020, 670


@dataclass(frozen=True, slots=True)
class StudioPanels:
    """Bundled child panels owned by StudioMainWindow."""

    header: SessionHeaderWidget
    mic: LiveMicPanel
    toolbar: CommandToolbarPanel
    fmt: FormattingPanel
    preset: PresetGlossaryPanel


def build_studio_panels() -> StudioPanels:
    """Instantiate the five primary Studio child panels."""
    return StudioPanels(
        header=SessionHeaderWidget(),
        mic=LiveMicPanel(),
        toolbar=CommandToolbarPanel(),
        fmt=FormattingPanel(),
        preset=PresetGlossaryPanel(),
    )


def build_manage_bar(
    on_presets: Callable[[], None],
    on_glossary: Callable[[], None],
    on_backup: Callable[[], None],
) -> tuple[QtWidgets.QFrame, list[QtWidgets.QPushButton]]:
    """Build the bottom configuration management bar for presets, glossary, and backup."""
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


def setup_studio_chrome(
    window: QtWidgets.QMainWindow,
    header: QtWidgets.QWidget,
    cols: tuple[Sequence[QtWidgets.QWidget], ...],
    manage_bar: QtWidgets.QWidget,
) -> None:
    """Configure StudioMainWindow title, theme, non-activating flag, and two-column layout."""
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


def sync_input_devices(
    controller: DictationControllerPort,
    mic_panel: LiveMicPanel,
    header: SessionHeaderWidget,
    selected_name: str | None,
    *,
    warn_if_missing: bool = True,
) -> str | None:
    """Query OS input devices via controller, populate combo, and alert if saved mic is missing."""
    normalized_selected = normalize_device_name(selected_name)
    try:
        raw_devices = controller.list_input_devices()
    except DomainError as exc:
        mic_panel.set_input_devices([], normalized_selected)
        header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return None
    devices = [d for item in raw_devices if (d := normalize_device_name(item)) is not None]
    mic_panel.set_input_devices(devices, normalized_selected)
    if normalized_selected is not None and normalized_selected not in devices:
        msg = (
            f'Selected microphone "{normalized_selected}" is unavailable. '
            "Reconnect it or choose another microphone."
        )
        if warn_if_missing:
            header.show_banner(msg, AlertLevel.WARNING.value)
            return msg
    return None


def clear_stale_mic_warning(header: SessionHeaderWidget, last_warning: str | None) -> str | None:
    """Clear the header banner only if it still displays the previous missing-mic warning."""
    if last_warning is not None and header.safety_banner.text() == last_warning:
        header.clear_safety_alert()
        return None
    return last_warning


def sync_and_track_devices(
    controller: DictationControllerPort,
    panels: StudioPanels,
    selected_name: str | None,
    last_warning: str | None,
    *,
    warn_if_missing: bool = True,
) -> str | None:
    """Sync OS input devices, display warning if missing, and clear stale mic warnings."""
    new_warning = sync_input_devices(
        controller, panels.mic, panels.header, selected_name, warn_if_missing=warn_if_missing
    )
    if new_warning is None:
        clear_stale_mic_warning(panels.header, last_warning)
    return new_warning


def refresh_devices_from_store(
    store: ConfigStorePort,
    controller: DictationControllerPort,
    panels: StudioPanels,
    last_warning: str | None,
) -> str | None:
    """Reload saved input_device_name from store and refresh OS device choices."""
    try:
        settings, _, _, _ = store.load_all()
    except DomainError as exc:
        panels.header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return last_warning
    return sync_and_track_devices(
        controller, panels, settings.input_device_name, last_warning, warn_if_missing=True
    )


def apply_input_device_selection(
    store: ConfigStorePort,
    controller: DictationControllerPort,
    panels: StudioPanels,
    device_name: object,
) -> bool:
    """Select mic via controller; revert combo from store when controller raises."""
    selected = normalize_device_name(device_name if isinstance(device_name, str) else None)
    try:
        controller.select_input_device(selected)
    except DomainError as exc:
        panels.header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        restore_saved_mic_selection(store, panels.mic, panels.header)
        return False
    return True


def trigger_cpu_fallback(controller: DictationControllerPort, header: SessionHeaderWidget) -> None:
    """Invoke controller.fallback_to_cpu() when present and surface any domain error."""
    fallback_fn = getattr(controller, "fallback_to_cpu", None)
    if not callable(fallback_fn):
        return
    try:
        fallback_fn()
    except DomainError as exc:
        header.show_banner(exc.user_message, AlertLevel.ERROR.value)


def reload_controller_config(
    controller: DictationControllerPort, header: SessionHeaderWidget
) -> None:
    """Invoke controller.reload_config() when present and display any returned warning."""
    reload_fn = getattr(controller, "reload_config", None)
    if not callable(reload_fn):
        return
    try:
        warnings = reload_fn()
    except DomainError as exc:
        header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return
    if isinstance(warnings, list) and warnings and isinstance(warnings[0], str):
        header.show_banner(warnings[0], AlertLevel.WARNING.value)


def persist_engine_profile(
    store: ConfigStorePort,
    controller: DictationControllerPort,
    header: SessionHeaderWidget,
    profile: EngineProfile,
) -> None:
    """Save an updated EngineProfile and reload controller configuration."""
    try:
        settings, _, _, _ = store.load_all()
        if settings.engine_profile != profile:
            store.save_settings(settings.model_copy(update={"engine_profile": profile}))
    except DomainError as exc:
        header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return
    reload_controller_config(controller, header)


def restore_saved_mic_selection(
    store: ConfigStorePort,
    mic_panel: LiveMicPanel,
    header: SessionHeaderWidget,
    *,
    show_error: bool = False,
) -> None:
    """Sync the microphone combo back to the persisted store setting without clearing banners."""
    try:
        settings, _, _, _ = store.load_all()
    except DomainError as exc:
        if show_error:
            header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return
    mic_panel.set_selected_input_device(settings.input_device_name)


def connect_panel_signals(
    panels: StudioPanels,
    controller: DictationControllerPort,
    on_profile: Callable[[EngineProfile], None],
    on_device: Callable[[object], None],
    on_refresh: Callable[[], None],
) -> None:
    """Wire child panel signals to the controller and StudioMainWindow handlers."""
    panels.mic.start_clicked.connect(controller.start_or_resume)
    panels.mic.pause_clicked.connect(controller.pause)
    panels.mic.stop_clicked.connect(controller.stop)
    panels.mic.engine_profile_changed.connect(on_profile)
    panels.mic.input_device_changed.connect(on_device)
    panels.mic.refresh_devices_clicked.connect(on_refresh)
    panels.toolbar.command_triggered.connect(controller.trigger_command)
    panels.toolbar.undo_clicked.connect(controller.undo_last_phrase)
    panels.fmt.formatting_changed.connect(controller.update_formatting)
    panels.preset.apply_preset_requested.connect(controller.apply_preset)


def refresh_store_and_devices(
    store: ConfigStorePort,
    controller: DictationControllerPort,
    panels: StudioPanels,
    last_warning: str | None,
    presets_override: list[LayoutPreset] | None = None,
) -> tuple[AppSettings, list[str], str | None] | None:
    """Load store, populate panels, and sync OS input microphones."""
    try:
        settings, loaded_presets, glossary, warnings = store.load_all()
    except DomainError as exc:
        panels.header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return None
    presets = loaded_presets if presets_override is None else presets_override
    cur = panels.preset.preset_combo.currentData()
    valid = isinstance(cur, str) and any(p.id == cur for p in presets)
    panels.preset.set_presets(presets, cur if valid else settings.active_preset_id)
    panels.preset.set_glossary(glossary)
    panels.mic.set_engine_profile(settings.engine_profile)
    new_warning = sync_and_track_devices(
        controller, panels, settings.input_device_name, last_warning, warn_if_missing=not warnings
    )
    return settings, warnings, new_warning
