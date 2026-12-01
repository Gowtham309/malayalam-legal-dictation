"""Shared validation helpers, stylesheet, and UI primitives for Studio dialogs."""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from collections.abc import Callable
from typing import Literal

from PySide6.QtWidgets import (
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
)

from src.domain.errors import ValidationError
from src.domain.models import GlossaryEntry
from src.ui.theme import (
    apply_studio_theme,
    ensure_combo_text,
    init_panel,
    make_button,
    set_variant,
)

__all__ = [
    "DIALOG_EXTRA_QSS",
    "MAX_FONT_NAME_LEN",
    "MAX_FONT_PT",
    "MAX_GLOSSARY_TEXT_LEN",
    "MAX_ID_LEN",
    "MAX_LINE_SPACING",
    "MAX_MARGIN_IN",
    "MAX_PRESET_NAME_LEN",
    "MAX_SPOKEN_VARIANTS",
    "MIN_FONT_PT",
    "MIN_LINE_SPACING",
    "build_footer_row",
    "build_list_card",
    "check_finite_bounds",
    "clean_text_field",
    "ensure_combo_text",
    "init_dialog_shell",
    "make_spinbox",
    "normalize_key",
    "parse_spoken_variants",
    "show_dialog_banner",
    "validate_glossary_draft",
]

MAX_ID_LEN = 128
MAX_PRESET_NAME_LEN = 128
MAX_FONT_NAME_LEN = 128
MAX_GLOSSARY_TEXT_LEN = 256
MAX_SPOKEN_VARIANTS = 50
MIN_FONT_PT = 4.0
MAX_FONT_PT = 144.0
MAX_MARGIN_IN = 10.0
MIN_LINE_SPACING = 0.5
MAX_LINE_SPACING = 10.0

_ASCII_CTRL_LIMIT = 0x20
_ASCII_DEL = 0x7F
_KEY_STRIP_RE = re.compile(r"[.\s]+")
_VARIANT_SPLIT_RE = re.compile(r"[,\r\n]+")

DIALOG_EXTRA_QSS = """
QDialog {
    background-color: #eef1f5;
    color: #111827;
}
QListWidget {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 4px;
}
QListWidget::item {
    padding: 6px 8px;
    border-radius: 3px;
}
QListWidget::item:selected {
    background-color: #dbeafe;
    color: #0f172a;
}
QLineEdit, QPlainTextEdit, QDoubleSpinBox {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #94a3b8;
    border-radius: 4px;
    padding: 4px 8px;
}
QLineEdit, QDoubleSpinBox {
    min-height: 24px;
}
QCheckBox {
    spacing: 6px;
    color: #0f172a;
    font-weight: 600;
}
"""


def normalize_key(value: str) -> str:
    """Normalize a preset name or glossary term for case/dot/space-insensitive uniqueness."""
    nfc = unicodedata.normalize("NFC", value)
    return _KEY_STRIP_RE.sub("", nfc).casefold()


def clean_text_field(value: str, label: str, max_len: int, *, require_key: bool = False) -> str:
    """Normalize text to NFC, trim, and reject blank, oversized, or control-char inputs."""
    cleaned = unicodedata.normalize("NFC", value).strip()
    if not cleaned:
        raise ValidationError(f"{label} cannot be blank.")
    if len(cleaned) > max_len:
        raise ValidationError(f"{label} must be {max_len} characters or fewer.")
    if any(ord(ch) < _ASCII_CTRL_LIMIT or ord(ch) == _ASCII_DEL for ch in cleaned):
        raise ValidationError(f"{label} contains invalid control characters.")
    if require_key and not normalize_key(cleaned):
        raise ValidationError(f"{label} must contain letters or numbers.")
    return cleaned


def check_finite_bounds(value: float, label: str, min_val: float, max_val: float) -> float:
    """Validate that a numeric input is finite and within [min_val, max_val]."""
    if not math.isfinite(value) or value < min_val or value > max_val:
        raise ValidationError(f"{label} must be between {min_val} and {max_val}.")
    return float(value)


def show_dialog_banner(banner: QLabel, message: str, variant: str) -> None:
    """Display an inline validation or status banner in a dialog."""
    banner.setText(message)
    set_variant(banner, variant)
    banner.show()


