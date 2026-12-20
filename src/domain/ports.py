"""Domain Port Protocols defining strict boundaries between layers."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from src.domain.enums import (
    ConflictChoice,
    EngineProfile,
    PauseReason,
    SessionState,
    VoiceCommand,
)
from src.domain.errors import DomainError
from src.domain.models import (
    AppSettings,
    AudioChunk,
    FormattingState,
    GlossaryEntry,
    ImportPreview,
    LastInsertionRef,
    LayoutPreset,
    ProcessedOutput,
    SafetyAlert,
    TextSpan,
)


@runtime_checkable
class AudioSourcePort(Protocol):
    """Local microphone capture & pause-aware phrase segmentation port."""

    def list_input_devices(self) -> list[str]: ...

    def select_input_device(self, device_name: str | None) -> None: ...

    def start(
        self,
        on_chunk: Callable[[AudioChunk], None],
        on_level: Callable[[float], None],
        on_error: Callable[[DomainError], None],
    ) -> None: ...

    def stop_and_flush(self) -> AudioChunk | None: ...

    def discard_buffers(self) -> None: ...


@runtime_checkable
class SpeechTranscriberPort(Protocol):
    """Offline CPU speech-to-text transcription port."""

    def load_profile(self, profile: EngineProfile, cpu_threads: int) -> None: ...

    def update_bias(self, glossary: Sequence[GlossaryEntry]) -> None: ...

    def transcribe(self, chunk: AudioChunk) -> str: ...


@runtime_checkable
class TextProcessorPort(Protocol):
    """Voice command parsing, legal normalization, and glossary matching port."""

    def set_glossary(self, entries: Sequence[GlossaryEntry]) -> None: ...

    def process(self, raw_text: str, is_pause_isolated: bool) -> ProcessedOutput: ...


@runtime_checkable
class WordTargetPort(Protocol):
    """MS Word desktop COM focus guard, insertion, formatting, and undo port."""

    def set_whitelisted_hwnds(self, hwnds: Sequence[int]) -> None: ...

    def lock_active_document(self) -> str: ...

    def check_guard(self) -> PauseReason | None: ...

    def insert_spans(
        self,
        spans: Sequence[TextSpan],
        fmt: FormattingState,
        *,
        attach_to_last: bool,
    ) -> LastInsertionRef | None: ...

    def insert_command(
        self,
        cmd: VoiceCommand,
        fmt: FormattingState,
        *,
        attach_to_last: bool,
    ) -> LastInsertionRef | None: ...

    def apply_layout_preset(self, preset: LayoutPreset) -> tuple[FormattingState, list[str]]: ...

    def undo_last_insertion(self) -> bool: ...

    def can_undo(self) -> bool: ...

    def clear_undo_ref(self) -> None: ...


@runtime_checkable
class ConfigStorePort(Protocol):
    """Atomic local JSON config, preset, glossary, and backup store port."""

    def load_all(
        self,
    ) -> tuple[AppSettings, list[LayoutPreset], list[GlossaryEntry], list[str]]: ...

    def save_settings(self, settings: AppSettings) -> None: ...

    def upsert_preset(self, preset: LayoutPreset) -> list[LayoutPreset]: ...

    def delete_or_reset_preset(self, preset_id: str) -> list[LayoutPreset]: ...

    def upsert_glossary(self, entry: GlossaryEntry) -> list[GlossaryEntry]: ...

    def delete_or_reset_glossary(self, entry_id: str) -> list[GlossaryEntry]: ...

    def export_backup(self, path: Path) -> None: ...

    def preview_import(self, path: Path) -> ImportPreview: ...

    def apply_import(
        self,
        preview: ImportPreview,
        decisions: dict[str, ConflictChoice],
    ) -> tuple[list[LayoutPreset], list[GlossaryEntry]]: ...


@runtime_checkable
class StudioViewPort(Protocol):
    """UI presentation callbacks implemented by StudioMainWindow."""

    def get_whitelisted_hwnds(self) -> list[int]: ...

    def on_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None: ...

    def on_mic_level(self, rms: float) -> None: ...

    def on_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None: ...

    def on_undo_available(self, available: bool) -> None: ...

    def on_formatting_changed(
        self,
        fmt: FormattingState,
        warning: str | None = None,
    ) -> None: ...


@runtime_checkable
class DictationControllerPort(Protocol):
    """User-triggered lifecycle, toolbar command, undo, and formatting actions."""

    def start_or_resume(self) -> None: ...

    def pause(self) -> None: ...

    def stop(self) -> None: ...

    def list_input_devices(self) -> list[str]: ...

    def select_input_device(self, device_name: str | None) -> None: ...

    def trigger_command(self, cmd: VoiceCommand) -> None: ...

    def undo_last_phrase(self) -> None: ...

    def update_formatting(self, fmt: FormattingState) -> None: ...

    def apply_preset(self, preset_id: str) -> None: ...
