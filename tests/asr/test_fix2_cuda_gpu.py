"""Reproduction and regression tests for FIX-2: CUDA GPU, Malayalam decoding, and CPU fallback."""

from __future__ import annotations

import os
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from src.asr.profile_catalog import (
    LEGAL_INITIAL_PROMPT,
    REQUIRED_MODEL_FILES,
    get_profile_spec,
)
from src.asr.whisper_engine import OfflineWhisperEngine
from src.dictation.coordinator import DictationCoordinator
from src.domain.constants import MALAYALAM_UNICODE_END, MALAYALAM_UNICODE_START
from src.domain.enums import AlertLevel, EngineProfile, ScriptKind, SessionState
from src.domain.models import AppSettings, AudioChunk, TextSpan
from tests.fakes_pipeline import FakeAudioSource, FakeTextProcessor, FakeWordTarget
from tests.fakes_studio import FakeConfigStore, FakeStudioView

DEFAULT_THREADS = 4
SAMPLE_RATE_HZ = 16_000
MIN_MALAYALAM_MAX_NEW_TOKENS = 192
FORBIDDEN_REPETITION_PENALTY = 1.15
FORBIDDEN_NO_REPEAT_NGRAM = 3
PRESERVED_CHUNK_SEQ_ID = 2
EXPECTED_GPU_LOAD_ATTEMPTS = 2


@dataclass(frozen=True)
class _FakeSegment:
    text: str


class _StubWhisperModel:
    """In-RAM faster-whisper model stub recording transcribe kwargs."""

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


def _make_chunk(seq_id: int = 1, duration_ms: int = 1200) -> AudioChunk:
    samples = int(SAMPLE_RATE_HZ * (duration_ms / 1000.0))
    pcm = np.full(samples, 0.05, dtype=np.float32)
    return AudioChunk(
        pcm=pcm,
        duration_ms=duration_ms,
        is_pause_isolated=False,
        is_forced_split=False,
        seq_id=seq_id,
    )


def _patch_cuda_available(monkeypatch: pytest.MonkeyPatch, count: int = 1) -> None:
    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: count)


