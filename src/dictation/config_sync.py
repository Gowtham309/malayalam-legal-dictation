"""Config, preset, glossary, and formatting synchronization for DictationCoordinator."""

from __future__ import annotations

import inspect
import logging
import os
import threading
import unicodedata
from collections.abc import Callable
from typing import Protocol, cast

from src.dictation.alerts import alert_for_error, log_event, notify_engine_status
from src.domain.constants import DEFAULT_CPU_THREADS, OFFLINE_BADGE_TEXT
from src.domain.enums import AlertLevel, EngineProfile, SessionState
from src.domain.errors import DomainError
from src.domain.models import AppSettings, FormattingState, LayoutPreset, SafetyAlert
from src.domain.ports import (
    AudioSourcePort,
    ConfigStorePort,
    SpeechTranscriberPort,
    StudioViewPort,
    TextProcessorPort,
    WordTargetPort,
)

_FALLBACK_MAX_CPU_THREADS = 8


class _ForceCpuLoader(Protocol):
    def load_profile(
        self, profile: EngineProfile, cpu_threads: int, *, force_cpu: bool = False
    ) -> None: ...


def load_asr_profile(
    asr: SpeechTranscriberPort,
    profile: EngineProfile,
    cpu_threads: int,
    *,
    force_cpu: bool = False,
) -> None:
    """Load an ASR profile, forwarding force_cpu=True only when supported by the adapter."""
    if force_cpu:
        try:
            supports_force_cpu = "force_cpu" in inspect.signature(asr.load_profile).parameters
        except (TypeError, ValueError):
            supports_force_cpu = False
        if supports_force_cpu:
            cast(_ForceCpuLoader, asr).load_profile(profile, cpu_threads, force_cpu=True)
            return
    asr.load_profile(profile, cpu_threads)


def _fallback_cpu_threads(configured_threads: int) -> int:
    return max(
        configured_threads,
        min(_FALLBACK_MAX_CPU_THREADS, os.cpu_count() or DEFAULT_CPU_THREADS),
    )


def _normalize_device_name(device_name: str | None) -> str | None:
    if device_name is None:
        return None
    return unicodedata.normalize("NFC", device_name).strip() or None


