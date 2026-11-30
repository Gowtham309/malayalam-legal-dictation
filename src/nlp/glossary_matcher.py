"""Longest-match-first, stem-safe bilingual legal glossary matcher."""

import re
import unicodedata
from collections.abc import Sequence

from src.domain.constants import MALAYALAM_UNICODE_END, MALAYALAM_UNICODE_START
from src.domain.models import GlossaryEntry

_BOUNDARY_CHARS = (
    rf"\u{MALAYALAM_UNICODE_START:04X}-\u{MALAYALAM_UNICODE_END:04X}A-Za-z0-9_\u200C\u200D"
)
_LEADING_BOUNDARY = rf"(?<![{_BOUNDARY_CHARS}])"
_TRAILING_BOUNDARY = rf"(?![{_BOUNDARY_CHARS}])"


def _has_malayalam(text: str) -> bool:
    """Return True if text contains any character in the Malayalam Unicode block."""
    return any(MALAYALAM_UNICODE_START <= ord(ch) <= MALAYALAM_UNICODE_END for ch in text)


def _variant_to_pattern(variant: str, *, full_boundary: bool) -> str:
    """Build an alternation branch for a normalized variant phrase."""
    escaped_parts = [re.escape(part) for part in variant.split()]
    body = r"\s+".join(escaped_parts)
    if full_boundary:
        return f"{body}{_TRAILING_BOUNDARY}"
    return body


class GlossaryMatcher:
    """Applies directional spoken_variant -> canonical replacements longest-first."""

    def __init__(self, entries: Sequence[GlossaryEntry] = ()) -> None:
        self._lookup: dict[str, str] = {}
        self._pattern: re.Pattern[str] | None = None
        self.rebuild(entries)

    def rebuild(self, entries: Sequence[GlossaryEntry]) -> None:
        """Rebuild compiled matching rules from the supplied glossary entries."""
        variant_specs: dict[str, tuple[str, bool]] = {}
        for entry in entries:
            canonical = unicodedata.normalize("NFC", entry.canonical).strip()
            if not canonical:
                continue
            for raw_variant in entry.spoken_variants:
                variant = " ".join(unicodedata.normalize("NFC", raw_variant).split())
                if not variant:
                    continue
                key = variant.casefold()
                full_boundary = entry.script == "en" or not _has_malayalam(variant)
                variant_specs[key] = (canonical, full_boundary)

        self._lookup = {key: spec[0] for key, spec in variant_specs.items()}
        if not variant_specs:
            self._pattern = None
            return

        ordered_keys = sorted(variant_specs.keys(), key=lambda k: (-len(k), k))
        branches = [
            _variant_to_pattern(key, full_boundary=variant_specs[key][1]) for key in ordered_keys
        ]
        self._pattern = re.compile(rf"{_LEADING_BOUNDARY}(?:{'|'.join(branches)})", re.IGNORECASE)

    def apply(self, text: str) -> str:
        """Apply longest-match-first, stem-safe glossary replacements to NFC text."""
        normalized = unicodedata.normalize("NFC", text)
        if self._pattern is None or not normalized:
            return normalized
        return self._pattern.sub(self._replace_match, normalized)

    def _replace_match(self, match: re.Match[str]) -> str:
        key = " ".join(match.group(0).split()).casefold()
        return self._lookup.get(key, match.group(0))
