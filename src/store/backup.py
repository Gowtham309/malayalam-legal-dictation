"""Portable JSON backup export, validation, conflict preview, and merge helpers."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

from pydantic import ValidationError as PydanticValidationError

from src.domain.constants import BACKUP_SCHEMA_VERSION
from src.domain.enums import ConflictChoice
from src.domain.errors import BackupError, ValidationError
from src.domain.models import (
    BackupPayload,
    GlossaryEntry,
    ImportConflict,
    ImportPreview,
    LayoutPreset,
)
from src.store.atomic_io import atomic_write_json
from src.store.validation import (
    MAX_ID_LEN,
    ensure_unique_glossary_key,
    ensure_unique_preset_name,
    normalize_key,
    validate_glossary_entry,
    validate_layout_preset,
)

_LOGGER = logging.getLogger(__name__)
_WRITE_ERR = "Could not save the backup file. Check destination permissions and disk space."
_READ_ERR = "Could not read the backup file. Check that it exists and is valid UTF-8."
_CORRUPT_ERR = "The selected backup file is invalid or corrupted."


@dataclass(frozen=True, slots=True)
class DefaultIdSets:
    """Known starter default IDs allowed to remain marked ``is_builtin=True``."""

    presets: AbstractSet[str] = frozenset()
    glossary: AbstractSet[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _MergeSpec[TItem: (LayoutPreset, GlossaryEntry)]:
    kind: Literal["preset", "glossary"]
    name_of: Callable[[TItem], str]
    id_prefix: str
    summarize: Callable[[TItem], str]
    default_ids: AbstractSet[str] = frozenset()


def _summarize_preset(preset: LayoutPreset) -> str:
    fmt = preset.formatting
    flags = (("Bold", fmt.bold), ("Italic", fmt.italic), ("Underline", fmt.underline))
    styles = [name for name, on in flags if on] + (["Heading"] if fmt.heading_mode else [])
    style_text = ", ".join(styles) if styles else "Normal"
    numbering = "Numbered headings" if preset.heading_numbering_enabled else "Plain headings"
    origin = "Built-in" if preset.is_builtin else "Custom"
    margins = (
        f"{preset.margin_left_in:g}/{preset.margin_right_in:g}/"
        f"{preset.margin_top_in:g}/{preset.margin_bottom_in:g} in"
    )
    return (
        f"{preset.name} ({origin}) - {fmt.malayalam_font} / {fmt.english_font} "
        f"{fmt.font_size_pt:g}pt, {style_text}, {fmt.alignment.value}, "
        f"margins {margins}, {preset.line_spacing:g}x spacing, {numbering}"
    )


def _summarize_glossary(entry: GlossaryEntry) -> str:
    origin = "Built-in" if entry.is_builtin else "Custom"
    script_label = "Malayalam" if entry.script == "ml" else "English"
    variants = ", ".join(entry.spoken_variants) if entry.spoken_variants else "none"
    return f"{entry.canonical} ({script_label}, {origin}) - aliases: {variants}"


def _validate_unique_items[TItem: (LayoutPreset, GlossaryEntry)](
    items: Sequence[TItem],
    validator: Callable[[TItem], TItem],
    unique_check: Callable[[TItem, list[TItem]], None],
    duplicate_id_msg: str,
) -> list[TItem]:
    clean_items: list[TItem] = []
    seen_ids: set[str] = set()
    for item in items:
        clean = validator(item)
        if clean.id in seen_ids:
            raise ValidationError(duplicate_id_msg)
        unique_check(clean, clean_items)
        seen_ids.add(clean.id)
        clean_items.append(clean)
    return clean_items


def _is_identical_builtin[TItem: (LayoutPreset, GlossaryEntry)](
    existing: TItem, incoming: TItem
) -> bool:
    return (
        existing.is_builtin
        and incoming.is_builtin
        and incoming.model_copy(update={"id": existing.id}) == existing
    )


def _preview_items[TItem: (LayoutPreset, GlossaryEntry)](
    incoming_items: Sequence[TItem], existing_items: Sequence[TItem], spec: _MergeSpec[TItem]
) -> tuple[int, list[ImportConflict]]:
    existing_by_key = {normalize_key(spec.name_of(item)): item for item in existing_items}
    new_count = 0
    conflicts: list[ImportConflict] = []
    for incoming in incoming_items:
        raw_name = spec.name_of(incoming)
        norm_key = normalize_key(raw_name)
        existing = existing_by_key.get(norm_key)
        if existing is None:
            new_count += 1
        elif not _is_identical_builtin(existing, incoming):
            conflict = ImportConflict(
                key=f"{spec.kind}:{norm_key}",
                kind=spec.kind,
                name=raw_name,
                existing=spec.summarize(existing),
                incoming=spec.summarize(incoming),
            )
            conflicts.append(conflict)
    return new_count, conflicts


def _allocate_unique_id(candidate_id: str, used_ids: set[str], id_prefix: str) -> str:
    if candidate_id not in used_ids:
        used_ids.add(candidate_id)
        return candidate_id
    for suffix in range(2, len(used_ids) + 3):
        candidate = f"{candidate_id}-{suffix}"
        if len(candidate) <= MAX_ID_LEN and candidate not in used_ids:
            used_ids.add(candidate)
            return candidate
    while True:
        fallback = f"{id_prefix}-{uuid4().hex[:12]}"
        if fallback not in used_ids:
            used_ids.add(fallback)
            return fallback


def _normalize_added_item[TItem: (LayoutPreset, GlossaryEntry)](
    incoming: TItem, unique_id: str, default_ids: AbstractSet[str]
) -> TItem:
    is_builtin = incoming.is_builtin and unique_id == incoming.id and unique_id in default_ids
    if unique_id == incoming.id and is_builtin == incoming.is_builtin:
        return incoming
    return incoming.model_copy(update={"id": unique_id, "is_builtin": is_builtin})


def _merge_items[TItem: (LayoutPreset, GlossaryEntry)](
    incoming_items: Sequence[TItem],
    existing_items: Sequence[TItem],
    conflict_keys: set[str],
    spec: _MergeSpec[TItem],
    decisions: dict[str, ConflictChoice],
) -> list[TItem]:
    merged = list(existing_items)
    index_by_key = {normalize_key(spec.name_of(item)): idx for idx, item in enumerate(merged)}
    used_ids = {item.id for item in merged}

    for incoming in incoming_items:
        norm_key = normalize_key(spec.name_of(incoming))
        existing_idx = index_by_key.get(norm_key)
        if existing_idx is None:
            unique_id = _allocate_unique_id(incoming.id, used_ids, spec.id_prefix)
            index_by_key[norm_key] = len(merged)
            merged.append(_normalize_added_item(incoming, unique_id, spec.default_ids))
            continue
        conflict_key = f"{spec.kind}:{norm_key}"
        if (
            conflict_key in conflict_keys
            and decisions.get(conflict_key, ConflictChoice.SKIP) == ConflictChoice.UPDATE
        ):
            existing = merged[existing_idx]
            merged[existing_idx] = incoming.model_copy(
                update={"id": existing.id, "is_builtin": existing.is_builtin}
            )
    return merged


def cleanup_temp_files(target_path: Path) -> None:
    """Remove leftover backup `.tmp` files matching ``target_path`` in its parent folder."""
    if not target_path.parent.exists():
        return
    for candidate in target_path.parent.glob(f".{target_path.name}.*.tmp"):
        if candidate.is_file():
            with contextlib.suppress(OSError):
                candidate.unlink(missing_ok=True)


def export_backup_file(
    path: Path, presets: Sequence[LayoutPreset], glossary: Sequence[GlossaryEntry]
) -> None:
    """Export presets and glossary (zero transcripts/audio/settings) to a portable JSON file."""
    timestamp = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    payload = BackupPayload(
        schema_version=cast(Literal[1], BACKUP_SCHEMA_VERSION),
        exported_at_utc=timestamp,
        presets=list(presets),
        glossary=list(glossary),
    )
    try:
        atomic_write_json(path, payload)
    except OSError as exc:
        with contextlib.suppress(OSError):
            cleanup_temp_files(path)
        _LOGGER.warning("backup_export_failed error_type=%s", type(exc).__name__)
        raise BackupError(_WRITE_ERR) from exc
    _LOGGER.info(
        "backup_exported presets=%d glossary=%d", len(payload.presets), len(payload.glossary)
    )


def read_and_validate_backup(path: Path) -> BackupPayload:
    """Read and strictly validate a portable backup JSON file without mutating local state."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _LOGGER.warning("backup_read_failed error_type=%s", type(exc).__name__)
        raise BackupError(_READ_ERR) from exc

    try:
        parsed = BackupPayload.model_validate_json(raw_text)
    except PydanticValidationError as exc:
        _LOGGER.warning("backup_schema_invalid error_type=%s", type(exc).__name__)
        raise BackupError(_CORRUPT_ERR) from exc

    if not parsed.exported_at_utc.strip():
        raise BackupError(_CORRUPT_ERR)

    try:
        clean_presets = _validate_unique_items(
            parsed.presets,
            validate_layout_preset,
            ensure_unique_preset_name,
            "Duplicate preset ID in backup file.",
        )
        clean_glossary = _validate_unique_items(
            parsed.glossary,
            validate_glossary_entry,
            ensure_unique_glossary_key,
            "Duplicate glossary ID in backup file.",
        )
    except ValidationError as exc:
        _LOGGER.warning("backup_validation_failed code=%s", exc.code)
        raise BackupError(exc.user_message) from exc

    return parsed.model_copy(update={"presets": clean_presets, "glossary": clean_glossary})