class ConfigFormattingSync:
    """Thread-safe synchronization for settings, layout presets, glossary, and ASR/NLP."""

    def __init__(
        self,
        store: ConfigStorePort,
        asr: SpeechTranscriberPort,
        nlp: TextProcessorPort,
        view: StudioViewPort,
    ) -> None:
        self._store = store
        self._asr = asr
        self._nlp = nlp
        self._view = view
        self._lock = threading.Lock()
        self._settings = AppSettings()
        self._formatting = self._settings.formatting
        self._presets: list[LayoutPreset] = []
        self._loaded_profile: tuple[EngineProfile, int] | None = None
        self._force_cpu = False
        self._last_engine_status = self.engine_status

    def sync_engine_status(self, *, force: bool = False) -> None:
        """Forward verified ASR accelerator status to view when changed or forced."""
        self._last_engine_status = notify_engine_status(
            self._view, self.engine_status, self._last_engine_status, force=force
        )

    @property
    def engine_status(self) -> str:
        """Return verified runtime ASR accelerator status string."""
        status = getattr(self._asr, "accelerator_status", OFFLINE_BADGE_TEXT)
        return status if isinstance(status, str) and status else OFFLINE_BADGE_TEXT

    @property
    def formatting(self) -> FormattingState:
        with self._lock:
            return self._formatting

    @property
    def input_device_name(self) -> str | None:
        with self._lock:
            return self._settings.input_device_name

    def reload(self, state: SessionState, audio: AudioSourcePort | None = None) -> list[str]:
        """Load settings, presets, and glossary from store and refresh ASR/NLP/audio."""
        settings, presets, glossary, warnings = self._store.load_all()
        with self._lock:
            self._settings, self._presets = settings, list(presets)
            if state == SessionState.IDLE:
                self._formatting = settings.formatting
        if audio is not None and state != SessionState.LISTENING:
            audio.select_input_device(settings.input_device_name)
        self._nlp.set_glossary(glossary)
        self._asr.update_bias(glossary)
        desired = (settings.engine_profile, settings.cpu_threads)
        if self._loaded_profile != desired:
            if self._force_cpu and settings.engine_profile == EngineProfile.BALANCED:
                threads = _fallback_cpu_threads(settings.cpu_threads)
                load_asr_profile(self._asr, EngineProfile.BALANCED, threads, force_cpu=True)
            else:
                self._force_cpu = False
                load_asr_profile(self._asr, *desired, force_cpu=False)
            self._loaded_profile = desired
        log_event(logging.INFO, "config_reloaded", presets=len(presets), glossary=len(glossary))
        return warnings

    def fallback_to_cpu(self) -> None:
        """Reload BALANCED (large-v3-turbo-ct2) on CPU int8 and keep it active."""
        with self._lock:
            configured_threads = self._settings.cpu_threads
            threads = _fallback_cpu_threads(configured_threads)
            if self._settings.engine_profile != EngineProfile.BALANCED:
                self._settings = self._settings.model_copy(
                    update={"engine_profile": EngineProfile.BALANCED}
                )
        load_asr_profile(self._asr, EngineProfile.BALANCED, threads, force_cpu=True)
        with self._lock:
            self._force_cpu = True
            self._loaded_profile = (EngineProfile.BALANCED, configured_threads)
        log_event(
            logging.INFO,
            "asr_cpu_fallback_loaded",
            profile=EngineProfile.BALANCED.value,
            cpu_threads=threads,
        )

    def update_input_device(
        self,
        device_name: str | None,
        audio: AudioSourcePort,
        on_save_error: Callable[[DomainError], None],
    ) -> None:
        """Normalize, persist, and sync the selected input microphone device name."""
        normalized = _normalize_device_name(device_name)
        with self._lock:
            updated = self._settings.model_copy(update={"input_device_name": normalized})
        try:
            self._store.save_settings(updated)
        except DomainError as exc:
            log_event(logging.ERROR, "settings_save_error", error_code=exc.code)
            on_save_error(exc)
            return
        with self._lock:
            self._settings = updated
        audio.select_input_device(normalized)
        log_event(logging.INFO, "input_device_updated", system_default=normalized is None)

    def update_formatting(
        self, fmt: FormattingState, on_save_error: Callable[[DomainError], None]
    ) -> None:
        """Update active formatting state, persist settings, and notify view."""
        self._persist_formatting(fmt, preset_id=None, on_save_error=on_save_error)
        self._view.on_formatting_changed(fmt)
        log_event(logging.INFO, "formatting_updated", font_size_pt=fmt.font_size_pt)

    def apply_preset(
        self,
        preset_id: str,
        word: WordTargetPort,
        on_alert: Callable[[SafetyAlert], None],
        on_error: Callable[[DomainError], None],
    ) -> None:
        """Apply a layout preset forward in Word and update active Studio formatting."""
        if (preset := self._find_preset(preset_id)) is None:
            alert = SafetyAlert(
                level=AlertLevel.WARNING,
                code="preset_not_found",
                message=f"Layout preset '{preset_id}' was not found.",
            )
            on_alert(alert)
            return
        try:
            word.set_whitelisted_hwnds(self._view.get_whitelisted_hwnds())
            applied_fmt, warnings = word.apply_layout_preset(preset)
        except DomainError as exc:
            on_error(exc)
            return
        self._persist_formatting(
            applied_fmt,
            preset_id=preset_id,
            on_save_error=lambda exc: on_alert(alert_for_error(exc)),
        )
        self._view.on_formatting_changed(applied_fmt, warning="; ".join(warnings) or None)
        log_event(logging.INFO, "preset_applied", preset_id=preset_id, warning_count=len(warnings))

    def _persist_formatting(
        self,
        fmt: FormattingState,
        *,
        preset_id: str | None,
        on_save_error: Callable[[DomainError], None] | None,
    ) -> None:
        with self._lock:
            self._formatting = fmt
            patch: dict[str, object] = {"formatting": fmt}
            if preset_id is not None:
                patch["active_preset_id"] = preset_id
            updated = self._settings.model_copy(update=patch)
            self._settings = updated
        try:
            self._store.save_settings(updated)
        except DomainError as exc:
            log_event(logging.ERROR, "settings_save_error", error_code=exc.code)
            if on_save_error is not None:
                on_save_error(exc)

    def _find_preset(self, preset_id: str) -> LayoutPreset | None:
        with self._lock:
            if (match := next((p for p in self._presets if p.id == preset_id), None)) is not None:
                return match
        try:
            _, presets, _, _ = self._store.load_all()
        except DomainError as exc:
            log_event(logging.ERROR, "preset_load_error", error_code=exc.code)
            return None
        with self._lock:
            self._presets = list(presets)
            return next((p for p in self._presets if p.id == preset_id), None)
