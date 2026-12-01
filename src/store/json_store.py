"""Local atomic JSON store for AppSettings, LayoutPresets, and GlossaryEntries."""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from src.domain.enums import ConflictChoice
from src.domain.errors import StoreCorruptError, ValidationError
from src.domain.models import AppSettings, GlossaryEntry, ImportPreview, LayoutPreset
from src.store.atomic_io import atomic_write_json, cleanup_temp_files
from src.store.backup import (
    DefaultIdSets,
    build_import_preview,
    export_backup_file,
    merge_backup_items,
    read_and_validate_backup,
)
from src.store.validation import (
    STORE_SCHEMA_VERSION,
    PersistedStore,
    ensure_unique_glossary_key,
    ensure_unique_preset_name,
    normalize_unicode_text,
    parse_and_migrate_store,
    validate_app_settings,
    validate_glossary_entry,
    validate_layout_preset,
    validate_persisted_store,
)

STORE_FILENAME = "studio_store.json"
CORRUPT_RECOVERY_WARNING = (
    "Your saved presets or glossary file was damaged and has been restored to built-in defaults."
)

_LOGGER = logging.getLogger(__name__)


_PRESETS_ADAPTER: TypeAdapter[list[LayoutPreset]] = TypeAdapter(list[LayoutPreset])
_GLOSSARY_ADAPTER: TypeAdapter[list[GlossaryEntry]] = TypeAdapter(list[GlossaryEntry])


def _load_defaults[TItem: (LayoutPreset, GlossaryEntry)](
    path: Path, adapter: TypeAdapter[list[TItem]]
) -> list[TItem]:
    try:
        raw = path.read_text(encoding="utf-8")
        return list(adapter.validate_json(raw))
    except (OSError, PydanticValidationError, ValueError) as exc:
        raise StoreCorruptError(
            f"Built-in default file '{path.name}' is missing or invalid."
        ) from exc


def _upsert_by_id[TItem: (LayoutPreset, GlossaryEntry)](
    items: list[TItem], clean_item: TItem
) -> list[TItem]:
    updated = list(items)
    for idx, existing in enumerate(updated):
        if existing.id == clean_item.id:
            updated[idx] = clean_item
            return updated
    updated.append(clean_item)
    return updated


def _reset_or_delete_by_id[TItem: (LayoutPreset, GlossaryEntry)](
    items: list[TItem],
    defaults_by_id: dict[str, TItem],
    target_id: str,
) -> list[TItem]:
    if target_id not in defaults_by_id:
        return [item for item in items if item.id != target_id]
    default_item = defaults_by_id[target_id]
    updated = list(items)
    for idx, existing in enumerate(updated):
        if existing.id == target_id:
            updated[idx] = default_item
            return updated
    updated.append(default_item)
    return updated


