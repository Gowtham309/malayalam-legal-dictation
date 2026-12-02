"""Deterministic legal text normalizer for numbers, units, INR, dates, and citations."""

import re
import unicodedata
from collections.abc import Sequence

_INDIAN_THOUSANDS_WIDTH = 3
_INDIAN_GROUP_WIDTH = 2
_MIN_SUFFIX_TOKENS = 2
_MIN_CHAIN_PARTS = 3
_TEN = 10
_TWENTY = 20
_HUNDRED = 100.0

_DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TEENS = ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen")
_ONE_WORDS = (*_DIGITS, *_TEENS, "eighteen", "nineteen")
_TEN_WORDS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")

_DIGIT_WORDS: dict[str, str] = {w: str(i) for i, w in enumerate(_ONE_WORDS[:_TEN])} | {"oh": "0"}
_ONES: dict[str, int] = {w: i for i, w in enumerate(_ONE_WORDS)} | {"oh": 0}
_TENS: dict[str, int] = {w: _TWENTY + i * _TEN for i, w in enumerate(_TEN_WORDS)}
_SIMPLE_NUMS: dict[str, int] = (
    _ONES | _TENS | {f"{t}-{d}": _TENS[t] + _ONES[d] for t in _TEN_WORDS for d in _DIGITS[1:]}
)
_SCALES: dict[str, int] = {
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}

_DENOM_BASES = ("third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_FRACTION_DENOMS: dict[str, str] = {
    "half": "2",
    "halves": "2",
    "quarter": "4",
    "quarters": "4",
    **{w: str(i) for i, base in enumerate(_DENOM_BASES, 3) for w in (base, f"{base}s")},
}

_ONES_ALT = "|".join(_ONES)
_TENS_ALT = "|".join(_TEN_WORDS)
_HYPHEN_TENS_PAT = rf"(?:{_TENS_ALT})-(?:{'|'.join(_DIGITS[1:])})"
_HYPHEN_TENS_RE = re.compile(_HYPHEN_TENS_PAT, re.IGNORECASE)
_NUM_WORD_BASE = (
    rf"(?:{_HYPHEN_TENS_PAT}|{_ONES_ALT}|{_TENS_ALT}|hundred|thousands?|lakhs?|lacs?|crores?)"
)

_CURRENCY_AMT = rf"(?:\d[\d,]*(?:\.\d+)?|{_NUM_WORD_BASE})(?:(?:\s+and)?\s+{_NUM_WORD_BASE})*"
_CURRENCY_RE = re.compile(
    rf"(?i)(?:\b(?:rupees|rs\.?|inr)|₹)\s*({_CURRENCY_AMT})"
    rf"(?:\s+only)?(?:\s*/-)?(?:\s+only)?(?![A-Za-z0-9_])"
)

_FRAC_NUM = rf"(?:\d+|{'|'.join(_ONE_WORDS[1:])})"
_FRAC_DENOM_ALT = "|".join(_FRACTION_DENOMS)
_FRACTION_RE = re.compile(rf"(?i)\b({_FRAC_NUM})[\s-]+({_FRAC_DENOM_ALT})\b")

_DIGIT_WORD_ALT = "|".join(_DIGIT_WORDS)
_DECIMAL_RE = re.compile(
    rf"(?i)\b({_NUM_WORD_BASE}(?:(?:\s+and)?\s+{_NUM_WORD_BASE})*|\d+)\s+point\s+"
    rf"((?:{_DIGIT_WORD_ALT}|\d+)(?:\s+(?:{_DIGIT_WORD_ALT}|\d+))*)\b"
)
_LAND_UNIT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(cents?|Ares|ares|acres?|hectares?)\b")

_SEG_WORD = rf"(?:{_HYPHEN_TENS_PAT}|{_ONES_ALT}|{_TENS_ALT}|hundred|thousand)"
_CODE_SEG = rf"(?:\d+[A-Za-z]?|{_SEG_WORD}(?:\s+{_SEG_WORD})*(?:\s+[A-Za-z](?![A-Za-z]))?)"
_CONNECTOR = r"(?:\s+(?:slash|hyphen|dash)\s+|\s*[/-]\s*)"
_CHAIN_RE = re.compile(rf"(?i)\b({_CODE_SEG}(?:{_CONNECTOR}{_CODE_SEG})+)\b")
_CODE_SEG_RE = re.compile(_CODE_SEG, re.IGNORECASE)
_CONNECTOR_RE = re.compile(_CONNECTOR, re.IGNORECASE)


