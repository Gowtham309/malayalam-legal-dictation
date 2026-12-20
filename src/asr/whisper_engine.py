"""Strictly offline speech-to-text engine backed by faster-whisper (CUDA/CPU)."""

import logging
import threading
import time
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, cast

from faster_whisper import WhisperModel

from src.asr._cuda_runtime import detect_cuda_gpu_label, is_cuda_available
from src.asr._decoding import WhisperModelProtocol, decode_segments
from src.asr._decoding import fit_hotwords_to_budget as _fit_hotwords_to_budget
from src.asr.profile_catalog import (
    ModelProfileSpec,
    find_missing_model_files,
    get_profile_spec,
)
from src.domain.constants import (
    ASR_MAX_HOTWORDS,
    DEFAULT_CPU_THREADS,
    OFFLINE_BADGE_TEXT,
)
from src.domain.enums import EngineProfile
from src.domain.errors import ModelLoadError
from src.domain.models import AudioChunk, GlossaryEntry

LOGGER = logging.getLogger(__name__)
_CUDA_COMPUTE_TYPE = "int8_float16"
__all__ = ["OfflineWhisperEngine", "WhisperModelFactory", "_fit_hotwords_to_budget"]


class WhisperModelFactory(Protocol):
    """Factory creating an offline Whisper model instance from a local directory."""

    def __call__(
        self,
        model_dir: Path,
        spec: ModelProfileSpec,
        cpu_threads: int,
    ) -> WhisperModelProtocol: ...


def _default_whisper_factory(
    model_dir: Path,
    spec: ModelProfileSpec,
    cpu_threads: int,
    *,
    device: str = "cpu",
    compute_type: str | None = None,
) -> WhisperModelProtocol:
    """Instantiate faster-whisper strictly with local_files_only=True."""
    model = WhisperModel(
        str(model_dir),
        device=device,
        compute_type=compute_type or spec.compute_type,
        cpu_threads=cpu_threads,
        local_files_only=True,
    )
    return cast(WhisperModelProtocol, model)


def _validate_local_model_dir(model_dir: Path, spec: ModelProfileSpec) -> None:
    """Verify local model directory and required files exist before loading."""
    try:
        is_dir = model_dir.is_dir()
    except OSError as exc:
        raise ModelLoadError(
            f"Offline speech model '{spec.dirname}' could not be accessed locally.",
            code="model_corrupt",
        ) from exc
    if not is_dir:
        raise ModelLoadError(
            f"Offline speech model '{spec.dirname}' was not found locally. "
            "Check the local models folder.",
            code="model_missing",
        )
    try:
        missing = find_missing_model_files(model_dir)
    except OSError as exc:
        raise ModelLoadError(
            f"Offline speech model '{spec.dirname}' could not be read locally.",
            code="model_corrupt",
        ) from exc
    if missing:
        missing_summary = ", ".join(missing)
        raise ModelLoadError(
            f"Offline speech model '{spec.dirname}' is incomplete or damaged ({missing_summary}).",
            code="model_corrupt",
        )


def _select_hotwords(glossary: Sequence[GlossaryEntry]) -> tuple[str | None, int]:
    """Build comma-separated hotwords and exact term count from glossary."""
    selected: list[str] = []
    seen: set[str] = set()
    for entry in glossary:
        term = unicodedata.normalize("NFC", entry.canonical).strip()
        if not term or term in seen:
            continue
        seen.add(term)
        selected.append(term)
        if len(selected) >= ASR_MAX_HOTWORDS:
            break
    if not selected:
        return None, 0
    return ", ".join(selected), len(selected)


def _log_profile_loaded(
    spec: ModelProfileSpec,
    target: tuple[str, str],
    cpu_threads: int,
    started: float,
) -> None:
    device, compute_type = target
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    LOGGER.info(
        "asr_profile_loaded profile=%s dirname=%s device=%s compute_type=%s "
        "cpu_threads=%d latency_ms=%d",
        spec.profile.value,
        spec.dirname,
        device,
        compute_type,
        cpu_threads,
        elapsed_ms,
    )


