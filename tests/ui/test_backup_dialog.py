"""Pytest-qt tests for BackupDialog export, corrupt-file handling, and conflict resolution."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog
from pytestqt.qtbot import QtBot

from src.domain.enums import Alignment, ConflictChoice
from src.domain.errors import BackupError
from src.domain.models import FormattingState, GlossaryEntry, LayoutPreset
from src.store.json_store import JsonConfigGlossaryStore
from src.ui.dialogs.backup_dialog import BackupDialog
from tests.conftest import DEFAULTS_DIR

_OVERLAP_COUNT = 40
_EXTRA_COUNT = 110
_EXPECTED_CONFLICTS = _OVERLAP_COUNT + 1
_CUSTOM_FONT_SIZE_PT = 13.0
_PC1_SPACING = 1.5
_PC2_SPACING = 2.25
_TABLE_COL_COUNT = 5
_RESOLUTION_COL = 4
_NAME_COL = 1
_KIND_COL = 0
_OVERRIDE_ROW_THRESHOLD = 10


def _make_store(root: Path, name: str = "data") -> JsonConfigGlossaryStore:
    store = JsonConfigGlossaryStore(data_dir=root / name, defaults_dir=DEFAULTS_DIR)
    store.load_all()
    return store


def _seed_41_conflict_backup(tmp_path: Path) -> tuple[JsonConfigGlossaryStore, Path]:
    """Create PC2 local store and PC1 backup with 40 glossary + 1 Affidavit preset conflicts."""
    pc1 = _make_store(tmp_path, "pc1")
    pc2 = _make_store(tmp_path, "pc2")

    affidavit_pc1 = next(p for p in pc1.load_all()[1] if p.name == "Affidavit").model_copy(
        update={
            "line_spacing": _PC1_SPACING,
            "formatting": FormattingState(
                malayalam_font="Rachana",
                english_font="Times New Roman",
                font_size_pt=_CUSTOM_FONT_SIZE_PT,
                alignment=Alignment.JUSTIFY,
            ),
        }
    )
    pc1.upsert_preset(affidavit_pc1)
    pc1.upsert_preset(
        LayoutPreset(
            id="pc1-hc-writ",
            name="High Court Writ",
            is_builtin=False,
            formatting=FormattingState(malayalam_font="Rachana", font_size_pt=_CUSTOM_FONT_SIZE_PT),
        )
    )
    pc2.upsert_preset(
        next(p for p in pc2.load_all()[1] if p.name == "Affidavit").model_copy(
            update={"line_spacing": _PC2_SPACING}
        )
    )

    for idx in range(_OVERLAP_COUNT):
        canonical = f"TaxTerm {idx:02d}"
        pc2.upsert_glossary(
            GlossaryEntry(
                id=f"pc2-tax-{idx:02d}",
                canonical=canonical,
                spoken_variants=[f"pc2 alias {idx}"],
                script="en",
            )
        )
        pc1.upsert_glossary(
            GlossaryEntry(
                id=f"pc1-tax-{idx:02d}",
                canonical=canonical,
                spoken_variants=[f"pc1 alias {idx}"],
                script="en",
            )
        )

    for idx in range(_EXTRA_COUNT):
        pc1.upsert_glossary(
            GlossaryEntry(
                id=f"pc1-extra-{idx:03d}",
                canonical=f"ഹർജിവിഷയം {idx:03d}",
                spoken_variants=[f"harji {idx}"],
                script="ml",
            )
        )

    backup_path = tmp_path / "legal-studio-backup.json"
    pc1.export_backup(backup_path)
    return pc2, backup_path


def _assert_41_conflict_preview_loaded(dialog: BackupDialog) -> None:
    assert dialog.preview_summary_label.text() == (
        f"New presets: 1 · New glossary terms: {_EXTRA_COUNT} · Conflicts: {_EXPECTED_CONFLICTS}"
    )
    assert dialog.update_all_btn.isEnabled()
    assert dialog.skip_all_btn.isEnabled()
    assert dialog.review_individually_btn.isEnabled()
    assert dialog.apply_import_btn.isEnabled()
    assert not dialog.conflicts_table.isVisible()
    assert dialog.conflicts_table.columnCount() == _TABLE_COL_COUNT
    assert dialog.conflicts_table.rowCount() == _EXPECTED_CONFLICTS


def test_backup_dialog_buttons_use_nofocus_policy(qtbot: QtBot, tmp_path: Path) -> None:
    """All BackupDialog action buttons enforce Qt.FocusPolicy.NoFocus."""
    dialog = BackupDialog(store=_make_store(tmp_path))
    qtbot.addWidget(dialog)
    dialog.show()

    buttons = (
        dialog.export_btn,
        dialog.select_import_btn,
        dialog.update_all_btn,
        dialog.skip_all_btn,
        dialog.review_individually_btn,
        dialog.apply_import_btn,
        dialog.close_btn,
    )
    for button in buttons:
        assert button.focusPolicy() == Qt.FocusPolicy.NoFocus

    assert not dialog.update_all_btn.isEnabled()
    assert not dialog.skip_all_btn.isEnabled()
    assert not dialog.review_individually_btn.isEnabled()
    assert not dialog.apply_import_btn.isEnabled()

    qtbot.mouseClick(dialog.close_btn, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_backup_dialog_export_success_cancel_and_inline_error(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Export writes valid backup on success and shows inline error banner without closing."""
    store = _make_store(tmp_path)
    dialog = BackupDialog(store=store)
    qtbot.addWidget(dialog)
    dialog.show()

    exported_path = tmp_path / "out" / "legal-studio-backup.json"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **kw: ("", "")))
    qtbot.mouseClick(dialog.export_btn, Qt.MouseButton.LeftButton)
    assert dialog.validation_banner.isHidden()

    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **kw: (str(exported_path), "JSON Backup Files (*.json)")),
    )
    qtbot.mouseClick(dialog.export_btn, Qt.MouseButton.LeftButton)
    assert exported_path.is_file()
    assert not dialog.validation_banner.isHidden()
    assert dialog.validation_banner.property("variant") == "info"
    assert dialog.isVisible()

    def fail_replace(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise OSError("Simulated write-protected USB")

    monkeypatch.setattr(os, "replace", fail_replace)
    failed_path = tmp_path / "usb" / "failed-backup.json"
    assert dialog.export_to_path(failed_path) is False
    assert dialog.isVisible()
    assert dialog.result() == 0
    assert not dialog.validation_banner.isHidden()
    assert dialog.validation_banner.property("variant") == "error"
    assert not failed_path.exists()


def test_s11_backup_dialog_corrupt_file_keeps_prior_preview_and_store_intact(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S-11: Selecting broken-notes.json shows inline error and leaves store and preview intact."""
    pc2, valid_backup = _seed_41_conflict_backup(tmp_path)
    dialog = BackupDialog(store=pc2)
    qtbot.addWidget(dialog)
    dialog.show()

    _, presets_before, glossary_before, _ = pc2.load_all()
    broken = tmp_path / "broken-notes.json"
    broken.write_text("{truncated json", encoding="utf-8")

    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **kw: ("", "")))
    qtbot.mouseClick(dialog.select_import_btn, Qt.MouseButton.LeftButton)
    assert not dialog.apply_import_btn.isEnabled()

    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *a, **kw: (str(broken), "JSON Backup Files (*.json)")),
    )
    qtbot.mouseClick(dialog.select_import_btn, Qt.MouseButton.LeftButton)
    assert dialog.isVisible()
    assert dialog.validation_banner.property("variant") == "error"
    assert not dialog.apply_import_btn.isEnabled()
    assert pc2.load_all()[1] == presets_before
    assert pc2.load_all()[2] == glossary_before

    assert dialog.load_import_preview(valid_backup) is not None
    assert dialog.apply_import_btn.isEnabled()
    assert dialog.load_import_preview(broken) is None
    assert dialog.validation_banner.property("variant") == "error"
    assert dialog.apply_import_btn.isEnabled()
    assert dialog.conflicts_table.rowCount() == _EXPECTED_CONFLICTS


def test_s11_backup_dialog_41_conflicts_batch_individual_and_apply_signal(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """S-11: 41 conflicts support Update All, Skip, Review Individually override, and Apply."""
    pc2, backup_path = _seed_41_conflict_backup(tmp_path)
    dialog = BackupDialog(store=pc2)
    qtbot.addWidget(dialog)
    dialog.show()

    emitted: list[tuple[list[LayoutPreset], list[GlossaryEntry]]] = []
    dialog.backup_imported.connect(lambda presets, glossary: emitted.append((presets, glossary)))

    assert dialog.load_import_preview(backup_path) is not None
    _assert_41_conflict_preview_loaded(dialog)

    assert all(c is ConflictChoice.SKIP for c in dialog.current_decisions().values())
    qtbot.mouseClick(dialog.update_all_btn, Qt.MouseButton.LeftButton)
    assert all(c is ConflictChoice.UPDATE for c in dialog.current_decisions().values())
    qtbot.mouseClick(dialog.skip_all_btn, Qt.MouseButton.LeftButton)
    assert all(c is ConflictChoice.SKIP for c in dialog.current_decisions().values())

    qtbot.mouseClick(dialog.review_individually_btn, Qt.MouseButton.LeftButton)
    assert dialog.review_individually_btn.isChecked()
    assert dialog.conflicts_table.isVisible()

    assert dialog.conflicts_table.item(0, _KIND_COL).text() == "Preset"
    assert dialog.conflicts_table.item(0, _NAME_COL).text() == "Affidavit"
    for row in range(_OVERRIDE_ROW_THRESHOLD + 1):
        combo = dialog.conflicts_table.cellWidget(row, _RESOLUTION_COL)
        assert isinstance(combo, QComboBox)
        combo.setCurrentIndex(combo.findData(ConflictChoice.UPDATE.value))

    decisions = dialog.current_decisions()
    assert decisions["preset:affidavit"] is ConflictChoice.UPDATE
    assert decisions["glossary:taxterm00"] is ConflictChoice.UPDATE
    assert decisions["glossary:taxterm39"] is ConflictChoice.SKIP

    qtbot.mouseClick(dialog.apply_import_btn, Qt.MouseButton.LeftButton)

    assert len(emitted) == 1
    updated_presets, updated_glossary = emitted[0]
    assert next(p for p in updated_presets if p.name == "Affidavit").line_spacing == _PC1_SPACING
    assert any(p.name == "High Court Writ" for p in updated_presets)
    assert next(g for g in updated_glossary if g.canonical == "TaxTerm 00").spoken_variants == [
        "pc1 alias 0"
    ]
    assert next(g for g in updated_glossary if g.canonical == "TaxTerm 39").spoken_variants == [
        "pc2 alias 39"
    ]
    assert dialog.validation_banner.property("variant") == "info"
    assert not dialog.apply_import_btn.isEnabled()
    assert not dialog.review_individually_btn.isChecked()
    assert not dialog.conflicts_table.isVisible()


def test_backup_dialog_zero_conflicts_and_apply_error_handling(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zero-conflict preview disables batch buttons; apply DomainError shows inline error."""
    source_store = _make_store(tmp_path, "src")
    source_store.upsert_glossary(
        GlossaryEntry(
            id="new-term", canonical="Mandamus", spoken_variants=["mandamus"], script="en"
        )
    )
    backup_path = tmp_path / "clean-backup.json"
    source_store.export_backup(backup_path)

    target_store = _make_store(tmp_path, "dst")
    dialog = BackupDialog(store=target_store)
    qtbot.addWidget(dialog)
    dialog.show()

    emitted: list[object] = []
    dialog.backup_imported.connect(lambda p, g: emitted.append((p, g)))

    dialog._on_apply_clicked()
    assert emitted == []

    preview = dialog.load_import_preview(backup_path)
    assert preview is not None
    assert preview.conflicts == []
    assert not dialog.update_all_btn.isEnabled()
    assert not dialog.skip_all_btn.isEnabled()
    assert not dialog.review_individually_btn.isEnabled()
    assert dialog.apply_import_btn.isEnabled()

    def fail_apply(
        _preview: object, _decisions: object
    ) -> tuple[list[LayoutPreset], list[GlossaryEntry]]:
        raise BackupError("Simulated disk read-only during apply")

    monkeypatch.setattr(target_store, "apply_import", fail_apply)
    qtbot.mouseClick(dialog.apply_import_btn, Qt.MouseButton.LeftButton)

    assert dialog.isVisible()
    assert dialog.validation_banner.property("variant") == "error"
    assert emitted == []
    assert dialog.apply_import_btn.isEnabled()
