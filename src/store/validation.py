"""Validation, NFC/key normalization, and schema migration for store data."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict

from src.domain.constants import MALAYALAM_UNICODE_END, MALAYALAM_UNICODE_START
from src.domain.errors import ValidationError
from src.domain.models import AppSettings, FormattingState, GlossaryEntry, LayoutPreset

STORE_SCHEMA_VERSION: Literal[2] = 2
MAX_ID_LEN = 128
MAX_PRESET_NAME_LEN = 128
MAX_FONT_NAME_LEN = 128
MAX_GLOSSARY_TEXT_LEN = 256
MAX_INPUT_DEVICE_NAME_LEN = 256
MAX_SPOKEN_VARIANTS = 50
MIN_FONT_SIZE_PT = 4.0
MAX_FONT_SIZE_PT = 144.0
MAX_MARGIN_IN = 10.0
MIN_LINE_SPACING = 0.5
MAX_LINE_SPACING = 10.0
MAX_CPU_THREADS = 128

_ASCII_CTRL_LIMIT = 0x20
_ASCII_DEL = 0x7F
_KEY_STRIP_PATTERN = re.compile(r"[.\s]+")
_ALLOWED_LEGACY_KEYS = frozenset({"schema_version", "settings", "presets", "glossary"})


class PersistedStore(BaseModel):
    """Schema-versioned on-disk configuration, presets, and glossary snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[2] = STORE_SCHEMA_VERSION
    settings: AppSettings
    presets: list[LayoutPreset]
    glossary: list[GlossaryEntry]


def normalize_unicode_text(value: str) -> str:
    """Normalize text to Unicode NFC and trim surrounding whitespace."""
    return unicodedata.normalize("NFC", value).strip()


def normalize_key(value: str) -> str:
    """Normalize a preset name or glossary term for case/dot/space-insensitive uniqueness."""
    nfc = unicodedata.normalize("NFC", value)
    return _KEY_STRIP_PATTERN.sub("", nfc).casefold()


def _validate_text_field(
    value: str, label: str, max_len: int, *, require_key_chars: bool = False
) -> str:
    cleaned = normalize_unicode_text(value)
    if not cleaned:
        raise ValidationError(f"{label} cannot be blank.")
    if len(cleaned) > max_len:
        raise ValidationError(f"{label} must be {max_len} characters or fewer.")
    if any(ord(ch) < _ASCII_CTRL_LIMIT or ord(ch) == _ASCII_DEL for ch in cleaned):
        raise ValidationError(f"{label} contains invalid control characters.")
    if require_key_chars and not normalize_key(cleaned):
        raise ValidationError(f"{label} must contain letters or numbers.")
    return cleaned


def _validate_finite_range(value: float, label: str, min_val: float, max_val: float) -> float:
    if not math.isfinite(value) or value < min_val or value > max_val:
        raise ValidationError(f"{label} must be between {min_val} and {max_val}.")
    return float(value)


def validate_formatting_state(fmt: FormattingState) -> FormattingState:
    """Validate and NFC-normalize typography and alignment settings."""
    ml_font = _validate_text_field(fmt.malayalam_font, "Malayalam font", MAX_FONT_NAME_LEN)
    en_font = _validate_text_field(fmt.english_font, "English font", MAX_FONT_NAME_LEN)
    size_pt = _validate_finite_range(
        fmt.font_size_pt, "Font size", MIN_FONT_SIZE_PT, MAX_FONT_SIZE_PT
    )
    return fmt.model_copy(
        update={"malayalam_font": ml_font, "english_font": en_font, "font_size_pt": size_pt}
    )


def _validate_optional_device_name(device_name: str | None) -> str | None:
    if device_name is None:
        return None
    cleaned = normalize_unicode_text(device_name)
    if not cleaned:
        return None
    return _validate_text_field(cleaned, "Input device name", MAX_INPUT_DEVICE_NAME_LEN)


def validate_app_settings(settings: AppSettings) -> AppSettings:
    """Validate and normalize persisted Studio application settings."""
    preset_id = _validate_text_field(settings.active_preset_id, "Active preset ID", MAX_ID_LEN)
    if settings.cpu_threads < 1 or settings.cpu_threads > MAX_CPU_THREADS:
        raise ValidationError(f"CPU threads must be between 1 and {MAX_CPU_THREADS}.")
    return settings.model_copy(
        update={
            "active_preset_id": preset_id,
            "formatting": validate_formatting_state(settings.formatting),
            "input_device_name": _validate_optional_device_name(settings.input_device_name),
        }
    )


def validate_layout_preset(preset: LayoutPreset) -> LayoutPreset:
    """Validate and NFC-normalize a layout preset."""
    preset_id = _validate_text_field(preset.id, "Preset ID", MAX_ID_LEN)
    name = _validate_text_field(
        preset.name, "Preset name", MAX_PRESET_NAME_LEN, require_key_chars=True
    )
    return preset.model_copy(
        update={
            "id": preset_id,
            "name": name,
            "formatting": validate_formatting_state(preset.formatting),
            "margin_left_in": _validate_finite_range(
                preset.margin_left_in, "Left margin", 0.0, MAX_MARGIN_IN
            ),
            "margin_right_in": _validate_finite_range(
                preset.margin_right_in, "Right margin", 0.0, MAX_MARGIN_IN
            ),
            "margin_top_in": _validate_finite_range(
                preset.margin_top_in, "Top margin", 0.0, MAX_MARGIN_IN
            ),
            "margin_bottom_in": _validate_finite_range(
                preset.margin_bottom_in, "Bottom margin", 0.0, MAX_MARGIN_IN
            ),
            "line_spacing": _validate_finite_range(
                preset.line_spacing, "Line spacing", MIN_LINE_SPACING, MAX_LINE_SPACING
            ),
        }
    )


