"""Pytest-qt tests for PresetsDialog and GlossaryDialog (S-07, S-09, G-05)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

from src.domain.enums import Alignment
from src.domain.models import GlossaryEntry, LayoutPreset
from src.store.json_store import JsonConfigGlossaryStore
from src.store.validation import MAX_GLOSSARY_TEXT_LEN, MAX_SPOKEN_VARIANTS
from src.ui.dialogs.glossary_dialog import GlossaryDialog
from src.ui.dialogs.presets_dialog import PresetsDialog
from src.ui.theme import ensure_combo_text
from tests.conftest import DEFAULTS_DIR

_SIZE_13_PT = 13.0
_MARGIN_1_75 = 1.75
_SPACING_1_75 = 1.75
_OUT_OF_RANGE_MARGIN = 15.0
_OUT_OF_RANGE_FONT = 2.0
_OUT_OF_RANGE_SPACING = 12.0
_EXPECTED_EMITS = 2
_UNIQUE_DIALOG_VARIANTS = 5
_RAW_DIALOG_MULTIPLIER = 11


def _make_real_store(tmp_path: Path) -> JsonConfigGlossaryStore:
    store = JsonConfigGlossaryStore(data_dir=tmp_path / "data", defaults_dir=DEFAULTS_DIR)
    store.load_all()
    return store


def test_s07_presets_dialog_create_edit_and_persist(qtbot: QtBot, tmp_path: Path) -> None:
    """S-07: PresetsDialog lists, creates, edits, persists, and emits presets_changed."""
    store = _make_real_store(tmp_path)
    dialog = PresetsDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    emitted_batches: list[list[LayoutPreset]] = []
    dialog.presets_changed.connect(emitted_batches.append)
    assert dialog.preset_list.count() == len(dialog.presets())

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    assert dialog.form.kind_badge.text() == "New"
    assert not dialog.delete_reset_btn.isEnabled()

    dialog.form.name_input.setText("High Court Writ")
    dialog.form.margin_left.setValue(_MARGIN_1_75)
    dialog.form.line_spacing.setValue(_SPACING_1_75)
    dialog.form.heading_numbering.setChecked(True)
    ensure_combo_text(dialog.form.ml_font_combo, "Rachana")
    ensure_combo_text(dialog.form.en_font_combo, "Times New Roman")
    dialog.form.font_size.setValue(_SIZE_13_PT)
    dialog.form.bold_btn.setChecked(True)
    dialog.form.alignment_combo.setCurrentIndex(
        dialog.form.alignment_combo.findData(Alignment.JUSTIFY)
    )
    qtbot.mouseClick(dialog.form.save_btn, Qt.MouseButton.LeftButton)

    assert not dialog.validation_banner.isHidden()
    assert dialog.validation_banner.property("variant") == "info"
    assert len(emitted_batches) == 1
    created = next(p for p in dialog.presets() if p.name == "High Court Writ")
    assert created.formatting.malayalam_font == "Rachana"
    assert created.formatting.font_size_pt == _SIZE_13_PT
    assert created.formatting.bold is True

    dialog.form.margin_right.setValue(_MARGIN_1_75)
    qtbot.mouseClick(dialog.form.save_btn, Qt.MouseButton.LeftButton)
    assert len(emitted_batches) == _EXPECTED_EMITS
    edited = next(p for p in dialog.presets() if p.id == created.id)
    assert edited.margin_right_in == _MARGIN_1_75

    qtbot.mouseClick(dialog.form.close_btn, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_presets_dialog_delete_custom_and_reset_builtin(qtbot: QtBot, tmp_path: Path) -> None:
    """PresetsDialog resets edited built-in presets to defaults and deletes custom presets."""
    store = _make_real_store(tmp_path)
    dialog = PresetsDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    dialog.preset_list.setCurrentRow(0)
    builtin_before = dialog.presets()[0]
    assert dialog.delete_reset_btn.text() == "Reset Built-in"
    dialog.form.margin_left.setValue(_MARGIN_1_75)
    qtbot.mouseClick(dialog.form.save_btn, Qt.MouseButton.LeftButton)
    assert dialog.presets()[0].margin_left_in == _MARGIN_1_75

    qtbot.mouseClick(dialog.delete_reset_btn, Qt.MouseButton.LeftButton)
    assert dialog.presets()[0] == builtin_before

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.form.name_input.setText("Temp Bench")
    qtbot.mouseClick(dialog.form.save_btn, Qt.MouseButton.LeftButton)
    assert dialog.delete_reset_btn.text() == "Delete"
    qtbot.mouseClick(dialog.delete_reset_btn, Qt.MouseButton.LeftButton)
    assert all(p.name != "Temp Bench" for p in dialog.presets())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "   "),
        ("name", "affidavit"),
        ("name", "Legal.Petition"),
        ("margin_left", _OUT_OF_RANGE_MARGIN),
        ("font_size", _OUT_OF_RANGE_FONT),
        ("line_spacing", _OUT_OF_RANGE_SPACING),
    ],
)
def test_s09_presets_dialog_rejects_invalid_inputs_without_closing(
    qtbot: QtBot, tmp_path: Path, field: str, value: object
) -> None:
    """S-09/G-05: PresetsDialog shows inline error banner without closing or mutating store."""
    store = _make_real_store(tmp_path)
    dialog = PresetsDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    emitted: list[list[LayoutPreset]] = []
    dialog.presets_changed.connect(emitted.append)
    before = dialog.presets()

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.form.name_input.setText("Unique Bench Preset")
    if field == "name":
        dialog.form.name_input.setText(str(value))
    elif field == "margin_left":
        dialog.form.margin_left.setRange(-5.0, 50.0)
        dialog.form.margin_left.setValue(float(value))  # type: ignore[arg-type]
    elif field == "font_size":
        dialog.form.font_size.setRange(0.0, 200.0)
        dialog.form.font_size.setValue(float(value))  # type: ignore[arg-type]
    elif field == "line_spacing":
        dialog.form.line_spacing.setRange(0.0, 50.0)
        dialog.form.line_spacing.setValue(float(value))  # type: ignore[arg-type]

    qtbot.mouseClick(dialog.form.save_btn, Qt.MouseButton.LeftButton)

    assert dialog.isVisible()
    assert dialog.result() == 0
    assert not dialog.validation_banner.isHidden()
    assert dialog.validation_banner.property("variant") == "error"
    assert emitted == []
    assert dialog.presets() == before


def test_s09_glossary_dialog_standalone_directional_and_filter(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-09: GlossaryDialog adds standalone & directional terms and filters by query/script."""
    store = _make_real_store(tmp_path)
    dialog = GlossaryDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    emitted: list[list[GlossaryEntry]] = []
    dialog.glossary_changed.connect(emitted.append)

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.canonical_input.setText("Caveat")
    dialog.script_combo.setCurrentIndex(dialog.script_combo.findData("en"))
    dialog.variants_input.setPlainText("")
    qtbot.mouseClick(dialog.save_btn, Qt.MouseButton.LeftButton)

    standalone = next(e for e in dialog.entries() if e.canonical == "Caveat")
    assert standalone.spoken_variants == []
    assert dialog.validation_banner.property("variant") == "info"

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.canonical_input.setText("locus standi")
    dialog.script_combo.setCurrentIndex(dialog.script_combo.findData("en"))
    dialog.variants_input.setPlainText("ലോകസ് സ്റ്റാൻഡി, lokas standi\nലോകസ് സ്റ്റാൻഡി")
    qtbot.mouseClick(dialog.save_btn, Qt.MouseButton.LeftButton)

    directional = next(e for e in dialog.entries() if e.canonical == "locus standi")
    assert directional.spoken_variants == ["ലോകസ് സ്റ്റാൻഡി", "lokas standi"]
    assert len(emitted) == _EXPECTED_EMITS

    dialog.search_input.setText("ലോകസ്")
    assert dialog.glossary_list.count() == 1
    dialog.search_input.clear()
    dialog.script_filter_combo.setCurrentIndex(dialog.script_filter_combo.findData("ml"))
    assert dialog.glossary_list.count() > 0
    for idx in range(dialog.glossary_list.count()):
        assert "[ML ·" in dialog.glossary_list.item(idx).text()

    qtbot.mouseClick(dialog.close_btn, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_glossary_dialog_delete_custom_and_reset_builtin(qtbot: QtBot, tmp_path: Path) -> None:
    """GlossaryDialog resets edited built-in terms and deletes custom entries."""
    store = _make_real_store(tmp_path)
    dialog = GlossaryDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    dialog.glossary_list.setCurrentRow(0)
    starter_zero = dialog.entries()[0]
    assert dialog.delete_reset_btn.text() == "Reset Built-in"
    dialog.variants_input.setPlainText("custom alias")
    qtbot.mouseClick(dialog.save_btn, Qt.MouseButton.LeftButton)
    assert dialog.entries()[0].spoken_variants == ["custom alias"]

    qtbot.mouseClick(dialog.delete_reset_btn, Qt.MouseButton.LeftButton)
    assert dialog.entries()[0] == starter_zero

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.canonical_input.setText("Caveat")
    qtbot.mouseClick(dialog.save_btn, Qt.MouseButton.LeftButton)
    assert dialog.delete_reset_btn.text() == "Delete"
    qtbot.mouseClick(dialog.delete_reset_btn, Qt.MouseButton.LeftButton)
    assert all(e.canonical != "Caveat" for e in dialog.entries())


@pytest.mark.parametrize(
    ("canonical", "variants"),
    [
        ("", ""),
        ("   ", "alias"),
        ("...", ""),
        ("T" * (MAX_GLOSSARY_TEXT_LEN + 1), ""),
        ("crpc", "see are pee see"),
        ("IA", "eye ay"),
        ("Valid Term", ",,,"),
    ],
)
def test_s09_glossary_dialog_rejects_duplicates_and_invalid_inputs(
    qtbot: QtBot, tmp_path: Path, canonical: str, variants: str
) -> None:
    """S-09/G-05: Rejects normalized duplicates (CrPC/crpc, I.A./IA) and blanks."""
    store = _make_real_store(tmp_path)
    dialog = GlossaryDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    emitted: list[list[GlossaryEntry]] = []
    dialog.glossary_changed.connect(emitted.append)
    before = dialog.entries()

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.canonical_input.setText(canonical)
    dialog.variants_input.setPlainText(variants)
    qtbot.mouseClick(dialog.save_btn, Qt.MouseButton.LeftButton)

    assert dialog.isVisible()
    assert dialog.result() == 0
    assert not dialog.validation_banner.isHidden()
    assert dialog.validation_banner.property("variant") == "error"
    assert emitted == []
    assert dialog.entries() == before
    assert _make_real_store(tmp_path).load_all()[2] == before


@pytest.mark.parametrize(
    "target_alignment",
    [Alignment.CENTER, Alignment.RIGHT, Alignment.JUSTIFY],
)
def test_presets_dialog_preserves_alignment_on_save_and_reload(
    qtbot: QtBot, tmp_path: Path, target_alignment: Alignment
) -> None:
    """PresetsDialog preserves CENTER, RIGHT, and JUSTIFY alignments through QVariant roundtrip."""
    store = _make_real_store(tmp_path)
    dialog = PresetsDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.form.name_input.setText(f"Bench {target_alignment.value}")
    align_idx = dialog.form.alignment_combo.findData(target_alignment.value)
    assert align_idx >= 0
    dialog.form.alignment_combo.setCurrentIndex(align_idx)
    qtbot.mouseClick(dialog.form.save_btn, Qt.MouseButton.LeftButton)

    created = next(p for p in dialog.presets() if p.name == f"Bench {target_alignment.value}")
    assert created.formatting.alignment is target_alignment

    reopened = PresetsDialog(store=_make_real_store(tmp_path))
    qtbot.addWidget(reopened)
    reopened.show()
    saved_row = next(
        idx
        for idx in range(reopened.preset_list.count())
        if reopened.preset_list.item(idx).data(Qt.ItemDataRole.UserRole) == created.id
    )
    reopened.preset_list.setCurrentRow(saved_row)
    assert reopened.form.alignment_combo.currentData() == target_alignment.value

    qtbot.mouseClick(reopened.form.save_btn, Qt.MouseButton.LeftButton)
    re_saved = next(p for p in reopened.presets() if p.id == created.id)
    assert re_saved.formatting.alignment is target_alignment


def test_presets_dialog_filters_legacy_non_unicode_fonts(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PresetsDialog filters legacy ML-TT, FML-, MLW-TT, and KARTHIKA-ML font families."""
    monkeypatch.setattr(
        QFontDatabase,
        "families",
        staticmethod(
            lambda system=QFontDatabase.WritingSystem.Any: (
                [
                    "ML-TTKarthika",
                    "FML-Indulekha",
                    "MLW-TTRevathi",
                    "Karthika-ML Normal",
                    "AnjaliOldLipi",
                    "Meera",
                ]
                if system == QFontDatabase.WritingSystem.Malayalam
                else ["ML-TTEnglish", "FML-Mono", "Times New Roman", "Garamond"]
            )
        ),
    )

    dialog = PresetsDialog(store=_make_real_store(tmp_path))
    qtbot.addWidget(dialog)
    dialog.show()

    ml_items = [
        dialog.form.ml_font_combo.itemText(i) for i in range(dialog.form.ml_font_combo.count())
    ]
    en_items = [
        dialog.form.en_font_combo.itemText(i) for i in range(dialog.form.en_font_combo.count())
    ]
    for legacy in ("ML-TTKarthika", "FML-Indulekha", "MLW-TTRevathi", "Karthika-ML Normal"):
        assert legacy not in ml_items
    for legacy_en in ("ML-TTEnglish", "FML-Mono"):
        assert legacy_en not in en_items
    assert "AnjaliOldLipi" in ml_items
    assert "Meera" in ml_items
    assert "Garamond" in en_items


def test_glossary_dialog_deduplicates_raw_variants_before_limit_check(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """GlossaryDialog allows >MAX_SPOKEN_VARIANTS raw aliases when deduped count is within cap."""
    store = _make_real_store(tmp_path)
    dialog = GlossaryDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    raw_variants = [
        f"alias {idx % _UNIQUE_DIALOG_VARIANTS}"
        for idx in range(_UNIQUE_DIALOG_VARIANTS * _RAW_DIALOG_MULTIPLIER)
    ]
    assert len(raw_variants) > MAX_SPOKEN_VARIANTS

    qtbot.mouseClick(dialog.new_btn, Qt.MouseButton.LeftButton)
    dialog.canonical_input.setText("Certiorari")
    dialog.script_combo.setCurrentIndex(dialog.script_combo.findData("en"))
    dialog.variants_input.setPlainText(", ".join(raw_variants))
    qtbot.mouseClick(dialog.save_btn, Qt.MouseButton.LeftButton)

    assert dialog.validation_banner.property("variant") == "info"
    saved = next(e for e in dialog.entries() if e.canonical == "Certiorari")
    assert saved.spoken_variants == [f"alias {idx}" for idx in range(_UNIQUE_DIALOG_VARIANTS)]
