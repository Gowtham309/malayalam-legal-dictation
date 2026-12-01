"""Composition root wiring §2-§8 modules strictly via §1 domain Protocols."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from typing import cast

from PySide6.QtWidgets import QMainWindow, QWidget

from src.app import workers
from src.app._adapters import (
    _CachedAsrAdapter,
    _ResolvedPorts,
    _ViewProxy,
    _WhitelistRelay,
    cleanup_startup,
    connect_whitelist_signal,
    init_asr_audio,
    installed_font_sets,
    resolve_app_dirs,
)
from src.asr import OfflineWhisperEngine
from src.audio import SileroOnnxVadRunner, SoundDeviceAudioSource, VadSegmenter
from src.dictation import DictationCoordinator
from src.domain import enums, errors, models, ports
from src.nlp import TextGlossaryProcessor
from src.store import JsonConfigGlossaryStore
from src.ui.studio_window import StudioMainWindow
from src.word import Win32FocusGuard, WordComBridge

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AppFactories:
    """Optional dependency overrides and factories for unit/E2E testing."""

    audio: ports.AudioSourcePort | None = None
    asr: ports.SpeechTranscriberPort | None = None
    nlp: ports.TextProcessorPort | None = None
    word: ports.WordTargetPort | None = None
    store: ports.ConfigStorePort | None = None
    view: ports.StudioViewPort | None = None
    view_factory: (
        Callable[[ports.DictationControllerPort, ports.ConfigStorePort], ports.StudioViewPort]
        | None
    ) = None
    com_init: Callable[[], None] | None = None
    com_uninit: Callable[[], None] | None = None


@dataclass(slots=True, weakref_slot=True)
class AppContainer:
    """Wired application container with deterministic shutdown."""

    env: models.AppEnvSettings
    store: ports.ConfigStorePort
    audio: workers.AudioWorker
    asr: ports.SpeechTranscriberPort
    nlp: ports.TextProcessorPort
    word: workers.StaWordProxy
    coordinator: DictationCoordinator
    view: ports.StudioViewPort
    word_worker: workers.WordComWorker
    asr_worker: workers.AsrWorker
    timer_controller: workers.SessionTimerController
    backup_opener: Callable[[QWidget], None] | None = None
    startup_alert: models.SafetyAlert | None = None
    _whitelist_relay: _WhitelistRelay | None = field(default=None, repr=False)
    _shutdown_done: bool = field(default=False, init=False, repr=False)

    @property
    def controller(self) -> ports.DictationControllerPort:
        return self.coordinator

    @property
    def window(self) -> QMainWindow | None:
        return self.view if isinstance(self.view, QMainWindow) else None

    def _stop_coordinator_safely(self) -> None:
        try:
            self.coordinator.stop()
        except errors.DomainError as exc:
            _LOGGER.warning("event=shutdown_stop_warning error_code=%s", exc.code)

    def shutdown(self) -> None:
        """Stop timers, audio capture, ASR worker, session, and STA Word COM thread."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self._whitelist_relay is not None:
            self._whitelist_relay.close()
        with ExitStack() as stack:
            stack.callback(self.word_worker.shutdown)
            stack.callback(self._stop_coordinator_safely)
            stack.callback(self.asr_worker.shutdown)
            stack.callback(self.audio.shutdown)
            stack.callback(self.timer_controller.shutdown)
        _LOGGER.info("event=container_shutdown_complete")


def _build_view(
    cfg: AppFactories,
    controller: ports.DictationControllerPort,
    store: ports.ConfigStorePort,
    backup_opener: Callable[[QWidget], None] | None,
) -> ports.StudioViewPort:
    if cfg.view is not None:
        return cfg.view
    if cfg.view_factory is not None:
        view = cfg.view_factory(controller, store)
    elif "on_open_backup" in inspect.signature(StudioMainWindow.__init__).parameters:
        return cast(
            ports.StudioViewPort,
            StudioMainWindow(controller, store, on_open_backup=backup_opener),
        )
    else:
        view = cast(ports.StudioViewPort, StudioMainWindow(controller, store))
    if backup_opener is not None and callable(setter := getattr(view, "set_backup_opener", None)):
        setter(backup_opener)
    return view


def _sync_initial_view(view: ports.StudioViewPort, p: _ResolvedPorts, can_undo: bool) -> None:
    if p.startup_alert is None:
        view.on_session_state(enums.SessionState.IDLE, None)
    view.on_formatting_changed(p.formatting, p.warnings[0] if p.warnings else None)
    if p.startup_alert is not None:
        view.on_session_state(enums.SessionState.IDLE, p.startup_alert)
    view.on_undo_available(can_undo)


