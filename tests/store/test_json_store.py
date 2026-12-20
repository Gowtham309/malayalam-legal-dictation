"""Tests for JsonConfigGlossaryStore, atomic JSON I/O, validation, and migration."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

from src.domain.enums import Alignment, EngineProfile
from src.domain.errors import BackupError, StoreCorruptError, ValidationError
from src.domain.models import AppSettings, FormattingState, GlossaryEntry, LayoutPreset
from src.store.atomic_io import atomic_write_json, cleanup_temp_files
from src.store.json_store import (
    CORRUPT_RECOVERY_WARNING,
    STORE_FILENAME,
    JsonConfigGlossaryStore,
)
from src.store.validation import (
    MAX_FONT_SIZE_PT,
    MAX_GLOSSARY_TEXT_LEN,
    MAX_INPUT_DEVICE_NAME_LEN,
    MAX_LINE_SPACING,
    MAX_MARGIN_IN,
    MAX_PRESET_NAME_LEN,
    MAX_SPOKEN_VARIANTS,
    STORE_SCHEMA_VERSION,
    normalize_key,
)
from tests.conftest import DEFAULTS_DIR

_CUSTOM_FONT_SIZE_PT = 13.0
_CUSTOM_CPU_THREADS = 6
_CUSTOM_MARGIN_LEFT_IN = 1.75
_CUSTOM_LINE_SPACING = 1.75
_LARGE_TERM_COUNT = 400
_MAX_STORE_BYTES = 1_048_576
_V0_PRESET_NAME = "High Court Writ"
_UNIQUE_DEDUP_VARIANTS = 5
_RAW_DUPLICATE_MULTIPLIER = 11
_TRIBUNE_120_NAME = (
    "Customs, Excise and Service Tax Appellate Tribunal, South Zonal Bench, Bengaluru"
)


def _make_store(tmp_path: Path) -> JsonConfigGlossaryStore:
    return JsonConfigGlossaryStore(data_dir=tmp_path / "data", defaults_dir=DEFAULTS_DIR)


def _custom_preset(
    preset_id: str = "custom-hc-writ", name: str = "High Court Writ"
) -> LayoutPreset:
    return LayoutPreset(
        id=preset_id,
        name=name,
        is_builtin=False,
        formatting=FormattingState(
            malayalam_font="Rachana",
            english_font="Times New Roman",
            font_size_pt=_CUSTOM_FONT_SIZE_PT,
            bold=False,
            italic=False,
            underline=False,
            alignment=Alignment.JUSTIFY,
            heading_mode=False,
        ),
        margin_left_in=_CUSTOM_MARGIN_LEFT_IN,
        margin_right_in=1.0,
        margin_top_in=1.0,
        margin_bottom_in=1.0,
        line_spacing=_CUSTOM_LINE_SPACING,
        heading_numbering_enabled=True,
    )


def test_load_all_initializes_defaults_on_fresh_directory(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """Fresh data directory initializes studio_store.json from assets/defaults."""
    store = _make_store(tmp_path)

    settings, presets, glossary, warnings = store.load_all()

    assert warnings == []
    assert settings == AppSettings()
    assert [p.id for p in presets] == [p.id for p in starter_presets]
    assert [g.id for g in glossary] == [g.id for g in starter_glossary]
    assert (tmp_path / "data" / STORE_FILENAME).is_file()


def test_s12_store_persists_settings_presets_glossary_and_never_stores_transcripts(
    tmp_path: Path,
) -> None:
    """S-09/S-12: Persists settings, presets, directional & standalone terms across restarts."""
    data_dir = tmp_path / "data"
    store = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR)
    store.load_all()

    new_settings = AppSettings(
        engine_profile=EngineProfile.FAST_LOW_RAM,
        cpu_threads=_CUSTOM_CPU_THREADS,
        active_preset_id="custom-hc-writ",
        formatting=FormattingState(
            malayalam_font="Rachana",
            english_font="Calibri",
            font_size_pt=_CUSTOM_FONT_SIZE_PT,
            bold=True,
        ),
    )
    store.upsert_preset(_custom_preset())
    store.save_settings(new_settings)
    store.upsert_glossary(
        GlossaryEntry(
            id="custom-standalone-caveat",
            canonical="Caveat",
            spoken_variants=[],
            script="en",
        )
    )
    store.upsert_glossary(
        GlossaryEntry(
            id="custom-locus-standi",
            canonical="locus standi",
            spoken_variants=["ലോകസ് സ്റ്റാൻഡി", "lokas standi"],
            script="en",
        )
    )

    reopened = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR)
    settings, presets, glossary, warnings = reopened.load_all()

    assert warnings == []
    assert settings == new_settings
    assert any(
        p.id == "custom-hc-writ" and p.margin_left_in == _CUSTOM_MARGIN_LEFT_IN for p in presets
    )
    standalone = next(g for g in glossary if g.id == "custom-standalone-caveat")
    directional = next(g for g in glossary if g.id == "custom-locus-standi")
    assert standalone.spoken_variants == []
    assert directional.spoken_variants == ["ലോകസ് സ്റ്റാൻഡി", "lokas standi"]

    files = list(data_dir.iterdir())
    assert [f.name for f in files] == [STORE_FILENAME]
    raw_disk = (data_dir / STORE_FILENAME).read_text(encoding="utf-8")
    parsed_disk = json.loads(raw_disk)
    assert set(parsed_disk) == {"schema_version", "settings", "presets", "glossary"}
    for forbidden_key in ("transcript", "dictated_text", "expected_text", "audio", "pcm"):
        assert forbidden_key not in raw_disk


def test_builtin_and_custom_preset_and_glossary_edit_reset_delete_lifecycle(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """Built-ins can be edited and reset to defaults; custom items can be deleted."""
    store = _make_store(tmp_path)
    store.load_all()

    builtin_preset = starter_presets[1]
    edited_preset = builtin_preset.model_copy(
        update={"margin_left_in": _CUSTOM_MARGIN_LEFT_IN, "is_builtin": False}
    )
    presets_after_edit = store.upsert_preset(edited_preset)
    stored_builtin = next(p for p in presets_after_edit if p.id == builtin_preset.id)
    assert stored_builtin.is_builtin is True
    assert stored_builtin.margin_left_in == _CUSTOM_MARGIN_LEFT_IN

    presets_after_reset = store.delete_or_reset_preset(builtin_preset.id)
    reset_preset = next(p for p in presets_after_reset if p.id == builtin_preset.id)
    assert reset_preset == builtin_preset

    custom = _custom_preset("custom-temp", "Temp Court")
    store.upsert_preset(custom)
    store.save_settings(AppSettings(active_preset_id="custom-temp"))
    after_delete = store.delete_or_reset_preset("custom-temp")
    assert all(p.id != "custom-temp" for p in after_delete)
    reloaded_settings, _, _, _ = _make_store(tmp_path).load_all()
    assert reloaded_settings.active_preset_id == AppSettings().active_preset_id

    builtin_term = starter_glossary[0]
    edited_term = builtin_term.model_copy(
        update={"spoken_variants": ["see are pee see"], "is_builtin": False}
    )
    terms_after_edit = store.upsert_glossary(edited_term)
    stored_term = next(g for g in terms_after_edit if g.id == builtin_term.id)
    assert stored_term.is_builtin is True
    assert stored_term.spoken_variants == ["see are pee see"]

    terms_after_reset = store.delete_or_reset_glossary(builtin_term.id)
    reset_term = next(g for g in terms_after_reset if g.id == builtin_term.id)
    assert reset_term == builtin_term

    store.upsert_glossary(GlossaryEntry(id="custom-del", canonical="Caveat", script="en"))
    after_term_delete = store.delete_or_reset_glossary("custom-del")
    assert all(g.id != "custom-del" for g in after_term_delete)


def test_g_l2_schema_v0_and_v1_migration_preserves_user_data(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
) -> None:
    """G-L2: Loading v0 (legacy keys, no schema_version) and v1 migrates cleanly to v2."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    store_path = data_dir / STORE_FILENAME

    v0_payload = {
        "presets": [
            starter_presets[0].model_dump(mode="json"),
            _custom_preset().model_dump(mode="json"),
        ],
        "glossary": [
            {"id": "v0-ml", "term": "ഹർജി", "aliases": ["ഹർജ്ജി"]},
            {"id": "v0-en", "term": "Mandamus", "aliases": ["മാൻഡമസ്"]},
        ],
    }
    store_path.write_text(json.dumps(v0_payload, ensure_ascii=False), encoding="utf-8")

    store = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR)
    settings, presets, glossary, warnings = store.load_all()

    assert warnings == []
    assert settings == AppSettings()
    assert any(p.name == _V0_PRESET_NAME for p in presets)
    ml_entry = next(g for g in glossary if g.id == "v0-ml")
    en_entry = next(g for g in glossary if g.id == "v0-en")
    assert (ml_entry.canonical, ml_entry.script, ml_entry.spoken_variants) == (
        "ഹർജി",
        "ml",
        ["ഹർജ്ജി"],
    )
    assert (en_entry.canonical, en_entry.script) == ("Mandamus", "en")

    migrated_disk = json.loads(store_path.read_text(encoding="utf-8"))
    assert migrated_disk["schema_version"] == STORE_SCHEMA_VERSION

    v1_payload = {
        "schema_version": 1,
        "settings": AppSettings(cpu_threads=_CUSTOM_CPU_THREADS).model_dump(mode="json"),
        "presets": [p.model_dump(mode="json") for p in presets],
        "glossary": [g.model_dump(mode="json") for g in glossary],
    }
    store_path.write_text(json.dumps(v1_payload, ensure_ascii=False), encoding="utf-8")
    v1_settings, v1_presets, v1_glossary, v1_warnings = JsonConfigGlossaryStore(
        data_dir=data_dir, defaults_dir=DEFAULTS_DIR
    ).load_all()
    assert v1_warnings == []
    assert v1_settings.cpu_threads == _CUSTOM_CPU_THREADS
    assert len(v1_presets) == len(presets)
    assert len(v1_glossary) == len(glossary)
    migrated_v1 = json.loads(store_path.read_text(encoding="utf-8"))
    assert migrated_v1["schema_version"] == STORE_SCHEMA_VERSION


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("CrPC", "crpc"),
        ("I.A.", "IA"),
        ("I. A.", "ia"),
        ("Legal Petition", "  legal.petition  "),
        ("കോടതി", "കോടതി"),
    ],
)
def test_normalize_key_equivalence(left: str, right: str) -> None:
    """normalize_key treats case, dots, and whitespace identically."""
    assert normalize_key(left) == normalize_key(right)


