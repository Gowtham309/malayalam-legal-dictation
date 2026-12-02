"""Strictly offline CPU speech-to-text engine backed by faster-whisper."""

import logging
import time
import unicodedata
from collections.abc import Iterable, Sequence, Sized
from pathlib import Path
from typing import Protocol, cast

import numpy as np
from faster_whisper import WhisperModel
from numpy.typing import NDArray

from src.asr.profile_catalog import (
    ModelProfileSpec,
    find_missing_model_files,
    get_profile_spec,
)
from src.domain.constants import (
    ASR_MAX_HOTWORDS,
    DEFAULT_CPU_THREADS,
    MALAYALAM_UNICODE_END,
    MALAYALAM_UNICODE_START,
)
from src.domain.enums import EngineProfile
from src.domain.errors import ModelLoadError
from src.domain.models import AudioChunk, GlossaryEntry

LOGGER = logging.getLogger(__name__)
_MAX_PROMPT_HOTWORDS_TOKENS = 180
_MAX_NEW_TOKENS = 96
_MAX_NO_SPEECH_PROB = 0.7
_MAX_COMPRESSION_RATIO = 2.4
_MIN_AVG_LOGPROB = -1.2
_ASCII_PRINTABLE_START = 0x0020
_ASCII_PRINTABLE_END = 0x007E
_ALLOWED_EXTRA_CHARS = frozenset("₹—\u2013\u2018\u2019\u201c\u201d•…\u200c\u200d")


class _SegmentProtocol(Protocol):
    """Minimal segment contract produced by faster-whisper."""

    @property
    def text(self) -> str: ...


class _WhisperModelProtocol(Protocol):
    """Minimal faster-whisper model surface used by OfflineWhisperEngine."""

    def transcribe(
        self,
        audio: NDArray[np.float32],
        **kwargs: object,
    ) -> tuple[Iterable[_SegmentProtocol], object]: ...


class WhisperModelFactory(Protocol):
    """Factory creating an offline Whisper model instance from a local directory."""

    def __call__(
        self,
        model_dir: Path,
        spec: ModelProfileSpec,
        cpu_threads: int,
    ) -> _WhisperModelProtocol: ...


def _default_whisper_factory(
    model_dir: Path,
    spec: ModelProfileSpec,
    cpu_threads: int,
) -> _WhisperModelProtocol:
    """Instantiate faster-whisper strictly with local_files_only=True on CPU."""
    model = WhisperModel(
        str(model_dir),
        device="cpu",
        compute_type=spec.compute_type,
        cpu_threads=cpu_threads,
        local_files_only=True,
    )
    return cast(_WhisperModelProtocol, model)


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


def _fit_hotwords_to_budget(model: object, initial_prompt: str, hotwords: str | None) -> str | None:
    """Trim trailing hotwords so prompt + hotwords stay within the 448-token decoder budget."""
    if hotwords is None:
        return None
    tokenizer = getattr(model, "hf_tokenizer", None)
    encode_fn = getattr(tokenizer, "encode", None) if tokenizer is not None else None
    if not callable(encode_fn):
        return hotwords
    prompt_tokens = len(cast(Sized, encode_fn(initial_prompt))) if initial_prompt else 0
    if prompt_tokens > _MAX_PROMPT_HOTWORDS_TOKENS:
        return None
    terms = [term.strip() for term in hotwords.split(",") if term.strip()]
    while terms:
        candidate = ", ".join(terms)
        if prompt_tokens + len(cast(Sized, encode_fn(candidate))) <= _MAX_PROMPT_HOTWORDS_TOKENS:
            return candidate
        terms.pop()
    return None


def _is_allowed_transcript_char(ch: str) -> bool:
    if ch == "\ufffd":
        return False
    code = ord(ch)
    if MALAYALAM_UNICODE_START <= code <= MALAYALAM_UNICODE_END:
        return True
    if _ASCII_PRINTABLE_START <= code <= _ASCII_PRINTABLE_END:
        return True
    return ch in _ALLOWED_EXTRA_CHARS or ch.isspace()


def _sanitize_transcript_text(text: str) -> str:
    nfc = unicodedata.normalize("NFC", text)
    filtered = "".join(ch for ch in nfc if _is_allowed_transcript_char(ch))
    return " ".join(filtered.split()).strip()


def _is_valid_segment(seg: _SegmentProtocol) -> bool:
    no_speech = getattr(seg, "no_speech_prob", None)
    if isinstance(no_speech, int | float) and no_speech >= _MAX_NO_SPEECH_PROB:
        return False
    comp = getattr(seg, "compression_ratio", None)
    if isinstance(comp, int | float) and comp > _MAX_COMPRESSION_RATIO:
        return False
    avg_lp = getattr(seg, "avg_logprob", None)
    return not (isinstance(avg_lp, int | float) and avg_lp < _MIN_AVG_LOGPROB)


