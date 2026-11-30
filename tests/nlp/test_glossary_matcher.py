"""Unit tests for longest-match-first, stem-safe GlossaryMatcher (S-09)."""

import unicodedata

from src.domain.models import GlossaryEntry
from src.nlp.glossary_matcher import GlossaryMatcher


def test_glossary_matcher_directional_aliases_and_stem_safety() -> None:
    entries = [
        GlossaryEntry(
            id="g-locus",
            canonical="locus standi",
            spoken_variants=["ലോകസ് സ്റ്റാൻഡി"],
            script="en",
        ),
        GlossaryEntry(
            id="g-affidavit",
            canonical="Affidavit",
            spoken_variants=["അഫിഡവിറ്റ്", "affidavid"],
            script="en",
        ),
        GlossaryEntry(
            id="g-harji",
            canonical="ഹർജി",
            spoken_variants=["ഹർജ്ജി"],
            script="ml",
        ),
        GlossaryEntry(
            id="g-harjikkaran",
            canonical="ഹർജിക്കാരൻ",
            spoken_variants=["ഹർജ്ജിക്കാരൻ"],
            script="ml",
        ),
    ]
    matcher = GlossaryMatcher(entries)

    assert matcher.apply("ഹർജിക്കാരൻ ഹർജിയിൽ ലോകസ് സ്റ്റാൻഡി ഉന്നയിച്ചു") == (
        "ഹർജിക്കാരൻ ഹർജിയിൽ locus standi ഉന്നയിച്ചു"
    )
    assert matcher.apply("ഹർജ്ജിയിൽ പുതിയ അഫിഡവിറ്റ് സമർപ്പിച്ചു") == ("ഹർജിയിൽ പുതിയ Affidavit സമർപ്പിച്ചു")
    assert matcher.apply("ഹർജ്ജിക്കാരൻ സമർപ്പിച്ച affidavid") == "ഹർജിക്കാരൻ സമർപ്പിച്ച Affidavit"
    assert matcher.apply("അഫിഡവിറ്റിന്റെ പകർപ്പ്") == "അഫിഡവിറ്റിന്റെ പകർപ്പ്"


def test_glossary_matcher_with_starter_glossary_and_nfd(
    starter_glossary: list[GlossaryEntry],
) -> None:
    matcher = GlossaryMatcher(starter_glossary)
    raw_nfd = unicodedata.normalize("NFD", "ബഹുമാനപെട്ട കോടതി മുമ്പാകെ റിട്ട് പെറ്റീഷൻ സി ആർ പി സി പ്രകാരം")
    assert matcher.apply(raw_nfd) == "ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ Writ Petition CrPC പ്രകാരം"


def test_glossary_matcher_longest_match_first_over_registration_order() -> None:
    entries = [
        GlossaryEntry(
            id="g-writ-short",
            canonical="Writ",
            spoken_variants=["റിട്ട്"],
            script="en",
        ),
        GlossaryEntry(
            id="g-writ-long",
            canonical="Writ Petition",
            spoken_variants=["റിട്ട് പെറ്റീഷൻ"],
            script="en",
        ),
        GlossaryEntry(
            id="g-sec-short",
            canonical="Sec.",
            spoken_variants=["Section"],
            script="en",
        ),
        GlossaryEntry(
            id="g-sec-long",
            canonical="Sec. 482 CrPC",
            spoken_variants=["Section 482"],
            script="en",
        ),
    ]
    matcher = GlossaryMatcher(entries)

    assert matcher.apply("റിട്ട് പെറ്റീഷൻ പ്രകാരം റിട്ട്") == "Writ Petition പ്രകാരം Writ"
    assert matcher.apply("Under Section 482 and Section 9") == "Under Sec. 482 CrPC and Sec. 9"


def test_s09_400_terms_including_120_char_name() -> None:
    long_name = (
        "Customs, Excise and Service Tax Appellate Tribunal, "
        "South Zonal Bench, Bengaluru, Karnataka Special Appellate Authority1"
    )
    long_spoken_variant = (
        "customs excise and service tax appellate tribunal "
        "south zonal bench bengaluru karnataka special appellate authority no 1"
    )
    expected_name_len = 120
    assert len(long_name) == expected_name_len
    assert len(long_spoken_variant) == expected_name_len

    entries = [
        GlossaryEntry(
            id=f"tax-{i}",
            canonical=f"CanonicalLegalTerm_{i}",
            spoken_variants=[f"spoken_alias_{i}"],
            script="en",
        )
        for i in range(420)
    ]
    entries.append(
        GlossaryEntry(
            id="tax-tribunal-120",
            canonical=long_name,
            spoken_variants=[
                "cestat south zonal bench bengaluru long tribunal",
                long_spoken_variant,
            ],
            script="en",
        )
    )
    matcher = GlossaryMatcher(entries)

    sample = f"Appeal before {long_spoken_variant} under spoken_alias_0 and spoken_alias_419"
    expected = f"Appeal before {long_name} under CanonicalLegalTerm_0 and CanonicalLegalTerm_419"
    assert matcher.apply(sample) == expected