@pytest.mark.parametrize("duplicate_term", ["crpc", "CRPC", "C.R.P.C.", "IA", "i.a.", "WP(C)"])
def test_s09_rejects_normalized_duplicate_glossary_without_overwriting(
    tmp_path: Path, duplicate_term: str
) -> None:
    """S-09/G-05: Normalized duplicate glossary terms raise ValidationError without overwriting."""
    store = _make_store(tmp_path)
    _, _, before_glossary, _ = store.load_all()
    before_disk = (tmp_path / "data" / STORE_FILENAME).read_text(encoding="utf-8")

    with pytest.raises(ValidationError):
        store.upsert_glossary(
            GlossaryEntry(
                id="custom-dup-term",
                canonical=duplicate_term,
                spoken_variants=["alias"],
                script="en",
            )
        )

    _, _, after_glossary, _ = _make_store(tmp_path).load_all()
    assert after_glossary == before_glossary
    assert (tmp_path / "data" / STORE_FILENAME).read_text(encoding="utf-8") == before_disk


def test_s09_rejects_blank_oversized_and_invalid_entries(tmp_path: Path) -> None:
    """S-09/G-05: Rejects blank, punctuation-only, control, oversized, and invalid values."""
    store = _make_store(tmp_path)
    _, before_presets, before_glossary, _ = store.load_all()

    invalid_presets = [
        _custom_preset(name="   "),
        _custom_preset(name="..."),
        _custom_preset(name="A" * (MAX_PRESET_NAME_LEN + 1)),
        _custom_preset(name="Bad\x00Name"),
        _custom_preset(name="Legal.Petition"),
        _custom_preset().model_copy(update={"margin_left_in": MAX_MARGIN_IN + 0.5}),
        _custom_preset().model_copy(update={"line_spacing": MAX_LINE_SPACING + 1.0}),
        _custom_preset().model_copy(
            update={"formatting": FormattingState(font_size_pt=MAX_FONT_SIZE_PT + 1.0)}
        ),
        _custom_preset().model_copy(
            update={"formatting": FormattingState().model_copy(update={"font_size_pt": math.nan})}
        ),
        _custom_preset().model_copy(
            update={"formatting": FormattingState().model_copy(update={"font_size_pt": math.inf})}
        ),
    ]
    for bad_preset in invalid_presets:
        with pytest.raises(ValidationError):
            store.upsert_preset(bad_preset)

    invalid_entries = [
        GlossaryEntry(id="bad-1", canonical="   ", script="en"),
        GlossaryEntry(id="bad-2", canonical="...", script="en"),
        GlossaryEntry(id="bad-3", canonical="X" * (MAX_GLOSSARY_TEXT_LEN + 1), script="en"),
        GlossaryEntry(id="bad-4", canonical="Valid", spoken_variants=["   "], script="en"),
        GlossaryEntry(
            id="bad-5",
            canonical="TooMany",
            spoken_variants=[f"v{i}" for i in range(MAX_SPOKEN_VARIANTS + 1)],
            script="en",
        ),
    ]
    for bad_entry in invalid_entries:
        with pytest.raises(ValidationError):
            store.upsert_glossary(bad_entry)

    with pytest.raises(ValidationError):
        store.save_settings(AppSettings(cpu_threads=999))
    with pytest.raises(ValidationError):
        store.delete_or_reset_preset("   ")
    with pytest.raises(ValidationError):
        store.delete_or_reset_glossary("   ")

    _, after_presets, after_glossary, _ = _make_store(tmp_path).load_all()
    assert after_presets == before_presets
    assert after_glossary == before_glossary