def _two_letter_prefix(first: str, second: str) -> str:
    return (
        rf"(?:{first}\.\s*{second}\.?|{first}\s+{second}\.?|"
        rf"{first}\.?\s*{second}\.|(?-i:{first}{second})|{first}{second}(?=\s+No\.?\b))"
    )


_CITATION_MAP: tuple[tuple[str, str], ...] = (
    (r"W\.?\s*P\.?\s*\(?\s*C\s*\)?", "W.P.(C)"),
    (r"Crl\.?\s*M\.?\s*C\.?", "Crl.M.C."),
    (r"Crl\.?\s*A\.?", "Crl.A."),
    (r"R\.?\s*S\.?\s*A\.?", "R.S.A."),
    (_two_letter_prefix("O", "S"), "O.S."),
    (_two_letter_prefix("I", "A"), "I.A."),
    (_two_letter_prefix("C", "C"), "C.C."),
    (_two_letter_prefix("C", "S"), "C.S."),
    (_two_letter_prefix("O", "P"), "O.P."),
    (_two_letter_prefix("A", "S"), "A.S."),
    (_two_letter_prefix("M", "C"), "M.C."),
)
_CITATION_PATTERNS = tuple(
    (
        re.compile(
            rf"(?i)\b{pat}(?:\s+(No\.?))?\s+"
            rf"(\d+(?:[/-]\d+[A-Za-z0-9-]*)*|{_SEG_WORD}(?:\s+{_SEG_WORD})*)\b"
        ),
        canon,
    )
    for pat, canon in _CITATION_MAP
)
_SURVEY_NO_RE = re.compile(
    rf"(?i)\b(Survey)\s+No\.?\s+(\d+[A-Za-z0-9/-]*|{_SEG_WORD}(?:\s+{_SEG_WORD})*)\b"
)
_LEGAL_REF_RE = re.compile(
    rf"(?i)\b(Section|Article|Order|Rule)\s+(\d+|{_SEG_WORD}(?:\s+{_SEG_WORD})*)\b"
)


def _format_indian_int(value: int) -> str:
    """Format a non-negative integer using Indian lakh/crore comma grouping."""
    digits = str(value)
    if len(digits) <= _INDIAN_THOUSANDS_WIDTH:
        return digits
    head, tail = digits[:-_INDIAN_THOUSANDS_WIDTH], digits[-_INDIAN_THOUSANDS_WIDTH:]
    groups: list[str] = []
    while len(head) > _INDIAN_GROUP_WIDTH:
        groups.append(head[-_INDIAN_GROUP_WIDTH:])
        head = head[:-_INDIAN_GROUP_WIDTH]
    if head:
        groups.append(head)
    return f"{','.join(reversed(groups))},{tail}"


def _step_cardinal(tok: str, total: float, current: float) -> tuple[float, float] | None:
    """Apply a single cardinal token to (total, current) state."""
    if tok in _SIMPLE_NUMS:
        return total, current + _SIMPLE_NUMS[tok]
    if tok == "hundred":
        return total, (current or 1.0) * _HUNDRED
    if tok in _SCALES:
        return total + (current or 1.0) * _SCALES[tok], 0.0
    if re.fullmatch(r"\d+(?:\.\d+)?", tok):
        return total, current + float(tok)
    return None


def _parse_cardinal(tokens: Sequence[str]) -> float | None:
    """Parse spoken English cardinal number tokens (with Indian scales) to a number."""
    total, current, seen = 0.0, 0.0, False
    for raw in tokens:
        tok = raw.replace(",", "").casefold()
        if tok == "and":
            continue
        stepped = _step_cardinal(tok, total, current)
        if stepped is None:
            return None
        total, current = stepped
        seen = True
    return (total + current) if seen else None


def _parse_spoken_code(tokens: Sequence[str]) -> str | None:
    """Convert spoken digit-by-digit or cardinal tokens to a compact numeral string."""
    lowered = [t.casefold() for t in tokens]
    if all(t in _DIGIT_WORDS for t in lowered):
        return "".join(_DIGIT_WORDS[t] for t in lowered)
    val = _parse_cardinal(lowered)
    return str(int(val)) if val is not None else None


def _normalize_currency(text: str) -> str:
    """Normalize Rupee amounts into canonical ``₹ 2,50,000/-`` format."""

    def _replace(match: re.Match[str]) -> str:
        val = _parse_cardinal(match.group(1).split())
        if val is None:
            return match.group(0)
        whole = int(val)
        if val == whole:
            return f"₹ {_format_indian_int(whole)}/-"
        whole_str, frac_str = f"{val:.2f}".split(".")
        return f"₹ {_format_indian_int(int(whole_str))}.{frac_str}"

    return _CURRENCY_RE.sub(_replace, text)


