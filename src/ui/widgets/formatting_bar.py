"""Unicode font, style, alignment, and legal layout preset/glossary summary panels."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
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
from src.domain.models import FormattingState, GlossaryEntry, LayoutPreset
from src.ui.theme import ensure_offscreen_fonts, init_panel, make_button

_GLOSSARY_PREVIEW_COUNT = 5
_FONT_SIZE_CHOICES: tuple[float, ...] = (10.0, 11.0, 12.0, 13.0, 14.0, 16.0, 18.0)
_LEGACY_FONT_PREFIXES: tuple[str, ...] = ("ML-TT", "FML-", "MLW-TT", "KARTHIKA-ML")

_ALIGNMENT_SPECS: tuple[tuple[Alignment, str], ...] = (
    (Alignment.LEFT, "Left"),
    (Alignment.CENTER, "Center"),
    (Alignment.RIGHT, "Right"),
    (Alignment.JUSTIFY, "Justify"),
)


def _is_unicode_font_name(name: str) -> bool:
    upper = name.strip().upper()
    return bool(upper) and not upper.startswith(_LEGACY_FONT_PREFIXES)


def _format_font_size(size_pt: float) -> str:
    return f"{float(size_pt):g} pt"


def _unique_fonts(preferred: list[str], discovered: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for name in [*preferred, *sorted(discovered)]:
        cleaned = name.strip()
        if _is_unicode_font_name(cleaned) and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _ensure_combo_value(combo: QComboBox, value: str) -> None:
    idx = combo.findText(value)
    if idx < 0:
        combo.addItem(value)
        idx = combo.findText(value)
    combo.setCurrentIndex(idx)


class FormattingPanel(QFrame):
    """Unicode font, size, B/I/U, and paragraph alignment controls."""

    formatting_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        ensure_offscreen_fonts()
        self._formatting = FormattingState()
        self._syncing = False
        layout = init_panel(self, "3. Unicode Fonts, Size & Styles", "Unicode fonts only")

        self.ml_font_combo, self.en_font_combo, self.size_combo = self._build_font_row(layout)
        self.align_group = QButtonGroup(self)
        self.align_group.setExclusive(True)
        self.bold_btn, self.italic_btn, self.underline_btn, self.align_buttons = (
            self._build_style_row(layout)
        )
        self.apply_formatting(self._formatting)

    def _build_font_row(self, layout: QVBoxLayout) -> tuple[QComboBox, QComboBox, QComboBox]:
        grid = QGridLayout()
        grid.setSpacing(6)
        ml_combo = QComboBox()
        ml_combo.setObjectName("ml_font_combo")
        ml_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        ml_combo.addItems(
            _unique_fonts(
                [DEFAULT_MALAYALAM_FONT, FALLBACK_MALAYALAM_FONT, "Rachana", "Meera"],
                QFontDatabase.families(QFontDatabase.WritingSystem.Malayalam),
            )
        )
        en_combo = QComboBox()
        en_combo.setObjectName("en_font_combo")
        en_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        en_combo.addItems(
            _unique_fonts(
                [DEFAULT_ENGLISH_FONT, FALLBACK_ENGLISH_FONT, "Arial", "Georgia"],
                QFontDatabase.families(QFontDatabase.WritingSystem.Latin),
            )
        )
        size_combo = QComboBox()
        size_combo.setObjectName("font_size_combo")
        size_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for pt in _FONT_SIZE_CHOICES:
            size_combo.addItem(_format_font_size(pt), pt)

        grid.addWidget(QLabel("Malayalam Font"), 0, 0)
        grid.addWidget(QLabel("English Font"), 0, 1)
        grid.addWidget(QLabel("Size"), 0, 2)
        grid.addWidget(ml_combo, 1, 0)
        grid.addWidget(en_combo, 1, 1)
        grid.addWidget(size_combo, 1, 2)
        layout.addLayout(grid)

        ml_combo.currentIndexChanged.connect(self._emit_edited)
        en_combo.currentIndexChanged.connect(self._emit_edited)
        size_combo.currentIndexChanged.connect(self._emit_edited)
        return ml_combo, en_combo, size_combo

    def _build_style_row(
        self, layout: QVBoxLayout
    ) -> tuple[QPushButton, QPushButton, QPushButton, dict[Alignment, QPushButton]]:
        row = QHBoxLayout()
        bold_btn = make_button("B", "bold_button", "default", checkable=True)
        italic_btn = make_button("I", "italic_button", "default", checkable=True)
        underline_btn = make_button("U", "underline_button", "default", checkable=True)
        for btn in (bold_btn, italic_btn, underline_btn):
            btn.clicked.connect(self._emit_edited)
            row.addWidget(btn)
        row.addSpacing(8)

        align_buttons: dict[Alignment, QPushButton] = {}
        for align, text in _ALIGNMENT_SPECS:
            btn = make_button(text, f"align_{align.value}_button", "default", checkable=True)
            self.align_group.addButton(btn)
            btn.clicked.connect(lambda _checked=False, a=align: self._emit_alignment(a))
            align_buttons[align] = btn
            row.addWidget(btn)
        row.addStretch(1)
        layout.addLayout(row)
        return bold_btn, italic_btn, underline_btn, align_buttons

    def apply_formatting(self, fmt: FormattingState) -> None:
        """Sync UI formatting controls to the given FormattingState without emitting."""
        self._formatting = fmt
        self._syncing = True
        try:
            _ensure_combo_value(self.ml_font_combo, fmt.malayalam_font)
            _ensure_combo_value(self.en_font_combo, fmt.english_font)
            size_text = _format_font_size(fmt.font_size_pt)
            if self.size_combo.findText(size_text) < 0:
                self.size_combo.addItem(size_text, float(fmt.font_size_pt))
            _ensure_combo_value(self.size_combo, size_text)
            self.bold_btn.setChecked(fmt.bold)
            self.italic_btn.setChecked(fmt.italic)
            self.underline_btn.setChecked(fmt.underline)
            target_align_btn = self.align_buttons.get(fmt.alignment)
            if target_align_btn is not None:
                target_align_btn.setChecked(True)
        finally:
            self._syncing = False

    def _emit_edited(self) -> None:
        if self._syncing:
            return
        size_data = self.size_combo.currentData()
        font_size = (
            float(size_data)
            if isinstance(size_data, int | float)
            else self._formatting.font_size_pt
        )
        updated = self._formatting.model_copy(
            update={
                "malayalam_font": self.ml_font_combo.currentText(),
                "english_font": self.en_font_combo.currentText(),
                "font_size_pt": font_size,
                "bold": self.bold_btn.isChecked(),
                "italic": self.italic_btn.isChecked(),
                "underline": self.underline_btn.isChecked(),
            }
        )
        self._formatting = updated
        self.formatting_changed.emit(updated)

    def _emit_alignment(self, alignment: Alignment) -> None:
        if self._syncing:
            return
        updated = self._formatting.model_copy(update={"alignment": alignment})
        self._formatting = updated
        self.formatting_changed.emit(updated)


FormattingBar = FormattingPanel


class PresetGlossaryPanel(QFrame):
    """Legal layout preset picker and loaded local glossary summary."""

    apply_preset_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._presets: list[LayoutPreset] = []
        layout = init_panel(self, "4. Legal Presets & Glossary", "Local JSON · Zero transcripts")

        row = QHBoxLayout()
        self.preset_combo = QComboBox()
        self.preset_combo.setObjectName("preset_combo")
        self.preset_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preset_combo.currentIndexChanged.connect(self._refresh_summary)
        self.apply_btn = make_button("Apply to Word", "apply_preset_button", "primary")
        self.apply_btn.clicked.connect(self._emit_apply)
        row.addWidget(self.preset_combo, 1)
        row.addWidget(self.apply_btn)
        layout.addLayout(row)

        summary_box = QFrame()
        summary_box.setObjectName("summary_box")
        summary_layout = QVBoxLayout(summary_box)
        summary_layout.setContentsMargins(8, 6, 8, 6)
        summary_layout.setSpacing(4)
        self.preset_summary_label = QLabel("No presets loaded")
        self.preset_summary_label.setWordWrap(True)
        self.glossary_summary_label = QLabel("Glossary: 0 terms")
        self.glossary_summary_label.setObjectName("muted_note")
        self.glossary_summary_label.setWordWrap(True)
        summary_layout.addWidget(self.preset_summary_label)
        summary_layout.addWidget(self.glossary_summary_label)
        layout.addWidget(summary_box)

    def set_presets(self, presets: list[LayoutPreset], active_preset_id: str) -> None:
        """Populate available presets and select the active preset."""
        self._presets = list(presets)
        self.preset_combo.blockSignals(True)
        try:
            self.preset_combo.clear()
            for preset in self._presets:
                self.preset_combo.addItem(preset.name, preset.id)
            idx = self.preset_combo.findData(active_preset_id)
            if idx >= 0:
                self.preset_combo.setCurrentIndex(idx)
        finally:
            self.preset_combo.blockSignals(False)
        self._refresh_summary()

    def set_glossary(self, glossary: list[GlossaryEntry]) -> None:
        """Render count and preview of loaded bilingual legal glossary terms."""
        preview = ", ".join(entry.canonical for entry in glossary[:_GLOSSARY_PREVIEW_COUNT])
        suffix = f" ({preview})" if preview else ""
        self.glossary_summary_label.setText(f"Glossary loaded: {len(glossary)} legal terms{suffix}")

    def _emit_apply(self) -> None:
        preset_id = self.preset_combo.currentData()
        if isinstance(preset_id, str) and preset_id:
            self.apply_preset_requested.emit(preset_id)

    def _refresh_summary(self) -> None:
        preset_id = self.preset_combo.currentData()
        preset = next((p for p in self._presets if p.id == preset_id), None)
        if preset is None:
            self.preset_summary_label.setText("No preset selected")
            return
        fmt = preset.formatting
        self.preset_summary_label.setText(
            f'{preset.name} · Margins L:{preset.margin_left_in}" R:{preset.margin_right_in}" '
            f"· Spacing {preset.line_spacing}x · {fmt.malayalam_font} / {fmt.english_font} "
            f"{_format_font_size(fmt.font_size_pt)}"
        )
