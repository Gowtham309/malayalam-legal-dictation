"""Studio visual theme tokens, QSS stylesheet, and themed widget primitives."""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

STUDIO_QSS = """
QMainWindow, QDialog, QWidget#studio_central {
    background-color: #eef1f5; color: #111827; font-size: 12px;
    font-family: "Segoe UI", "Noto Sans Malayalam", "Nirmala UI", sans-serif;
}
QLabel { color: #111827; }
QFrame#studio_header, QFrame#studio_panel {
    background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 6px;
}
QLabel#app_title { font-size: 16px; font-weight: 700; color: #0f172a; }
QLabel#app_subtitle, QLabel#panel_subtitle, QLabel#muted_note { font-size: 11px; color: #475569; }
QLabel#panel_title { font-size: 12px; font-weight: 700; color: #0f172a; text-transform: uppercase; }
QFrame#panel_divider { background-color: #e2e8f0; max-height: 1px; min-height: 1px; }
QLabel[badge="true"] {
    padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 700;
    border: 1px solid #94a3b8; background-color: #f8fafc; color: #0f172a;
}
QLabel[badge="true"][variant="solid"] {
    background-color: #1e293b; border-color: #0f172a; color: #ffffff;
}
QLabel[badge="true"][variant="offline"] {
    background-color: #ecfdf5; border-color: #059669; color: #065f46;
}
QLabel[badge="true"][variant="listening"] {
    background-color: #dbeafe; border-color: #2563eb; color: #1e3a8a;
}
QLabel[badge="true"][variant="warning"] {
    background-color: #fef3c7; border-color: #d97706; color: #92400e;
}
QLabel[badge="true"][variant="error"] {
    background-color: #fee2e2; border-color: #dc2626; color: #991b1b;
}
QLabel#safety_banner {
    padding: 6px 10px; border-radius: 4px; font-size: 12px; font-weight: 600;
    border: 1px solid #94a3b8; background-color: #f1f5f9; color: #0f172a;
}
QLabel#safety_banner[variant="info"] {
    background-color: #eff6ff; border-color: #3b82f6; color: #1e40af;
}
QLabel#safety_banner[variant="warning"] {
    background-color: #fffbeb; border-color: #d97706; color: #92400e;
}
QLabel#safety_banner[variant="error"] {
    background-color: #fef2f2; border-color: #dc2626; color: #991b1b;
}
QPushButton {
    background-color: #ffffff; color: #111827; border: 1px solid #94a3b8; border-radius: 4px;
    padding: 4px 10px; min-height: 24px; font-size: 12px; font-weight: 600;
}
QPushButton:hover:enabled { background-color: #f1f5f9; border-color: #475569; }
QPushButton[variant="primary"] {
    background-color: #0f172a; color: #ffffff; border-color: #0f172a;
}
QPushButton[variant="primary"]:hover:enabled { background-color: #1e293b; }
QPushButton[variant="primary"]:disabled {
    background-color: #cbd5e1; color: #64748b; border-color: #cbd5e1;
}
QPushButton[variant="secondary"] {
    background-color: #e2e8f0; color: #0f172a; border-color: #94a3b8;
}
QPushButton:disabled, QPushButton[variant="secondary"]:disabled {
    background-color: #f1f5f9; color: #94a3b8; border-color: #cbd5e1;
}
QPushButton:checked { background-color: #1e293b; color: #ffffff; border-color: #0f172a; }
QComboBox {
    background-color: #ffffff; color: #111827; border: 1px solid #94a3b8;
    border-radius: 4px; padding: 4px 8px; min-height: 24px;
}
QComboBox QAbstractItemView {
    background-color: #ffffff; color: #111827; border: 1px solid #94a3b8;
    selection-background-color: #1e293b; selection-color: #ffffff; outline: 0px;
}
QListView, QListWidget, QTableWidget {
    background-color: #ffffff; color: #111827; alternate-background-color: #f8fafc;
    border: 1px solid #94a3b8; border-radius: 4px;
    selection-background-color: #1e293b; selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #f8fafc; color: #111827; border: 1px solid #94a3b8;
    padding: 4px 6px; font-weight: 600;
}
QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {
    background-color: #ffffff; color: #111827; border: 1px solid #94a3b8; border-radius: 4px;
    padding: 4px 8px; selection-background-color: #1e293b; selection-color: #ffffff;
}
QCheckBox { color: #111827; spacing: 6px; }
QToolTip {
    background-color: #f8fafc; color: #111827; border: 1px solid #94a3b8; padding: 3px 6px;
}
QProgressBar#mic_level_bar {
    border: 1px solid #94a3b8; border-radius: 4px; background-color: #f8fafc;
    height: 12px; text-align: center;
}
QProgressBar#mic_level_bar::chunk { background-color: #0f766e; border-radius: 3px; }
QFrame#summary_box {
    background-color: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px;
}
"""

