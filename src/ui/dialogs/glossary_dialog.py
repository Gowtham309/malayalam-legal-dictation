"""Modal dialog for managing directional bilingual legal glossary terms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.domain.errors import DomainError
from src.domain.models import GlossaryEntry
from src.domain.ports import ConfigStorePort
from src.ui.dialogs._common import (
    build_footer_row,
    build_list_card,
    init_dialog_shell,
    normalize_key,
    show_dialog_banner,
    validate_glossary_draft,
)
from src.ui.theme import init_panel, make_badge, make_button, set_variant

_DIALOG_MIN_WIDTH = 820
_DIALOG_MIN_HEIGHT = 520
_LIST_MIN_WIDTH = 310
_PREVIEW_VARIANTS = 2


def _matches_filter(entry: GlossaryEntry, query: str, script_filter: str) -> bool:
    if script_filter and entry.script != script_filter:
        return False
    cleaned = query.strip()
    if not cleaned:
        return True
    q_lower = cleaned.casefold()
    q_norm = normalize_key(cleaned)
    if q_lower in entry.canonical.casefold():
        return True
    if q_norm and q_norm in normalize_key(entry.canonical):
        return True
    return any(
        q_lower in variant.casefold() or (q_norm and q_norm in normalize_key(variant))
        for variant in entry.spoken_variants
    )


def _format_list_label(entry: GlossaryEntry) -> str:
    tag = "Built-in" if entry.is_builtin else "Custom"
    preview = ", ".join(entry.spoken_variants[:_PREVIEW_VARIANTS])
    if len(entry.spoken_variants) > _PREVIEW_VARIANTS:
        preview = f"{preview}, ..."
    suffix = f" <- {preview}" if preview else ""
    return f"{entry.canonical}  [{entry.script.upper()} · {tag}]{suffix}"


@dataclass(frozen=True, slots=True)
class _GlossaryFormWidgets:
    canonical_input: QLineEdit
    kind_badge: QLabel
    script_combo: QComboBox
    variants_input: QPlainTextEdit
    delete_reset_btn: QPushButton


def _build_script_and_variants(layout: QVBoxLayout) -> tuple[QComboBox, QPlainTextEdit]:
    script_row = QHBoxLayout()
    script_combo = QComboBox()
    script_combo.setObjectName("script_combo")
    script_combo.addItem("Malayalam (ml)", "ml")
    script_combo.addItem("English (en)", "en")
    script_row.addWidget(QLabel("Target Script"))
    script_row.addWidget(script_combo)
    script_row.addStretch(1)

    variants_input = QPlainTextEdit()
    variants_input.setObjectName("spoken_variants_input")
    variants_input.setPlaceholderText("e.g. see are pee see, cr pc\nഹർജ്ജി, ഹരജി")
    hint = QLabel("Spoken aliases map directionally to canonical; inflections stay safe.")
    hint.setObjectName("muted_note")
    hint.setWordWrap(True)

    layout.addLayout(script_row)
    layout.addWidget(QLabel("Spoken Variants / Aliases (optional, comma or newline-separated)"))
    layout.addWidget(variants_input, 1)
    layout.addWidget(hint)
    return script_combo, variants_input


def _populate_glossary_widgets(entry: GlossaryEntry | None, form: _GlossaryFormWidgets) -> None:
    is_builtin = bool(entry and entry.is_builtin)
    badge = "New" if entry is None else ("Built-in" if is_builtin else "Custom")
    form.kind_badge.setText(badge)
    set_variant(form.kind_badge, "solid" if is_builtin else "outline")
    form.delete_reset_btn.setText("Reset Built-in" if is_builtin else "Delete")
    form.delete_reset_btn.setEnabled(entry is not None)

    if entry is None:
        form.canonical_input.setText("")
        form.script_combo.setCurrentIndex(0)
        form.variants_input.setPlainText("")
        return
    form.canonical_input.setText(entry.canonical)
    form.script_combo.setCurrentIndex(max(form.script_combo.findData(entry.script), 0))
    form.variants_input.setPlainText(", ".join(entry.spoken_variants))


class GlossaryDialog(QDialog):
    """Manage built-in and custom bilingual legal glossary terms backed by ConfigStorePort."""

    glossary_changed = Signal(list)

    def __init__(self, store: ConfigStorePort, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store
        _, _, glossary, warnings = self._store.load_all()
        self._entries: list[GlossaryEntry] = list(glossary)
        self._editing_id: str | None = None

        self.validation_banner, columns = init_dialog_shell(
            self, "Manage Bilingual Legal Glossary", _DIALOG_MIN_WIDTH, _DIALOG_MIN_HEIGHT
        )
        columns.addWidget(self._build_list_panel(), 5)
        columns.addWidget(self._build_form_panel(), 6)
        self._refresh_list(select_id=self._entries[0].id if self._entries else None)
        if warnings:
            show_dialog_banner(self.validation_banner, warnings[0], "warning")

    def entries(self) -> list[GlossaryEntry]:
        """Return the latest list of glossary entries held by the dialog."""
        return list(self._entries)

    def _build_list_panel(self) -> QFrame:
        panel, layout, self.glossary_list = build_list_card(
            "Glossary Terms", "Directional aliases", _LIST_MIN_WIDTH, "glossary_list"
        )
        self.glossary_list.currentItemChanged.connect(self._on_selection_changed)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_input = QLineEdit()
        self.search_input.setObjectName("glossary_search_input")
        self.search_input.setPlaceholderText("Search term or alias...")
        self.search_input.textChanged.connect(self._on_filter_changed)

        self.script_filter_combo = QComboBox()
        self.script_filter_combo.setObjectName("glossary_script_filter")
        self.script_filter_combo.addItem("All", "")
        self.script_filter_combo.addItem("ML", "ml")
        self.script_filter_combo.addItem("EN", "en")
        self.script_filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self.search_input, 1)
        filter_row.addWidget(self.script_filter_combo)
        layout.insertLayout(2, filter_row)

        actions = QHBoxLayout()
        self.new_btn = make_button("+ New Term", "new_glossary_button", "secondary")
        self.new_btn.clicked.connect(self._on_new_clicked)
        self.delete_reset_btn = make_button("Delete", "delete_reset_glossary_button", "default")
        self.delete_reset_btn.clicked.connect(self._on_delete_or_reset_clicked)
        actions.addWidget(self.new_btn)
        actions.addWidget(self.delete_reset_btn)
        layout.addLayout(actions)
        return panel

    def _build_form_panel(self) -> QFrame:
        panel = QFrame()
        layout = init_panel(panel, "Term Details", "Normalized key uniqueness")

        top_row = QHBoxLayout()
        self.canonical_input = QLineEdit()
        self.canonical_input.setObjectName("canonical_input")
        self.canonical_input.setPlaceholderText("e.g. CrPC or ഹർജി")
        self.kind_badge = make_badge("New", "glossary_kind_badge", "outline")
        top_row.addWidget(QLabel("Canonical Term"))
        top_row.addWidget(self.canonical_input, 1)
        top_row.addWidget(self.kind_badge)
        layout.addLayout(top_row)

        self.script_combo, self.variants_input = _build_script_and_variants(layout)
        self._form_widgets = _GlossaryFormWidgets(
            self.canonical_input,
            self.kind_badge,
            self.script_combo,
            self.variants_input,
            self.delete_reset_btn,
        )
        footer, self.save_btn, self.close_btn = build_footer_row(
            "Save Term",
            "save_glossary_button",
            "close_glossary_button",
            self._on_save_clicked,
            self.accept,
        )
        layout.addLayout(footer)
        return panel

    def _on_filter_changed(self) -> None:
        self._refresh_list(select_id=self._editing_id)

    def _refresh_list(self, select_id: str | None) -> None:
        query = self.search_input.text()
        script_val = self.script_filter_combo.currentData()
        script_filter = script_val if isinstance(script_val, str) else ""
        filtered = [e for e in self._entries if _matches_filter(e, query, script_filter)]

        self.glossary_list.blockSignals(True)
        try:
            self.glossary_list.clear()
            selected_row = 0 if filtered else -1
            for idx, entry in enumerate(filtered):
                item = QListWidgetItem(_format_list_label(entry))
                item.setData(Qt.ItemDataRole.UserRole, entry.id)
                self.glossary_list.addItem(item)
                if entry.id == select_id:
                    selected_row = idx
            if selected_row >= 0:
                self.glossary_list.setCurrentRow(selected_row)
        finally:
            self.glossary_list.blockSignals(False)
        self._on_selection_changed(self.glossary_list.currentItem(), None)

    def _on_selection_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        entry_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        entry = next((e for e in self._entries if e.id == entry_id), None)
        self._editing_id = entry.id if entry else None
        _populate_glossary_widgets(entry, self._form_widgets)

    def _on_new_clicked(self) -> None:
        self.validation_banner.hide()
        self.glossary_list.blockSignals(True)
        self.glossary_list.clearSelection()
        self.glossary_list.setCurrentRow(-1)
        self.glossary_list.blockSignals(False)
        self._on_selection_changed(None, None)
        self.canonical_input.setFocus()

    def _apply_store_update(
        self, updated: list[GlossaryEntry], select_id: str | None, msg: str
    ) -> None:
        self._entries = list(updated)
        self._refresh_list(select_id=select_id)
        self.glossary_changed.emit(list(self._entries))
        show_dialog_banner(self.validation_banner, msg, "info")

    def _on_save_clicked(self) -> None:
        raw_script = self.script_combo.currentData()
        script_val: Literal["ml", "en"] = (
            cast(Literal["ml", "en"], raw_script) if raw_script in ("ml", "en") else "ml"
        )
        try:
            candidate = validate_glossary_draft(
                self.canonical_input.text(),
                self.variants_input.toPlainText(),
                script_val,
                self._editing_id,
                self._entries,
            )
            updated = self._store.upsert_glossary(candidate)
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return
        self._apply_store_update(updated, candidate.id, f"Saved term '{candidate.canonical}'.")

    def _on_delete_or_reset_clicked(self) -> None:
        if not self._editing_id:
            return
        current = next((e for e in self._entries if e.id == self._editing_id), None)
        try:
            updated = self._store.delete_or_reset_glossary(self._editing_id)
        except DomainError as err:
            show_dialog_banner(self.validation_banner, err.user_message, "error")
            return
        was_builtin = bool(current and current.is_builtin)
        msg = "Built-in glossary term reset." if was_builtin else "Glossary term deleted."
        self._apply_store_update(updated, self._editing_id if was_builtin else None, msg)