def test_s09_supports_400_terms_and_120_char_tribunal_name(tmp_path: Path) -> None:
    """S-09: Handles ~400 legal glossary terms including long tribunal names under 1 MB."""
    store = _make_store(tmp_path)
    store.load_all()
    store.upsert_glossary(
        GlossaryEntry(
            id="custom-tribunal",
            canonical=_TRIBUNE_120_NAME,
            spoken_variants=["CESTAT Bengaluru"],
            script="en",
        )
    )
    for idx in range(_LARGE_TERM_COUNT):
        store.upsert_glossary(
            GlossaryEntry(
                id=f"custom-tax-{idx}",
                canonical=f"Tax Term {idx}",
                spoken_variants=[f"tax alias {idx}"],
                script="en",
            )
        )

    store_size = (tmp_path / "data" / STORE_FILENAME).stat().st_size
    assert store_size < _MAX_STORE_BYTES
    _, _, loaded_glossary, _ = _make_store(tmp_path).load_all()
    assert any(g.canonical == _TRIBUNE_120_NAME for g in loaded_glossary)
    assert len(loaded_glossary) >= _LARGE_TERM_COUNT


@pytest.mark.parametrize(
    "corrupt_bytes",
    [
        b'{"schema_version": 2, "settings": ',
        b"{not valid json",
        b"[]",
        b'{"schema_version": true}',
        b'{"schema_version": 99, "presets": [], "glossary": []}',
        b'{"schema_version": 2, "settings": "wrong", "presets": [], "glossary": []}',
        b"\xff\xfe\x00\x00invalid-utf8",
    ],
)
def test_s13_corrupted_store_falls_back_to_defaults_with_warning(
    tmp_path: Path,
    corrupt_bytes: bytes,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """S-13/G-01: Corrupt/truncated/invalid JSON recovers cleanly to defaults with a warning."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    store_path = data_dir / STORE_FILENAME
    store_path.write_bytes(corrupt_bytes)

    settings, presets, glossary, warnings = JsonConfigGlossaryStore(
        data_dir=data_dir, defaults_dir=DEFAULTS_DIR
    ).load_all()

    assert warnings == [CORRUPT_RECOVERY_WARNING]
    assert settings == AppSettings()
    assert [p.id for p in presets] == [p.id for p in starter_presets]
    assert [g.id for g in glossary] == [g.id for g in starter_glossary]

    _, _, _, second_warnings = JsonConfigGlossaryStore(
        data_dir=data_dir, defaults_dir=DEFAULTS_DIR
    ).load_all()
    assert second_warnings == []


def test_atomic_write_uses_fsync_and_os_replace_with_zero_stray_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Atomic writes invoke os.fsync + os.replace on a .tmp file and leave zero .tmp files."""
    data_dir = tmp_path / "data"
    store = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR)
    store.load_all()

    fsync_calls: list[int] = []
    replace_calls: list[tuple[Path, Path]] = []
    real_fsync = os.fsync
    real_replace = os.replace

    def spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        real_fsync(fd)

    def spy_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        replace_calls.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", spy_fsync)
    monkeypatch.setattr(os, "replace", spy_replace)

    store.upsert_preset(_custom_preset())

    assert len(fsync_calls) == 1
    assert len(replace_calls) == 1
    src_path, dst_path = replace_calls[0]
    assert src_path.suffix == ".tmp"
    assert src_path.parent == data_dir
    assert dst_path == data_dir / STORE_FILENAME
    assert list(data_dir.glob("*.tmp")) == []