class JsonConfigGlossaryStore:
    """Atomic local JSON persistence adapter implementing ConfigStorePort."""

    def __init__(self, data_dir: Path, defaults_dir: Path) -> None:
        self._data_dir = data_dir
        self._store_path = data_dir / STORE_FILENAME
        self._default_presets = [
            validate_layout_preset(item)
            for item in _load_defaults(defaults_dir / "starter_presets.json", _PRESETS_ADAPTER)
        ]
        self._default_glossary = [
            validate_glossary_entry(item)
            for item in _load_defaults(defaults_dir / "starter_glossary.json", _GLOSSARY_ADAPTER)
        ]
        self._default_presets_by_id = {p.id: p for p in self._default_presets}
        self._default_glossary_by_id = {g.id: g for g in self._default_glossary}
        self._loaded = False
        self._settings = AppSettings()
        self._presets: list[LayoutPreset] = []
        self._glossary: list[GlossaryEntry] = []

    def _build_default_store(self) -> PersistedStore:
        return PersistedStore(
            schema_version=STORE_SCHEMA_VERSION,
            settings=validate_app_settings(AppSettings()),
            presets=list(self._default_presets),
            glossary=list(self._default_glossary),
        )

    def _apply_store(self, store: PersistedStore) -> None:
        self._settings = store.settings
        self._presets = list(store.presets)
        self._glossary = list(store.glossary)
        self._loaded = True

    def _persist_store(self, store: PersistedStore) -> None:
        try:
            atomic_write_json(self._store_path, store)
        except OSError as exc:
            raise StoreCorruptError("Unable to write configuration file to disk.") from exc
        self._apply_store(store)

    def load_all(
        self,
    ) -> tuple[AppSettings, list[LayoutPreset], list[GlossaryEntry], list[str]]:
        """Load persisted config, presets, and glossary; recover defaults on corruption."""
        cleanup_temp_files(self._data_dir)
        warnings: list[str] = []
        if not self._store_path.exists():
            self._persist_store(self._build_default_store())
            _LOGGER.info(
                "store_initialized presets=%d glossary=%d",
                len(self._presets),
                len(self._glossary),
            )
            return self._settings, list(self._presets), list(self._glossary), warnings

        try:
            raw_text = self._store_path.read_text(encoding="utf-8")
            store, was_migrated = parse_and_migrate_store(raw_text)
        except (
            OSError,
            UnicodeDecodeError,
            ValueError,
            PydanticValidationError,
            ValidationError,
        ) as exc:
            _LOGGER.warning("store_corrupt_recovered error_type=%s", type(exc).__name__)
            self._persist_store(self._build_default_store())
            warnings.append(CORRUPT_RECOVERY_WARNING)
            return self._settings, list(self._presets), list(self._glossary), warnings

        if was_migrated:
            self._persist_store(store)
            _LOGGER.info("store_migrated schema_version=%d", STORE_SCHEMA_VERSION)
        else:
            self._apply_store(store)
        return self._settings, list(self._presets), list(self._glossary), warnings

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load_all()

    def _save_snapshot(
        self,
        *,
        settings: AppSettings | None = None,
        presets: list[LayoutPreset] | None = None,
        glossary: list[GlossaryEntry] | None = None,
    ) -> PersistedStore:
        return PersistedStore(
            schema_version=STORE_SCHEMA_VERSION,
            settings=self._settings if settings is None else settings,
            presets=list(self._presets) if presets is None else presets,
            glossary=list(self._glossary) if glossary is None else glossary,
        )

    def save_settings(self, settings: AppSettings) -> None:
        """Persist updated Studio preferences atomically."""
        self._ensure_loaded()
        self._persist_store(self._save_snapshot(settings=validate_app_settings(settings)))

    def upsert_preset(self, preset: LayoutPreset) -> list[LayoutPreset]:
        """Insert or update a layout preset while rejecting normalized duplicate names."""
        self._ensure_loaded()
        clean = validate_layout_preset(preset)
        if clean.id in self._default_presets_by_id:
            clean = clean.model_copy(update={"is_builtin": True})
        ensure_unique_preset_name(clean, self._presets)
        self._persist_store(self._save_snapshot(presets=_upsert_by_id(self._presets, clean)))
        return list(self._presets)

    def delete_or_reset_preset(self, preset_id: str) -> list[LayoutPreset]:
        """Reset a built-in starter preset to defaults or delete a custom preset."""
        self._ensure_loaded()
        clean_id = normalize_unicode_text(preset_id)
        if not clean_id:
            raise ValidationError("Preset ID cannot be blank.")
        if clean_id in self._default_presets_by_id:
            remaining = [item for item in self._presets if item.id != clean_id]
            ensure_unique_preset_name(self._default_presets_by_id[clean_id], remaining)
        updated = _reset_or_delete_by_id(self._presets, self._default_presets_by_id, clean_id)
        next_settings = self._resolve_active_preset(updated, clean_id)
        self._persist_store(self._save_snapshot(settings=next_settings, presets=updated))
        return list(self._presets)

    def _resolve_active_preset(self, presets: list[LayoutPreset], deleted_id: str) -> AppSettings:
        if (
            deleted_id in self._default_presets_by_id
            or self._settings.active_preset_id != deleted_id
            or not presets
        ):
            return self._settings
        ids = {p.id for p in presets}
        default_id = AppSettings().active_preset_id
        fallback_id = default_id if default_id in ids else presets[0].id
        return self._settings.model_copy(update={"active_preset_id": fallback_id})

    def upsert_glossary(self, entry: GlossaryEntry) -> list[GlossaryEntry]:
        """Insert or update a glossary term while rejecting normalized duplicate keys."""
        self._ensure_loaded()
        clean = validate_glossary_entry(entry)
        if clean.id in self._default_glossary_by_id:
            clean = clean.model_copy(update={"is_builtin": True})
        ensure_unique_glossary_key(clean, self._glossary)
        self._persist_store(self._save_snapshot(glossary=_upsert_by_id(self._glossary, clean)))
        return list(self._glossary)

    def delete_or_reset_glossary(self, entry_id: str) -> list[GlossaryEntry]:
        """Reset a built-in starter glossary entry to defaults or delete a custom entry."""
        self._ensure_loaded()
        clean_id = normalize_unicode_text(entry_id)
        if not clean_id:
            raise ValidationError("Glossary entry ID cannot be blank.")
        if clean_id in self._default_glossary_by_id:
            remaining = [item for item in self._glossary if item.id != clean_id]
            ensure_unique_glossary_key(self._default_glossary_by_id[clean_id], remaining)
        updated = _reset_or_delete_by_id(self._glossary, self._default_glossary_by_id, clean_id)
        self._persist_store(self._save_snapshot(glossary=updated))
        return list(self._glossary)

    def export_backup(self, path: Path) -> None:
        """Export presets and glossary to a portable backup file."""
        self._ensure_loaded()
        export_backup_file(path, self._presets, self._glossary)

    def preview_import(self, path: Path) -> ImportPreview:
        """Preview backup import and detect conflicts against current local data."""
        self._ensure_loaded()
        payload = read_and_validate_backup(path)
        return build_import_preview(payload, self._presets, self._glossary)

    def apply_import(
        self,
        preview: ImportPreview,
        decisions: dict[str, ConflictChoice],
    ) -> tuple[list[LayoutPreset], list[GlossaryEntry]]:
        """Apply backup import with conflict decisions atomically."""
        self._ensure_loaded()
        merged_presets, merged_glossary = merge_backup_items(
            preview,
            decisions,
            self._presets,
            self._glossary,
            DefaultIdSets(
                presets=self._default_presets_by_id.keys(),
                glossary=self._default_glossary_by_id.keys(),
            ),
        )
        candidate = validate_persisted_store(
            self._save_snapshot(presets=merged_presets, glossary=merged_glossary)
        )
        self._persist_store(candidate)
        return list(self._presets), list(self._glossary)
