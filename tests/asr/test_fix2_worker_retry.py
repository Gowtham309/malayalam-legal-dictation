"""Integration test for FIX-2 wired AsrWorker + SessionTimerController retry-loop prevention."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from pytestqt.qtbot import QtBot

from src.app.container import AppFactories, build_container
from src.asr.profile_catalog import REQUIRED_MODEL_FILES, get_profile_spec
from src.asr.whisper_engine import OfflineWhisperEngine
from src.domain.enums import EngineProfile, ScriptKind, SessionState
from src.domain.models import AppEnvSettings, AppSettings, AudioChunk, TextSpan
from tests.fakes_pipeline import FakeAudioSource, FakeTextProcessor, FakeWordTarget
from tests.fakes_studio import FakeConfigStore, FakeStudioView

SAMPLE_RATE_HZ = 16_000
CHUNK_DURATION_MS = 1500
CHUNK_SEQ_ID = 2
TIMER_SPIN_WAIT_MS = 500
FALLBACK_WAIT_MS = 350
WORKER_STOP_WAIT_MS = 3000


@dataclass(frozen=True)
class _FakeSegment:
    text: str


class _StubWhisperModel:
    """Thread-safe stub recording GPU/CPU transcribe invocations."""

    def __init__(
        self,
        segments: list[_FakeSegment] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._segments = segments if segments is not None else [_FakeSegment("ഹർജി")]
        self._error = error
        self.calls: list[tuple[NDArray[np.float32], dict[str, Any]]] = []

    def transcribe(
        self,
        audio: NDArray[np.float32],
        **kwargs: object,
    ) -> tuple[list[_FakeSegment], object]:
        self.calls.append((audio, dict(kwargs)))
        if self._error is not None:
            raise self._error
        return self._segments, object()


def _create_valid_model_dir(models_dir: Path, profile: EngineProfile) -> Path:
    spec = get_profile_spec(profile)
    target = models_dir / spec.dirname
    target.mkdir(parents=True, exist_ok=True)
    for name in (*REQUIRED_MODEL_FILES, "vocabulary.json"):
        (target / name).write_text("stub-weight-data", encoding="utf-8")
    return target


def _make_chunk(seq_id: int = CHUNK_SEQ_ID) -> AudioChunk:
    samples = int(SAMPLE_RATE_HZ * (CHUNK_DURATION_MS / 1000.0))
    return AudioChunk(
        pcm=np.full(samples, 0.05, dtype=np.float32),
        duration_ms=CHUNK_DURATION_MS,
        is_pause_isolated=False,
        is_forced_split=False,
        seq_id=seq_id,
    )


def _build_wired_runtime(
    tmp_path: Path,
) -> tuple[Any, FakeAudioSource, OfflineWhisperEngine, FakeWordTarget, FakeStudioView]:
    audio, asr = FakeAudioSource(), OfflineWhisperEngine(tmp_path / "models")
    nlp, word = FakeTextProcessor(), FakeWordTarget()
    store = FakeConfigStore(settings=AppSettings(engine_profile=EngineProfile.BALANCED))
    view = FakeStudioView()
    container = build_container(
        AppEnvSettings(data_dir=tmp_path / "data", models_dir=tmp_path / "models"),
        factories=AppFactories(
            audio=audio,
            asr=asr,
            nlp=nlp,
            word=word,
            store=store,
            view=view,
            com_init=lambda: None,
            com_uninit=lambda: None,
        ),
    )
    return container, audio, asr, word, view


def test_fix2_wired_worker_and_timer_prevent_gpu_retry_loop_and_drain_after_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
) -> None:
    """Wired AsrWorker + SessionTimerController must not spin on gpu_inference_failed."""
    _create_valid_model_dir(tmp_path / "models", EngineProfile.BALANCED)
    _create_valid_model_dir(tmp_path / "models", EngineProfile.FAST_LOW_RAM)
    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: 1)

    failing_cuda_model = _StubWhisperModel(
        error=RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
    )
    working_cpu_model = _StubWhisperModel(segments=[_FakeSegment("ഹർജി അനുവദിക്കണം")])

    def _ctor(*_args: object, **kwargs: object) -> _StubWhisperModel:
        return failing_cuda_model if kwargs.get("device") == "cuda" else working_cpu_model

    monkeypatch.setattr("src.asr.whisper_engine.WhisperModel", _ctor)

    container, audio, asr, word, view = _build_wired_runtime(tmp_path)
    try:
        coord = container.coordinator
        coord.start_or_resume()
        audio.emit_chunk(_make_chunk())

        qtbot.waitUntil(lambda: coord.state == SessionState.PAUSED, timeout=WORKER_STOP_WAIT_MS)
        qtbot.wait(TIMER_SPIN_WAIT_MS)

        assert len(failing_cuda_model.calls) == 1
        assert coord.state == SessionState.PAUSED
        assert coord.queue_depth == 1
        paused_alerts = [
            alert for state, alert in view.state_events if state == SessionState.PAUSED and alert
        ]
        assert paused_alerts
        assert paused_alerts[-1].code == "gpu_inference_failed"

        coord.fallback_to_cpu()
        qtbot.wait(FALLBACK_WAIT_MS)
        assert len(working_cpu_model.calls) == 0
        assert coord.state == SessionState.PAUSED
        assert coord.queue_depth == 1
        assert asr.active_spec is not None and asr.active_spec.profile == EngineProfile.BALANCED

        coord.start_or_resume()
        qtbot.waitUntil(lambda: coord.queue_depth == 0, timeout=WORKER_STOP_WAIT_MS)
        assert len(failing_cuda_model.calls) == 1
        assert len(working_cpu_model.calls) == 1
        assert word.inserted_spans[-1] == [
            TextSpan(text="ഹർജി അനുവദിക്കണം", script=ScriptKind.MALAYALAM)
        ]
    finally:
        container.shutdown()
