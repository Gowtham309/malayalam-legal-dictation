"""Modal dialog for creating, editing, deleting, and resetting legal layout presets."""

from __future__ import annotations

import uuid

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QListWidgetItem, QWidget

from src.domain.enums import Alignment
from src.domain.errors import DomainError, ValidationError
from src.domain.models import FormattingState, LayoutPreset
from src.domain.ports import ConfigStorePort
from src.ui.dialogs._common import (
    MAX_FONT_NAME_LEN,
    MAX_FONT_PT,
    MAX_LINE_SPACING,
    MAX_MARGIN_IN,
    MAX_PRESET_NAME_LEN,
    MIN_FONT_PT,
    MIN_LINE_SPACING,
    build_list_card,
    check_finite_bounds,
    clean_text_field,
    init_dialog_shell,
    normalize_key,
    show_dialog_banner,
)
from src.ui.dialogs._preset_form import (
    PresetFormWidgets,
    build_preset_form_panel,
    populate_preset_form,
)
from src.ui.theme import make_button

_DIALOG_MIN_WIDTH = 760
_DIALOG_MIN_HEIGHT = 500
_LIST_MIN_WIDTH = 240


def _coerce_alignment(raw: object) -> Alignment:
    if isinstance(raw, Alignment):
        return raw
    if isinstance(raw, str):
        try:
            return Alignment(raw)
        except ValueError:
            return Alignment.LEFT
    return Alignment.LEFT


def _build_formatting_state(form: PresetFormWidgets) -> FormattingState:
    ml_font = clean_text_field(
        form.ml_font_combo.currentText(), "Malayalam font", MAX_FONT_NAME_LEN
    )
    en_font = clean_text_field(form.en_font_combo.currentText(), "English font", MAX_FONT_NAME_LEN)
    size_pt = check_finite_bounds(form.font_size.value(), "Font size", MIN_FONT_PT, MAX_FONT_PT)
    alignment = _coerce_alignment(form.alignment_combo.currentData())
    return FormattingState(
        malayalam_font=ml_font,
        english_font=en_font,
        font_size_pt=size_pt,
        bold=form.bold_btn.isChecked(),
        italic=form.italic_btn.isChecked(),
        underline=form.underline_btn.isChecked(),
        alignment=alignment,
        heading_mode=form.heading_mode_btn.isChecked(),
    )


def _check_margin(value: float, label: str) -> float:
    return check_finite_bounds(value, label, 0.0, MAX_MARGIN_IN)


def build_validated_preset(
    form: PresetFormWidgets, editing_id: str | None, existing: list[LayoutPreset]
) -> LayoutPreset:
    """Validate form inputs and build a LayoutPreset, raising ValidationError on failure."""
    name = clean_text_field(
        form.name_input.text(), "Preset name", MAX_PRESET_NAME_LEN, require_key=True
    )
    target_key = normalize_key(name)
    for item in existing:
        if item.id != editing_id and normalize_key(item.name) == target_key:
            raise ValidationError(f"A layout preset matching '{name}' already exists.")
    current = next((p for p in existing if p.id == editing_id), None)
    spacing = check_finite_bounds(
        form.line_spacing.value(), "Line spacing", MIN_LINE_SPACING, MAX_LINE_SPACING
    )
    return LayoutPreset(
        id=editing_id or f"custom-preset-{uuid.uuid4().hex[:12]}",
        name=name,
        is_builtin=current.is_builtin if current else False,
        formatting=_build_formatting_state(form),
        margin_left_in=_check_margin(form.margin_left.value(), "Left margin"),
        margin_right_in=_check_margin(form.margin_right.value(), "Right margin"),
        margin_top_in=_check_margin(form.margin_top.value(), "Top margin"),
        margin_bottom_in=_check_margin(form.margin_bottom.value(), "Bottom margin"),
        line_spacing=spacing,
        heading_numbering_enabled=form.heading_numbering.isChecked(),
    )


