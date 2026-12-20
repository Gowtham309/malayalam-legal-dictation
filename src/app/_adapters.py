"""Private adapter proxies, startup path/font helpers, and cleanup utilities for container."""

from __future__ import annotations

import inspect
import logging
import sys
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QMainWindow

from src.app import workers
from src.domain import constants, enums, errors, models, ports
from src.ui.theme import ensure_offscreen_fonts

_LOGGER = logging.getLogger(__name__)


class _UnavailableAudioSource:
    """Fallback AudioSourcePort raising ModelLoadError only when dictation starts."""

    def __init__(self, error: errors.ModelLoadError) -> None:
        self._error = error

    def list_input_devices(self) -> list[str]:
        return []

    def select_input_device(self, device_name: str | None) -> None:
        _ = device_name

    def start(
        self,
        on_chunk: Callable[[models.AudioChunk], None],
        on_level: Callable[[float], None],
        on_error: Callable[[errors.DomainError], None],
    ) -> None:
        _ = (on_chunk, on_level, on_error)
        raise self._error

    def stop_and_flush(self) -> models.AudioChunk | None:
        return None

    def discard_buffers(self) -> None:
        return None


class _ViewProxy:
    """Late-bound StudioViewPort proxy breaking container construction cycle."""

    def __init__(self) -> None:
        self._target: ports.StudioViewPort | None = None

    def attach(self, target: ports.StudioViewPort) -> None:
        self._target = target

    def get_whitelisted_hwnds(self) -> list[int]:
        return self._target.get_whitelisted_hwnds() if self._target else []

    def on_session_state(self, state: enums.SessionState, alert: models.SafetyAlert | None) -> None:
        if self._target:
            self._target.on_session_state(state, alert)

    def on_mic_level(self, rms: float) -> None:
        if self._target:
            self._target.on_mic_level(rms)

    def on_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None:
        if self._target:
            self._target.on_cpu_lag(active, queue_depth, latency_ms)

    def on_undo_available(self, available: bool) -> None:
        if self._target:
            self._target.on_undo_available(available)

    def on_formatting_changed(
        self, fmt: models.FormattingState, warning: str | None = None
    ) -> None:
        if self._target:
            self._target.on_formatting_changed(fmt, warning)

    def on_engine_status(self, status: str) -> None:
        if self._target and callable(fn := getattr(self._target, "on_engine_status", None)):
            fn(status)


class _ForceCpuTranscriber(Protocol):
    def load_profile(
        self, profile: enums.EngineProfile, cpu_threads: int, *, force_cpu: bool = False
    ) -> None: ...


class _CachedAsrAdapter:
    """Idempotent SpeechTranscriberPort proxy avoiding duplicate profile loads."""

    def __init__(self, inner: ports.SpeechTranscriberPort) -> None:
        self._inner = inner
        self._loaded: tuple[enums.EngineProfile, int, bool] | None = None

    @property
    def accelerator_status(self) -> str:
        status = getattr(self._inner, "accelerator_status", constants.OFFLINE_BADGE_TEXT)
        return status if isinstance(status, str) and status else constants.OFFLINE_BADGE_TEXT

    def load_profile(
        self,
        profile: enums.EngineProfile,
        cpu_threads: int,
        *,
        force_cpu: bool = False,
    ) -> None:
        desired = (profile, cpu_threads, force_cpu)
        if self._loaded == desired:
            return
        if force_cpu:
            try:
                supports_force_cpu = (
                    "force_cpu" in inspect.signature(self._inner.load_profile).parameters
                )
            except (TypeError, ValueError):
                supports_force_cpu = False
            if supports_force_cpu:
                cast(_ForceCpuTranscriber, self._inner).load_profile(
                    profile, cpu_threads, force_cpu=True
                )
            else:
                self._inner.load_profile(profile, cpu_threads)
        else:
            self._inner.load_profile(profile, cpu_threads)
        self._loaded = desired

    def update_bias(self, glossary: Sequence[models.GlossaryEntry]) -> None:
        self._inner.update_bias(glossary)

    def transcribe(self, chunk: models.AudioChunk) -> str:
        return self._inner.transcribe(chunk)


class _WhitelistRelay(QObject):
    """Guarded Qt slot forwarding whitelisted HWND changes until shutdown starts."""

    def __init__(
        self, word_proxy: workers.StaWordProxy, word_worker: workers.WordComWorker
    ) -> None:
        super().__init__(None)
        self._word_proxy, self._word_worker = word_proxy, word_worker
        self._closed = False

    def close(self) -> None:
        self._closed = True

    @Slot(list)
    def on_hwnds_changed(self, hwnds: list[object]) -> None:
        if self._closed or not self._word_worker.is_running():
            return
        ids = [h for h in hwnds if isinstance(h, int)]
        try:
            self._word_proxy.set_whitelisted_hwnds(ids)
        except errors.WordFocusError as exc:
            _LOGGER.debug("event=whitelist_sync_skipped error_code=%s", exc.code)


