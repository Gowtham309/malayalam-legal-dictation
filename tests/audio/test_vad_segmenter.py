"""Unit and scenario tests for SileroOnnxVadRunner and VadSegmenter (S-05, S-06)."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from src.audio.vad_segmenter import OnnxVadRunner, SileroOnnxVadRunner, VadSegmenter
from src.domain.constants import (
    AUDIO_SAMPLE_RATE_HZ,
    PAUSE_ISOLATION_MAX_SPEECH_MS,
    PAUSE_ISOLATION_POST_MS,
    PAUSE_ISOLATION_PRE_MS,
    PHRASE_HARD_SPLIT_MAX_MS,
    PHRASE_HARD_SPLIT_MIN_MS,
    PHRASE_SOFT_SPLIT_MS,
    PRE_ROLL_MS,
    VAD_FRAME_SAMPLES,
)
from src.domain.errors import ModelLoadError
from src.domain.models import AudioChunk

_FRAME_MS = (VAD_FRAME_SAMPLES * 1000) // AUDIO_SAMPLE_RATE_HZ
_SILENCE_PROB_CEIL = 0.5
_EXPECTED_SOFT_CHUNKS = 2
_MIN_FORCED_CHUNKS = 2
_EXPECTED_FIRST_HARD_MS = 4800
_MAX_SILENCE_HEAP_BYTES = 512 * 1024
_MAX_SPEECH_HEAP_BYTES = 2 * 1024 * 1024


class ScriptedVadRunner:
    """Deterministic frame-probability runner for boundary & scenario testing."""

    def __init__(self, probs: list[float], default_prob: float = 0.0) -> None:
        self._probs = list(probs)
        self._default_prob = default_prob
        self.reset_calls = 0

    def prob(self, frame_512: NDArray[np.float32], sample_rate: int) -> float:
        _ = (frame_512, sample_rate)
        if self._probs:
            return self._probs.pop(0)
        return self._default_prob

    def reset(self) -> None:
        self.reset_calls += 1


def _frame(amplitude: float = 0.0) -> NDArray[np.float32]:
    return np.full(VAD_FRAME_SAMPLES, amplitude, dtype=np.float32)


def _frames_for_ms(duration_ms: int) -> int:
    return (duration_ms + _FRAME_MS - 1) // _FRAME_MS


def test_silero_onnx_runner_loads_and_scores_silence(tmp_path: Path) -> None:
    """SileroOnnxVadRunner runs pure-CPU ONNX inference and raises ModelLoadError if missing."""
    runner = SileroOnnxVadRunner()
    assert isinstance(runner, OnnxVadRunner)
    prob = runner.prob(_frame(0.0), AUDIO_SAMPLE_RATE_HZ)
    assert 0.0 <= prob < _SILENCE_PROB_CEIL
    runner.reset()

    with pytest.raises(ValueError, match="Unsupported sample_rate"):
        runner.prob(_frame(0.0), 8000)
    with pytest.raises(ValueError, match="Expected 1-D frame"):
        runner.prob(np.zeros(256, dtype=np.float32), AUDIO_SAMPLE_RATE_HZ)

    missing = tmp_path / "missing_silero.onnx"
    with pytest.raises(ModelLoadError, match="not found"):
        SileroOnnxVadRunner(model_path=missing)

    corrupt = tmp_path / "corrupt.onnx"
    corrupt.write_bytes(b"not an onnx model")
    with pytest.raises(ModelLoadError, match="could not be loaded"):
        SileroOnnxVadRunner(model_path=corrupt)


def test_vad_segmenter_rejects_invalid_inputs() -> None:
    """VadSegmenter validates sample rate and 512-sample mono float32 frames."""
    runner = ScriptedVadRunner([])
    with pytest.raises(ValueError, match="Unsupported sample_rate"):
        VadSegmenter(runner, sample_rate=0)

    segmenter = VadSegmenter(runner)
    with pytest.raises(ValueError, match="Expected 1-D frame"):
        segmenter.feed_frame(np.zeros(128, dtype=np.float32))


def test_s06_40s_silence_retains_250ms_preroll_and_emits_zero_chunks() -> None:
    """40s quiet audio emits zero chunks and bounds pre-roll memory to ~250 ms."""
    runner = SileroOnnxVadRunner()
    segmenter = VadSegmenter(runner)
    quiet_frame = _frame(0.0005)
    total_frames = 40_000 // _FRAME_MS  # 1250 frames = 40.0 s

    tracemalloc.start()
    start_cur, _ = tracemalloc.get_traced_memory()
    emitted: list[AudioChunk] = []
    for _ in range(total_frames):
        chunk = segmenter.feed_frame(quiet_frame)
        if chunk is not None:
            emitted.append(chunk)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert emitted == []
    expected_preroll_frames = (PRE_ROLL_MS + _FRAME_MS - 1) // _FRAME_MS
    assert segmenter.pre_roll_frame_count == expected_preroll_frames
    assert (peak - start_cur) < _MAX_SILENCE_HEAP_BYTES
    assert segmenter.flush() is None


def test_s06_soft_split_on_low_energy_dip_after_2800ms() -> None:
    """Speech longer than 2800 ms splits cleanly on the first dip with prob < 0.35."""
    speech_frames = _frames_for_ms(PHRASE_SOFT_SPLIT_MS) + 2  # >= 2880 ms
    probs = [0.9] * speech_frames + [0.20] + [0.9] * 10 + [0.05] * 15
    segmenter = VadSegmenter(ScriptedVadRunner(probs))

    chunks: list[AudioChunk] = []
    for prob_idx in range(len(probs)):
        amp = 0.02 if prob_idx == speech_frames else 0.2
        out = segmenter.feed_frame(_frame(amp))
        if out is not None:
            chunks.append(out)

    assert len(chunks) == _EXPECTED_SOFT_CHUNKS
    first, second = chunks
    assert first.is_forced_split is False
    assert first.is_pause_isolated is False
    assert first.duration_ms >= PHRASE_SOFT_SPLIT_MS
    assert second.is_pause_isolated is False
    assert second.seq_id == 1


def test_s06_15s_unbroken_speech_hard_splits_at_lowest_rms_without_growth() -> None:
    """15s dip-free speech hard-splits at lowest-RMS frame in [4500, 5500] ms."""
    total_frames = _frames_for_ms(15_000)
    # Mark a deliberate quiet dip in RMS (while VAD prob stays high >= 0.50) at frame 150 (4800 ms)
    quiet_target_idx = 149  # (149 + 1) * 32 = 4800 ms, inside [4500, 5500] ms
    runner = ScriptedVadRunner([], default_prob=0.92)
    segmenter = VadSegmenter(runner)

    chunks: list[AudioChunk] = []
    tracemalloc.start()
    start_cur, _ = tracemalloc.get_traced_memory()
    for idx in range(total_frames):
        # Place low RMS near 4800 ms of each 5s segment
        amp = 0.03 if (idx % 150 == quiet_target_idx) else 0.25
        out = segmenter.feed_frame(_frame(amp))
        if out is not None:
            chunks.append(out)
    flushed = segmenter.flush()
    if flushed is not None:
        chunks.append(flushed)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    forced_chunks = [c for c in chunks if c.is_forced_split]
    assert len(forced_chunks) >= _MIN_FORCED_CHUNKS
    for chunk in forced_chunks:
        assert PHRASE_HARD_SPLIT_MIN_MS <= chunk.duration_ms <= PHRASE_HARD_SPLIT_MAX_MS
        assert chunk.is_pause_isolated is False
    # First forced split must end right at frame 149 -> (149 + 1) * 32 = 4800 ms
    assert forced_chunks[0].duration_ms == _EXPECTED_FIRST_HARD_MS
    assert (peak - start_cur) < _MAX_SPEECH_HEAP_BYTES


def test_s05_pause_isolation_rules_and_continuous_phrase_protection() -> None:
    """is_pause_isolated=True iff pre>=350ms, post>=400ms, speech<=1800ms (S-05)."""
    pre_frames = _frames_for_ms(PAUSE_ISOLATION_PRE_MS)
    post_frames = _frames_for_ms(PAUSE_ISOLATION_POST_MS)
    short_speech = _frames_for_ms(600)
    long_speech = _frames_for_ms(PAUSE_ISOLATION_MAX_SPEECH_MS) + 2

    # 1) Isolated command ("period" spoken with >=350ms before, >=400ms after, <=1800ms)
    probs_isolated = [0.05] * pre_frames + [0.9] * short_speech + [0.05] * post_frames
    seg1 = VadSegmenter(ScriptedVadRunner(probs_isolated))
    emitted_1 = [c for _ in probs_isolated if (c := seg1.feed_frame(_frame(0.1))) is not None]
    assert len(emitted_1) == 1
    assert emitted_1[0].is_pause_isolated is True

    # 2) Speech without >=350ms pre-silence (e.g. session start or right after phrase) -> False
    probs_no_pre = (
        [0.05] * (_frames_for_ms(PAUSE_ISOLATION_PRE_MS) - 2)
        + [0.9] * short_speech
        + [0.05] * post_frames
    )
    seg2 = VadSegmenter(ScriptedVadRunner(probs_no_pre))
    emitted_2 = [c for _ in probs_no_pre if (c := seg2.feed_frame(_frame(0.1))) is not None]
    assert len(emitted_2) == 1
    assert emitted_2[0].is_pause_isolated is False

    # 3) Continuous phrase >1800ms ("limitation period" / "notice period") -> False
    probs_long = [0.05] * pre_frames + [0.9] * long_speech + [0.05] * post_frames
    seg3 = VadSegmenter(ScriptedVadRunner(probs_long))
    emitted_3 = [c for _ in probs_long if (c := seg3.feed_frame(_frame(0.1))) is not None]
    assert len(emitted_3) == 1
    assert emitted_3[0].is_pause_isolated is False

    # 4) Phrase ending in "period" after a short 160ms gap (<400ms) stays merged & untagged
    short_gap = _frames_for_ms(160)
    probs_merged = (
        [0.05] * pre_frames
        + [0.9] * _frames_for_ms(1400)
        + [0.05] * short_gap
        + [0.9] * short_speech
        + [0.05] * post_frames
    )
    seg4 = VadSegmenter(ScriptedVadRunner(probs_merged))
    emitted_4 = [c for _ in probs_merged if (c := seg4.feed_frame(_frame(0.1))) is not None]
    assert len(emitted_4) == 1
    assert emitted_4[0].is_pause_isolated is False

    # 5) Flush before 400ms post-silence -> is_pause_isolated=False
    probs_short_post = [0.05] * pre_frames + [0.9] * short_speech + [0.05] * 3
    seg5 = VadSegmenter(ScriptedVadRunner(probs_short_post))
    for _ in probs_short_post:
        assert seg5.feed_frame(_frame(0.1)) is None
    flushed = seg5.flush()
    assert flushed is not None
    assert flushed.is_pause_isolated is False


def test_vad_segmenter_reset_clears_buffers_and_seq_id() -> None:
    """reset() drops buffered audio, resets seq_id, and delegates reset to VAD runner."""
    runner = ScriptedVadRunner([0.9] * 5, default_prob=0.05)
    segmenter = VadSegmenter(runner)
    for _ in range(5):
        segmenter.feed_frame(_frame(0.2))
    segmenter.reset()

    assert runner.reset_calls == 1
    assert segmenter.pre_roll_frame_count == 0
    assert segmenter.flush() is None
