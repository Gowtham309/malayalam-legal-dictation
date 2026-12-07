"""Studio desktop entry point wiring AppEnvSettings, QApplication, and AppContainer."""

import json
import logging
import os
import sys
import unicodedata
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, cast

from pydantic import TypeAdapter

from src.app.container import AppContainer, AppFactories, build_container
from src.domain.enums import AlertLevel, ConflictChoice, PauseReason, SessionState, VoiceCommand

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow
from src.domain.models import (
    AppEnvSettings,
    AppSettings,
    BackupPayload,
    FormattingState,
    GlossaryEntry,
    ImportPreview,
    LayoutPreset,
    SafetyAlert,
)
from src.domain.ports import ConfigStorePort, DictationControllerPort, StudioViewPort

_LOGGER = logging.getLogger(__name__)
_DEFAULTS_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "defaults"


class _BootstrapConfigStore:
    """In-memory starter ConfigStorePort retained for isolated UI shell smoke tests."""

    def __init__(self, defaults_dir: Path = _DEFAULTS_DIR) -> None:
        self._settings = AppSettings()
        self._presets = _load_json_list(defaults_dir / "starter_presets.json", LayoutPreset)
        self._glossary = _load_json_list(defaults_dir / "starter_glossary.json", GlossaryEntry)

    def load_all(
        self,
    ) -> tuple[AppSettings, list[LayoutPreset], list[GlossaryEntry], list[str]]:
        return self._settings, list(self._presets), list(self._glossary), []

    def save_settings(self, settings: AppSettings) -> None:
        self._settings = settings

    def upsert_preset(self, preset: LayoutPreset) -> list[LayoutPreset]:
        self._presets = [p for p in self._presets if p.id != preset.id] + [preset]
        return list(self._presets)

    def delete_or_reset_preset(self, preset_id: str) -> list[LayoutPreset]:
        self._presets = [p for p in self._presets if p.id != preset_id or p.is_builtin]
        return list(self._presets)

    def upsert_glossary(self, entry: GlossaryEntry) -> list[GlossaryEntry]:
        self._glossary = [g for g in self._glossary if g.id != entry.id] + [entry]
        return list(self._glossary)

    def delete_or_reset_glossary(self, entry_id: str) -> list[GlossaryEntry]:
        self._glossary = [g for g in self._glossary if g.id != entry_id or g.is_builtin]
        return list(self._glossary)

    def export_backup(self, path: Path) -> None:
        _ = path

    def preview_import(self, path: Path) -> ImportPreview:
        _ = path
        payload = BackupPayload(
            exported_at_utc="1970-01-01T00:00:00Z",
            presets=list(self._presets),
            glossary=list(self._glossary),
        )
        return ImportPreview(payload=payload, new_presets=0, new_glossary=0, conflicts=[])

    def apply_import(
        self,
        preview: ImportPreview,
        decisions: dict[str, ConflictChoice],
    ) -> tuple[list[LayoutPreset], list[GlossaryEntry]]:
        _ = (preview, decisions)
        return list(self._presets), list(self._glossary)