@dataclass(frozen=True, slots=True)
class _ResolvedPorts:
    store: ports.ConfigStorePort
    nlp: ports.TextProcessorPort
    asr: ports.SpeechTranscriberPort
    audio: ports.AudioSourcePort
    formatting: models.FormattingState
    warnings: list[str]
    startup_alert: models.SafetyAlert | None


def installed_font_sets() -> tuple[set[str], set[str]]:
    if QGuiApplication.instance() is None:
        ml = {constants.DEFAULT_MALAYALAM_FONT, constants.FALLBACK_MALAYALAM_FONT}
        return ml, {constants.DEFAULT_ENGLISH_FONT, constants.FALLBACK_ENGLISH_FONT}
    ensure_offscreen_fonts()
    ml_fonts = set(QFontDatabase.families(QFontDatabase.WritingSystem.Malayalam))
    en_fonts = set(QFontDatabase.families(QFontDatabase.WritingSystem.Latin))
    return ml_fonts, en_fonts or set(QFontDatabase.families())


def resolve_app_dirs(env: models.AppEnvSettings) -> tuple[Path, Path]:
    app_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent.parent
    )
    meipass = getattr(sys, "_MEIPASS", None)
    base = Path(meipass) if isinstance(meipass, str) and meipass else app_dir
    defaults_dir = base / "assets" / "defaults"
    if not defaults_dir.is_dir():
        defaults_dir = app_dir / "assets" / "defaults"
    models_app_dir = (
        base if (base / "models").is_dir() else (app_dir if (app_dir / "models").is_dir() else None)
    )
    return defaults_dir, env.resolve_models_dir(app_dir=models_app_dir)


def connect_whitelist_signal(view: ports.StudioViewPort, relay: _WhitelistRelay) -> None:
    sig = getattr(view, "whitelisted_hwnds_changed", None)
    if sig is not None and callable(getattr(sig, "connect", None)):
        sig.connect(relay.on_hwnds_changed, Qt.ConnectionType.QueuedConnection)


def cleanup_startup(
    relay: _WhitelistRelay,
    word_worker: workers.WordComWorker,
    asr_worker: workers.AsrWorker | None,
    timer_controller: workers.SessionTimerController | None,
    view: ports.StudioViewPort | None,
) -> None:
    relay.close()
    with ExitStack() as stack:
        stack.callback(word_worker.shutdown)
        if asr_worker is not None:
            stack.callback(asr_worker.shutdown)
        if timer_controller is not None:
            stack.callback(timer_controller.shutdown)
        if isinstance(view, QMainWindow):
            stack.callback(view.close)


def sync_initial_view(view: ports.StudioViewPort, p: _ResolvedPorts, can_undo: bool) -> None:
    """Sync initial session state, formatting, verified engine status, and undo state."""
    if p.startup_alert is None:
        view.on_session_state(enums.SessionState.IDLE, None)
    view.on_formatting_changed(p.formatting, p.warnings[0] if p.warnings else None)
    if p.startup_alert is not None:
        view.on_session_state(enums.SessionState.IDLE, p.startup_alert)
    if callable(on_status := getattr(view, "on_engine_status", None)):
        on_status(getattr(p.asr, "accelerator_status", constants.OFFLINE_BADGE_TEXT))
    view.on_undo_available(can_undo)


def init_asr_audio(
    asr: ports.SpeechTranscriberPort,
    settings: models.AppSettings,
    glossary: list[models.GlossaryEntry],
    audio_override: ports.AudioSourcePort | None,
    fallback_audio_factory: Callable[[], ports.AudioSourcePort],
) -> tuple[ports.AudioSourcePort, models.SafetyAlert | None]:
    alert: models.SafetyAlert | None = None
    try:
        asr.load_profile(settings.engine_profile, settings.cpu_threads)
        asr.update_bias(glossary)
    except errors.ModelLoadError as exc:
        _LOGGER.warning("event=asr_startup_load_failed error_code=%s", exc.code)
        alert = models.SafetyAlert(
            level=enums.AlertLevel.WARNING, code=exc.code, message=exc.user_message
        )
    if audio_override is not None:
        return audio_override, alert
    try:
        return fallback_audio_factory(), alert
    except errors.ModelLoadError as exc:
        _LOGGER.warning("event=vad_startup_load_failed error_code=%s", exc.code)
        vad_alert = models.SafetyAlert(
            level=enums.AlertLevel.WARNING, code=exc.code, message=exc.user_message
        )
        return _UnavailableAudioSource(exc), alert or vad_alert
