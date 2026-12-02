"""Voice Activity Detection (Silero ONNX) and pause-aware phrase segmentation."""

from __future__ import annotations

import logging
import math
from collections import deque
from importlib import resources
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray

from src.domain.constants import (
    AUDIO_SAMPLE_RATE_HZ,
    PAUSE_ISOLATION_MAX_SPEECH_MS,
    PAUSE_ISOLATION_POST_MS,
    PAUSE_ISOLATION_PRE_MS,
    PHRASE_HARD_SPLIT_MAX_MS,
    PHRASE_HARD_SPLIT_MIN_MS,
    PHRASE_SOFT_SPLIT_MS,
    PRE_ROLL_MS,
    VAD_DIP_PROB_THRESHOLD,
    VAD_FRAME_SAMPLES,
    VAD_SPEECH_PROB_THRESHOLD,
)
from src.domain.errors import ModelLoadError
from src.domain.models import AudioChunk

_LOGGER = logging.getLogger(__name__)
_CONTEXT_SAMPLES = 64
_STATE_SHAPE = (2, 1, 128)
_MODEL_PKG = "silero_vad.data"
_MODEL_FILE = "silero_vad.onnx"


@runtime_checkable
class OnnxVadRunner(Protocol):
    """Protocol for single-frame speech probability inference."""

    def prob(self, frame_512: NDArray[np.float32], sample_rate: int) -> float: ...

    def reset(self) -> None: ...


class SileroOnnxVadRunner:
    """CPU-only Silero VAD ONNX inference runner using pure NumPy + ONNX Runtime."""

    def __init__(self, model_path: Path | None = None) -> None:
        resolved = self._resolve_model_path(model_path)
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        try:
            self._session = ort.InferenceSession(
                str(resolved), providers=["CPUExecutionProvider"], sess_options=opts
            )
        except Exception as exc:
            _LOGGER.error("event=vad_model_load_failed error_code=model_load_error")
            raise ModelLoadError(f"Offline Silero VAD model could not be loaded: {exc}") from exc
        self._sr_arr = np.array(AUDIO_SAMPLE_RATE_HZ, dtype=np.int64)
        self._state = np.zeros(_STATE_SHAPE, dtype=np.float32)
        self._context = np.zeros((1, _CONTEXT_SAMPLES), dtype=np.float32)

    @staticmethod
    def _resolve_model_path(model_path: Path | None) -> Path:
        if model_path is not None:
            if not model_path.is_file():
                raise ModelLoadError(f"Offline Silero VAD model not found at {model_path}")
            return model_path
        try:
            resolved = Path(str(resources.files(_MODEL_PKG).joinpath(_MODEL_FILE)))
        except Exception as exc:
            raise ModelLoadError(f"Silero VAD package resource missing: {exc}") from exc
        if not resolved.is_file():
            raise ModelLoadError(f"Silero VAD ONNX file missing at {resolved}")
        return resolved

    def reset(self) -> None:
        """Reset recurrent Silero hidden state and 64-sample context window."""
        self._state.fill(0.0)
        self._context.fill(0.0)

    def prob(
        self, frame_512: NDArray[np.float32], sample_rate: int = AUDIO_SAMPLE_RATE_HZ
    ) -> float:
        """Return speech probability in [0.0, 1.0] for one 512-sample 16 kHz frame."""
        if sample_rate != AUDIO_SAMPLE_RATE_HZ:
            raise ValueError(f"Unsupported sample_rate={sample_rate}; expected 16000 Hz")
        if frame_512.ndim != 1 or frame_512.shape[0] != VAD_FRAME_SAMPLES:
            raise ValueError(f"Expected 1-D frame of {VAD_FRAME_SAMPLES} samples")

        batch_frame = np.asarray(frame_512, dtype=np.float32)[None, :]
        model_input = np.concatenate([self._context, batch_frame], axis=1)
        out, new_state = self._session.run(
            None, {"input": model_input, "state": self._state, "sr": self._sr_arr}
        )
        self._state = np.asarray(new_state, dtype=np.float32)
        self._context = model_input[:, -_CONTEXT_SAMPLES:]
        return float(out[0, 0])


def _compute_rms(frame: NDArray[np.float32]) -> float:
    return float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) if frame.size else 0.0


