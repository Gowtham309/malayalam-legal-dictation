"""Unit tests for pinned offline Whisper profiles and legal initial prompt (G-M2)."""

import unicodedata
from pathlib import Path
from typing import cast

import pytest

from src.asr.profile_catalog import (
    LEGAL_INITIAL_PROMPT,
    LEGAL_INITIAL_PROMPT_VERSION,
    PROFILE_CATALOG,
    REQUIRED_MODEL_FILES,
    find_missing_model_files,
    get_profile_spec,
)
from src.domain.enums import EngineProfile
from src.domain.errors import ModelLoadError

BALANCED_BEAM_SIZE = 1
FAST_LOW_RAM_BEAM_SIZE = 2
BALANCED_RAM_HINT_GB = 1.6
FAST_LOW_RAM_HINT_GB = 0.5


def test_profile_catalog_balanced_pins_model_and_beam_size() -> None:
    """BALANCED profile must pin large-v3-turbo-ct2, int8, and beam_size=1."""
    spec = get_profile_spec(EngineProfile.BALANCED)

    assert spec is PROFILE_CATALOG[EngineProfile.BALANCED]
    assert spec.profile == EngineProfile.BALANCED
    assert spec.dirname == "large-v3-turbo-ct2"
    assert spec.model_id == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    assert spec.compute_type == "int8"
    assert spec.beam_size == BALANCED_BEAM_SIZE
    assert spec.ram_hint_gb == pytest.approx(BALANCED_RAM_HINT_GB)


def test_profile_catalog_fast_low_ram_pins_model_and_beam_size() -> None:
    """FAST_LOW_RAM profile must pin small, int8, and beam_size=2."""
    spec = get_profile_spec(EngineProfile.FAST_LOW_RAM)

    assert spec is PROFILE_CATALOG[EngineProfile.FAST_LOW_RAM]
    assert spec.profile == EngineProfile.FAST_LOW_RAM
    assert spec.dirname == "small"
    assert spec.model_id == "Systran/faster-whisper-small"
    assert spec.compute_type == "int8"
    assert spec.beam_size == FAST_LOW_RAM_BEAM_SIZE
    assert spec.ram_hint_gb == pytest.approx(FAST_LOW_RAM_HINT_GB)


def test_profile_catalog_legal_initial_prompt_is_versioned_nfc_bilingual() -> None:
    """Pinned initial_prompt must be versioned, NFC-normalized, and bilingual ML+EN."""
    assert LEGAL_INITIAL_PROMPT_VERSION == "1.0.0"
    assert unicodedata.is_normalized("NFC", LEGAL_INITIAL_PROMPT)
    assert any("\u0d00" <= ch <= "\u0d7f" for ch in LEGAL_INITIAL_PROMPT)
    for token in ("High Court", "Writ Petition", "CrPC", "ഹർജി", "വക്കാലത്ത്", "കോടതി"):
        assert token in LEGAL_INITIAL_PROMPT

    for profile in (EngineProfile.BALANCED, EngineProfile.FAST_LOW_RAM):
        spec = get_profile_spec(profile)
        assert spec.prompt_version == LEGAL_INITIAL_PROMPT_VERSION
        assert spec.initial_prompt == LEGAL_INITIAL_PROMPT


def test_get_profile_spec_unknown_profile_raises_model_load_error() -> None:
    """Unsupported engine profiles must raise ModelLoadError cleanly."""
    with pytest.raises(ModelLoadError) as exc_info:
        get_profile_spec(cast(EngineProfile, "nonexistent_profile"))

    assert exc_info.value.code == "unsupported_profile"


def test_find_missing_model_files_accepts_vocab_json_or_txt(tmp_path: Path) -> None:
    """Complete model directories with vocabulary.json or vocabulary.txt pass."""
    for vocab_name in ("vocabulary.json", "vocabulary.txt"):
        model_dir = tmp_path / f"model_{vocab_name}"
        model_dir.mkdir()
        for filename in (*REQUIRED_MODEL_FILES, vocab_name):
            (model_dir / filename).write_text("ok", encoding="utf-8")

        assert find_missing_model_files(model_dir) == []


def test_find_missing_model_files_detects_missing_and_zero_byte_files(tmp_path: Path) -> None:
    """Missing or zero-byte required files and missing vocabulary must be reported."""
    model_dir = tmp_path / "corrupt"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    (model_dir / "model.bin").write_bytes(b"")

    missing = find_missing_model_files(model_dir)

    assert missing == ["model.bin", "tokenizer.json", "vocabulary.json|vocabulary.txt"]