class PresetsDialog(QDialog):
    """Manage built-in and custom court layout presets backed by ConfigStorePort."""

    presets_changed = Signal(list)

    def __init__(self, store: ConfigStorePort, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store
        _, presets, _, warnings = self._store.load_all()
        self._presets: list[LayoutPreset] = list(presets)
        self._editing_id: str | None = None

        self.validation_banner, columns = init_dialog_shell(
            self, "Manage Legal Layout Presets", _DIALOG_MIN_WIDTH, _DIALOG_MIN_HEIGHT
        )
        form_panel, self.form = build_preset_form_panel(self._on_save_clicked, self.accept)
        columns.addWidget(self._build_list_panel(), 1)
        columns.addWidget(form_panel, 2)
        self._refresh_list(select_id=self._presets[0].id if self._presets else None)
        if warnings:
            show_dialog_banner(self.validation_banner, warnings[0], "warning")

    def presets(self) -> list[LayoutPreset]:
        """Return the latest list of presets held by the dialog."""
        return list(self._presets)

    def _build_list_panel(self) -> QFrame:
        panel, layout, self.preset_list = build_list_card(
            "Layout Presets", "Built-in & Custom", _LIST_MIN_WIDTH, "presets_list"
        )
        self.preset_list.currentItemChanged.connect(self._on_selection_changed)

        actions = QHBoxLayout()
        self.new_btn = make_button("+ New Preset", "new_preset_button", "secondary")
        self.new_btn.clicked.connect(self._on_new_clicked)
        self.delete_reset_btn = make_button("Delete", "delete_reset_preset_button", "default")
        self.delete_reset_btn.clicked.connect(self._on_delete_or_reset_clicked)
        actions.addWidget(self.new_btn)
        actions.addWidget(self.delete_reset_btn)
        layout.addLayout(actions)
        return panel

    def _refresh_list(self, select_id: str | None) -> None:
        self.preset_list.blockSignals(True)
        try:
            self.preset_list.clear()
            selected_row = 0 if self._presets else -1
            for idx, preset in enumerate(self._presets):
                tag = "Built-in" if preset.is_builtin else "Custom"
                item = QListWidgetItem(f"{preset.name}  [{tag}]")
                item.setData(Qt.ItemDataRole.UserRole, preset.id)
                self.preset_list.addItem(item)
                if preset.id == select_id:
                    selected_row = idx
            if selected_row >= 0:
                self.preset_list.setCurrentRow(selected_row)
        finally:
            self.preset_list.blockSignals(False)
        self._on_selection_changed(self.preset_list.currentItem(), None)

    def _on_selection_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        preset_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        preset = next((p for p in self._presets if p.id == preset_id), None)
        self._editing_id = preset.id if preset else None
        is_builtin = bool(preset and preset.is_builtin)
        self.delete_reset_btn.setText("Reset Built-in" if is_builtin else "Delete")
        self.delete_reset_btn.setEnabled(preset is not None)
        populate_preset_form(self.form, preset)

    def _on_new_clicked(self) -> None:
        self.validation_banner.hide()
        self.preset_list.blockSignals(True)
        self.preset_list.clearSelection()
        self.preset_list.setCurrentRow(-1)
        self.preset_list.blockSignals(False)
        self._on_selection_changed(None, None)
        self.form.name_input.setFocus()

    def _on_save_clicked(self) -> None:
        try:
            candidate = build_validated_preset(self.form, self._editing_id, self._presets)
            updated = self._store.upsert_preset(candidate)
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return
        self._presets = list(updated)
        self._refresh_list(select_id=candidate.id)
        self.presets_changed.emit(list(self._presets))
        show_dialog_banner(self.validation_banner, f"Saved preset '{candidate.name}'.", "info")

    def _on_delete_or_reset_clicked(self) -> None:
        if not self._editing_id:
            return
        current = next((p for p in self._presets if p.id == self._editing_id), None)
        try:
            updated = self._store.delete_or_reset_preset(self._editing_id)
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return
        was_builtin = bool(current and current.is_builtin)
        self._presets = list(updated)
        self._refresh_list(select_id=self._editing_id if was_builtin else None)
        self.presets_changed.emit(list(self._presets))
        msg = "Built-in preset reset to defaults." if was_builtin else "Custom preset deleted."
        show_dialog_banner(self.validation_banner, msg, "info")
