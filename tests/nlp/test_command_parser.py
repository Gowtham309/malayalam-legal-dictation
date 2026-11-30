"""Unit tests for pause-isolated voice command parsing and voice-undo blocking."""

import unicodedata

import pytest

from src.domain.enums import ScriptKind, VoiceCommand
from src.domain.models import TextSpan
from src.nlp.command_parser import parse_isolated_command
from src.nlp.processor import TextGlossaryProcessor


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("comma", VoiceCommand.COMMA),
        ("കോമ", VoiceCommand.COMMA),
        ("koma", VoiceCommand.COMMA),
        ("full stop", VoiceCommand.FULL_STOP),
        ("period", VoiceCommand.FULL_STOP),
        ("പൂർണ്ണവിരാമം", VoiceCommand.FULL_STOP),
        ("question mark", VoiceCommand.QUESTION_MARK),
        ("ചോദ്യചിഹ്നം", VoiceCommand.QUESTION_MARK),
        ("colon", VoiceCommand.COLON),
        ("കോളൻ", VoiceCommand.COLON),
        ("semicolon", VoiceCommand.SEMICOLON),
        ("സെമികോളൻ", VoiceCommand.SEMICOLON),
        ("open bracket", VoiceCommand.OPEN_BRACKET),
        ("തുറക്കുന്ന ബ്രാക്കറ്റ്", VoiceCommand.OPEN_BRACKET),
        ("close bracket", VoiceCommand.CLOSE_BRACKET),
        ("അടയ്ക്കുന്ന ബ്രാക്കറ്റ്", VoiceCommand.CLOSE_BRACKET),
        ("new line", VoiceCommand.NEW_LINE),
        ("പുതിയ വരി", VoiceCommand.NEW_LINE),
        ("new paragraph", VoiceCommand.NEW_PARAGRAPH),
        ("പുതിയ ഖണ്ഡിക", VoiceCommand.NEW_PARAGRAPH),
        ("puthiya khandika", VoiceCommand.NEW_PARAGRAPH),
        ("numbered heading", VoiceCommand.NUMBERED_HEADING),
        ("നമ്പർ ചെയ്ത തലക്കെട്ട്", VoiceCommand.NUMBERED_HEADING),
        ("body text", VoiceCommand.BODY_TEXT),
        ("സാധാരണ വാചകം", VoiceCommand.BODY_TEXT),
    ],
)
def test_command_parser_matches_all_11_starter_commands_when_isolated(
    spoken: str, expected: VoiceCommand
) -> None:
    assert parse_isolated_command(spoken, is_pause_isolated=True) is expected
    assert parse_isolated_command(spoken, is_pause_isolated=False) is None


def test_command_parser_handles_whisper_punctuation_and_nfd() -> None:
    nfd_purnavirama = unicodedata.normalize("NFD", "പൂർണ്ണവിരാമം")
    assert parse_isolated_command("  Comma. ", is_pause_isolated=True) is VoiceCommand.COMMA
    assert parse_isolated_command(nfd_purnavirama, is_pause_isolated=True) is VoiceCommand.FULL_STOP
    assert parse_isolated_command(".", is_pause_isolated=True) is None
    assert parse_isolated_command("   ", is_pause_isolated=True) is None


@pytest.mark.parametrize("phrase", ["limitation period", "notice period", "period of six months"])
def test_command_parser_keeps_legal_period_phrases_literal(phrase: str) -> None:
    assert parse_isolated_command(phrase, is_pause_isolated=False) is None
    assert parse_isolated_command(phrase, is_pause_isolated=True) is None


@pytest.mark.parametrize("spoken", ["undo", "Undo", "undo.", "UNDO"])
def test_s03_voice_undo_ignored(spoken: str) -> None:
    processor = TextGlossaryProcessor()
    assert parse_isolated_command(spoken, is_pause_isolated=True) is None
    assert parse_isolated_command(spoken, is_pause_isolated=False) is None
    out_isolated = processor.process(spoken, is_pause_isolated=True)
    out_continuous = processor.process(spoken, is_pause_isolated=False)
    assert out_isolated.commands == []
    assert out_continuous.commands == []
    assert out_isolated.spans == [TextSpan(text=spoken, script=ScriptKind.ENGLISH)]
    assert out_continuous.spans == [TextSpan(text=spoken, script=ScriptKind.ENGLISH)]
