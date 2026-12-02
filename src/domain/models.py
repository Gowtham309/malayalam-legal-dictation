"""Pure domain models, volatile RAM contracts, and environment settings."""

import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.domain.constants import (
    APP_NAME,
    DEFAULT_ACTIVE_PRESET_ID,
    DEFAULT_CPU_THREADS,
    DEFAULT_ENGLISH_FONT,
    DEFAULT_FONT_SIZE_PT,
    DEFAULT_MALAYALAM_FONT,
)
from src.domain.enums import (
    AlertLevel,
    Alignment,
    EngineProfile,
    PauseReason,
    ScriptKind,
    VoiceCommand,
)


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """In-RAM 16 kHz mono float32 phrase segment (never written to disk)."""

    pcm: NDArray[np.float32]
    duration_ms: int
    is_pause_isolated: bool
    is_forced_split: bool
    seq_id: int

    def __post_init__(self) -> None:
        if self.duration_ms < 0:
            raise ValueError("duration_ms must be non-negative")
        if self.seq_id < 0:
            raise ValueError("seq_id must be non-negative")
        if self.pcm.ndim != 1:
            raise ValueError("pcm must be a 1-D mono float32 array")
        if self.pcm.dtype != np.float32:
            raise ValueError("pcm dtype must be float32")


@dataclass(frozen=True, slots=True)
class LastInsertionRef:
    """Volatile in-RAM reference to the single most recently inserted Word phrase."""

    doc_id: str
    start_pos: int
    end_pos: int
    expected_text: str
    has_trailing_toolbar: bool = False

    def __post_init__(self) -> None:
        if not self.doc_id:
            raise ValueError("doc_id must be non-empty")
        if self.start_pos < 0 or self.end_pos < self.start_pos:
            raise ValueError("Invalid Word range: require 0 <= start_pos <= end_pos")


class _StrictModel(BaseModel):
    """Base Pydantic model enforcing frozen immutability and no extra fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class TextSpan(_StrictModel):
    """Single script-tagged text span ready for MS Word insertion."""

    text: str
    script: ScriptKind


class ProcessedOutput(_StrictModel):
    """Normalized spans and/or isolated commands produced from a phrase."""

    spans: list[TextSpan]
    commands: list[VoiceCommand]


class FormattingState(_StrictModel):
    """Active Studio typography and paragraph style settings."""

    malayalam_font: str = DEFAULT_MALAYALAM_FONT
    english_font: str = DEFAULT_ENGLISH_FONT
    font_size_pt: float = Field(default=DEFAULT_FONT_SIZE_PT, gt=0)
    bold: bool = False
    italic: bool = False
    underline: bool = False
    alignment: Alignment = Alignment.LEFT
    heading_mode: bool = False


class LayoutPreset(_StrictModel):
    """Named court/document formatting and page-setup preset."""

    id: str
    name: str
    is_builtin: bool = False
    formatting: FormattingState
    margin_left_in: float = Field(default=1.5, ge=0)
    margin_right_in: float = Field(default=1.0, ge=0)
    margin_top_in: float = Field(default=1.0, ge=0)
    margin_bottom_in: float = Field(default=1.0, ge=0)
    line_spacing: float = Field(default=1.5, gt=0)
    heading_numbering_enabled: bool = True


class GlossaryEntry(_StrictModel):
    """Bilingual legal term with directional spoken variants mapping to canonical."""

    id: str
    canonical: str
    spoken_variants: list[str] = Field(default_factory=list)
    script: Literal["ml", "en"]
    is_builtin: bool = False


class BackupPayload(_StrictModel):
    """Portable local backup containing only presets and glossary (zero transcripts)."""

    schema_version: Literal[1] = 1
    exported_at_utc: str
    presets: list[LayoutPreset]
    glossary: list[GlossaryEntry]


class ImportConflict(_StrictModel):
    """Single naming/key collision detected while previewing a backup import."""

    key: str
    kind: Literal["preset", "glossary"]
    name: str
    existing: str
    incoming: str


class ImportPreview(_StrictModel):
    """Dry-run summary before applying a portable backup import."""

    payload: BackupPayload
    new_presets: int
    new_glossary: int
    conflicts: list[ImportConflict]


class AppSettings(_StrictModel):
    """Persisted local Studio preferences (zero transcripts or audio)."""

    engine_profile: EngineProfile = EngineProfile.BALANCED
    cpu_threads: int = Field(default=DEFAULT_CPU_THREADS, ge=1)
    active_preset_id: str = DEFAULT_ACTIVE_PRESET_ID
    formatting: FormattingState = Field(default_factory=FormattingState)
    input_device_name: str | None = None

    @field_validator("input_device_name", mode="before")
    @classmethod
    def _normalize_input_device_name(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = unicodedata.normalize("NFC", value).strip()
            return stripped or None
        return value


class SafetyAlert(_StrictModel):
    """Non-blocking status/safety banner displayed in StudioMainWindow."""

    level: AlertLevel
    code: str
    message: str
    pause_reason: PauseReason | None = None


class AppEnvSettings(BaseSettings):
    """Environment overrides read from MLDS_* variables (no secrets, no I/O)."""

    model_config = SettingsConfigDict(env_prefix="MLDS_", extra="forbid", frozen=True)

    data_dir: Path | None = None
    models_dir: Path | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("data_dir", "models_dir", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or "INFO"
        return value

    def resolve_data_dir(self) -> Path:
        """Return configured data directory or default Windows LocalAppData path."""
        if self.data_dir is not None:
            return self.data_dir
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / APP_NAME / "data"

    def resolve_models_dir(self, app_dir: Path | None = None) -> Path:
        """Return configured models directory or default local models path."""
        if self.models_dir is not None:
            return self.models_dir
        if app_dir is not None:
            return app_dir / "models"
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / APP_NAME / "models"
