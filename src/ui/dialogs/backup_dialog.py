"""Modal dialog for exporting and importing portable preset/glossary backups."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.domain.enums import ConflictChoice
from src.domain.errors import DomainError
from src.domain.models import ImportConflict, ImportPreview
from src.domain.ports import ConfigStorePort
from src.ui.dialogs._common import init_dialog_shell, show_dialog_banner
from src.ui.theme import init_panel, make_button

_DIALOG_MIN_WIDTH = 780
_DIALOG_MIN_HEIGHT = 540
_TABLE_ROW_HEIGHT = 36
_COL_KIND, _COL_NAME, _COL_EXISTING, _COL_INCOMING, _COL_ACTION = range(5)
_TABLE_HEADERS = ("Kind", "Name", "Existing", "Incoming", "Resolution")
_JSON_FILTER = "JSON Backup Files (*.json);;All Files (*)"
_EMPTY_PREVIEW_TEXT = "No backup file selected. Choose a backup file to preview changes."
_DONE_PREVIEW_TEXT = "Import complete. Select another backup file to preview."


def _format_summary(preview: ImportPreview, counts: tuple[int, int] | None = None) -> str:
    base = (
        f"New presets: {preview.new_presets} · "
        f"New glossary terms: {preview.new_glossary} · Conflicts: {len(preview.conflicts)}"
    )
    return base if counts is None else f"{base} · Update: {counts[0]} · Skip: {counts[1]}"


def _make_readonly_item(text: str, key: str | None = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
    item.setToolTip(text)
    if key is not None:
        item.setData(Qt.ItemDataRole.UserRole, key)
    return item


def _make_choice_combo() -> QComboBox:
    combo = QComboBox()
    combo.addItem("Update Existing", ConflictChoice.UPDATE.value)
    combo.addItem("Skip", ConflictChoice.SKIP.value)
    combo.setCurrentIndex(combo.findData(ConflictChoice.SKIP.value))
    return combo


def _build_conflicts_table() -> QTableWidget:
    table = QTableWidget(0, len(_TABLE_HEADERS))
    table.setObjectName("conflicts_table")
    table.setHorizontalHeaderLabels(list(_TABLE_HEADERS))
    table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    if (v_header := table.verticalHeader()) is not None:
        v_header.setVisible(False)
        v_header.setDefaultSectionSize(_TABLE_ROW_HEIGHT)
    if (h_header := table.horizontalHeader()) is not None:
        for col in (_COL_KIND, _COL_ACTION):
            h_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        for col in (_COL_NAME, _COL_EXISTING, _COL_INCOMING):
            h_header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
    table.hide()
    return table


def _build_export_card(on_export: Callable[[], None]) -> tuple[QFrame, QPushButton]:
    panel = QFrame()
    layout = init_panel(panel, "Export Local Setup", "Presets & Custom Glossary Only")
    note = QLabel(
        "Portable backups save your layout presets and custom glossary entries only. "
        "Zero dictated text, client names, or microphone audio are ever stored."
    )
    note.setObjectName("muted_note")
    note.setWordWrap(True)
    layout.addWidget(note)

    row = QHBoxLayout()
    row.addStretch(1)
    export_btn = make_button("Export Backup...", "export_backup_button", "secondary")
    export_btn.clicked.connect(on_export)
    row.addWidget(export_btn)
    layout.addLayout(row)
    return panel, export_btn


def _populate_conflict_row(
    table: QTableWidget, row_idx: int, conflict: ImportConflict
) -> QComboBox:
    kind_label = "Preset" if conflict.kind == "preset" else "Glossary"
    table.setItem(row_idx, _COL_KIND, _make_readonly_item(kind_label, conflict.key))
    table.setItem(row_idx, _COL_NAME, _make_readonly_item(conflict.name))
    table.setItem(row_idx, _COL_EXISTING, _make_readonly_item(conflict.existing))
    table.setItem(row_idx, _COL_INCOMING, _make_readonly_item(conflict.incoming))
    combo = _make_choice_combo()
    table.setCellWidget(row_idx, _COL_ACTION, combo)
    return combo


class BackupDialog(QDialog):
    """Modal dialog for exporting and importing portable preset/glossary backups."""

    backup_imported = Signal(list, list)

    def __init__(self, store: ConfigStorePort, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store
        self._preview: ImportPreview | None = None
        self._conflict_combos: dict[str, QComboBox] = {}

        self.validation_banner, columns = init_dialog_shell(
            self, "Backup & Restore Local Setup", _DIALOG_MIN_WIDTH, _DIALOG_MIN_HEIGHT
        )
        stack = QVBoxLayout()
        stack.setSpacing(10)
        export_card, self.export_btn = _build_export_card(self._on_export_clicked)
        stack.addWidget(export_card)
        stack.addWidget(self._build_import_card(), 1)
        columns.addLayout(stack, 1)

    def _build_import_card(self) -> QFrame:
        panel = QFrame()
        layout = init_panel(panel, "Import & Conflict Preview", "Merge or Resolve Collisions")

        select_row = QHBoxLayout()
        select_row.setSpacing(8)
        self.select_import_btn = make_button(
            "Select Backup File...", "select_import_button", "secondary"
        )
        self.select_import_btn.clicked.connect(self._on_select_import_clicked)
        self.preview_summary_label = QLabel(_EMPTY_PREVIEW_TEXT)
        self.preview_summary_label.setObjectName("preview_summary_label")
        self.preview_summary_label.setWordWrap(True)
        select_row.addWidget(self.select_import_btn)
        select_row.addWidget(self.preview_summary_label, 1)
        layout.addLayout(select_row)
        layout.addLayout(self._build_batch_row())
        self.conflicts_table = _build_conflicts_table()
        layout.addWidget(self.conflicts_table, 1)
        layout.addLayout(self._build_footer_row())
        return panel

    def _build_batch_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self.update_all_btn = make_button("Update All Existing", "update_all_button", "default")
        self.update_all_btn.clicked.connect(lambda: self._set_all_conflicts(ConflictChoice.UPDATE))
        self.skip_all_btn = make_button("Skip Conflicts", "skip_all_button", "default")
        self.skip_all_btn.clicked.connect(lambda: self._set_all_conflicts(ConflictChoice.SKIP))
        self.review_individually_btn = make_button(
            "Review Individually", "review_individually_button", "secondary", checkable=True
        )
        self.review_individually_btn.toggled.connect(self._on_review_toggled)
        for btn in (self.update_all_btn, self.skip_all_btn, self.review_individually_btn):
            btn.setEnabled(False)
            row.addWidget(btn)
        row.addStretch(1)
        return row

    def _build_footer_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addStretch(1)
        self.apply_import_btn = make_button("Apply Import", "apply_import_button", "primary")
        self.apply_import_btn.setEnabled(False)
        self.apply_import_btn.clicked.connect(self._on_apply_clicked)
        self.close_btn = make_button("Close", "close_backup_button", "default")
        self.close_btn.clicked.connect(self.accept)
        row.addWidget(self.apply_import_btn)
        row.addWidget(self.close_btn)
        return row

    def export_to_path(self, path: Path) -> bool:
        """Export presets and glossary backup to path; returns False on DomainError."""
        try:
            self._store.export_backup(path)
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return False
        msg = f"Backup exported to '{path.name}' (presets and glossary only)."
        show_dialog_banner(self.validation_banner, msg, "info")
        return True

    def load_import_preview(self, path: Path) -> ImportPreview | None:
        """Load and display an ImportPreview from path, keeping prior state on error."""
        try:
            preview = self._store.preview_import(path)
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return None
        self._preview = preview
        self._populate_preview(preview)
        msg = f"Preview loaded from '{path.name}'. Review summary before applying."
        show_dialog_banner(self.validation_banner, msg, "info")
        return preview

    def current_decisions(self) -> dict[str, ConflictChoice]:
        """Return current per-conflict Update/Skip decisions keyed by conflict key."""
        valid = (ConflictChoice.UPDATE.value, ConflictChoice.SKIP.value)
        return {
            k: ConflictChoice(v) if (v := combo.currentData()) in valid else ConflictChoice.SKIP
            for k, combo in self._conflict_combos.items()
        }

    def _populate_preview(self, preview: ImportPreview) -> None:
        conflict_count = len(preview.conflicts)
        self.preview_summary_label.setText(_format_summary(preview))
        self._conflict_combos.clear()
        self.conflicts_table.clearContents()
        self.conflicts_table.setRowCount(conflict_count)
        for row_idx, conflict in enumerate(preview.conflicts):
            combo = _populate_conflict_row(self.conflicts_table, row_idx, conflict)
            combo.currentIndexChanged.connect(self._update_summary_counts)
            self._conflict_combos[conflict.key] = combo
        self._sync_conflict_controls(conflict_count > 0)
        self.apply_import_btn.setEnabled(True)

    def _sync_conflict_controls(self, has_conflicts: bool) -> None:
        for btn in (self.update_all_btn, self.skip_all_btn, self.review_individually_btn):
            btn.setEnabled(has_conflicts)
        if not has_conflicts:
            self.review_individually_btn.setChecked(False)
        self.conflicts_table.setVisible(has_conflicts and self.review_individually_btn.isChecked())

    def _set_all_conflicts(self, choice: ConflictChoice) -> None:
        for combo in self._conflict_combos.values():
            combo.blockSignals(True)
            if (idx := combo.findData(choice.value)) >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)
        self._update_summary_counts()

    def _update_summary_counts(self) -> None:
        if self._preview is None or not self._preview.conflicts:
            return
        decisions = self.current_decisions()
        updates = sum(1 for c in decisions.values() if c is ConflictChoice.UPDATE)
        self.preview_summary_label.setText(
            _format_summary(self._preview, (updates, len(decisions) - updates))
        )

    def _on_review_toggled(self, checked: bool) -> None:
        self.conflicts_table.setVisible(checked and bool(self._conflict_combos))

    def _on_export_clicked(self) -> None:
        selected, _ = QFileDialog.getSaveFileName(
            self, "Export Studio Backup", "legal-studio-backup.json", _JSON_FILTER
        )
        if selected:
            self.export_to_path(Path(selected))

    def _on_select_import_clicked(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(self, "Select Studio Backup", "", _JSON_FILTER)
        if selected:
            self.load_import_preview(Path(selected))

    def _on_apply_clicked(self) -> None:
        if self._preview is None:
            return
        try:
            presets, glossary = self._store.apply_import(self._preview, self.current_decisions())
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return
        self.backup_imported.emit(list(presets), list(glossary))
        self._reset_after_import()
        msg = f"Import applied: {len(presets)} presets and {len(glossary)} glossary terms active."
        show_dialog_banner(self.validation_banner, msg, "info")

    def _reset_after_import(self) -> None:
        self._preview = None
        self._conflict_combos.clear()
        self.conflicts_table.clearContents()
        self.conflicts_table.setRowCount(0)
        self.review_individually_btn.setChecked(False)
        self._sync_conflict_controls(False)
        self.apply_import_btn.setEnabled(False)
        self.preview_summary_label.setText(_DONE_PREVIEW_TEXT)
