"""Tests for portable JSON backup export, validation, conflict preview, and merge (S-11, S-12)."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from src.domain.constants import BACKUP_SCHEMA_VERSION
from src.domain.enums import Alignment, ConflictChoice
from src.domain.errors import BackupError
from src.domain.models import (
    AppSettings,
    BackupPayload,
    FormattingState,
    GlossaryEntry,
    LayoutPreset,
)
from src.store.backup import (
    build_import_preview,
    export_backup_file,
    merge_backup_items,
    read_and_validate_backup,
)
from src.store.json_store import STORE_FILENAME, JsonConfigGlossaryStore
from src.store.validation import MAX_ID_LEN, normalize_key
from tests.conftest import DEFAULTS_DIR

_OVERLAP_GLOSSARY_COUNT = 40
_EXTRA_GLOSSARY_COUNT = 110
_TOTAL_PC1_CUSTOM_TERMS = _OVERLAP_GLOSSARY_COUNT + _EXTRA_GLOSSARY_COUNT
_EXPECTED_CONFLICT_COUNT = _OVERLAP_GLOSSARY_COUNT + 1
_HALF_SPLIT = 20
_CUSTOM_FONT_SIZE_PT = 13.0
_CUSTOM_SPACING = 1.5
_ALT_SPACING = 2.25
_DEFAULT_AFFIDAVIT_SPACING = 2.0
_EXPECTED_NEW_PRESETS = 2
_CONFIDENTIAL_SENTINEL = "Mathew Joseph Crime No. 88/2026"
_CLIENT_TEXT_KEYS = frozenset({"transcript", "dictated_text", "expected_text", "audio", "pcm"})


def _make_store(root: Path, name: str = "data") -> JsonConfigGlossaryStore:
    store = JsonConfigGlossaryStore(data_dir=root / name, defaults_dir=DEFAULTS_DIR)
    store.load_all()
    return store


def _make_preset(
    preset_id: str,
    name: str,
    *,
    is_builtin: bool = False,
    spacing: float = _CUSTOM_SPACING,
    formatting: FormattingState | None = None,
) -> LayoutPreset:
    resolved_fmt = formatting or FormattingState(
        malayalam_font="Rachana",
        english_font="Times New Roman",
        font_size_pt=_CUSTOM_FONT_SIZE_PT,
        alignment=Alignment.JUSTIFY,
    )
    return LayoutPreset(
        id=preset_id,
        name=name,
        is_builtin=is_builtin,
        formatting=resolved_fmt,
        margin_left_in=1.5,
        margin_right_in=1.0,
        margin_top_in=1.0,
        margin_bottom_in=1.0,
        line_spacing=spacing,
        heading_numbering_enabled=True,
    )


def _make_term(
    term_id: str,
    canonical: str,
    aliases: list[str] | None = None,
    *,
    script: str = "en",
    is_builtin: bool = False,
) -> GlossaryEntry:
    resolved_script = "ml" if script == "ml" else "en"
    return GlossaryEntry(
        id=term_id,
        canonical=canonical,
        spoken_variants=[] if aliases is None else aliases,
        script=resolved_script,
        is_builtin=is_builtin,
    )


def _valid_backup_dict(
    presets: list[LayoutPreset], glossary: list[GlossaryEntry]
) -> dict[str, Any]:
    return {
        "schema_version": BACKUP_SCHEMA_VERSION,
        "exported_at_utc": "2026-12-01T10:00:00Z",
        "presets": [p.model_dump(mode="json") for p in presets],
        "glossary": [g.model_dump(mode="json") for g in glossary],
    }


def _mutate_wrong_version(payload: dict[str, Any]) -> None:
    payload["schema_version"] = 2


def _mutate_extra_settings(payload: dict[str, Any]) -> None:
    payload["settings"] = AppSettings().model_dump(mode="json")


def _mutate_blank_timestamp(payload: dict[str, Any]) -> None:
    payload["exported_at_utc"] = "   "


def _mutate_dup_preset_id(payload: dict[str, Any]) -> None:
    payload["presets"] = [
        _make_preset("dup-p", "One").model_dump(mode="json"),
        _make_preset("dup-p", "Two").model_dump(mode="json"),
    ]


def _mutate_dup_preset_name(payload: dict[str, Any]) -> None:
    payload["presets"] = [
        _make_preset("p-1", "High Court").model_dump(mode="json"),
        _make_preset("p-2", "high.court").model_dump(mode="json"),
    ]


def _mutate_dup_glossary_id(payload: dict[str, Any]) -> None:
    payload["glossary"] = [
        _make_term("dup-g", "Term One").model_dump(mode="json"),
        _make_term("dup-g", "Term Two").model_dump(mode="json"),
    ]


def _mutate_dup_glossary_key(payload: dict[str, Any]) -> None:
    payload["glossary"] = [
        _make_term("g-1", "I.A.").model_dump(mode="json"),
        _make_term("g-2", "IA").model_dump(mode="json"),
    ]


def _mutate_blank_preset_name(payload: dict[str, Any]) -> None:
    payload["presets"] = [_make_preset("p-blank", "   ").model_dump(mode="json")]


def _seed_conflict_stores(
    tmp_path: Path,
) -> tuple[JsonConfigGlossaryStore, Path, list[GlossaryEntry]]:
    """Create PC2 store (40 overlap terms + Affidavit) and PC1 backup (40 + 110 + HC Writ)."""
    pc1_store = _make_store(tmp_path, "pc1")
    pc2_store = _make_store(tmp_path, "pc2")

    _, pc1_presets, _, _ = pc1_store.load_all()
    affidavit_pc1 = next(p for p in pc1_presets if p.name == "Affidavit").model_copy(
        update={
            "line_spacing": _CUSTOM_SPACING,
            "formatting": FormattingState(
                malayalam_font="Rachana",
                english_font="Times New Roman",
                font_size_pt=_CUSTOM_FONT_SIZE_PT,
                bold=True,
                alignment=Alignment.JUSTIFY,
            ),
        }
    )
    pc1_store.upsert_preset(affidavit_pc1)
    pc1_store.upsert_preset(_make_preset("pc1-hc-writ", "High Court Writ"))

    affidavit_pc2 = next(p for p in pc2_store.load_all()[1] if p.name == "Affidavit").model_copy(
        update={"line_spacing": _ALT_SPACING}
    )
    pc2_store.upsert_preset(affidavit_pc2)

    overlap_pc1: list[GlossaryEntry] = []
    for idx in range(_OVERLAP_GLOSSARY_COUNT):
        canonical = f"TaxTerm {idx:02d}"
        pc2_term = _make_term(f"pc2-tax-{idx:02d}", canonical, [f"pc2 alias {idx}"])
        pc1_term = _make_term(f"pc1-tax-{idx:02d}", canonical, [f"pc1 alias {idx}", f"alt {idx}"])
        pc2_store.upsert_glossary(pc2_term)
        pc1_store.upsert_glossary(pc1_term)
        overlap_pc1.append(pc1_term)

    for idx in range(_EXTRA_GLOSSARY_COUNT):
        pc1_store.upsert_glossary(
            _make_term(
                f"pc1-extra-{idx:03d}",
                f"ഹർജിവിഷയം {idx:03d}",
                [f"harji vishayam {idx}"],
                script="ml",
            )
        )

    backup_path = tmp_path / "legal-studio-backup.json"
    pc1_store.export_backup(backup_path)
    return pc2_store, backup_path, overlap_pc1


def test_export_backup_writes_schema_v1_without_settings_or_transcripts(
    tmp_path: Path,
) -> None:
    """export_backup writes schema_version=1, presets, and glossary only (zero settings/text)."""
    store = _make_store(tmp_path)
    store.save_settings(AppSettings(cpu_threads=8))
    store.upsert_preset(_make_preset("custom-writ", "High Court Writ"))
    store.upsert_glossary(_make_term("custom-caveat", "Caveat", ["caviat"]))

    backup_path = tmp_path / "backups" / "legal-studio-backup.json"
    store.export_backup(backup_path)

    raw_obj = json.loads(backup_path.read_text(encoding="utf-8"))
    assert set(raw_obj.keys()) == {"schema_version", "exported_at_utc", "presets", "glossary"}
    assert raw_obj["schema_version"] == BACKUP_SCHEMA_VERSION
    assert "settings" not in raw_obj
    assert not any(key in raw_obj for key in _CLIENT_TEXT_KEYS)

    payload = BackupPayload.model_validate(raw_obj)
    assert any(p.name == "High Court Writ" for p in payload.presets)
    assert any(g.canonical == "Caveat" for g in payload.glossary)
    assert list(backup_path.parent.glob("*.tmp")) == []


def test_export_backup_oserror_cleans_temp_files_and_raises_plain_backup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S-11/G-01/G-03: Simulated USB unplug or write OSError cleans .tmp and raises BackupError."""
    store = _make_store(tmp_path)
    export_dir = tmp_path / "usb_drive"
    export_dir.mkdir()
    target = export_dir / "legal-studio-backup.json"
    stale_tmp = export_dir / ".legal-studio-backup.json.stale.tmp"
    stale_tmp.write_text("partial", encoding="utf-8")

    def fail_replace(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise OSError("Simulated write-protected USB stick")

    monkeypatch.setattr(os, "replace", fail_replace)

    with pytest.raises(BackupError) as exc_info:
        store.export_backup(target)

    msg = exc_info.value.user_message
    assert "traceback" not in msg.lower()
    assert "oserror" not in msg.lower()
    assert not target.exists()
    assert list(export_dir.glob("*.tmp")) == []


def test_export_backup_suppresses_cleanup_oserror_on_unplugged_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """export_backup still raises plain BackupError if USB path disappears during cleanup."""
    export_dir = tmp_path / "vanished_usb"
    export_dir.mkdir()
    target = export_dir / "backup.json"

    def fail_atomic(_path: Path, _data: object) -> None:
        raise PermissionError("Read-only USB")

    def fail_cleanup(_directory: Path) -> None:
        raise OSError("Device disconnected")

    monkeypatch.setattr("src.store.backup.atomic_write_json", fail_atomic)
    monkeypatch.setattr("src.store.backup.cleanup_temp_files", fail_cleanup)

    with pytest.raises(BackupError) as exc_info:
        export_backup_file(target, [], [])

    assert "backup" in exc_info.value.user_message.lower()


@pytest.mark.parametrize(
    "builder",
    [
        "{corrupt truncated json",
        "[]",
        b"\xff\xfe\x00\x00not-utf8",
        _mutate_wrong_version,
        _mutate_extra_settings,
        _mutate_blank_timestamp,
        _mutate_dup_preset_id,
        _mutate_dup_preset_name,
        _mutate_dup_glossary_id,
        _mutate_dup_glossary_key,
        _mutate_blank_preset_name,
    ],
)
def test_preview_import_rejects_invalid_backup_without_mutating_local_store(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
    builder: str | bytes | Callable[[dict[str, Any]], None],
) -> None:
    """S-11/G-05/G-L2: Rejects corrupt/extra-field/duplicate/non-UTF8 files, preserving store."""
    store = _make_store(tmp_path)
    store.upsert_glossary(_make_term("local-term", "Retrenchment", ["retrench"]))
    store_path = tmp_path / "data" / STORE_FILENAME
    disk_before = store_path.read_text(encoding="utf-8")
    _, presets_before, glossary_before, _ = store.load_all()

    bad_path = tmp_path / "broken-notes.json"
    if isinstance(builder, bytes):
        bad_path.write_bytes(builder)
    elif isinstance(builder, str):
        bad_path.write_text(builder, encoding="utf-8")
    else:
        payload_dict = _valid_backup_dict(starter_presets[:1], starter_glossary[:1])
        builder(payload_dict)
        bad_path.write_text(json.dumps(payload_dict), encoding="utf-8")

    with pytest.raises(BackupError):
        store.preview_import(bad_path)

    assert store_path.read_text(encoding="utf-8") == disk_before
    _, presets_after, glossary_after, _ = store.load_all()
    assert presets_after == presets_before
    assert glossary_after == glossary_before


def test_read_and_validate_backup_rejects_missing_or_directory_path(tmp_path: Path) -> None:
    """read_and_validate_backup raises BackupError for missing file or directory path."""
    with pytest.raises(BackupError):
        read_and_validate_backup(tmp_path / "missing.json")
    with pytest.raises(BackupError):
        read_and_validate_backup(tmp_path)


def test_preview_suppresses_identical_builtins_and_detects_41_conflicts(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """Identical built-ins do not conflict; 40 terms + customized Affidavit yield 41 conflicts."""
    pc2_store, backup_path, _ = _seed_conflict_stores(tmp_path)
    preview = pc2_store.preview_import(backup_path)

    assert preview.new_presets == 1
    assert preview.new_glossary == _EXTRA_GLOSSARY_COUNT
    assert len(preview.conflicts) == _EXPECTED_CONFLICT_COUNT
    conflict_keys = {c.key for c in preview.conflicts}
    assert "preset:affidavit" in conflict_keys
    assert "preset:legalpetition" not in conflict_keys
    assert "preset:courtnotice" not in conflict_keys
    assert "glossary:crpc" not in conflict_keys
    for idx in range(_OVERLAP_GLOSSARY_COUNT):
        assert f"glossary:taxterm{idx:02d}" in conflict_keys

    # Even if an identical built-in arrives with a different ID, it must remain suppressed.
    renamed_id_payload = BackupPayload(
        exported_at_utc="2026-12-01T10:00:00Z",
        presets=[starter_presets[0].model_copy(update={"id": "other-id"})],
        glossary=[starter_glossary[0].model_copy(update={"id": "other-g-id"})],
    )
    suppressed = build_import_preview(renamed_id_payload, starter_presets, starter_glossary)
    assert suppressed.new_presets == 0
    assert suppressed.new_glossary == 0
    assert suppressed.conflicts == []


def test_preview_conflict_summaries_format_styles_and_aliases() -> None:
    """Conflict summaries render preset styles/headings and glossary script/aliases clearly."""
    styled_fmt = FormattingState(
        malayalam_font="Rachana",
        english_font="Times New Roman",
        font_size_pt=_CUSTOM_FONT_SIZE_PT,
        bold=True,
        italic=True,
        underline=True,
        heading_mode=True,
    )
    existing_preset = _make_preset(
        "p-1",
        "Brief",
        is_builtin=False,
        formatting=styled_fmt,
    ).model_copy(update={"heading_numbering_enabled": False})
    incoming_preset = _make_preset("p-2", "Brief", is_builtin=True)
    existing_term = _make_term("g-1", "ഹർജി", [], script="ml", is_builtin=False)
    incoming_term = _make_term("g-2", "ഹർജി", ["harji"], script="ml", is_builtin=True)
    payload = BackupPayload(
        exported_at_utc="2026-12-01T10:00:00Z",
        presets=[incoming_preset],
        glossary=[incoming_term],
    )

    preview = build_import_preview(payload, [existing_preset], [existing_term])
    preset_c = next(c for c in preview.conflicts if c.kind == "preset")
    glossary_c = next(c for c in preview.conflicts if c.kind == "glossary")

    assert "Bold, Italic, Underline, Heading" in preset_c.existing
    assert "Plain headings" in preset_c.existing
    assert "Normal" in preset_c.incoming
    assert "Numbered headings" in preset_c.incoming
    assert "Malayalam, Custom" in glossary_c.existing
    assert "aliases: none" in glossary_c.existing
    assert "Malayalam, Built-in" in glossary_c.incoming
    assert "aliases: harji" in glossary_c.incoming


def test_apply_import_batch_update_preserves_builtin_id_for_reset(tmp_path: Path) -> None:
    """S-11: Batch UPDATE updates Affidavit & 40 terms while preserving is_builtin IDs."""
    pc2_store, backup_path, _ = _seed_conflict_stores(tmp_path)
    preview = pc2_store.preview_import(backup_path)
    decisions = {c.key: ConflictChoice.UPDATE for c in preview.conflicts}

    presets, glossary = pc2_store.apply_import(preview, decisions)

    affidavit = next(p for p in presets if p.name == "Affidavit")
    assert affidavit.id == "builtin-affidavit"
    assert affidavit.is_builtin is True
    assert affidavit.line_spacing == _CUSTOM_SPACING
    assert affidavit.formatting.malayalam_font == "Rachana"
    assert any(p.name == "High Court Writ" for p in presets)

    sample_term = next(g for g in glossary if g.canonical == "TaxTerm 00")
    assert sample_term.id == "pc2-tax-00"
    assert sample_term.spoken_variants == ["pc1 alias 0", "alt 0"]

    reset_presets = pc2_store.delete_or_reset_preset("builtin-affidavit")
    reset_affidavit = next(p for p in reset_presets if p.id == "builtin-affidavit")
    assert reset_affidavit.line_spacing == _DEFAULT_AFFIDAVIT_SPACING


def test_apply_import_batch_skip_and_mixed_per_item_decisions(tmp_path: Path) -> None:
    """S-11: Batch SKIP preserves all existing items; mixed decisions update selected subset."""
    pc2_store, backup_path, _ = _seed_conflict_stores(tmp_path)
    preview = pc2_store.preview_import(backup_path)

    skip_presets, skip_glossary = pc2_store.apply_import(
        preview, {c.key: ConflictChoice.SKIP for c in preview.conflicts}
    )
    assert next(p for p in skip_presets if p.name == "Affidavit").line_spacing == _ALT_SPACING
    assert any(p.name == "High Court Writ" for p in skip_presets)
    assert next(g for g in skip_glossary if g.canonical == "TaxTerm 00").spoken_variants == [
        "pc2 alias 0"
    ]
    assert len(skip_glossary) > _OVERLAP_GLOSSARY_COUNT + _EXTRA_GLOSSARY_COUNT

    # Mixed per-item decisions on a fresh PC2 store
    pc2_mixed, backup_mixed, _ = _seed_conflict_stores(tmp_path / "mixed")
    mixed_preview = pc2_mixed.preview_import(backup_mixed)
    mixed_decisions: dict[str, ConflictChoice] = {"preset:affidavit": ConflictChoice.UPDATE}
    for idx in range(_OVERLAP_GLOSSARY_COUNT):
        key = f"glossary:taxterm{idx:02d}"
        mixed_decisions[key] = ConflictChoice.UPDATE if idx < _HALF_SPLIT else ConflictChoice.SKIP

    mixed_presets, mixed_glossary = pc2_mixed.apply_import(mixed_preview, mixed_decisions)
    assert next(p for p in mixed_presets if p.name == "Affidavit").line_spacing == _CUSTOM_SPACING
    assert next(g for g in mixed_glossary if g.canonical == "TaxTerm 00").spoken_variants == [
        "pc1 alias 0",
        "alt 0",
    ]
    assert next(g for g in mixed_glossary if g.canonical == "TaxTerm 39").spoken_variants == [
        "pc2 alias 39"
    ]


def test_merge_backup_items_allocates_unique_id_on_non_conflicting_id_collision() -> None:
    """Incoming non-conflicting item colliding on ID gets a fresh unique ID and is_builtin=False."""
    existing_preset = _make_preset("shared-id", "Existing Bench", is_builtin=True)
    long_id = "x" * MAX_ID_LEN
    existing_long = _make_preset(long_id, "Long Existing", is_builtin=False)

    incoming_colliding = _make_preset("shared-id", "New Bench", is_builtin=True)
    incoming_long = _make_preset(long_id, "New Long Bench", is_builtin=True)
    payload = BackupPayload(
        exported_at_utc="2026-12-01T10:00:00Z",
        presets=[incoming_colliding, incoming_long],
        glossary=[],
    )
    preview = build_import_preview(payload, [existing_preset, existing_long], [])
    assert preview.new_presets == _EXPECTED_NEW_PRESETS
    assert preview.conflicts == []

    merged_presets, _ = merge_backup_items(preview, {}, [existing_preset, existing_long], [])
    ids = [p.id for p in merged_presets]
    assert len(ids) == len(set(ids))
    added_short = next(p for p in merged_presets if p.name == "New Bench")
    added_long = next(p for p in merged_presets if p.name == "New Long Bench")
    assert added_short.id == "shared-id-2"
    assert added_short.is_builtin is False
    assert added_long.id.startswith("preset-")
    assert len(added_long.id) <= MAX_ID_LEN
    assert added_long.is_builtin is False


def test_s11_second_pc_round_trip_and_zero_client_trace(tmp_path: Path) -> None:
    """S-11/G-03: Full second-PC transfer preserves setup with zero client text/audio on disk."""
    pc2_store, backup_path, _ = _seed_conflict_stores(tmp_path)

    # Corrupt file first: leaves PC2 untouched
    broken = tmp_path / "broken-notes.json"
    broken.write_text('{"schema_version": 1, "presets": [', encoding="utf-8")
    with pytest.raises(BackupError):
        pc2_store.preview_import(broken)

    # Valid transfer
    preview = pc2_store.preview_import(backup_path)
    pc2_store.apply_import(preview, {c.key: ConflictChoice.UPDATE for c in preview.conflicts})

    reloaded = _make_store(tmp_path, "pc2")
    _, presets, glossary, warnings = reloaded.load_all()
    assert warnings == []
    assert any(p.name == "High Court Writ" for p in presets)
    assert next(p for p in presets if p.name == "Affidavit").line_spacing == _CUSTOM_SPACING
    assert len({normalize_key(g.canonical) for g in glossary}) >= _TOTAL_PC1_CUSTOM_TERMS

    backup_text = backup_path.read_text(encoding="utf-8")
    pc2_store_text = (tmp_path / "pc2" / STORE_FILENAME).read_text(encoding="utf-8")
    assert _CONFIDENTIAL_SENTINEL not in backup_text
    assert _CONFIDENTIAL_SENTINEL not in pc2_store_text


def test_s12_wiped_pc_resets_to_builtin_defaults_without_backup(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """S-12/G-03: Wiped PC launched fresh without backup resets cleanly to built-in defaults."""
    wiped_store = JsonConfigGlossaryStore(
        data_dir=tmp_path / "fresh_ssd", defaults_dir=DEFAULTS_DIR
    )
    settings, presets, glossary, warnings = wiped_store.load_all()

    assert warnings == []
    assert settings == AppSettings()
    assert [p.name for p in presets] == [p.name for p in starter_presets]
    assert {"Legal Petition", "Affidavit", "Court Notice"} <= {p.name for p in presets}
    assert [g.canonical for g in glossary] == [g.canonical for g in starter_glossary]
    store_json = (tmp_path / "fresh_ssd" / STORE_FILENAME).read_text(encoding="utf-8")
    assert _CONFIDENTIAL_SENTINEL not in store_json