class VadSegmenter:
    """In-RAM streaming VAD phrase segmenter with pre-roll, splits, and pause isolation."""

    def __init__(self, vad_model: OnnxVadRunner, sample_rate: int = AUDIO_SAMPLE_RATE_HZ) -> None:
        if sample_rate <= 0 or (VAD_FRAME_SAMPLES * 1000) % sample_rate != 0:
            raise ValueError(f"Unsupported sample_rate={sample_rate}")
        self._vad_model = vad_model
        self._sample_rate = sample_rate
        self._frame_ms = (VAD_FRAME_SAMPLES * 1000) // sample_rate
        self._pre_roll_max_frames = max(1, math.ceil(PRE_ROLL_MS / self._frame_ms))
        self._pre_roll: deque[NDArray[np.float32]] = deque(maxlen=self._pre_roll_max_frames)
        self._in_speech = False
        self._silence_ms = 0
        self._pre_speech_silence_ms = 0
        self._post_silence_ms = 0
        self._speech_onset_idx = 0
        self._last_speech_idx = 0
        self._active_frames: list[NDArray[np.float32]] = []
        self._active_rms: list[float] = []
        self._seq_id = 0

    @property
    def pre_roll_frame_count(self) -> int:
        """Current number of frames retained in the bounded pre-roll ring buffer."""
        return len(self._pre_roll)

    def reset(self) -> None:
        """Clear all in-RAM buffers and reset VAD state."""
        self._pre_roll.clear()
        self._clear_active_state()
        self._silence_ms = 0
        self._seq_id = 0
        self._vad_model.reset()

    def feed_frame(self, frame_512: NDArray[np.float32]) -> AudioChunk | None:
        """Feed one 512-sample mono float32 frame; return a finished AudioChunk if ready."""
        arr = np.asarray(frame_512, dtype=np.float32)
        if arr.ndim != 1 or arr.shape[0] != VAD_FRAME_SAMPLES:
            raise ValueError(f"Expected 1-D frame with {VAD_FRAME_SAMPLES} samples")
        frame = np.array(arr, dtype=np.float32, copy=True)
        prob = float(self._vad_model.prob(frame, self._sample_rate))
        rms = _compute_rms(frame)
        if not self._in_speech:
            return self._handle_silence_frame(frame, rms, prob)
        return self._handle_speech_frame(frame, rms, prob)

    def flush(self) -> AudioChunk | None:
        """Emit any in-progress speech segment (never marked pause-isolated) and clear buffers."""
        if not self._in_speech or not self._active_frames:
            self._clear_active_state()
            self._pre_roll.clear()
            self._silence_ms = 0
            self._vad_model.reset()
            return None
        frames = self._active_frames[: self._last_speech_idx + 1]
        self._clear_active_state()
        self._pre_roll.clear()
        self._silence_ms = 0
        self._vad_model.reset()
        return self._build_chunk(frames, is_pause_isolated=False, is_forced_split=False)

    def _handle_silence_frame(
        self, frame: NDArray[np.float32], rms: float, prob: float
    ) -> AudioChunk | None:
        if prob < VAD_SPEECH_PROB_THRESHOLD:
            self._pre_roll.append(frame)
            self._silence_ms += self._frame_ms
            return None
        self._in_speech = True
        self._pre_speech_silence_ms = self._silence_ms
        self._silence_ms = 0
        self._post_silence_ms = 0
        self._active_frames = [*self._pre_roll, frame]
        self._active_rms = [*(_compute_rms(f) for f in self._pre_roll), rms]
        self._speech_onset_idx = len(self._pre_roll)
        self._last_speech_idx = len(self._active_frames) - 1
        self._pre_roll.clear()
        return None

    def _handle_speech_frame(
        self, frame: NDArray[np.float32], rms: float, prob: float
    ) -> AudioChunk | None:
        self._active_frames.append(frame)
        self._active_rms.append(rms)
        if prob >= VAD_SPEECH_PROB_THRESHOLD:
            self._last_speech_idx = len(self._active_frames) - 1
            self._post_silence_ms = 0
        else:
            self._post_silence_ms += self._frame_ms

        speech_span_ms = (self._last_speech_idx - self._speech_onset_idx + 1) * self._frame_ms
        if speech_span_ms >= PHRASE_SOFT_SPLIT_MS and prob < VAD_DIP_PROB_THRESHOLD:
            return self._emit_soft_split()
        if len(self._active_frames) * self._frame_ms >= PHRASE_HARD_SPLIT_MAX_MS:
            return self._emit_hard_split()
        if prob < VAD_SPEECH_PROB_THRESHOLD and self._post_silence_ms >= PAUSE_ISOLATION_POST_MS:
            return self._emit_silence_ended(speech_span_ms)
        return None

    def _seed_pre_roll(self, trailing: list[NDArray[np.float32]], silence_ms: int) -> None:
        self._pre_roll.clear()
        for silent_frame in trailing[-self._pre_roll_max_frames :]:
            self._pre_roll.append(silent_frame)
        self._silence_ms = silence_ms

    def _emit_silence_ended(self, speech_span_ms: int) -> AudioChunk:
        is_isolated = (
            self._pre_speech_silence_ms >= PAUSE_ISOLATION_PRE_MS
            and self._post_silence_ms >= PAUSE_ISOLATION_POST_MS
            and speech_span_ms <= PAUSE_ISOLATION_MAX_SPEECH_MS
        )
        speech_frames = self._active_frames[: self._last_speech_idx + 1]
        trailing = self._active_frames[self._last_speech_idx + 1 :]
        self._seed_pre_roll(trailing, self._post_silence_ms)
        self._clear_active_state()
        return self._build_chunk(
            speech_frames, is_pause_isolated=is_isolated, is_forced_split=False
        )

    def _emit_soft_split(self) -> AudioChunk:
        speech_frames = self._active_frames[: self._last_speech_idx + 1]
        trailing = self._active_frames[self._last_speech_idx + 1 :]
        self._seed_pre_roll(trailing, self._post_silence_ms)
        self._clear_active_state()
        return self._build_chunk(speech_frames, is_pause_isolated=False, is_forced_split=False)

    def _emit_hard_split(self) -> AudioChunk:
        candidates = [
            idx
            for idx in range(len(self._active_frames))
            if PHRASE_HARD_SPLIT_MIN_MS <= (idx + 1) * self._frame_ms <= PHRASE_HARD_SPLIT_MAX_MS
        ]
        split_idx = (
            min(candidates, key=lambda idx: self._active_rms[idx])
            if candidates
            else len(self._active_frames) - 1
        )
        emit_frames = self._active_frames[: split_idx + 1]
        rem_frames = self._active_frames[split_idx + 1 :]
        rem_rms = self._active_rms[split_idx + 1 :]
        last_speech_idx = self._last_speech_idx
        post_silence_ms = self._post_silence_ms

        self._clear_active_state()
        if rem_frames and last_speech_idx > split_idx:
            self._seed_pre_roll([], 0)
            self._in_speech = True
            self._active_frames = rem_frames
            self._active_rms = rem_rms
            self._last_speech_idx = last_speech_idx - (split_idx + 1)
            self._post_silence_ms = post_silence_ms
        elif rem_frames:
            self._seed_pre_roll(rem_frames, len(rem_frames) * self._frame_ms)
        else:
            self._seed_pre_roll(emit_frames[last_speech_idx + 1 :], post_silence_ms)
        return self._build_chunk(emit_frames, is_pause_isolated=False, is_forced_split=True)

    def _clear_active_state(self) -> None:
        self._in_speech = False
        self._pre_speech_silence_ms = 0
        self._post_silence_ms = 0
        self._speech_onset_idx = 0
        self._last_speech_idx = 0
        self._active_frames = []
        self._active_rms = []

    def _build_chunk(
        self,
        frames: list[NDArray[np.float32]],
        *,
        is_pause_isolated: bool,
        is_forced_split: bool,
    ) -> AudioChunk:
        pcm = np.concatenate(frames).astype(np.float32, copy=False)
        duration_ms = (pcm.shape[0] * 1000) // self._sample_rate
        chunk = AudioChunk(
            pcm=pcm,
            duration_ms=duration_ms,
            is_pause_isolated=is_pause_isolated,
            is_forced_split=is_forced_split,
            seq_id=self._seq_id,
        )
        self._seq_id += 1
        return chunk