def test_atomic_write_replace_failure_cleans_tmp_and_preserves_valid_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated os.replace failure leaves previous valid file intact and removes .tmp file."""
    data_dir = tmp_path / "data"
    store = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR)
    store.load_all()
    store_path = data_dir / STORE_FILENAME
    valid_before = store_path.read_text(encoding="utf-8")

    stray_tmp = data_dir / ".stale.tmp"
    stray_tmp.write_text("leftover", encoding="utf-8")

    def fail_replace(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise OSError("Simulated replace failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(StoreCorruptError):
        store.upsert_preset(_custom_preset())

    assert store_path.read_text(encoding="utf-8") == valid_before
    assert [p.name for p in data_dir.glob("*.tmp")] == [".stale.tmp"]

    monkeypatch.undo()
    JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR).load_all()
    assert list(data_dir.glob("*.tmp")) == []


def test_atomic_write_json_direct_oserror_cleanup_and_backup_stubs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """atomic_write_json cleans up on OSError; missing defaults & missing backup raise errors."""
    target = tmp_path / "direct.json"
    atomic_write_json(target, AppSettings())
    assert target.is_file()
    assert list(tmp_path.glob("*.tmp")) == []

    def fail_fsync(_fd: int) -> None:
        raise OSError("Simulated disk full")

    monkeypatch.setattr(os, "fsync", fail_fsync)
    with pytest.raises(OSError):
        atomic_write_json(tmp_path / "failed.json", AppSettings())
    assert not (tmp_path / "failed.json").exists()
    assert list(tmp_path.glob("*.tmp")) == []
    monkeypatch.undo()

    with pytest.raises(StoreCorruptError):
        JsonConfigGlossaryStore(data_dir=tmp_path / "d", defaults_dir=tmp_path / "missing")

    store = _make_store(tmp_path)
    backup_path = tmp_path / "b.json"
    store.export_backup(backup_path)
    assert backup_path.is_file()
    with pytest.raises(BackupError):
        store.preview_import(tmp_path / "missing-backup.json")


def test_reset_renamed_builtin_colliding_with_custom_raises_without_mutating_state(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """Resetting a renamed built-in raises ValidationError if its default key now collides."""
    store = _make_store(tmp_path)
    store.load_all()
    store_path = tmp_path / "data" / STORE_FILENAME

    builtin_preset = starter_presets[0]
    store.upsert_preset(builtin_preset.model_copy(update={"name": "Renamed Builtin Preset"}))
    store.upsert_preset(_custom_preset("custom-preset-collision", builtin_preset.name.lower()))

    builtin_term = starter_glossary[0]
    store.upsert_glossary(builtin_term.model_copy(update={"canonical": "Renamed Builtin Term"}))
    store.upsert_glossary(
        GlossaryEntry(
            id="custom-glossary-collision",
            canonical=builtin_term.canonical.lower(),
            spoken_variants=["alias"],
            script=builtin_term.script,
        )
    )

    disk_before = store_path.read_text(encoding="utf-8")

    with pytest.raises(ValidationError):
        store.delete_or_reset_preset(builtin_preset.id)
    assert store_path.read_text(encoding="utf-8") == disk_before

    with pytest.raises(ValidationError):
        store.delete_or_reset_glossary(builtin_term.id)
    assert store_path.read_text(encoding="utf-8") == disk_before

    # Verify in-memory lists were not mutated either by flushing settings through the same instance.
    store.save_settings(AppSettings(cpu_threads=_CUSTOM_CPU_THREADS))
    _, reloaded_presets, reloaded_glossary, _ = _make_store(tmp_path).load_all()
    assert any(
        p.id == builtin_preset.id and p.name == "Renamed Builtin Preset" for p in reloaded_presets
    )
    assert any(p.id == "custom-preset-collision" for p in reloaded_presets)
    assert any(
        g.id == builtin_term.id and g.canonical == "Renamed Builtin Term" for g in reloaded_glossary
    )
    assert any(g.id == "custom-glossary-collision" for g in reloaded_glossary)


def test_glossary_deduplicates_raw_variants_before_limit_check(tmp_path: Path) -> None:
    """GlossaryEntry with >MAX_SPOKEN_VARIANTS raw aliases succeeds when deduped <= limit."""
    store = _make_store(tmp_path)
    store.load_all()

    raw_variants = [
        f"alias {idx % _UNIQUE_DEDUP_VARIANTS}"
        for idx in range(_UNIQUE_DEDUP_VARIANTS * _RAW_DUPLICATE_MULTIPLIER)
    ]
    assert len(raw_variants) > MAX_SPOKEN_VARIANTS

    updated = store.upsert_glossary(
        GlossaryEntry(
            id="custom-dedup-variants",
            canonical="Mandamus",
            spoken_variants=raw_variants,
            script="en",
        )
    )
    saved = next(g for g in updated if g.id == "custom-dedup-variants")
    assert saved.spoken_variants == [f"alias {idx}" for idx in range(_UNIQUE_DEDUP_VARIANTS)]


def test_cleanup_temp_files_preserves_non_dotfile_tmp(tmp_path: Path) -> None:
    """cleanup_temp_files deletes leftover dotfile .tmp temps while keeping regular .tmp files."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    dot_tmp = data_dir / ".studio_store.json.stale.tmp"
    regular_tmp = data_dir / "user_notes.tmp"
    dot_tmp.write_text("stale", encoding="utf-8")
    regular_tmp.write_text("keep", encoding="utf-8")

    cleanup_temp_files(data_dir)

    assert not dot_tmp.exists()
    assert regular_tmp.is_file()
    assert regular_tmp.read_text(encoding="utf-8") == "keep"