class _BootstrapController:
    """In-memory DictationControllerPort stub retained for isolated UI shell tests."""

    def __init__(self, store: ConfigStorePort) -> None:
        self._store = store
        self._view: StudioViewPort | None = None
        self._state = SessionState.IDLE

    def attach_view(self, view: StudioViewPort) -> None:
        self._view = view
        settings, _, _, _ = self._store.load_all()
        view.on_session_state(self._state, None)
        view.on_undo_available(False)
        view.on_formatting_changed(settings.formatting, None)

    def start_or_resume(self) -> None:
        self._state = SessionState.LISTENING
        if self._view is not None:
            self._view.on_session_state(self._state, None)

    def pause(self) -> None:
        self._state = SessionState.PAUSED
        if self._view is not None:
            alert = SafetyAlert(
                level=AlertLevel.INFO,
                code="paused",
                message="Dictation paused",
                pause_reason=PauseReason.USER_CLICK,
            )
            self._view.on_session_state(self._state, alert)

    def stop(self) -> None:
        self._state = SessionState.STOPPED
        if self._view is not None:
            self._view.on_session_state(self._state, None)
            self._view.on_undo_available(False)

    def list_input_devices(self) -> list[str]:
        return []

    def select_input_device(self, device_name: str | None) -> None:
        if self._state == SessionState.LISTENING:
            if self._view is not None:
                self._view.on_session_state(
                    self._state,
                    SafetyAlert(
                        level=AlertLevel.WARNING,
                        code="mic_switch_while_listening",
                        message="Pause or stop dictation before switching the input microphone.",
                    ),
                )
            return
        settings, _, _, _ = self._store.load_all()
        normalized = (
            unicodedata.normalize("NFC", device_name).strip()
            if isinstance(device_name, str)
            else None
        )
        self._store.save_settings(
            settings.model_copy(update={"input_device_name": normalized or None})
        )

    def trigger_command(self, cmd: VoiceCommand) -> None:
        _LOGGER.info("action=trigger_command cmd=%s", cmd.value)

    def undo_last_phrase(self) -> None:
        _LOGGER.info("action=undo_last_phrase")

    def update_formatting(self, fmt: FormattingState) -> None:
        settings, _, _, _ = self._store.load_all()
        self._store.save_settings(settings.model_copy(update={"formatting": fmt}))
        if self._view is not None:
            self._view.on_formatting_changed(fmt, None)

    def apply_preset(self, preset_id: str) -> None:
        settings, presets, _, _ = self._store.load_all()
        match = next((p for p in presets if p.id == preset_id), None)
        if match is None:
            return
        updated = settings.model_copy(
            update={"active_preset_id": match.id, "formatting": match.formatting}
        )
        self._store.save_settings(updated)
        if self._view is not None:
            self._view.on_formatting_changed(match.formatting, None)


def _load_json_list[ModelT](path: Path, model_cls: type[ModelT]) -> list[ModelT]:
    if not path.exists():
        return []
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, list):
        return []
    adapter = TypeAdapter(model_cls)
    return [adapter.validate_python(item) for item in parsed]


def _configure_logging(env: AppEnvSettings) -> None:
    logging.basicConfig(
        level=getattr(logging, env.log_level, logging.INFO),
        format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s",
    )


def _load_studio_window_cls() -> Callable[
    [DictationControllerPort, ConfigStorePort], "QMainWindow"
]:
    from src.ui.studio_window import StudioMainWindow  # noqa: PLC0415

    return StudioMainWindow


def _configure_high_dpi_and_app() -> object:
    from PySide6.QtCore import Qt  # noqa: PLC0415
    from PySide6.QtGui import QGuiApplication  # noqa: PLC0415
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    existing = QApplication.instance()
    if existing is not None:
        return existing
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    return QApplication(sys.argv)


def _build_main_container(
    env: AppEnvSettings,
    window_cls: Callable[[DictationControllerPort, ConfigStorePort], "QMainWindow"],
) -> AppContainer:
    from src.ui.studio_window import StudioMainWindow  # noqa: PLC0415

    if window_cls is StudioMainWindow:
        return build_container(env)
    return build_container(
        env,
        factories=AppFactories(
            view_factory=lambda ctrl, st: cast(StudioViewPort, window_cls(ctrl, st))
        ),
    )


def main() -> int:
    """Initialize UTF-8, logging, Qt application, and launch StudioMainWindow."""
    os.environ.setdefault("PYTHONUTF8", "1")
    env = AppEnvSettings()
    _configure_logging(env)

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = cast(QApplication, _configure_high_dpi_and_app())
    container = _build_main_container(env, _load_studio_window_cls())
    app.aboutToQuit.connect(container.shutdown)
    try:
        if container.window is not None:
            container.window.show()
        return int(app.exec())
    finally:
        with suppress(RuntimeError, TypeError):
            app.aboutToQuit.disconnect(container.shutdown)
        if container.window is not None and container.window.isVisible():
            container.window.close()
        container.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
