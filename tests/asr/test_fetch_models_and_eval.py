"""Tests for build-time fetch_models CLI and deterministic ML+EN eval benchmark (G-M1)."""

import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from scripts import fetch_models
from src.asr.profile_catalog import REQUIRED_MODEL_FILES, get_profile_spec
from src.asr.whisper_engine import OfflineWhisperEngine
from src.domain.enums import EngineProfile
from src.domain.models import AudioChunk, GlossaryEntry

SAMPLE_RATE_HZ = 16000
BASELINE_MAX_WER = 0.15
BASELINE_MIN_KEYWORD_RETENTION = 0.95
BASELINE_MAX_MEAN_LATENCY_MS = 2500.0
BASELINE_MAX_SINGLE_LATENCY_MS = 3000.0


@dataclass(frozen=True)
class _FakeSegment:
    text: str


@dataclass(frozen=True)
class _EvalSample:
    seq_id: int
    duration_ms: int
    expected_text: str
    simulated_segments: tuple[str, ...]
    required_legal_terms: tuple[str, ...]


_EVAL_FIXTURES: tuple[_EvalSample, ...] = (
    _EvalSample(
        seq_id=1,
        duration_ms=2300,
        expected_text=(
            "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന Writ Petition പ്രകാരം "
            "Section 482 CrPC അനുസരിച്ച് Interim Stay നൽകണം"
        ),
        simulated_segments=(
            "ബഹുമാനപ്പെട്ട High Court മുമ്പാകെ സമർപ്പിക്കുന്ന",
            "Writ Petition പ്രകാരം Section 482 CrPC അനുസരിച്ച് Interim Stay നൽകണം",
        ),
        required_legal_terms=("High Court", "Writ Petition", "Section 482 CrPC", "Interim Stay"),
    ),
    _EvalSample(
        seq_id=2,
        duration_ms=2100,
        expected_text="Petitioner സമർപ്പിക്കുന്ന Affidavit പ്രകാരം Respondent നോട്ടീസ് കൈപ്പറ്റി",
        simulated_segments=("Petitioner സമർപ്പിക്കുന്ന Affidavit പ്രകാരം Respondent നോട്ടീസ് കൈപ്പറ്റി",),
        required_legal_terms=("Petitioner", "Affidavit", "Respondent"),
    ),
    _EvalSample(
        seq_id=3,
        duration_ms=2400,
        expected_text="O.S. No. 142/2026 കേസിൽ Plaintiff വാദിയും Defendant പ്രതിവാദിയും ആണ്",
        simulated_segments=("O.S. No. 142/2026 കേസിൽ Plaintiff വാദിയും Defendant പ്രതിവാദിയും ആണ്",),
        required_legal_terms=("O.S.", "Plaintiff", "വാദിയും", "Defendant", "പ്രതിവാദിയും"),
    ),
    _EvalSample(
        seq_id=4,
        duration_ms=1900,
        expected_text="ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ വക്കാലത്ത് ഹർജി സമർപ്പിക്കുന്നു",
        simulated_segments=(
            unicodedata.normalize("NFD", "ബഹുമാനപ്പെട്ട കോടതി മുമ്പാകെ വക്കാലത്ത് ഹർജി സമർപ്പിക്കുന്നു"),
        ),
        required_legal_terms=("കോടതി", "വക്കാലത്ത്", "ഹർജി"),
    ),
    _EvalSample(
        seq_id=5,
        duration_ms=2200,
        expected_text="W.P.(C) കേസിൽ I.A. പ്രകാരം BNSS BNS IPC CPC വകുപ്പുകൾ ബാധകമാണ്",
        simulated_segments=("W.P.(C) കേസിൽ I.A. പ്രകാരം BNSS BNS IPC CPC വകുപ്പുകൾ ബാധകമാണ്",),
        required_legal_terms=("W.P.(C)", "I.A.", "BNSS", "BNS", "IPC", "CPC"),
    ),
)


class _DeterministicEvalModel:
    """Deterministic stub Whisper model keyed by fixture audio marker."""

    def __init__(self, fixture_map: dict[int, _EvalSample]) -> None:
        self._fixture_map = fixture_map

    def transcribe(
        self,
        audio: NDArray[np.float32],
        **kwargs: object,
    ) -> tuple[list[_FakeSegment], object]:
        assert kwargs.get("language") == "ml"
        assert kwargs.get("vad_filter") is False
        assert kwargs.get("condition_on_previous_text") is False
        seq_id = round(float(audio[0]) * 1000)
        sample = self._fixture_map[seq_id]
        return [_FakeSegment(text) for text in sample.simulated_segments], object()


