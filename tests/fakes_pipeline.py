"""In-memory Protocol fakes for audio, ASR, NLP, and Word target ports."""

from collections.abc import Callable, Sequence

from src.domain.enums import EngineProfile, PauseReason, ScriptKind, VoiceCommand
from src.domain.errors import DomainError, UndoConflictError
from src.domain.models import (
    AudioChunk,
    FormattingState,
    GlossaryEntry,
    LastInsertionRef,
    LayoutPreset,
    ProcessedOutput,
    TextSpan,
)


class FakeAudioSource:
    """In-memory AudioSourcePort fake."""

    def __init__(self, devices: list[str] | None = None) -> None:
        self.devices: list[str] = ["Fake USB Mic"] if devices is None else devices
        self.selected_device: str | None = None
        self.selected_history: list[str | None] = []
        self.started = False
        self.discarded = False
        self.flush_chunk: AudioChunk | None = None
        self._on_chunk: Callable[[AudioChunk], None] | None = None
        self._on_level: Callable[[float], None] | None = None
        self._on_error: Callable[[DomainError], None] | None = None

    def list_input_devices(self) -> list[str]:
        return list(self.devices)

    def select_input_device(self, device_name: str | None) -> None:
        self.selected_device = device_name
        self.selected_history.append(device_name)

    def start(
        self,
        on_chunk: Callable[[AudioChunk], None],
        on_level: Callable[[float], None],
        on_error: Callable[[DomainError], None],
    ) -> None:
        self.started = True
        self._on_chunk, self._on_level, self._on_error = on_chunk, on_level, on_error

    def stop_and_flush(self) -> AudioChunk | None:
        self.started = False
        chunk, self.flush_chunk = self.flush_chunk, None
        return chunk

    def discard_buffers(self) -> None:
        self.discarded, self.flush_chunk = True, None

    def emit_chunk(self, chunk: AudioChunk) -> None:
        if self._on_chunk is not None:
            self._on_chunk(chunk)

    def emit_level(self, rms: float) -> None:
        if self._on_level is not None:
            self._on_level(rms)

    def emit_error(self, error: DomainError) -> None:
        if self._on_error is not None:
            self._on_error(error)


class FakeSpeechTranscriber:
    """In-memory SpeechTranscriberPort fake."""

    def __init__(self, default_text: str = "") -> None:
        self.default_text = default_text
        self.loaded_profiles: list[tuple[EngineProfile, int]] = []
        self.bias_glossary: list[GlossaryEntry] = []
        self.queued_texts: list[str] = []

    def load_profile(self, profile: EngineProfile, cpu_threads: int) -> None:
        self.loaded_profiles.append((profile, cpu_threads))

    def update_bias(self, glossary: Sequence[GlossaryEntry]) -> None:
        self.bias_glossary = list(glossary)

    def transcribe(self, chunk: AudioChunk) -> str:
        _ = chunk
        return self.queued_texts.pop(0) if self.queued_texts else self.default_text


class FakeTextProcessor:
    """In-memory TextProcessorPort fake."""

    def __init__(self) -> None:
        self.glossary: list[GlossaryEntry] = []
        self.next_output: ProcessedOutput | None = None

    def set_glossary(self, entries: Sequence[GlossaryEntry]) -> None:
        self.glossary = list(entries)

    def process(self, raw_text: str, is_pause_isolated: bool) -> ProcessedOutput:
        _ = is_pause_isolated
        if self.next_output is not None:
            out, self.next_output = self.next_output, None
            return out
        spans = [TextSpan(text=raw_text, script=ScriptKind.MALAYALAM)] if raw_text else []
        return ProcessedOutput(spans=spans, commands=[])


class FakeWordTarget:
    """In-memory WordTargetPort fake."""

    def __init__(self) -> None:
        self.whitelisted_hwnds: list[int] = []
        self.doc_id = "fake-doc-1"
        self.guard_reason: PauseReason | None = None
        self.undo_conflict = False
        self.inserted_spans: list[list[TextSpan]] = []
        self.inserted_commands: list[VoiceCommand] = []
        self.last_ref: LastInsertionRef | None = None
        self.applied_presets: list[LayoutPreset] = []
        self.cursor_pos = 0

    def set_whitelisted_hwnds(self, hwnds: Sequence[int]) -> None:
        self.whitelisted_hwnds = list(hwnds)

    def lock_active_document(self) -> str:
        return self.doc_id

    def check_guard(self) -> PauseReason | None:
        return self.guard_reason

    def insert_spans(
        self, spans: Sequence[TextSpan], fmt: FormattingState, *, attach_to_last: bool
    ) -> LastInsertionRef | None:
        _ = fmt
        text = "".join(s.text for s in spans)
        self.inserted_spans.append(list(spans))
        start = self.last_ref.start_pos if (attach_to_last and self.last_ref) else self.cursor_pos
        prev = self.last_ref.expected_text if (attach_to_last and self.last_ref) else ""
        self.cursor_pos += len(text)
        self.last_ref = LastInsertionRef(
            self.doc_id, start, self.cursor_pos, prev + text, attach_to_last
        )
        return self.last_ref

    def insert_command(
        self, cmd: VoiceCommand, fmt: FormattingState, *, attach_to_last: bool
    ) -> LastInsertionRef | None:
        _ = fmt
        self.inserted_commands.append(cmd)
        if not attach_to_last or self.last_ref is None:
            return self.last_ref
        self.cursor_pos += 1
        self.last_ref = LastInsertionRef(
            self.doc_id,
            self.last_ref.start_pos,
            self.cursor_pos,
            self.last_ref.expected_text + " ",
            True,
        )
        return self.last_ref

    def apply_layout_preset(self, preset: LayoutPreset) -> tuple[FormattingState, list[str]]:
        self.applied_presets.append(preset)
        return preset.formatting, []

    def undo_last_insertion(self) -> bool:
        if self.undo_conflict:
            self.last_ref = None
            raise UndoConflictError("Document edited manually; use Word Ctrl+Z.")
        if self.last_ref is None:
            return False
        self.last_ref = None
        return True

    def can_undo(self) -> bool:
        return self.last_ref is not None

    def clear_undo_ref(self) -> None:
        self.last_ref = None