def test_store_persists_input_device_name_and_excludes_from_backup(tmp_path: Path) -> None:
    """AppSettings.input_device_name persists locally, normalizes blanks, and skips backups."""
    data_dir = tmp_path / "data"
    store = JsonConfigGlossaryStore(data_dir=data_dir, defaults_dir=DEFAULTS_DIR)
    store.load_all()

    store.save_settings(AppSettings(input_device_name="  USB Headset Mic  "))
    reloaded, _, _, warnings = JsonConfigGlossaryStore(
        data_dir=data_dir, defaults_dir=DEFAULTS_DIR
    ).load_all()
    assert warnings == []
    assert reloaded.input_device_name == "USB Headset Mic"

    backup_path = tmp_path / "legal-studio-backup.json"
    store.export_backup(backup_path)
    backup_text = backup_path.read_text(encoding="utf-8")
    parsed_backup = json.loads(backup_text)
    assert "settings" not in parsed_backup
    assert "input_device_name" not in backup_text
    assert "USB Headset Mic" not in backup_text

    store.save_settings(AppSettings(input_device_name="   "))
    reset_settings, _, _, _ = JsonConfigGlossaryStore(
        data_dir=data_dir, defaults_dir=DEFAULTS_DIR
    ).load_all()
    assert reset_settings.input_device_name is None