class OfflineWhisperEngine:
    """Offline SpeechTranscriberPort implementation using faster-whisper (CUDA or CPU)."""

    def __init__(
        self,
        models_dir: Path,
        model_factory: WhisperModelFactory | None = None,
    ) -> None:
        self._models_dir = models_dir
        self._custom_factory = model_factory
        self._lock = threading.RLock()
        self._model: WhisperModelProtocol | None = None
        self._active_spec: ModelProfileSpec | None = None
        self._hotwords: str | None = None
        self._active_device = "cpu"
        self._active_compute_type = "int8"
        self._gpu_label = "NVIDIA CUDA GPU"
        self._gpu_verified = False
        self._accelerator_status = OFFLINE_BADGE_TEXT

    @property
    def models_dir(self) -> Path:
        """Return configured local models root directory."""
        return self._models_dir

    @property
    def is_loaded(self) -> bool:
        """Return whether an offline Whisper model profile is currently loaded."""
        with self._lock:
            return self._model is not None and self._active_spec is not None

    @property
    def active_spec(self) -> ModelProfileSpec | None:
        """Return the active pinned profile specification, if loaded."""
        with self._lock:
            return self._active_spec

    @property
    def hotwords(self) -> str | None:
        """Return the active hotwords string derived from the glossary."""
        with self._lock:
            return self._hotwords

    @property
    def accelerator_status(self) -> str:
        """Return verified runtime accelerator badge status."""
        with self._lock:
            return self._accelerator_status

    def load_profile(
        self,
        profile: EngineProfile,
        cpu_threads: int = DEFAULT_CPU_THREADS,
        *,
        force_cpu: bool = False,
    ) -> None:
        """Load a pinned local CTranslate2 Whisper profile with zero network access."""
        if cpu_threads < 1:
            raise ModelLoadError(
                "CPU thread count must be at least 1.",
                code="invalid_cpu_threads",
            )
        spec = get_profile_spec(profile)
        model_dir = self._models_dir / spec.dirname
        _validate_local_model_dir(model_dir, spec)
        target = self._resolve_execution_target(spec, force_cpu=force_cpu)
        started = time.perf_counter()
        model = self._create_model(model_dir, spec, cpu_threads, target)
        gpu_label = detect_cuda_gpu_label() if target[0] == "cuda" else None
        with self._lock:
            self._model = model
            self._active_spec = spec
            self._active_device, self._active_compute_type = target
            if gpu_label is not None:
                self._gpu_label = gpu_label
            self._gpu_verified = False
            self._accelerator_status = OFFLINE_BADGE_TEXT
        _log_profile_loaded(spec, target, cpu_threads, started)

    def _resolve_execution_target(
        self, spec: ModelProfileSpec, *, force_cpu: bool
    ) -> tuple[str, str]:
        if (
            self._custom_factory is None
            and spec.profile == EngineProfile.BALANCED
            and not force_cpu
            and is_cuda_available()
        ):
            return "cuda", _CUDA_COMPUTE_TYPE
        return "cpu", spec.compute_type

    def _create_model(
        self,
        model_dir: Path,
        spec: ModelProfileSpec,
        cpu_threads: int,
        target: tuple[str, str],
    ) -> WhisperModelProtocol:
        device, compute_type = target
        try:
            if self._custom_factory is not None:
                return self._custom_factory(model_dir, spec, cpu_threads)
            return _default_whisper_factory(
                model_dir,
                spec,
                cpu_threads,
                device=device,
                compute_type=compute_type,
            )
        except ModelLoadError:
            raise
        except Exception as exc:
            LOGGER.warning(
                "asr_model_load_failed profile=%s error_type=%s",
                spec.profile.value,
                type(exc).__name__,
            )
            raise ModelLoadError(
                f"Could not load offline speech model '{spec.dirname}'. "
                "Local model files may be missing or damaged.",
                code="model_corrupt",
            ) from exc

    def update_bias(self, glossary: Sequence[GlossaryEntry]) -> None:
        """Refresh hotwords from up to 60 canonical glossary terms in RAM."""
        hotwords, term_count = _select_hotwords(glossary)
        with self._lock:
            self._hotwords = hotwords
        LOGGER.debug("asr_bias_updated term_count=%d", term_count)

    def transcribe(self, chunk: AudioChunk) -> str:
        """Transcribe an in-RAM 16 kHz float32 AudioChunk to Unicode NFC text."""
        with self._lock:
            model, spec = self._model, self._active_spec
            hotwords, active_device = self._hotwords, self._active_device
        if model is None or spec is None:
            raise ModelLoadError(
                "Offline speech model is not loaded. Load a profile before dictating.",
                code="model_not_loaded",
            )
        if chunk.pcm.size == 0:
            return ""
        started = time.perf_counter()
        try:
            text = decode_segments(model, spec, chunk, hotwords, active_device=active_device)
        except ModelLoadError:
            with self._lock:
                if self._model is model:
                    self._gpu_verified = False
                    self._accelerator_status = OFFLINE_BADGE_TEXT
            raise
        with self._lock:
            if self._model is model and active_device == "cuda":
                self._gpu_verified = True
                self._accelerator_status = f"GPU ACTIVE - {self._gpu_label}"
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        LOGGER.debug("asr_transcribed seq_id=%d latency_ms=%d", chunk.seq_id, elapsed_ms)
        return text