def init_dialog_shell(
    dialog: QDialog, title: str, min_width: int, min_height: int
) -> tuple[QLabel, QHBoxLayout]:
    """Apply Studio dialog theme and create the banner + two-column container."""
    dialog.setWindowTitle(title)
    dialog.setMinimumSize(min_width, min_height)
    apply_studio_theme(dialog)
    dialog.setStyleSheet(dialog.styleSheet() + DIALOG_EXTRA_QSS)

    root = QVBoxLayout(dialog)
    root.setContentsMargins(12, 12, 12, 12)
    root.setSpacing(10)

    banner = QLabel()
    banner.setObjectName("safety_banner")
    banner.setWordWrap(True)
    banner.hide()
    root.addWidget(banner)

    columns = QHBoxLayout()
    columns.setSpacing(10)
    root.addLayout(columns, 1)
    return banner, columns


def build_list_card(
    title: str, subtitle: str, min_width: int, list_object_name: str
) -> tuple[QFrame, QVBoxLayout, QListWidget]:
    """Create a titled list-panel QFrame with an embedded QListWidget."""
    panel = QFrame()
    panel.setMinimumWidth(min_width)
    layout = init_panel(panel, title, subtitle)
    list_widget = QListWidget()
    list_widget.setObjectName(list_object_name)
    layout.addWidget(list_widget, 1)
    return panel, layout, list_widget


def build_footer_row(
    save_label: str,
    save_obj_name: str,
    close_obj_name: str,
    on_save: Callable[[], None],
    on_close: Callable[[], None],
) -> tuple[QHBoxLayout, QPushButton, QPushButton]:
    """Build a right-aligned Save / Close button row."""
    row = QHBoxLayout()
    row.addStretch(1)
    save_btn = make_button(save_label, save_obj_name, "primary")
    save_btn.clicked.connect(on_save)
    close_btn = make_button("Close", close_obj_name, "default")
    close_btn.clicked.connect(on_close)
    row.addWidget(save_btn)
    row.addWidget(close_btn)
    return row, save_btn, close_btn


def parse_spoken_variants(raw_text: str) -> list[str]:
    """Parse optional comma/newline-separated spoken aliases into NFC-normalized unique strings."""
    if not raw_text.strip():
        return []
    deduped: list[str] = []
    seen: set[str] = set()
    for part in _VARIANT_SPLIT_RE.split(raw_text):
        if not part.strip():
            continue
        cleaned = clean_text_field(part, "Spoken alias", MAX_GLOSSARY_TEXT_LEN, require_key=True)
        if cleaned not in seen:
            seen.add(cleaned)
            deduped.append(cleaned)
    if not deduped:
        raise ValidationError("Spoken aliases must contain valid terms or be left blank.")
    if len(deduped) > MAX_SPOKEN_VARIANTS:
        raise ValidationError(
            f"Glossary entry cannot have more than {MAX_SPOKEN_VARIANTS} spoken variants."
        )
    return deduped


def validate_glossary_draft(
    canonical_raw: str,
    variants_raw: str,
    script: Literal["ml", "en"],
    editing_id: str | None,
    existing_entries: list[GlossaryEntry],
) -> GlossaryEntry:
    """Validate glossary form inputs and reject normalized duplicate canonical keys."""
    canonical = clean_text_field(
        canonical_raw, "Glossary term", MAX_GLOSSARY_TEXT_LEN, require_key=True
    )
    target_key = normalize_key(canonical)
    for existing in existing_entries:
        if existing.id != editing_id and normalize_key(existing.canonical) == target_key:
            raise ValidationError(f"A glossary entry matching '{canonical}' already exists.")
    variants = parse_spoken_variants(variants_raw)
    current = next((e for e in existing_entries if e.id == editing_id), None)
    return GlossaryEntry(
        id=editing_id or f"custom-glossary-{uuid.uuid4().hex[:12]}",
        canonical=canonical,
        spoken_variants=variants,
        script=script,
        is_builtin=current.is_builtin if current else False,
    )


def make_spinbox(
    min_val: float, max_val: float, step: float, suffix: str, *, decimals: int = 2
) -> QDoubleSpinBox:
    """Create a configured QDoubleSpinBox for margins, spacing, or font sizes."""
    spin = QDoubleSpinBox()
    spin.setRange(min_val, max_val)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    spin.setSuffix(suffix)
    return spin
