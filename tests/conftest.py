"""Shared pytest fixtures and reusable Protocol fakes for all 7 domain ports."""

from pathlib import Path

import pytest
from pydantic import TypeAdapter

from src.domain.models import GlossaryEntry, LayoutPreset
from tests.fakes_pipeline import (
    FakeAudioSource,
    FakeSpeechTranscriber,
    FakeTextProcessor,
    FakeWordTarget,
)
from tests.fakes_studio import (
    FakeConfigStore,
    FakeDictationController,
    FakeStudioView,
)

__all__ = [
    "DEFAULTS_DIR",
    "FakeAudioSource",
    "FakeConfigStore",
    "FakeDictationController",
    "FakeSpeechTranscriber",
    "FakeStudioView",
    "FakeTextProcessor",
    "FakeWordTarget",
]

DEFAULTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "defaults"


@pytest.fixture
def starter_presets() -> list[LayoutPreset]:
    """Load validated built-in starter layout presets."""
    raw = (DEFAULTS_DIR / "starter_presets.json").read_text(encoding="utf-8")
    return TypeAdapter(list[LayoutPreset]).validate_json(raw)


@pytest.fixture
def starter_glossary() -> list[GlossaryEntry]:
    """Load validated built-in starter bilingual legal glossary entries."""
    raw = (DEFAULTS_DIR / "starter_glossary.json").read_text(encoding="utf-8")
    return TypeAdapter(list[GlossaryEntry]).validate_json(raw)


@pytest.fixture
def fake_audio_source() -> FakeAudioSource:
    return FakeAudioSource()


@pytest.fixture
def fake_transcriber() -> FakeSpeechTranscriber:
    return FakeSpeechTranscriber()


@pytest.fixture
def fake_text_processor() -> FakeTextProcessor:
    return FakeTextProcessor()


@pytest.fixture
def fake_word_target() -> FakeWordTarget:
    return FakeWordTarget()


@pytest.fixture
def fake_config_store(
    starter_presets: list[LayoutPreset], starter_glossary: list[GlossaryEntry]
) -> FakeConfigStore:
    return FakeConfigStore(presets=starter_presets, glossary=starter_glossary)


@pytest.fixture
def fake_studio_view() -> FakeStudioView:
    return FakeStudioView()


@pytest.fixture
def fake_controller() -> FakeDictationController:
    return FakeDictationController()