_PRESET_SPEC = _MergeSpec[LayoutPreset]("preset", lambda p: p.name, "preset", _summarize_preset)
_GLOSSARY_SPEC: _MergeSpec[GlossaryEntry] = _MergeSpec(
    "glossary", lambda g: g.canonical, "term", _summarize_glossary
)


def build_import_preview(
    payload: BackupPayload,
    existing_presets: Sequence[LayoutPreset],
    existing_glossary: Sequence[GlossaryEntry],
) -> ImportPreview:
    """Compare validated backup payload against existing presets and glossary."""
    new_p, p_c = _preview_items(payload.presets, existing_presets, _PRESET_SPEC)
    new_g, g_c = _preview_items(payload.glossary, existing_glossary, _GLOSSARY_SPEC)
    return ImportPreview(
        payload=payload, new_presets=new_p, new_glossary=new_g, conflicts=[*p_c, *g_c]
    )


def merge_backup_items(
    preview: ImportPreview,
    decisions: dict[str, ConflictChoice],
    existing_presets: Sequence[LayoutPreset],
    existing_glossary: Sequence[GlossaryEntry],
    default_ids: DefaultIdSets | None = None,
) -> tuple[list[LayoutPreset], list[GlossaryEntry]]:
    """Merge non-conflicting incoming items and apply conflict decisions cleanly."""
    defaults = default_ids or DefaultIdSets()
    c_keys = {c.key for c in preview.conflicts}
    p_spec = replace(_PRESET_SPEC, default_ids=defaults.presets)
    g_spec = replace(_GLOSSARY_SPEC, default_ids=defaults.glossary)
    return (
        _merge_items(preview.payload.presets, existing_presets, c_keys, p_spec, decisions),
        _merge_items(preview.payload.glossary, existing_glossary, c_keys, g_spec, decisions),
    )