def _run_transcribe(
    model: _WhisperModelProtocol,
    pcm: NDArray[np.float32],
    beam_size: int,
    initial_prompt: str | None,
    hotwords: str | None,
) -> list[str]:
    segments, _info = model.transcribe(
        pcm,
        language="ml",
        beam_size=beam_size,
        temperature=0.0,
        vad_filter=False,
        condition_on_previous_text=False,
        initial_prompt=initial_prompt,
        prefix=None,
        hotwords=hotwords,
        without_timestamps=True,
        suppress_blank=True,
        no_speech_threshold=0.6,
        log_prob_threshold=-1.0,
        compression_ratio_threshold=2.2,
        repetition_penalty=1.15,
        no_repeat_ngram_size=3,
        max_new_tokens=_MAX_NEW_TOKENS,
    )
    parts: list[str] = []
    for seg in segments:
        if not _is_valid_segment(seg):
            continue
        cleaned = _sanitize_transcript_text(seg.text)
        if cleaned:
            parts.append(cleaned)
    return parts


def _decode_segments(
    model: _WhisperModelProtocol,
    spec: ModelProfileSpec,
    chunk: AudioChunk,
    hotwords: str | None,
) -> str:
    """Run offline faster-whisper inference on contiguous PCM and normalize to NFC."""
    pcm = np.ascontiguousarray(chunk.pcm, dtype=np.float32)
    fitted = _fit_hotwords_to_budget(model, spec.initial_prompt, hotwords)
    try:
        try:
            parts = _run_transcribe(model, pcm, spec.beam_size, spec.initial_prompt, fitted)
        except RuntimeError as exc:
            if "448" not in str(exc) and "position encodings" not in str(exc):
                raise
            LOGGER.warning("asr_prompt_budget_fallback seq_id=%d", chunk.seq_id)
            parts = _run_transcribe(model, pcm, spec.beam_size, None, None)
    except ModelLoadError:
        raise
    except Exception as exc:
        LOGGER.warning(
            "asr_transcribe_failed seq_id=%d error_type=%s", chunk.seq_id, type(exc).__name__
        )
        raise ModelLoadError(
            "Offline speech transcription failed. Please reload the speech profile.",
            code="transcription_failed",
        ) from exc
    return _sanitize_transcript_text(" ".join(parts))


class OfflineWhisperEngine:
    """Offline CPU SpeechTranscriberPort implementation using faster-whisper."""

    def __init__(
        self,
        models_dir: Path,
        model_factory: WhisperModelFactory | None = None,
    ) -> None:
        self._models_dir = models_dir
        self._model_factory = model_factory or _default_whisper_factory
        self._model: _WhisperModelProtocol | None = None
        self._active_spec: ModelProfileSpec | None = None
        self._hotwords: str | None = None

    @property
    def models_dir(self) -> Path:
        """Return configured local models root directory."""
        return self._models_dir

    @property
    def is_loaded(self) -> bool:
        """Return whether an offline Whisper model profile is currently loaded."""
        return self._model is not None and self._active_spec is not None

    @property
    def active_spec(self) -> ModelProfileSpec | None:
        """Return the active pinned profile specification, if loaded."""
        return self._active_spec

    @property
    def hotwords(self) -> str | None:
        """Return the active hotwords string derived from the glossary."""
        return self._hotwords

    def load_profile(
        self,
        profile: EngineProfile,
        cpu_threads: int = DEFAULT_CPU_THREADS,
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
        # Release prior model weights only after validating the target directory.
        self._model = None
        self._active_spec = None
        started = time.perf_counter()
        model = self._create_model(model_dir, spec, cpu_threads)
        self._model = model
        self._active_spec = spec
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        LOGGER.info(
            "asr_profile_loaded profile=%s dirname=%s compute_type=%s cpu_threads=%d latency_ms=%d",
            spec.profile.value,
            spec.dirname,
            spec.compute_type,
            cpu_threads,
            elapsed_ms,
        )

    def _create_model(
        self, model_dir: Path, spec: ModelProfileSpec, cpu_threads: int
    ) -> _WhisperModelProtocol:
        try:
            return self._model_factory(model_dir, spec, cpu_threads)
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
        self._hotwords, term_count = _select_hotwords(glossary)
        LOGGER.debug("asr_bias_updated term_count=%d", term_count)

    def transcribe(self, chunk: AudioChunk) -> str:
        """Transcribe an in-RAM 16 kHz float32 AudioChunk to Unicode NFC text."""
        model = self._model
        spec = self._active_spec
        hotwords = self._hotwords
        if model is None or spec is None:
            raise ModelLoadError(
                "Offline speech model is not loaded. Load a profile before dictating.",
                code="model_not_loaded",
            )
        if chunk.pcm.size == 0:
            return ""
        started = time.perf_counter()
        text = _decode_segments(model, spec, chunk, hotwords)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        LOGGER.debug(
            "asr_transcribed seq_id=%d latency_ms=%d",
            chunk.seq_id,
            elapsed_ms,
        )
        return text