def test_store_v2_without_input_device_name_is_backwards_compatible(
    tmp_path: Path,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """Existing v2 studio_store.json without input_device_name loads with None default."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    v2_legacy_payload = {
        "schema_version": STORE_SCHEMA_VERSION,
        "settings": {
            "engine_profile": "balanced",
            "cpu_threads": 4,
            "active_preset_id": "builtin-legal-petition",
            "formatting": FormattingState().model_dump(mode="json"),
        },
        "presets": [p.model_dump(mode="json") for p in starter_presets],
        "glossary": [g.model_dump(mode="json") for g in starter_glossary],
    }
    (data_dir / STORE_FILENAME).write_text(
        json.dumps(v2_legacy_payload, ensure_ascii=False), encoding="utf-8"
    )

    settings, presets, glossary, warnings = JsonConfigGlossaryStore(
        data_dir=data_dir, defaults_dir=DEFAULTS_DIR
    ).load_all()

    assert warnings == []
    assert settings.input_device_name is None
    assert len(presets) == len(starter_presets)
    assert len(glossary) == len(starter_glossary)


def test_store_rejects_control_chars_and_oversized_input_device_name(tmp_path: Path) -> None:
    """ValidationError is raised for control characters or oversized input_device_name."""
    store = _make_store(tmp_path)
    store.load_all()

    with pytest.raises(ValidationError):
        store.save_settings(AppSettings(input_device_name="Bad\x00Mic"))
    with pytest.raises(ValidationError):
        store.save_settings(AppSettings(input_device_name="M" * (MAX_INPUT_DEVICE_NAME_LEN + 1)))
