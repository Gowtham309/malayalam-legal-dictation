"""Scenario-level tests for TextGlossaryProcessor (S-01, S-03, S-05, S-09)."""

import unicodedata

from src.domain.enums import ScriptKind, VoiceCommand
from src.domain.models import GlossaryEntry, TextSpan
from src.domain.ports import TextProcessorPort
from src.nlp import TextGlossaryProcessor


def test_s01_mixed_malayalam_english_writ_petition_pipeline(
    starter_glossary: list[GlossaryEntry],
) -> None:
    processor = TextGlossaryProcessor(starter_glossary)
    assert isinstance(processor, TextProcessorPort)

    part1 = processor.process(
        "ബഹുമാനപെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന റിട്ട് പെറ്റീഷൻ പ്രകാരം സെക്ഷൻ 482 സി ആർ പി സി അനുസരിച്ച്",
        is_pause_isolated=False,
    )
    assert part1.commands == []
    combined = "".join(span.text for span in part1.spans)
    assert unicodedata.is_normalized("NFC", combined)
    assert combined == (
        "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന Writ Petition പ്രകാരം Section 482 CrPC അനുസരിച്ച്"
    )
    assert any(s.script == ScriptKind.MALAYALAM and "ബഹുമാനപ്പെട്ട" in s.text for s in part1.spans)
    assert any(s.script == ScriptKind.ENGLISH and "High Court" in s.text for s in part1.spans)
    assert any(s.script == ScriptKind.ENGLISH and "Section 482 CrPC" in s.text for s in part1.spans)

    cmd_comma = processor.process("comma", is_pause_isolated=True)
    assert cmd_comma.commands == [VoiceCommand.COMMA]
    assert cmd_comma.spans == []

    cmd_para = processor.process("puthiya khandika", is_pause_isolated=True)
    assert cmd_para.commands == [VoiceCommand.NEW_PARAGRAPH]
    assert cmd_para.spans == []


def test_s05_legal_period_and_property_citation_pipeline(
    starter_glossary: list[GlossaryEntry],
) -> None:
    processor = TextGlossaryProcessor(starter_glossary)

    literal_period = processor.process(
        "The suit is filed within the limitation period of three years from the notice period",
        is_pause_isolated=False,
    )
    assert literal_period.commands == []
    assert literal_period.spans == [
        TextSpan(
            text=(
                "The suit is filed within the limitation period of three years "
                "from the notice period"
            ),
            script=ScriptKind.ENGLISH,
        )
    ]

    mixed_plaint = processor.process(
        "One fourth undivided share in two point seven five cents equivalent to "
        "one point one one Ares in Survey No. four one two slash three A hyphen one "
        "valued at Rupees two lakhs fifty thousand only dated 15 slash 08 slash 2026 "
        "for ഒ എസ് No. one four two slash two zero two six",
        is_pause_isolated=False,
    )
    assert mixed_plaint.commands == []
    assert mixed_plaint.spans == [
        TextSpan(
            text=(
                "1/4 undivided share in 2.75 cents equivalent to 1.11 Ares in "
                "Survey No. 412/3A-1 valued at ₹ 2,50,000/- dated 15/08/2026 "
                "for O.S. No. 142/2026"
            ),
            script=ScriptKind.ENGLISH,
        )
    ]


def test_s09_set_glossary_updates_rules_and_edge_inputs() -> None:
    processor = TextGlossaryProcessor()
    processor.set_glossary(
        [
            GlossaryEntry(
                id="custom-1",
                canonical="locus standi",
                spoken_variants=["ലോകസ് സ്റ്റാൻഡി"],
                script="en",
            )
        ]
    )
    out = processor.process("ഹർജിയിൽ ലോകസ് സ്റ്റാൻഡി", is_pause_isolated=False)
    assert out.spans == [
        TextSpan(text="ഹർജിയിൽ ", script=ScriptKind.MALAYALAM),
        TextSpan(text="locus standi", script=ScriptKind.ENGLISH),
    ]

    empty_out = processor.process("   ", is_pause_isolated=False)
    assert empty_out.spans == []
    assert empty_out.commands == []

    punct_out = processor.process("---", is_pause_isolated=False)
    assert punct_out.spans == [TextSpan(text="---", script=ScriptKind.PUNCTUATION)]