def _token_edit_distance(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r_tok in enumerate(ref, start=1):
        curr = [i]
        for j, h_tok in enumerate(hyp, start=1):
            cost = 0 if r_tok == h_tok else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _write_complete_model(target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in (*REQUIRED_MODEL_FILES, "vocabulary.json"):
        (target_dir / name).write_text("model-bytes", encoding="utf-8")


def test_fetch_models_dry_run_prints_pinned_profiles_without_disk_or_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--dry-run must report pinned profiles with zero downloads or disk writes."""
    models_dir = tmp_path / "models"

    def _forbid_download(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("download_model must not be called in --dry-run")

    monkeypatch.setattr(fetch_models, "download_model", _forbid_download)
    exit_code = fetch_models.main(["--models-dir", str(models_dir), "--dry-run"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert not models_dir.exists()
    assert "large-v3-turbo-ct2" in captured.out
    assert "small" in captured.out
    assert "dry-run: would fetch" in captured.out


def test_fetch_models_skips_complete_model_unless_forced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Existing complete local models skip download unless --force is passed."""
    small_spec = get_profile_spec(EngineProfile.FAST_LOW_RAM)
    _write_complete_model(tmp_path / small_spec.dirname)
    calls: list[tuple[str, str, bool]] = []

    def _record_download(model_id: str, output_dir: str, local_files_only: bool) -> str:
        calls.append((model_id, output_dir, local_files_only))
        return output_dir

    monkeypatch.setattr(fetch_models, "download_model", _record_download)

    skip_code = fetch_models.main(["--models-dir", str(tmp_path), "--profile", "fast_low_ram"])
    skip_out = capsys.readouterr().out
    assert skip_code == 0
    assert calls == []
    assert "skip: local model files already complete" in skip_out

    force_code = fetch_models.main(
        ["--models-dir", str(tmp_path), "--profile", "fast_low_ram", "--force"]
    )
    assert force_code == 0
    assert calls == [(small_spec.model_id, str(tmp_path / small_spec.dirname), False)]


def test_fetch_models_downloads_and_verifies_or_reports_incomplete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Non-dry-run downloads missing files and returns 1 if verification fails."""
    balanced_spec = get_profile_spec(EngineProfile.BALANCED)

    def _complete_download(_model_id: str, output_dir: str, local_files_only: bool) -> str:
        assert local_files_only is False
        _write_complete_model(Path(output_dir))
        return output_dir

    monkeypatch.setattr(fetch_models, "download_model", _complete_download)
    ok_code = fetch_models.main(["--models-dir", str(tmp_path), "--profile", "balanced"])
    assert ok_code == 0
    assert f"verified: {balanced_spec.dirname}" in capsys.readouterr().out

    incomplete_root = tmp_path / "broken"
    monkeypatch.setattr(fetch_models, "download_model", lambda *_a, **_kw: str(incomplete_root))
    fail_code = fetch_models.main(["--models-dir", str(incomplete_root), "--profile", "balanced"])
    assert fail_code == 1
    assert "incomplete after fetch" in capsys.readouterr().err


def test_asr_eval_benchmark_mixed_malayalam_english_legal_quality_and_latency(
    tmp_path: Path,
    starter_glossary: list[GlossaryEntry],
) -> None:
    """G-M1: Deterministic eval benchmark measures ML+EN legal WER, term retention, and latency."""
    spec = get_profile_spec(EngineProfile.BALANCED)
    _write_complete_model(tmp_path / spec.dirname)
    fixture_map = {sample.seq_id: sample for sample in _EVAL_FIXTURES}
    eval_model = _DeterministicEvalModel(fixture_map)

    engine = OfflineWhisperEngine(tmp_path, model_factory=lambda *_: eval_model)
    engine.load_profile(EngineProfile.BALANCED)
    engine.update_bias(starter_glossary)

    total_edits = 0
    total_ref_tokens = 0
    retained_terms = 0
    total_terms = 0
    latencies_ms: list[float] = []

    for sample in _EVAL_FIXTURES:
        pcm = np.full(int(SAMPLE_RATE_HZ * (sample.duration_ms / 1000.0)), 0.0, dtype=np.float32)
        pcm[0] = sample.seq_id / 1000.0
        chunk = AudioChunk(
            pcm=pcm,
            duration_ms=sample.duration_ms,
            is_pause_isolated=False,
            is_forced_split=False,
            seq_id=sample.seq_id,
        )
        started = time.perf_counter()
        hypothesis = engine.transcribe(chunk)
        latencies_ms.append((time.perf_counter() - started) * 1000.0)

        assert unicodedata.is_normalized("NFC", hypothesis)
        ref_tokens = sample.expected_text.split()
        hyp_tokens = hypothesis.split()
        total_edits += _token_edit_distance(ref_tokens, hyp_tokens)
        total_ref_tokens += len(ref_tokens)
        total_terms += len(sample.required_legal_terms)
        retained_terms += sum(1 for term in sample.required_legal_terms if term in hypothesis)

    wer = total_edits / total_ref_tokens
    term_retention = retained_terms / total_terms
    mean_latency_ms = sum(latencies_ms) / len(latencies_ms)
    max_latency_ms = max(latencies_ms)

    assert wer <= BASELINE_MAX_WER
    assert term_retention >= BASELINE_MIN_KEYWORD_RETENTION
    assert mean_latency_ms <= BASELINE_MAX_MEAN_LATENCY_MS
    assert max_latency_ms <= BASELINE_MAX_SINGLE_LATENCY_MS
