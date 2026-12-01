"""Local atomic JSON configuration, presets, and legal glossary store."""

from src.store.atomic_io import atomic_write_json, cleanup_temp_files
from src.store.json_store import (
    CORRUPT_RECOVERY_WARNING,
    STORE_FILENAME,
    JsonConfigGlossaryStore,
)
from src.store.validation import (
    STORE_SCHEMA_VERSION,
    PersistedStore,
    ensure_unique_glossary_key,
    ensure_unique_preset_name,
    normalize_key,
    normalize_unicode_text,
    parse_and_migrate_store,
    validate_app_settings,
    validate_formatting_state,
    validate_glossary_entry,
    validate_layout_preset,
    validate_persisted_store,
)

__all__ = [
    "CORRUPT_RECOVERY_WARNING",
    "STORE_FILENAME",
    "STORE_SCHEMA_VERSION",
    "JsonConfigGlossaryStore",
    "PersistedStore",
    "atomic_write_json",
    "cleanup_temp_files",
    "ensure_unique_glossary_key",
    "ensure_unique_preset_name",
    "normalize_key",
    "normalize_unicode_text",
    "parse_and_migrate_store",
    "validate_app_settings",
    "validate_formatting_state",
    "validate_glossary_entry",
    "validate_layout_preset",
    "validate_persisted_store",
]
