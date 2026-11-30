"""Offline Whisper ASR engine module."""

from src.asr.profile_catalog import (
    LEGAL_INITIAL_PROMPT,
    LEGAL_INITIAL_PROMPT_VERSION,
    PROFILE_CATALOG,
    REQUIRED_MODEL_FILES,
    VOCABULARY_FILE_CANDIDATES,
    ModelProfileSpec,
    find_missing_model_files,
    get_profile_spec,
)
from src.asr.whisper_engine import OfflineWhisperEngine, WhisperModelFactory

__all__ = [
    "LEGAL_INITIAL_PROMPT",
    "LEGAL_INITIAL_PROMPT_VERSION",
    "PROFILE_CATALOG",
    "REQUIRED_MODEL_FILES",
    "VOCABULARY_FILE_CANDIDATES",
    "ModelProfileSpec",
    "OfflineWhisperEngine",
    "WhisperModelFactory",
    "find_missing_model_files",
    "get_profile_spec",
]