def test_fix2_balanced_prefers_cuda_int8_float16_when_cuda_available(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BALANCED (large-v3-turbo-ct2) must load on CUDA int8_float16 when CUDA is available."""
    model_dir = _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    captured: list[tuple[tuple[object, ...], dict[str, object]]] = []
    stub_model = _StubWhisperModel()

    def _fake_ctor(*args: object, **kwargs: object) -> _StubWhisperModel:
        captured.append((args, dict(kwargs)))
        return stub_model

    _patch_cuda_available(monkeypatch, count=1)
    monkeypatch.setattr("src.asr.whisper_engine.WhisperModel", _fake_ctor)

    engine = OfflineWhisperEngine(tmp_path)
    engine.load_profile(EngineProfile.BALANCED, cpu_threads=DEFAULT_THREADS)

    assert len(captured) == 1
    args, kwargs = captured[0]
    assert args == (str(model_dir),)
    assert kwargs["device"] == "cuda"
    assert kwargs["compute_type"] == "int8_float16"
    assert kwargs["local_files_only"] is True


def test_fix2_registers_nvidia_bin_dll_directories_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CUDA initialization must cleanly register nvidia/*/bin DLL directories when present."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    site_pkgs = tmp_path / "site_packages"
    cublas_bin = site_pkgs / "nvidia" / "cublas" / "bin"
    cudnn_bin = site_pkgs / "nvidia" / "cudnn" / "bin"
    cublas_bin.mkdir(parents=True)
    cudnn_bin.mkdir(parents=True)
    (cublas_bin / "cublas64_12.dll").write_bytes(b"dll")
    (cudnn_bin / "cudnn64_9.dll").write_bytes(b"dll")

    monkeypatch.syspath_prepend(str(site_pkgs))
    monkeypatch.delitem(sys.modules, "nvidia", raising=False)
    added_dirs: list[str] = []

    def _fake_add_dll_directory(path: str) -> object:
        added_dirs.append(os.path.normpath(path))
        return object()

    if hasattr(os, "add_dll_directory"):
        monkeypatch.setattr(os, "add_dll_directory", _fake_add_dll_directory)
    monkeypatch.setenv("PATH", "")
    _patch_cuda_available(monkeypatch, count=1)
    monkeypatch.setattr(
        "src.asr.whisper_engine.WhisperModel", lambda *_a, **_kw: _StubWhisperModel()
    )

    engine = OfflineWhisperEngine(tmp_path)
    engine.load_profile(EngineProfile.BALANCED)
    engine.load_profile(EngineProfile.BALANCED)

    path_entries = [os.path.normpath(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    registered = set(added_dirs) | set(path_entries)
    assert os.path.normpath(str(cublas_bin)) in registered
    assert os.path.normpath(str(cudnn_bin)) in registered


def test_fix2_gpu_status_verified_only_after_successful_gpu_inference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GPU active badge status must appear only after real CUDA inference succeeds."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    _patch_cuda_available(monkeypatch, count=1)
    stub_model = _StubWhisperModel(segments=[_FakeSegment("ഹർജി")])
    monkeypatch.setattr("src.asr.whisper_engine.WhisperModel", lambda *_a, **_kw: stub_model)

    engine = OfflineWhisperEngine(tmp_path)
    engine.load_profile(EngineProfile.BALANCED)

    status_after_load = engine.accelerator_status  # type: ignore[attr-defined]
    assert not status_after_load.startswith("GPU ACTIVE")

    text = engine.transcribe(_make_chunk(seq_id=1))
    assert text == "ഹർജി"
    status_after_infer = engine.accelerator_status  # type: ignore[attr-defined]
    assert status_after_infer.startswith("GPU ACTIVE - ")
    assert len(status_after_infer) > len("GPU ACTIVE - ")


def test_fix2_malayalam_decoding_omits_byte_breaking_penalties_and_allows_utf8_tokens(
    tmp_path: Path,
) -> None:
    """Avoid repetition_penalty=1.15/no_repeat_ngram_size=3 and allow >=192 new tokens."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    stub_model = _StubWhisperModel(segments=[_FakeSegment("ബഹുമാനപ്പെട്ട കോടതി")])
    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: stub_model)
    engine.load_profile(EngineProfile.BALANCED)

    engine.transcribe(_make_chunk())

    _, kwargs = stub_model.calls[0]
    assert kwargs.get("repetition_penalty") != FORBIDDEN_REPETITION_PENALTY
    assert kwargs.get("no_repeat_ngram_size") != FORBIDDEN_NO_REPEAT_NGRAM
    assert int(kwargs["max_new_tokens"]) >= MIN_MALAYALAM_MAX_NEW_TOKENS


def test_fix2_legal_initial_prompt_is_malayalam_first_and_nfc() -> None:
    """LEGAL_INITIAL_PROMPT must start with Malayalam Unicode text and stay NFC-normalized."""
    stripped = LEGAL_INITIAL_PROMPT.lstrip()
    assert stripped
    assert unicodedata.is_normalized("NFC", LEGAL_INITIAL_PROMPT)
    first_code = ord(stripped[0])
    assert MALAYALAM_UNICODE_START <= first_code <= MALAYALAM_UNICODE_END
    assert "കോടതി" in LEGAL_INITIAL_PROMPT or "ഹർജി" in LEGAL_INITIAL_PROMPT
    assert "High Court" in LEGAL_INITIAL_PROMPT


