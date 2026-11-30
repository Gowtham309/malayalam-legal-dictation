"""TextProcessorPort implementation combining commands, glossary, normalizer, and script spans."""

import unicodedata
from collections.abc import Sequence

from src.domain.constants import MALAYALAM_UNICODE_END, MALAYALAM_UNICODE_START
from src.domain.enums import ScriptKind
from src.domain.models import GlossaryEntry, ProcessedOutput, TextSpan
from src.nlp.command_parser import parse_isolated_command
from src.nlp.glossary_matcher import GlossaryMatcher
from src.nlp.legal_normalizer import normalize_legal_text


def _classify_char(ch: str) -> ScriptKind | None:
    """Return explicit ScriptKind for script-bearing characters, or None for neutral."""
    code = ord(ch)
    if MALAYALAM_UNICODE_START <= code <= MALAYALAM_UNICODE_END:
        return ScriptKind.MALAYALAM
    if ch.isalnum() or ch == "₹":
        return ScriptKind.ENGLISH
    return None


def _split_script_spans(text: str) -> list[TextSpan]:
    """Split normalized text into contiguous Malayalam and English TextSpan runs."""
    if not text:
        return []
    spans: list[TextSpan] = []
    current_script: ScriptKind | None = None
    buf: list[str] = []

    for ch in text:
        kind = _classify_char(ch)
        if kind is None or kind == current_script:
            buf.append(ch)
            continue
        if current_script is not None and buf:
            spans.append(TextSpan(text="".join(buf), script=current_script))
            buf.clear()
        current_script = kind
        buf.append(ch)

    if buf:
        final_script = current_script if current_script is not None else ScriptKind.PUNCTUATION
        spans.append(TextSpan(text="".join(buf), script=final_script))
    return spans


class TextGlossaryProcessor:
    """Implements ``TextProcessorPort`` for pause-aware bilingual legal dictation."""

    def __init__(self, initial_entries: Sequence[GlossaryEntry] = ()) -> None:
        self._matcher = GlossaryMatcher(initial_entries)

    def set_glossary(self, entries: Sequence[GlossaryEntry]) -> None:
        """Update active bilingual legal glossary entries."""
        self._matcher.rebuild(entries)

    def process(self, raw_text: str, is_pause_isolated: bool) -> ProcessedOutput:
        """Process raw ASR phrase into isolated VoiceCommands or script-tagged TextSpans."""
        nfc_text = unicodedata.normalize("NFC", raw_text).strip()
        if not nfc_text:
            return ProcessedOutput(spans=[], commands=[])

        command = parse_isolated_command(nfc_text, is_pause_isolated)
        if command is not None:
            return ProcessedOutput(spans=[], commands=[command])

        with_glossary = self._matcher.apply(nfc_text)
        normalized = normalize_legal_text(with_glossary)
        spans = _split_script_spans(normalized)
        return ProcessedOutput(spans=spans, commands=[])