_FALLBACK_WIN_FONTS: tuple[str, ...] = (
    "segoeui.ttf",
    "segoeuib.ttf",
    "Nirmala.ttc",
    "NirmalaB.ttf",
)
_LIGHT_PALETTE_ROLES: tuple[tuple[QPalette.ColorRole, str], ...] = (
    (QPalette.ColorRole.Window, "#eef1f5"),
    (QPalette.ColorRole.WindowText, "#111827"),
    (QPalette.ColorRole.Base, "#ffffff"),
    (QPalette.ColorRole.AlternateBase, "#f8fafc"),
    (QPalette.ColorRole.ToolTipBase, "#f8fafc"),
    (QPalette.ColorRole.ToolTipText, "#111827"),
    (QPalette.ColorRole.Text, "#111827"),
    (QPalette.ColorRole.Button, "#ffffff"),
    (QPalette.ColorRole.ButtonText, "#111827"),
    (QPalette.ColorRole.BrightText, "#ffffff"),
    (QPalette.ColorRole.Highlight, "#1e293b"),
    (QPalette.ColorRole.HighlightedText, "#ffffff"),
    (QPalette.ColorRole.PlaceholderText, "#64748b"),
)


def ensure_offscreen_fonts() -> None:
    """Load core Windows fonts into QFontDatabase when running offscreen."""
    if sys.platform != "win32" or QFontDatabase.families():
        return
    fonts_dir = Path("C:/Windows/Fonts")
    for name in _FALLBACK_WIN_FONTS:
        candidate = fonts_dir / name
        if candidate.is_file():
            QFontDatabase.addApplicationFont(str(candidate))


def _build_light_palette() -> QPalette:
    palette = QPalette()
    active_groups = (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    )
    for role, hex_color in _LIGHT_PALETTE_ROLES:
        color = QColor(hex_color)
        for group in active_groups:
            palette.setColor(group, role, color)
    muted = QColor("#94a3b8")
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, muted)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, muted)
    return palette


def _apply_light_palette(widget: QWidget) -> None:
    palette = _build_light_palette()
    app = QApplication.instance()
    if isinstance(app, QApplication):
        style = app.style()
        if style is None or style.objectName().lower() != "fusion":
            app.setStyle("Fusion")
        hints = app.styleHints()
        if hints is not None:
            hints.setColorScheme(Qt.ColorScheme.Light)
        app.setPalette(palette)
    widget.setPalette(palette)


def apply_studio_theme(widget: QWidget) -> None:
    """Apply the light palette and compact high-contrast Studio QSS to a widget."""
    ensure_offscreen_fonts()
    _apply_light_palette(widget)
    widget.setStyleSheet(STUDIO_QSS)


def repolish_widget(widget: QWidget) -> None:
    """Refresh QSS styling after dynamic property updates."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


def set_variant(widget: QWidget, variant: str) -> None:
    """Set dynamic QSS variant property and refresh widget appearance."""
    widget.setProperty("variant", variant)
    repolish_widget(widget)


def make_badge(text: str, object_name: str, variant: str = "outline") -> QLabel:
    """Create a compact status badge QLabel."""
    label = QLabel(text)
    label.setObjectName(object_name)
    label.setProperty("badge", True)
    label.setProperty("variant", variant)
    return label


def make_button(
    text: str,
    object_name: str = "",
    variant: str = "default",
    checkable: bool = False,
) -> QPushButton:
    """Create a themed non-focus-stealing push button."""
    button = QPushButton(text)
    if object_name:
        button.setObjectName(object_name)
    button.setProperty("variant", variant)
    button.setCheckable(checkable)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return button


def init_panel(frame: QFrame, title: str, subtitle: str = "") -> QVBoxLayout:
    """Initialize a titled card QFrame and return its body layout."""
    frame.setObjectName("studio_panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(10, 8, 10, 10)
    layout.setSpacing(8)

    header = QHBoxLayout()
    header.setSpacing(6)
    title_label = QLabel(title)
    title_label.setObjectName("panel_title")
    header.addWidget(title_label)
    header.addStretch(1)
    if subtitle:
        sub_label = QLabel(subtitle)
        sub_label.setObjectName("panel_subtitle")
        header.addWidget(sub_label)
    layout.addLayout(header)

    divider = QFrame()
    divider.setObjectName("panel_divider")
    layout.addWidget(divider)
    return layout


_LEGACY_FONT_PREFIXES: tuple[str, ...] = ("ML-TT", "FML-", "MLW-TT", "KARTHIKA-ML")


def is_unicode_font_name(name: str) -> bool:
    """Return True if a font family name is non-empty and not a legacy ASCII/ML-TT font."""
    upper = name.strip().upper()
    return bool(upper) and not upper.startswith(_LEGACY_FONT_PREFIXES)


def unique_fonts(preferred: list[str], discovered: list[str]) -> list[str]:
    """Return deduplicated Unicode font family names with preferred choices first."""
    seen: set[str] = set()
    items: list[str] = []
    for name in [*preferred, *sorted(discovered)]:
        cleaned = name.strip()
        if is_unicode_font_name(cleaned) and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return items


def ensure_combo_text(combo: QComboBox, value: str) -> None:
    """Select value in combo, inserting it first if missing."""
    idx = combo.findText(value)
    if idx < 0:
        combo.addItem(value)
        idx = combo.findText(value)
    combo.setCurrentIndex(idx)