def validate_glossary_entry(entry: GlossaryEntry) -> GlossaryEntry:
    """Validate and NFC-normalize a glossary entry and its directional spoken variants."""
    entry_id = _validate_text_field(entry.id, "Glossary entry ID", MAX_ID_LEN)
    canonical = _validate_text_field(
        entry.canonical, "Glossary term", MAX_GLOSSARY_TEXT_LEN, require_key_chars=True
    )
    deduped_variants: list[str] = []
    seen_variants: set[str] = set()
    for raw_variant in entry.spoken_variants:
        cleaned = _validate_text_field(
            raw_variant, "Spoken alias", MAX_GLOSSARY_TEXT_LEN, require_key_chars=True
        )
        if cleaned not in seen_variants:
            seen_variants.add(cleaned)
            deduped_variants.append(cleaned)
    if len(deduped_variants) > MAX_SPOKEN_VARIANTS:
        raise ValidationError(
            f"Glossary entry cannot have more than {MAX_SPOKEN_VARIANTS} spoken variants."
        )
    return entry.model_copy(
        update={"id": entry_id, "canonical": canonical, "spoken_variants": deduped_variants}
    )


def ensure_unique_preset_name(candidate: LayoutPreset, existing: list[LayoutPreset]) -> None:
    """Reject a preset if another entry shares the same normalized name."""
    target_key = normalize_key(candidate.name)
    for item in existing:
        if item.id != candidate.id and normalize_key(item.name) == target_key:
            raise ValidationError(f"A layout preset matching '{candidate.name}' already exists.")


def ensure_unique_glossary_key(candidate: GlossaryEntry, existing: list[GlossaryEntry]) -> None:
    """Reject a glossary entry if another entry shares the same normalized canonical key."""
    target_key = normalize_key(candidate.canonical)
    for item in existing:
        if item.id != candidate.id and normalize_key(item.canonical) == target_key:
            raise ValidationError(
                f"A glossary entry matching '{candidate.canonical}' already exists."
            )


def _infer_script(text: str) -> Literal["ml", "en"]:
    for ch in text:
        if MALAYALAM_UNICODE_START <= ord(ch) <= MALAYALAM_UNICODE_END:
            return "ml"
    return "en"


def _migrate_v0_glossary_item(item: object) -> object:
    if not isinstance(item, dict):
        return item
    migrated = dict(item)
    if "canonical" not in migrated and "term" in migrated:
        migrated["canonical"] = migrated.pop("term")
    if "spoken_variants" not in migrated and "aliases" in migrated:
        migrated["spoken_variants"] = migrated.pop("aliases")
    if "script" not in migrated and isinstance(migrated.get("canonical"), str):
        migrated["script"] = _infer_script(migrated["canonical"])
    return migrated


def _migrate_legacy_payload(raw: dict[str, object], version: int) -> dict[str, object]:
    if version not in (0, 1):
        raise ValueError(f"Unsupported schema_version={version}")
    if not set(raw).issubset(_ALLOWED_LEGACY_KEYS):
        raise ValueError("Unexpected keys in legacy store")
    presets = raw.get("presets")
    glossary = raw.get("glossary")
    if not isinstance(presets, list) or not isinstance(glossary, list):
        raise ValueError("Missing presets or glossary lists in legacy store")
    settings = raw.get("settings")
    if settings is None:
        settings = AppSettings().model_dump(mode="json")
    migrated_glossary = (
        [_migrate_v0_glossary_item(item) for item in glossary] if version == 0 else glossary
    )
    return {
        "schema_version": STORE_SCHEMA_VERSION,
        "settings": settings,
        "presets": presets,
        "glossary": migrated_glossary,
    }


def validate_persisted_store(store: PersistedStore) -> PersistedStore:
    """Validate and normalize every item inside a parsed PersistedStore."""
    clean_settings = validate_app_settings(store.settings)
    clean_presets: list[LayoutPreset] = []
    seen_preset_ids: set[str] = set()
    for preset in store.presets:
        clean_preset = validate_layout_preset(preset)
        if clean_preset.id in seen_preset_ids:
            raise ValidationError("Duplicate preset ID in persisted store.")
        ensure_unique_preset_name(clean_preset, clean_presets)
        seen_preset_ids.add(clean_preset.id)
        clean_presets.append(clean_preset)

    clean_glossary: list[GlossaryEntry] = []
    seen_glossary_ids: set[str] = set()
    for entry in store.glossary:
        clean_entry = validate_glossary_entry(entry)
        if clean_entry.id in seen_glossary_ids:
            raise ValidationError("Duplicate glossary ID in persisted store.")
        ensure_unique_glossary_key(clean_entry, clean_glossary)
        seen_glossary_ids.add(clean_entry.id)
        clean_glossary.append(clean_entry)

    return PersistedStore(
        schema_version=STORE_SCHEMA_VERSION,
        settings=clean_settings,
        presets=clean_presets,
        glossary=clean_glossary,
    )


def parse_and_migrate_store(raw_text: str) -> tuple[PersistedStore, bool]:
    """Parse JSON store, migrate v0/v1 schemas to current version, and validate."""
    parsed = json.loads(raw_text)
    if not isinstance(parsed, dict):
        raise ValueError("Store root must be a JSON object")
    version = parsed.get("schema_version", 0)
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError("Invalid schema_version type")
    was_migrated = version != STORE_SCHEMA_VERSION
    payload = _migrate_legacy_payload(parsed, version) if was_migrated else parsed
    store = PersistedStore.model_validate(payload)
    return validate_persisted_store(store), was_migrated
