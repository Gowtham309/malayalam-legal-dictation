"""MS Word font fallback resolution, complex-script run formatting, and preset helpers."""

from __future__ import annotations

from typing import Protocol

from src.domain.constants import (
    DEFAULT_ENGLISH_FONT,
    DEFAULT_MALAYALAM_FONT,
    FALLBACK_ENGLISH_FONT,
    FALLBACK_MALAYALAM_FONT,
)
from src.domain.enums import Alignment, ScriptKind, VoiceCommand
from src.domain.models import FormattingState, LayoutPreset

POINTS_PER_INCH = 72.0
POINTS_PER_LINE = 12.0
WD_LINE_SPACE_MULTIPLE = 5
WD_UNDERLINE_NONE = 0
WD_UNDERLINE_SINGLE = 1

ALIGNMENT_CODES: dict[Alignment, int] = {
    Alignment.LEFT: 0,
    Alignment.CENTER: 1,
    Alignment.RIGHT: 2,
    Alignment.JUSTIFY: 3,
}

COMMAND_TEXT_MAP: dict[VoiceCommand, str] = {
    VoiceCommand.COMMA: ",",
    VoiceCommand.FULL_STOP: ".",
    VoiceCommand.QUESTION_MARK: "?",
    VoiceCommand.COLON: ":",
    VoiceCommand.SEMICOLON: ";",
    VoiceCommand.OPEN_BRACKET: "(",
    VoiceCommand.CLOSE_BRACKET: ")",
    VoiceCommand.NEW_LINE: "\x0b",
    VoiceCommand.NEW_PARAGRAPH: "\r",
}


class WordFontLike(Protocol):
    """Duck-typed Word COM Range.Font interface."""

    Name: str
    Size: float
    Bold: bool
    Italic: bool
    Underline: int
    NameBi: str
    SizeBi: float
    BoldBi: bool
    ItalicBi: bool


class WordParagraphFormatLike(Protocol):
    """Duck-typed Word COM ParagraphFormat interface."""

    Alignment: int
    LineSpacingRule: int
    LineSpacing: float


class WordPageSetupLike(Protocol):
    """Duck-typed Word COM PageSetup interface."""

    LeftMargin: float
    RightMargin: float
    TopMargin: float
    BottomMargin: float


class WordRangeLike(Protocol):
    """Duck-typed Word COM Range interface."""

    Font: WordFontLike
    ParagraphFormat: WordParagraphFormatLike


def _resolve_single_font(
    requested: str,
    fallbacks: tuple[str, str],
    installed: set[str],
    label: str,
) -> tuple[str, str | None]:
    lookup = {name.casefold(): name for name in installed if name.strip()}
    matched = lookup.get(requested.strip().casefold())
    if matched is not None:
        return matched, None
    chosen = next(
        (lookup[c.casefold()] for c in fallbacks if c.casefold() in lookup),
        fallbacks[-1],
    )
    warning = f"{label} font '{requested}' is not installed; using '{chosen}' instead."
    return chosen, warning


def resolve_formatting(
    fmt: FormattingState,
    installed_ml_fonts: set[str],
    installed_en_fonts: set[str],
) -> tuple[FormattingState, list[str]]:
    """Resolve requested Malayalam and English fonts against installed Windows fonts."""
    ml_font, ml_warn = _resolve_single_font(
        fmt.malayalam_font,
        (DEFAULT_MALAYALAM_FONT, FALLBACK_MALAYALAM_FONT),
        installed_ml_fonts,
        "Malayalam",
    )
    en_font, en_warn = _resolve_single_font(
        fmt.english_font,
        (DEFAULT_ENGLISH_FONT, FALLBACK_ENGLISH_FONT),
        installed_en_fonts,
        "English",
    )
    warnings = [w for w in (ml_warn, en_warn) if w is not None]
    resolved = fmt.model_copy(update={"malayalam_font": ml_font, "english_font": en_font})
    return resolved, warnings


def _apply_bi_font(font: WordFontLike, fmt: FormattingState) -> None:
    font.NameBi = fmt.malayalam_font
    font.SizeBi = fmt.font_size_pt
    font.BoldBi = fmt.bold
    font.ItalicBi = fmt.italic


def _apply_latin_font(font: WordFontLike, fmt: FormattingState) -> None:
    font.Name = fmt.english_font
    font.Size = fmt.font_size_pt
    font.Bold = fmt.bold
    font.Italic = fmt.italic


def apply_span_font(font: WordFontLike, script: ScriptKind, fmt: FormattingState) -> None:
    """Apply complex-script (NameBi/SizeBi/BoldBi) or Latin (Name/Size/Bold) Word font."""
    if script == ScriptKind.MALAYALAM:
        _apply_bi_font(font, fmt)
    elif script == ScriptKind.ENGLISH:
        _apply_latin_font(font, fmt)
    else:
        _apply_bi_font(font, fmt)
        _apply_latin_font(font, fmt)
    font.Underline = WD_UNDERLINE_SINGLE if fmt.underline else WD_UNDERLINE_NONE


def apply_paragraph_format(
    para_fmt: WordParagraphFormatLike,
    alignment: Alignment,
    line_spacing: float,
) -> None:
    """Apply alignment and line spacing to a Word ParagraphFormat."""
    para_fmt.Alignment = ALIGNMENT_CODES[alignment]
    para_fmt.LineSpacingRule = WD_LINE_SPACE_MULTIPLE
    para_fmt.LineSpacing = line_spacing * POINTS_PER_LINE


def apply_page_margins(page_setup: WordPageSetupLike, preset: LayoutPreset) -> None:
    """Apply section-level page margins (inches converted to points)."""
    page_setup.LeftMargin = preset.margin_left_in * POINTS_PER_INCH
    page_setup.RightMargin = preset.margin_right_in * POINTS_PER_INCH
    page_setup.TopMargin = preset.margin_top_in * POINTS_PER_INCH
    page_setup.BottomMargin = preset.margin_bottom_in * POINTS_PER_INCH


def apply_range_formatting(
    rng: WordRangeLike,
    script: ScriptKind,
    fmt: FormattingState,
    line_spacing: float,
) -> None:
    """Apply both script-appropriate font attributes and paragraph formatting to a range."""
    apply_span_font(rng.Font, script, fmt)
    apply_paragraph_format(rng.ParagraphFormat, fmt.alignment, line_spacing)


def apply_forward_formatting(
    rng: WordRangeLike,
    fmt: FormattingState,
    line_spacing: float,
) -> None:
    """Apply bilingual font attributes and paragraph formatting forward from cursor."""
    _apply_bi_font(rng.Font, fmt)
    _apply_latin_font(rng.Font, fmt)
    rng.Font.Underline = WD_UNDERLINE_SINGLE if fmt.underline else WD_UNDERLINE_NONE
    apply_paragraph_format(rng.ParagraphFormat, fmt.alignment, line_spacing)
