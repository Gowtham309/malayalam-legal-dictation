"""Config, preset, glossary, and formatting synchronization for DictationCoordinator."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from src.dictation.alerts import alert_for_error, log_event
from src.domain.enums import AlertLevel, EngineProfile, SessionState
from src.domain.errors import DomainError
from src.domain.models import AppSettings, FormattingState, LayoutPreset, SafetyAlert
from src.domain.ports import (
    ConfigStorePort,
    SpeechTranscriberPort,
    StudioViewPort,
    TextProcessorPort,
    WordTargetPort,
)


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

    @property
    def formatting(self) -> FormattingState:
        with self._lock:
            return self._formatting

    def reload(self, state: SessionState) -> list[str]:
        """Load settings, presets, and glossary from store and refresh ASR/NLP."""
        settings, presets, glossary, warnings = self._store.load_all()
        desired = (settings.engine_profile, settings.cpu_threads)
        if self._loaded_profile != desired:
            self._asr.load_profile(*desired)
            self._loaded_profile = desired
        self._asr.update_bias(glossary)
        self._nlp.set_glossary(glossary)
        with self._lock:
            self._settings, self._presets = settings, list(presets)
            if state == SessionState.IDLE:
                self._formatting = settings.formatting
        log_event(logging.INFO, "config_reloaded", presets=len(presets), glossary=len(glossary))
        return warnings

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
        state: SessionState,
        on_error: Callable[[DomainError], None],
    ) -> None:
        """Apply a layout preset forward in Word and update active Studio formatting."""
        if (preset := self._find_preset(preset_id)) is None:
            alert = SafetyAlert(
                level=AlertLevel.WARNING,
                code="preset_not_found",
                message=f"Layout preset '{preset_id}' was not found.",
            )
            self._view.on_session_state(state, alert)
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
            on_save_error=lambda exc: self._view.on_session_state(state, alert_for_error(exc)),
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
