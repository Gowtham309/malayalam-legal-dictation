"""Pinned offline Whisper model profiles and versioned legal initial prompt."""

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from src.domain.enums import EngineProfile
from src.domain.errors import ModelLoadError

LEGAL_INITIAL_PROMPT_VERSION = "1.0.0"

_RAW_LEGAL_INITIAL_PROMPT = (
    "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന Writ Petition, Affidavit, "
    "O.S., I.A., W.P.(C), CrPC, IPC, BNS, BNSS, CPC, Section, Petitioner, "
    "Respondent, Plaintiff, Defendant, Interim Stay, ഹർജി, വക്കാലത്ത്, വാദി, "
    "പ്രതിവാദി, ഹർജിക്കാരൻ, കോടതി."
)
LEGAL_INITIAL_PROMPT = unicodedata.normalize("NFC", _RAW_LEGAL_INITIAL_PROMPT)

REQUIRED_MODEL_FILES: tuple[str, ...] = ("config.json", "model.bin", "tokenizer.json")
VOCABULARY_FILE_CANDIDATES: tuple[str, ...] = ("vocabulary.json", "vocabulary.txt")


@dataclass(frozen=True, slots=True)
class ModelProfileSpec:
    """Pinned offline CTranslate2 Whisper configuration for a CPU execution profile."""

    profile: EngineProfile
    dirname: str
    beam_size: int
    ram_hint_gb: float
    model_id: str = ""
    compute_type: str = "int8"
    prompt_version: str = LEGAL_INITIAL_PROMPT_VERSION
    initial_prompt: str = LEGAL_INITIAL_PROMPT


PROFILE_CATALOG: dict[EngineProfile, ModelProfileSpec] = {
    EngineProfile.BALANCED: ModelProfileSpec(
        profile=EngineProfile.BALANCED,
        dirname="large-v3-turbo-ct2",
        beam_size=1,
        ram_hint_gb=1.6,
        model_id="mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        compute_type="int8",
        prompt_version=LEGAL_INITIAL_PROMPT_VERSION,
        initial_prompt=LEGAL_INITIAL_PROMPT,
    ),
    EngineProfile.FAST_LOW_RAM: ModelProfileSpec(
        profile=EngineProfile.FAST_LOW_RAM,
        dirname="small",
        beam_size=2,
        ram_hint_gb=0.5,
        model_id="Systran/faster-whisper-small",
        compute_type="int8",
        prompt_version=LEGAL_INITIAL_PROMPT_VERSION,
        initial_prompt=LEGAL_INITIAL_PROMPT,
    ),
}


def get_profile_spec(profile: EngineProfile) -> ModelProfileSpec:
    """Return the pinned offline model specification for ``profile``."""
    spec = PROFILE_CATALOG.get(profile)
    if spec is None:
        raise ModelLoadError(
            f"Unsupported offline speech profile: {profile}",
            code="unsupported_profile",
        )
    return spec


def find_missing_model_files(model_dir: Path) -> list[str]:
    """Return missing or zero-byte required CTranslate2 Whisper files in ``model_dir``."""
    missing: list[str] = []
    for filename in REQUIRED_MODEL_FILES:
        candidate = model_dir / filename
        if not candidate.is_file() or candidate.stat().st_size == 0:
            missing.append(filename)
    has_vocab = any(
        (model_dir / name).is_file() and (model_dir / name).stat().st_size > 0
        for name in VOCABULARY_FILE_CANDIDATES
    )
    if not has_vocab:
        missing.append("vocabulary.json|vocabulary.txt")
    return missing