def _normalize_fractions(text: str) -> str:
    """Normalize spoken fractions such as ``One fourth`` into ``1/4``."""

    def _replace(match: re.Match[str]) -> str:
        num_raw = match.group(1).casefold()
        denom = _FRACTION_DENOMS[match.group(2).casefold()]
        num = num_raw if num_raw.isdigit() else str(_ONES[num_raw])
        return f"{num}/{denom}"

    return _FRACTION_RE.sub(_replace, text)


def _normalize_decimals(text: str) -> str:
    """Normalize spoken ``X point Y Z`` decimals and land-unit spacing."""

    def _replace(match: re.Match[str]) -> str:
        int_raw = match.group(1).strip()
        int_val = int_raw if int_raw.isdigit() else _parse_spoken_code(int_raw.split())
        if int_val is None:
            return match.group(0)
        frac_digits = "".join(
            tok if tok.isdigit() else _DIGIT_WORDS[tok.casefold()] for tok in match.group(2).split()
        )
        return f"{int_val}.{frac_digits}"

    updated = _DECIMAL_RE.sub(_replace, text)
    return _LAND_UNIT_RE.sub(r"\1 \2", updated)


def _format_code_segment(segment: str) -> str:
    """Format one segment inside a slash/hyphen chain (e.g. ``three A`` -> ``3A``)."""
    stripped = segment.strip()
    if re.fullmatch(r"\d+[A-Za-z]?", stripped):
        return stripped
    tokens = stripped.split()
    suffix = ""
    if len(tokens) >= _MIN_SUFFIX_TOKENS and len(tokens[-1]) == 1 and tokens[-1].isalpha():
        suffix = tokens.pop().upper()
    num_str = _parse_spoken_code(tokens)
    return f"{num_str}{suffix}" if num_str is not None else stripped


def _normalize_slash_hyphen(text: str) -> str:
    """Normalize spoken slash/hyphen chains into compact IDs and dates."""

    def _replace(match: re.Match[str]) -> str:
        chain = match.group(1)
        if _HYPHEN_TENS_RE.fullmatch(chain):
            return match.group(0)
        out: list[str] = []
        pos = 0
        while pos < len(chain):
            seg_match = _CODE_SEG_RE.match(chain, pos)
            if seg_match is None:
                return match.group(0)
            out.append(_format_code_segment(seg_match.group(0)))
            pos = seg_match.end()
            if pos < len(chain):
                conn_match = _CONNECTOR_RE.match(chain, pos)
                if conn_match is None:
                    return match.group(0)
                conn = conn_match.group(0).strip().casefold()
                out.append("/" if conn in {"slash", "/"} else "-")
                pos = conn_match.end()
        if len(out) < _MIN_CHAIN_PARTS:
            return match.group(0)
        return "".join(out)

    return _CHAIN_RE.sub(_replace, text)


def _resolve_code(raw: str) -> str | None:
    """Return digit-leading codes verbatim or convert spoken number words."""
    stripped = raw.strip()
    return stripped if stripped[0].isdigit() else _parse_spoken_code(stripped.split())


def _sub_citation(pattern: re.Pattern[str], canon: str, text: str) -> str:
    """Replace matched citation prefixes with canonical dotted form."""

    def _replace(match: re.Match[str]) -> str:
        no_part = "No. " if match.group(1) else ""
        num = _resolve_code(match.group(2))
        return f"{canon} {no_part}{num}" if num is not None else match.group(0)

    return pattern.sub(_replace, text)


def _normalize_citations_and_sections(text: str) -> str:
    """Normalize court case citations, survey numbers, and section references."""

    def _replace_survey(match: re.Match[str]) -> str:
        num = _resolve_code(match.group(2))
        return f"{match.group(1).title()} No. {num}" if num is not None else match.group(0)

    updated = _SURVEY_NO_RE.sub(_replace_survey, text)
    for pattern, canon in _CITATION_PATTERNS:
        updated = _sub_citation(pattern, canon, updated)

    def _replace_ref(match: re.Match[str]) -> str:
        num = _resolve_code(match.group(2))
        return f"{match.group(1).title()} {num}" if num is not None else match.group(0)

    return _LEGAL_REF_RE.sub(_replace_ref, updated)


def normalize_legal_text(text: str) -> str:
    """Normalize legal text to Unicode NFC and format numbers, units, INR, and citations."""
    normalized = unicodedata.normalize("NFC", text)
    normalized = _normalize_fractions(normalized)
    normalized = _normalize_decimals(normalized)
    normalized = _normalize_currency(normalized)
    normalized = _normalize_slash_hyphen(normalized)
    return _normalize_citations_and_sections(normalized)
