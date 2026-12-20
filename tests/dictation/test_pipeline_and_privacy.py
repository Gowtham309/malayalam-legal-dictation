"""Tests for ChunkPipeline error/lag handling and strict privacy/logging gates (S-12, G-M5)."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
import pytest

from src.dictation.coordinator import DictationCoordinator
from src.dictation.pipeline import ChunkPipeline, PipelineCallbacks, PipelinePorts
from src.domain.enums import AlertLevel, PauseReason, SessionState, VoiceCommand
from src.domain.errors import DomainError, MicDisconnectedError, ModelLoadError
from src.domain.models import AudioChunk, FormattingState, GlossaryEntry, LayoutPreset
from tests.fakes_pipeline import (
    FakeAudioSource,
    FakeSpeechTranscriber,
    FakeTextProcessor,
    FakeWordTarget,
)
from tests.fakes_studio import FakeConfigStore, FakeStudioView

_SENSITIVE_STRINGS = (
    "Mathew Joseph",
    "Crime No. 88/2026",
    "confidential bail affidavit",
    "ബഹുമാനപ്പെട്ട",
    "ഹർജിക്കാരി",
    "Section 482 CrPC",
    "secret_phrase_xyz",
)
_SAMPLE_LEN = 320
_TWO_CHUNKS = 2
_KEY_VALUE_ALLOWED_LOGGERS = ("src.dictation.coordinator",)


class _Clock:
    def __init__(self, start: float = 1.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _audio_chunk(seq_id: int) -> AudioChunk:
    pcm = np.linspace(-0.25, 0.25, _SAMPLE_LEN, dtype=np.float32)
    return AudioChunk(
        pcm=pcm,
        duration_ms=2200,
        is_pause_isolated=False,
        is_forced_split=False,
        seq_id=seq_id,
    )


def test_pipeline_catches_asr_and_word_domain_errors_as_safety_alerts(
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """ASR and Word DomainErrors surface as non-crashing SafetyAlerts with no crash."""

    class _AsrErrorFake(FakeSpeechTranscriber):
        def __init__(self) -> None:
            super().__init__()
            self.next_exc: DomainError | None = None

        def transcribe(self, chunk: AudioChunk) -> str:
            _ = chunk
            if self.next_exc is not None:
                exc, self.next_exc = self.next_exc, None
                raise exc
            return super().transcribe(chunk)

    class _WordErrorFake(FakeWordTarget):
        def __init__(self) -> None:
            super().__init__()
            self.insert_exc: DomainError | None = None

        def insert_spans(self, spans: object, fmt: object, *, attach_to_last: bool) -> object:
            if self.insert_exc is not None:
                exc, self.insert_exc = self.insert_exc, None
                raise exc
            return super().insert_spans(spans, fmt, attach_to_last=attach_to_last)  # type: ignore[arg-type]

    audio = FakeAudioSource()
    asr = _AsrErrorFake()
    nlp = FakeTextProcessor()
    word = _WordErrorFake()
    store = FakeConfigStore(presets=starter_presets, glossary=starter_glossary)
    view = FakeStudioView()
    coord = DictationCoordinator(audio, asr, nlp, word, store, view)
    coord.start_or_resume()

    # 1. ASR failure raises DomainError -> ERROR SafetyAlert, stays LISTENING
    asr.next_exc = DomainError("Offline ASR failed on chunk.", code="asr_failure")
    coord.on_audio_chunk(_audio_chunk(1))
    assert coord.process_next_chunk() is False
    assert coord.state is SessionState.LISTENING
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].level is AlertLevel.ERROR
    assert view.state_events[-1][1].code == "asr_failure"

    # 2. ModelLoadError -> ERROR SafetyAlert, pauses safely, and preserves buffered chunk
    asr.next_exc = ModelLoadError("Missing faster-whisper weights.")
    coord.on_audio_chunk(_audio_chunk(2))
    assert coord.process_next_chunk() is False
    assert coord.state is SessionState.PAUSED
    assert coord.queue_depth == 1
    assert view.state_events[-1][0] is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].code == "model_load_error"

    # Resume and drain the preserved chunk before testing Word insertion error
    coord.start_or_resume()
    assert coord.process_next_chunk() is True
    assert coord.queue_depth == 0

    # 3. Word insertion error with PauseReason code -> pauses cleanly
    asr.queued_texts = ["വാദം"]
    word.insert_exc = DomainError("Word modal blocking.", code=PauseReason.WORD_MODAL_DIALOG.value)
    coord.on_audio_chunk(_audio_chunk(3))
    assert coord.process_next_chunk() is False
    assert coord.state is SessionState.PAUSED
    assert view.state_events[-1][1] is not None
    assert view.state_events[-1][1].pause_reason is PauseReason.WORD_MODAL_DIALOG


def test_s12_privacy_and_structured_logging_gate_zero_text_or_audio_leaks(
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """S-12: Dictation logs only key=value telemetry and writes zero text or audio to disk."""
    monkeypatch.chdir(tmp_path)
    caplog.set_level(logging.DEBUG, logger="src.dictation.coordinator")

    clock = _Clock(start=50.0)
    audio = FakeAudioSource()
    asr = FakeSpeechTranscriber()
    nlp = FakeTextProcessor()
    word = FakeWordTarget()
    store = FakeConfigStore(presets=starter_presets, glossary=starter_glossary)
    view = FakeStudioView()
    coord = DictationCoordinator(audio, asr, nlp, word, store, view, clock=clock)

    coord.start_or_resume()

    # Process sensitive Malayalam + English legal phrases + CPU lag drop + toolbar + undo conflict
    asr.queued_texts = [
        "Mathew Joseph Crime No. 88/2026 confidential bail affidavit",
        "ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ ഹർജിക്കാരി സമർപ്പിക്കുന്ന Section 482 CrPC",
        "secret_phrase_xyz",
    ]
    for seq in (1, 2, 3, 4):
        clock.advance(1.0)
        coord.on_audio_chunk(_audio_chunk(seq))
    clock.advance(0.2)
    coord.process_next_chunk()
    coord.process_next_chunk()
    coord.process_next_chunk()

    coord.trigger_command(VoiceCommand.FULL_STOP)
    word.undo_conflict = True
    coord.undo_last_phrase()
    audio.emit_error(MicDisconnectedError("Mic unplugged"))
    coord.start_or_resume()
    coord.pause()
    coord.stop()

    dictation_records = [r for r in caplog.records if r.name in _KEY_VALUE_ALLOWED_LOGGERS]
    assert dictation_records
    for record in dictation_records:
        msg = record.getMessage()
        assert "event=" in msg
        tokens = msg.split()
        assert all("=" in token for token in tokens), f"Non key=value token in log: {msg}"
        lowered = msg.lower()
        for sensitive in _SENSITIVE_STRINGS:
            assert sensitive.lower() not in lowered
        assert "pcm" not in lowered
        assert "expected_text" not in lowered
        assert "array(" not in lowered

    # Zero files created on disk in tmp_path during dictation session
    assert list(tmp_path.rglob("*")) == []


def test_pipeline_mutex_between_process_next_drain_and_clear() -> None:
    """process_next(), drain(), and clear() are mutually safe with zero double-processing."""

    class _SyncAsr(FakeSpeechTranscriber):
        def __init__(self) -> None:
            super().__init__()
            self.entered_first = threading.Event()
            self.release_first = threading.Event()
            self.seen_seq_ids: list[int] = []
            self.active_calls = 0
            self.max_concurrent_calls = 0
            self._state_lock = threading.Lock()

        def transcribe(self, chunk: AudioChunk) -> str:
            with self._state_lock:
                self.active_calls += 1
                self.max_concurrent_calls = max(self.max_concurrent_calls, self.active_calls)
                self.seen_seq_ids.append(chunk.seq_id)
                first_call = len(self.seen_seq_ids) == 1
            if first_call:
                self.entered_first.set()
                assert self.release_first.wait(timeout=2.0)
            with self._state_lock:
                self.active_calls -= 1
            return super().transcribe(chunk)

    asr = _SyncAsr()
    word = FakeWordTarget()
    view = FakeStudioView()
    pipeline = ChunkPipeline(
        PipelinePorts(asr=asr, nlp=FakeTextProcessor(), word=word, view=view),
        PipelineCallbacks(
            get_formatting=FormattingState,
            on_error=lambda _exc: None,
            on_guard=lambda _reason: None,
        ),
        clock=_Clock(start=10.0),
    )

    # 1. process_next() and drain() run concurrently -> mutual exclusion, no double-processing
    asr.queued_texts = ["വാചകം ഒന്ന്", "വാചകം രണ്ട്"]
    pipeline.enqueue(_audio_chunk(1))
    pipeline.enqueue(_audio_chunk(2))

    t_process = threading.Thread(target=pipeline.process_next)
    t_drain = threading.Thread(target=lambda: pipeline.drain(None))
    t_process.start()
    assert asr.entered_first.wait(timeout=2.0)
    t_drain.start()
    asr.release_first.set()
    t_process.join(timeout=2.0)
    t_drain.join(timeout=2.0)

    assert asr.max_concurrent_calls == 1
    assert sorted(asr.seen_seq_ids) == [1, _TWO_CHUNKS]
    assert len(word.inserted_spans) == _TWO_CHUNKS

    # 2. clear() called while drain() is mid-flight -> cleared chunk is never run afterward
    asr.entered_first.clear()
    asr.release_first.clear()
    asr.seen_seq_ids.clear()
    asr.queued_texts = ["പ്രഥമം", "ഉപേക്ഷിച്ചത്"]
    pipeline.enqueue(_audio_chunk(10))
    pipeline.enqueue(_audio_chunk(11))

    t_drain_clear = threading.Thread(target=lambda: pipeline.drain(None))
    t_drain_clear.start()
    assert asr.entered_first.wait(timeout=2.0)
    pipeline.clear()
    asr.release_first.set()
    t_drain_clear.join(timeout=2.0)

    assert asr.seen_seq_ids == [10]
    assert pipeline.queue_depth == 0
    assert pipeline.process_next() is False


def test_pipeline_drain_catches_guard_domain_error_safely() -> None:
    """ChunkPipeline.drain() catches DomainError from word.check_guard() and notifies on_error."""

    class _GuardErrorWord(FakeWordTarget):
        def check_guard(self) -> PauseReason | None:
            raise DomainError("Word COM check failed", code="com_guard_error")

    asr = FakeSpeechTranscriber()
    asr.queued_texts = ["വാചകം", "ഫ്ലഷ്"]
    errors: list[DomainError] = []
    pipeline = ChunkPipeline(
        PipelinePorts(
            asr=asr,
            nlp=FakeTextProcessor(),
            word=_GuardErrorWord(),
            view=FakeStudioView(),
        ),
        PipelineCallbacks(
            get_formatting=FormattingState,
            on_error=errors.append,
            on_guard=lambda _reason: None,
        ),
        clock=_Clock(start=20.0),
    )

    pipeline.enqueue(_audio_chunk(1))
    pipeline.drain(_audio_chunk(2))

    assert len(errors) == 1
    assert errors[0].code == "com_guard_error"
    assert asr.queued_texts == ["വാചകം", "ഫ്ലഷ്"]