def test_fix2_cuda_inference_error_preserves_chunk_pauses_safely_and_keeps_balanced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mid-session CUDA failure must pause safely, keep chunk in RAM, and preserve Word text."""
    _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    _create_valid_model_dir(tmp_path, EngineProfile.FAST_LOW_RAM)
    _patch_cuda_available(monkeypatch, count=1)
    failing_cuda_model = _StubWhisperModel(
        error=RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
    )
    monkeypatch.setattr(
        "src.asr.whisper_engine.WhisperModel", lambda *_a, **_kw: failing_cuda_model
    )

    audio = FakeAudioSource()
    asr = OfflineWhisperEngine(tmp_path)
    nlp = FakeTextProcessor()
    word = FakeWordTarget()
    word.insert_spans(
        [TextSpan(text="മുമ്പ് ടൈപ്പ് ചെയ്ത വാചകം", script=ScriptKind.MALAYALAM)],
        AppSettings().formatting,
        attach_to_last=False,
    )
    store = FakeConfigStore(settings=AppSettings(engine_profile=EngineProfile.BALANCED))
    view = FakeStudioView()
    coordinator = DictationCoordinator(audio, asr, nlp, word, store, view)

    coordinator.start_or_resume()
    failed_chunk = _make_chunk(seq_id=PRESERVED_CHUNK_SEQ_ID, duration_ms=1500)
    audio.emit_chunk(failed_chunk)
    coordinator.process_next_chunk()

    assert coordinator.state == SessionState.PAUSED
    assert coordinator.queue_depth == 1
    assert word.inserted_spans == [
        [TextSpan(text="മുമ്പ് ടൈപ്പ് ചെയ്ത വാചകം", script=ScriptKind.MALAYALAM)]
    ]
    assert word.can_undo() is True
    assert asr.active_spec is not None
    assert asr.active_spec.profile == EngineProfile.BALANCED
    assert store.settings.engine_profile == EngineProfile.BALANCED
    paused_alerts = [
        alert for state, alert in view.state_events if state == SessionState.PAUSED and alert
    ]
    assert paused_alerts
    assert paused_alerts[-1].level in (AlertLevel.ERROR, AlertLevel.WARNING)
    assert paused_alerts[-1].message.strip()


def test_fix2_explicit_cpu_fallback_uses_balanced_on_cpu_and_drains_preserved_chunk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit CPU fallback uses BALANCED (large-v3-turbo-ct2) on CPU and drains chunk."""
    balanced_dir = _create_valid_model_dir(tmp_path, EngineProfile.BALANCED)
    _create_valid_model_dir(tmp_path, EngineProfile.FAST_LOW_RAM)
    _patch_cuda_available(monkeypatch, count=1)

    load_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    failing_cuda_model = _StubWhisperModel(error=RuntimeError("CUDA cublas failure"))
    working_cpu_model = _StubWhisperModel(segments=[_FakeSegment("ഹർജി അനുവദിക്കണം")])

    def _ctor(*args: object, **kwargs: object) -> _StubWhisperModel:
        load_calls.append((args, dict(kwargs)))
        if kwargs.get("device") == "cuda":
            return failing_cuda_model
        return working_cpu_model

    monkeypatch.setattr("src.asr.whisper_engine.WhisperModel", _ctor)

    audio = FakeAudioSource()
    asr = OfflineWhisperEngine(tmp_path)
    nlp = FakeTextProcessor()
    word = FakeWordTarget()
    store = FakeConfigStore(settings=AppSettings(engine_profile=EngineProfile.BALANCED))
    view = FakeStudioView()
    coordinator = DictationCoordinator(audio, asr, nlp, word, store, view)

    coordinator.start_or_resume()
    audio.emit_chunk(_make_chunk(seq_id=PRESERVED_CHUNK_SEQ_ID, duration_ms=1500))
    coordinator.process_next_chunk()
    assert coordinator.state == SessionState.PAUSED
    assert coordinator.queue_depth == 1

    coordinator.fallback_to_cpu()  # type: ignore[attr-defined]
    assert len(load_calls) == EXPECTED_GPU_LOAD_ATTEMPTS
    cpu_args, cpu_kwargs = load_calls[-1]
    assert cpu_args == (str(balanced_dir),)
    assert cpu_kwargs["device"] == "cpu"
    assert cpu_kwargs["compute_type"] == "int8"
    assert asr.active_spec is not None
    assert asr.active_spec.profile == EngineProfile.BALANCED

    coordinator.start_or_resume()
    assert coordinator.process_next_chunk() is True
    assert coordinator.queue_depth == 0
    assert word.inserted_spans[-1] == [TextSpan(text="ഹർജി അനുവദിക്കണം", script=ScriptKind.MALAYALAM)]
