"""Offline Whisper segment decoding, prompt-budget fitting, and NFC sanitization."""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Iterable, Sized
from typing import Protocol, cast

import numpy as np
from numpy.typing import NDArray

from src.asr.profile_catalog import ModelProfileSpec
from src.domain.constants import MALAYALAM_UNICODE_END, MALAYALAM_UNICODE_START
from src.domain.errors import ModelLoadError
from src.domain.models import AudioChunk

LOGGER = logging.getLogger("src.asr.whisper_engine")
_MAX_PROMPT_HOTWORDS_TOKENS = 180
_MAX_NEW_TOKENS = 256
_REPETITION_PENALTY = 1.0
_NO_REPEAT_NGRAM_SIZE = 12
_MAX_NO_SPEECH_PROB = 0.7
_MAX_COMPRESSION_RATIO = 2.4
_MIN_AVG_LOGPROB = -1.2
_ASCII_PRINTABLE_START = 0x0020
_ASCII_PRINTABLE_END = 0x007E
_ALLOWED_EXTRA_CHARS = frozenset("₹—\u2013\u2018\u2019\u201c\u201d•…\u200c\u200d")


class SegmentProtocol(Protocol):
    """Minimal segment contract produced by faster-whisper."""

    @property
    def text(self) -> str: ...


class WhisperModelProtocol(Protocol):
    """Minimal faster-whisper model surface used by OfflineWhisperEngine."""

    def transcribe(
        self,
        audio: NDArray[np.float32],
        **kwargs: object,
    ) -> tuple[Iterable[SegmentProtocol], object]: ...


def fit_hotwords_to_budget(model: object, initial_prompt: str, hotwords: str | None) -> str | None:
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


def sanitize_transcript_text(text: str) -> str:
    """Normalize Whisper output to Unicode NFC and strip unsupported script artifacts."""
    nfc = unicodedata.normalize("NFC", text)
    filtered = "".join(ch for ch in nfc if _is_allowed_transcript_char(ch))
    return " ".join(filtered.split()).strip()


def _is_valid_segment(seg: SegmentProtocol) -> bool:
    no_speech = getattr(seg, "no_speech_prob", None)
    if isinstance(no_speech, int | float) and no_speech >= _MAX_NO_SPEECH_PROB:
        return False
    comp = getattr(seg, "compression_ratio", None)
    if isinstance(comp, int | float) and comp > _MAX_COMPRESSION_RATIO:
        return False
    avg_lp = getattr(seg, "avg_logprob", None)
    return not (isinstance(avg_lp, int | float) and avg_lp < _MIN_AVG_LOGPROB)


def _run_transcribe(
    model: WhisperModelProtocol,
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
        repetition_penalty=_REPETITION_PENALTY,
        no_repeat_ngram_size=_NO_REPEAT_NGRAM_SIZE,
        max_new_tokens=_MAX_NEW_TOKENS,
    )
    parts: list[str] = []
    for seg in segments:
        if not _is_valid_segment(seg):
            continue
        cleaned = sanitize_transcript_text(seg.text)
        if cleaned:
            parts.append(cleaned)
    return parts


def decode_segments(
    model: WhisperModelProtocol,
    spec: ModelProfileSpec,
    chunk: AudioChunk,
    hotwords: str | None,
    *,
    active_device: str = "cpu",
) -> str:
    """Run offline faster-whisper inference on contiguous PCM and normalize to NFC."""
    pcm = np.ascontiguousarray(chunk.pcm, dtype=np.float32)
    fitted = fit_hotwords_to_budget(model, spec.initial_prompt, hotwords)
    try:
        try:
            parts = _run_transcribe(model, pcm, spec.beam_size, spec.initial_prompt, fitted)
        except (RuntimeError, ValueError) as exc:
            if "448" not in str(exc) and "position encodings" not in str(exc):
                raise
            LOGGER.warning("asr_prompt_budget_fallback seq_id=%d", chunk.seq_id)
            parts = _run_transcribe(model, pcm, spec.beam_size, None, None)
    except ModelLoadError:
        raise
    except Exception as exc:
        LOGGER.warning(
            "asr_transcribe_failed seq_id=%d device=%s error_type=%s",
            chunk.seq_id,
            active_device,
            type(exc).__name__,
        )
        if active_device == "cuda":
            raise ModelLoadError(
                "GPU speech inference failed. Click Use CPU Fallback to continue dictating "
                "without losing buffered audio.",
                code="gpu_inference_failed",
            ) from exc
        raise ModelLoadError(
            "Offline speech transcription failed. Please reload the speech profile.",
            code="transcription_failed",
        ) from exc
    return sanitize_transcript_text(" ".join(parts))
