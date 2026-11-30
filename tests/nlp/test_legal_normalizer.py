"""Unit tests for deterministic legal text normalization (S-05 & NFC)."""

import unicodedata

from src.nlp.legal_normalizer import normalize_legal_text


def test_normalizer_enforces_unicode_nfc_for_malayalam() -> None:
    nfd_text = unicodedata.normalize("NFD", "ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ")
    result = normalize_legal_text(nfd_text)
    assert unicodedata.is_normalized("NFC", result)
    assert result == "ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ"


def test_normalizer_formats_fractions_and_decimal_land_units() -> None:
    raw = (
        "One fourth undivided share in two point seven five cents "
        "equivalent to one point one one Ares and three-fourths of zero point five acres"
    )
    expected = "1/4 undivided share in 2.75 cents equivalent to 1.11 Ares and 3/4 of 0.5 acres"
    assert normalize_legal_text(raw) == expected


def test_normalizer_formats_indian_rupees() -> None:
    assert normalize_legal_text("Rupees two lakhs fifty thousand only") == "₹ 2,50,000/-"
    assert normalize_legal_text("Rs. 1250000") == "₹ 12,50,000/-"
    assert normalize_legal_text("INR 1000/-") == "₹ 1,000/-"
    assert normalize_legal_text("Rupees 1000/- only") == "₹ 1,000/-"
    assert normalize_legal_text("Rupees one crore twenty five lakhs") == "₹ 1,25,00,000/-"
    assert normalize_legal_text("Rupees twenty-five thousand") == "₹ 25,000/-"
    assert normalize_legal_text("Rupees 1500.50") == "₹ 1,500.50"
    assert normalize_legal_text("Rupees 100.996") == "₹ 101.00"
    assert normalize_legal_text("Rupees costs are awarded") == "Rupees costs are awarded"
    assert normalize_legal_text("arrears two lakhs") == "arrears two lakhs"
    assert normalize_legal_text("for 5 years two months") == "for 5 years two months"


def test_normalizer_formats_dates_survey_ids_and_case_citations() -> None:
    assert normalize_legal_text("one five slash zero eight slash two zero two six") == "15/08/2026"
    assert (
        normalize_legal_text("twenty-five slash zero eight slash two zero two six") == "25/08/2026"
    )
    assert normalize_legal_text("Survey No. forty-two slash three") == "Survey No. 42/3"
    assert normalize_legal_text("twenty-five hyphen one") == "25-1"
    assert normalize_legal_text("15 slash 08 slash 2026") == "15/08/2026"
    assert normalize_legal_text("15 / 08 / 2026") == "15/08/2026"
    assert (
        normalize_legal_text("Survey No. four one two slash three A hyphen one")
        == "Survey No. 412/3A-1"
    )
    assert normalize_legal_text("Survey No. four one two") == "Survey No. 412"
    assert normalize_legal_text("O S No one four two slash two zero two six") == "O.S. No. 142/2026"
    assert normalize_legal_text("O.S. No. one four two of 2026") == "O.S. No. 142 of 2026"
    assert normalize_legal_text("W P C No 100/2026 and section four eight two") == (
        "W.P.(C) No. 100/2026 and Section 482"
    )
    assert normalize_legal_text("dated as 15/08/2026") == "dated as 15/08/2026"
    assert normalize_legal_text("As 15/08/2026 is a holiday") == "As 15/08/2026 is a holiday"
    assert normalize_legal_text("A S 142/2026 and AS 143/2026 and as No. 144/2026") == (
        "A.S. 142/2026 and A.S. 143/2026 and A.S. No. 144/2026"
    )


def test_normalizer_preserves_prose_numbers_and_hyphenated_tens() -> None:
    text = "The suit is filed within the limitation period of three years and twenty-five days"
    result = normalize_legal_text(text)
    assert result == text
