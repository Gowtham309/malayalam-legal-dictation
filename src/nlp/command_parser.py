"""Pause-isolated voice command parser (blocking voice-triggered Undo)."""

import unicodedata

from src.domain.enums import VoiceCommand

_STRIP_PUNCTUATION = " \t\r\n.,?!।\"'"

_COMMAND_ALIASES: dict[str, VoiceCommand] = {
    "comma": VoiceCommand.COMMA,
    "കോമ": VoiceCommand.COMMA,
    "koma": VoiceCommand.COMMA,
    "full stop": VoiceCommand.FULL_STOP,
    "fullstop": VoiceCommand.FULL_STOP,
    "period": VoiceCommand.FULL_STOP,
    "പൂർണ്ണവിരാമം": VoiceCommand.FULL_STOP,
    "പൂർണവിരാമം": VoiceCommand.FULL_STOP,
    "poornaviraamam": VoiceCommand.FULL_STOP,
    "poornaviramam": VoiceCommand.FULL_STOP,
    "question mark": VoiceCommand.QUESTION_MARK,
    "ചോദ്യചിഹ്നം": VoiceCommand.QUESTION_MARK,
    "ചോദ്യ ചിഹ്നം": VoiceCommand.QUESTION_MARK,
    "chodyachihnam": VoiceCommand.QUESTION_MARK,
    "colon": VoiceCommand.COLON,
    "കോളൻ": VoiceCommand.COLON,
    "semicolon": VoiceCommand.SEMICOLON,
    "semi colon": VoiceCommand.SEMICOLON,
    "semi-colon": VoiceCommand.SEMICOLON,
    "സെമികോളൻ": VoiceCommand.SEMICOLON,
    "സെമി കോളൻ": VoiceCommand.SEMICOLON,
    "open bracket": VoiceCommand.OPEN_BRACKET,
    "opening bracket": VoiceCommand.OPEN_BRACKET,
    "തുറക്കുന്ന ബ്രാക്കറ്റ്": VoiceCommand.OPEN_BRACKET,
    "ഓപ്പൺ ബ്രാക്കറ്റ്": VoiceCommand.OPEN_BRACKET,
    "close bracket": VoiceCommand.CLOSE_BRACKET,
    "closing bracket": VoiceCommand.CLOSE_BRACKET,
    "അടയ്ക്കുന്ന ബ്രാക്കറ്റ്": VoiceCommand.CLOSE_BRACKET,
    "ക്ലോസ് ബ്രാക്കറ്റ്": VoiceCommand.CLOSE_BRACKET,
    "new line": VoiceCommand.NEW_LINE,
    "newline": VoiceCommand.NEW_LINE,
    "പുതിയ വരി": VoiceCommand.NEW_LINE,
    "puthiya vari": VoiceCommand.NEW_LINE,
    "new paragraph": VoiceCommand.NEW_PARAGRAPH,
    "പുതിയ ഖണ്ഡിക": VoiceCommand.NEW_PARAGRAPH,
    "puthiya khandika": VoiceCommand.NEW_PARAGRAPH,
    "numbered heading": VoiceCommand.NUMBERED_HEADING,
    "നമ്പർ ചെയ്ത തലക്കെട്ട്": VoiceCommand.NUMBERED_HEADING,
    "നമ്പർ തലക്കെട്ട്": VoiceCommand.NUMBERED_HEADING,
    "തലക്കെട്ട്": VoiceCommand.NUMBERED_HEADING,
    "body text": VoiceCommand.BODY_TEXT,
    "സാധാരണ വാചകം": VoiceCommand.BODY_TEXT,
    "ബോഡി ടെക്സ്റ്റ്": VoiceCommand.BODY_TEXT,
}


def parse_isolated_command(text: str, is_pause_isolated: bool) -> VoiceCommand | None:
    """Return a VoiceCommand only when the entire pause-isolated phrase matches.

    Continuous speech (`is_pause_isolated=False`) and multi-word phrases such as
    ``"limitation period"`` or ``"notice period"`` always return ``None``. Spoken
    ``"undo"`` is intentionally absent from ``VoiceCommand`` and never matches.
    """
    if not is_pause_isolated:
        return None
    normalized = unicodedata.normalize("NFC", text)
    cleaned = " ".join(normalized.strip(_STRIP_PUNCTUATION).split()).casefold()
    if not cleaned:
        return None
    return _COMMAND_ALIASES.get(cleaned)
