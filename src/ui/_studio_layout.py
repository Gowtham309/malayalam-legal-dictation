"""Layout and chrome builders for StudioMainWindow."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6 import QtWidgets
from PySide6.QtCore import Qt

from src.domain.constants import APP_DISPLAY_NAME
from src.domain.enums import AlertLevel
from src.domain.errors import DomainError
from src.domain.ports import DictationControllerPort
from src.ui.theme import apply_studio_theme, make_button
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget

_MIN_W, _MIN_H, _DEF_W, _DEF_H = 880, 620, 1020, 670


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
    try:
        devices = controller.list_input_devices()
    except DomainError as exc:
        mic_panel.set_input_devices([], selected_name)
        header.show_banner(exc.user_message, AlertLevel.WARNING.value)
        return None
    mic_panel.set_input_devices(devices, selected_name)
    if selected_name is not None and selected_name not in devices:
        msg = (
            f'Selected microphone "{selected_name}" is unavailable. '
            "Reconnect it or choose another microphone."
        )
        if warn_if_missing:
            header.show_banner(msg, AlertLevel.WARNING.value)
            return msg
    return None
