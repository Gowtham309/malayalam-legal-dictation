"""Form widgets and validation helpers for PresetsDialog."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.domain.constants import (
    DEFAULT_ENGLISH_FONT,
    DEFAULT_MALAYALAM_FONT,
    FALLBACK_ENGLISH_FONT,
    FALLBACK_MALAYALAM_FONT,
)
from src.domain.enums import Alignment
from src.domain.models import FormattingState, LayoutPreset
from src.ui.dialogs._common import (
    MAX_FONT_PT,
    MAX_LINE_SPACING,
    MAX_MARGIN_IN,
    MIN_FONT_PT,
    MIN_LINE_SPACING,
    build_footer_row,
    make_spinbox,
)
from src.ui.theme import (
    ensure_combo_text,
    init_panel,
    make_badge,
    make_button,
    set_variant,
    unique_fonts,
)

_ALIGNMENT_OPTIONS: tuple[tuple[Alignment, str], ...] = (
    (Alignment.LEFT, "Left"),
    (Alignment.CENTER, "Center"),
    (Alignment.RIGHT, "Right"),
    (Alignment.JUSTIFY, "Justify"),
)


@dataclass(frozen=True, slots=True)
class PresetFormWidgets:
    """Widget references owned by the preset editor panel."""

    name_input: QLineEdit
    kind_badge: QLabel
    margin_left: QDoubleSpinBox
    margin_right: QDoubleSpinBox
    margin_top: QDoubleSpinBox
    margin_bottom: QDoubleSpinBox
    line_spacing: QDoubleSpinBox
    heading_numbering: QCheckBox
    ml_font_combo: QComboBox
    en_font_combo: QComboBox
    font_size: QDoubleSpinBox
    bold_btn: QPushButton
    italic_btn: QPushButton
    underline_btn: QPushButton
    heading_mode_btn: QPushButton
    alignment_combo: QComboBox
    save_btn: QPushButton
    close_btn: QPushButton


def _build_margin_grid(
    layout: QVBoxLayout,
) -> tuple[
    QDoubleSpinBox, QDoubleSpinBox, QDoubleSpinBox, QDoubleSpinBox, QDoubleSpinBox, QCheckBox
]:
    grid = QGridLayout()
    grid.setSpacing(6)
    left = make_spinbox(0.0, MAX_MARGIN_IN, 0.25, " in")
    right = make_spinbox(0.0, MAX_MARGIN_IN, 0.25, " in")
    top = make_spinbox(0.0, MAX_MARGIN_IN, 0.25, " in")
    bottom = make_spinbox(0.0, MAX_MARGIN_IN, 0.25, " in")
    spacing = make_spinbox(MIN_LINE_SPACING, MAX_LINE_SPACING, 0.15, " x")
    numbering = QCheckBox("Numbered Headings")
    numbering.setObjectName("heading_numbering_check")

    fields: tuple[tuple[str, QWidget, int, int], ...] = (
        ("Left Margin", left, 0, 0),
        ("Right Margin", right, 0, 1),
        ("Top Margin", top, 0, 2),
        ("Bottom Margin", bottom, 2, 0),
        ("Line Spacing", spacing, 2, 1),
    )
    for label, widget, row, col in fields:
        grid.addWidget(QLabel(label), row, col)
        grid.addWidget(widget, row + 1, col)
    grid.addWidget(numbering, 3, 2)
    layout.addLayout(grid)
    return left, right, top, bottom, spacing, numbering


def _make_font_combo(
    obj_name: str, preferred: list[str], system: QFontDatabase.WritingSystem
) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(obj_name)
    combo.addItems(unique_fonts(preferred, QFontDatabase.families(system)))
    return combo


def _build_font_grid(layout: QVBoxLayout) -> tuple[QComboBox, QComboBox, QDoubleSpinBox]:
    grid = QGridLayout()
    grid.setSpacing(6)
    ml_combo = _make_font_combo(
        "preset_ml_font_combo",
        [DEFAULT_MALAYALAM_FONT, FALLBACK_MALAYALAM_FONT, "Rachana", "Meera"],
        QFontDatabase.WritingSystem.Malayalam,
    )
    en_combo = _make_font_combo(
        "preset_en_font_combo",
        [DEFAULT_ENGLISH_FONT, FALLBACK_ENGLISH_FONT, "Arial", "Georgia"],
        QFontDatabase.WritingSystem.Latin,
    )
    size_spin = make_spinbox(MIN_FONT_PT, MAX_FONT_PT, 1.0, " pt", decimals=1)
    for col, (lbl, widget) in enumerate(
        (("Malayalam Font", ml_combo), ("English Font", en_combo), ("Font Size", size_spin))
    ):
        grid.addWidget(QLabel(lbl), 0, col)
        grid.addWidget(widget, 1, col)
    layout.addLayout(grid)
    return ml_combo, en_combo, size_spin


def _build_style_row(
    layout: QVBoxLayout,
) -> tuple[QPushButton, QPushButton, QPushButton, QPushButton, QComboBox]:
    row = QHBoxLayout()
    row.setSpacing(6)
    bold_btn = make_button("B", "preset_bold_button", "default", True)
    italic_btn = make_button("I", "preset_italic_button", "default", True)
    underline_btn = make_button("U", "preset_underline_button", "default", True)
    heading_btn = make_button("Heading", "preset_heading_button", "default", True)
    align_combo = QComboBox()
    align_combo.setObjectName("preset_alignment_combo")
    for align, label in _ALIGNMENT_OPTIONS:
        align_combo.addItem(label, align.value)

    row.addWidget(QLabel("Styles"))
    for btn in (bold_btn, italic_btn, underline_btn, heading_btn):
        row.addWidget(btn)
    row.addSpacing(8)
    row.addWidget(QLabel("Alignment"))
    row.addWidget(align_combo)
    row.addStretch(1)
    layout.addLayout(row)
    return bold_btn, italic_btn, underline_btn, heading_btn, align_combo


def _build_name_row(layout: QVBoxLayout) -> tuple[QLineEdit, QLabel]:
    row = QHBoxLayout()
    name_input = QLineEdit()
    name_input.setObjectName("preset_name_input")
    name_input.setPlaceholderText("e.g. Writ Petition (Kerala HC)")
    kind_badge = make_badge("New", "preset_kind_badge", "outline")
    row.addWidget(QLabel("Preset Name"))
    row.addWidget(name_input, 1)
    row.addWidget(kind_badge)
    layout.addLayout(row)
    return name_input, kind_badge


def build_preset_form_panel(
    on_save: Callable[[], None], on_close: Callable[[], None]
) -> tuple[QFrame, PresetFormWidgets]:
    """Build the preset editor form QFrame and return all widget references."""
    panel = QFrame()
    layout = init_panel(panel, "Preset Configuration", "Margins · Fonts · Styles")
    name_input, kind_badge = _build_name_row(layout)
    left, right, top, bottom, spacing, numbering = _build_margin_grid(layout)
    ml_combo, en_combo, size_spin = _build_font_grid(layout)
    bold_btn, italic_btn, underline_btn, heading_btn, align_combo = _build_style_row(layout)
    layout.addStretch(1)
    footer, save_btn, close_btn = build_footer_row(
        "Save Preset", "save_preset_button", "close_presets_button", on_save, on_close
    )
    layout.addLayout(footer)
    widgets = PresetFormWidgets(
        name_input,
        kind_badge,
        left,
        right,
        top,
        bottom,
        spacing,
        numbering,
        ml_combo,
        en_combo,
        size_spin,
        bold_btn,
        italic_btn,
        underline_btn,
        heading_btn,
        align_combo,
        save_btn,
        close_btn,
    )
    return panel, widgets


def populate_preset_form(form: PresetFormWidgets, preset: LayoutPreset | None) -> None:
    """Populate preset editor widgets from a LayoutPreset (or defaults for new)."""
    target = preset or LayoutPreset(id="", name="", formatting=FormattingState())
    is_builtin = bool(preset and preset.is_builtin)
    form.kind_badge.setText("New" if preset is None else ("Built-in" if is_builtin else "Custom"))
    set_variant(form.kind_badge, "solid" if is_builtin else "outline")

    fmt = target.formatting
    form.name_input.setText(target.name)
    form.margin_left.setValue(target.margin_left_in)
    form.margin_right.setValue(target.margin_right_in)
    form.margin_top.setValue(target.margin_top_in)
    form.margin_bottom.setValue(target.margin_bottom_in)
    form.line_spacing.setValue(target.line_spacing)
    form.heading_numbering.setChecked(target.heading_numbering_enabled)
    ensure_combo_text(form.ml_font_combo, fmt.malayalam_font)
    ensure_combo_text(form.en_font_combo, fmt.english_font)
    form.font_size.setValue(fmt.font_size_pt)
    form.bold_btn.setChecked(fmt.bold)
    form.italic_btn.setChecked(fmt.italic)
    form.underline_btn.setChecked(fmt.underline)
    form.heading_mode_btn.setChecked(fmt.heading_mode)
    form.alignment_combo.setCurrentIndex(max(form.alignment_combo.findData(fmt.alignment.value), 0))