def _build_ports(env: models.AppEnvSettings, cfg: AppFactories) -> _ResolvedPorts:
    defaults_dir, models_dir = resolve_app_dirs(env)
    store = cfg.store or JsonConfigGlossaryStore(env.resolve_data_dir(), defaults_dir)
    settings, _presets, glossary, warnings = store.load_all()
    nlp = cfg.nlp or TextGlossaryProcessor(glossary)
    nlp.set_glossary(glossary)
    raw_asr = cfg.asr or OfflineWhisperEngine(models_dir)
    asr: ports.SpeechTranscriberPort = (
        raw_asr if isinstance(raw_asr, _CachedAsrAdapter) else _CachedAsrAdapter(raw_asr)
    )
    raw_audio, startup_alert = init_asr_audio(
        asr,
        settings,
        glossary,
        cfg.audio,
        lambda: SoundDeviceAudioSource(VadSegmenter(SileroOnnxVadRunner())),
    )
    return _ResolvedPorts(store, nlp, asr, raw_audio, settings.formatting, warnings, startup_alert)


def _start_word_runtime(cfg: AppFactories) -> tuple[workers.WordComWorker, workers.StaWordProxy]:
    ml_fonts, en_fonts = installed_font_sets()
    raw_word: ports.WordTargetPort = cfg.word or WordComBridge(
        Win32FocusGuard(), ml_fonts, en_fonts
    )
    word_worker = workers.WordComWorker(
        cfg.com_init or workers.default_com_init, cfg.com_uninit or workers.default_com_uninit
    )
    word_proxy = workers.StaWordProxy(raw_word, word_worker)
    word_worker.start()
    return word_worker, word_proxy


def _wire_runtime(
    p: _ResolvedPorts, word_proxy: workers.StaWordProxy
) -> tuple[
    workers.AsrWorker,
    workers.AudioWorker,
    _ViewProxy,
    DictationCoordinator,
    workers.SessionTimerController,
]:
    coord_ref: list[DictationCoordinator] = []

    def _process_next() -> bool:
        return coord_ref[0].process_next_chunk()

    asr_worker = workers.AsrWorker(_process_next)
    audio_worker = workers.AudioWorker(p.audio, asr_worker.notify_chunk_available)
    view_proxy = _ViewProxy()
    coordinator = DictationCoordinator(
        audio_worker, p.asr, p.nlp, word_proxy, p.store, cast(ports.StudioViewPort, view_proxy)
    )
    coord_ref.append(coordinator)
    timer = workers.SessionTimerController(
        coordinator.poll_word_guard,
        lambda: asr_worker.notify_chunk_available() if coordinator.queue_depth > 0 else None,
    )
    return asr_worker, audio_worker, view_proxy, coordinator, timer


def _assemble_container(
    env: models.AppEnvSettings,
    cfg: AppFactories,
    p: _ResolvedPorts,
    backup_opener: Callable[[QWidget], None] | None,
) -> AppContainer:
    word_worker, word_proxy = _start_word_runtime(cfg)
    asr_worker: workers.AsrWorker | None = None
    timer: workers.SessionTimerController | None = None
    view: ports.StudioViewPort | None = None
    relay = _WhitelistRelay(word_proxy, word_worker)
    try:
        asr_worker, audio_worker, view_proxy, coordinator, timer = _wire_runtime(p, word_proxy)
        view = _build_view(cfg, coordinator, p.store, backup_opener)
        view_proxy.attach(view)
        connect_whitelist_signal(view, relay)
        with suppress(errors.ModelLoadError):
            coordinator.reload_config()
        asr_worker.start()
        _sync_initial_view(view, p, word_proxy.can_undo())
        timer.start()
    except BaseException:
        cleanup_startup(relay, word_worker, asr_worker, timer, view)
        raise
    return AppContainer(
        env,
        p.store,
        audio_worker,
        p.asr,
        p.nlp,
        word_proxy,
        coordinator,
        view,
        word_worker,
        asr_worker,
        timer,
        backup_opener,
        p.startup_alert,
        relay,
    )


def build_container(
    env: models.AppEnvSettings | None = None,
    *,
    backup_opener: Callable[[QWidget], None] | None = None,
    factories: AppFactories | None = None,
) -> AppContainer:
    """Wire §2-§8 concrete adapters behind §1 Protocols and start worker threads."""
    resolved_env, cfg = env or models.AppEnvSettings(), factories or AppFactories()
    return _assemble_container(resolved_env, cfg, _build_ports(resolved_env, cfg), backup_opener)
