"""In-memory Protocol fakes for config store, Studio view, and dictation controller."""

from pathlib import Path

from src.domain.enums import AlertLevel, ConflictChoice, SessionState, VoiceCommand
from src.domain.models import (
    AppSettings,
    BackupPayload,
    FormattingState,
    GlossaryEntry,
    ImportPreview,
    LayoutPreset,
    SafetyAlert,
)


class FakeConfigStore:
    """In-memory ConfigStorePort fake."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        presets: list[LayoutPreset] | None = None,
        glossary: list[GlossaryEntry] | None = None,
    ) -> None:
        self.settings = settings or AppSettings()
        self.presets = list(presets) if presets is not None else []
        self.glossary = list(glossary) if glossary is not None else []
        self.warnings: list[str] = []
        self.exported_paths: list[Path] = []

    def load_all(self) -> tuple[AppSettings, list[LayoutPreset], list[GlossaryEntry], list[str]]:
        return self.settings, list(self.presets), list(self.glossary), list(self.warnings)

    def save_settings(self, settings: AppSettings) -> None:
        self.settings = settings

    def upsert_preset(self, preset: LayoutPreset) -> list[LayoutPreset]:
        self.presets = [p for p in self.presets if p.id != preset.id] + [preset]
        return list(self.presets)

    def delete_or_reset_preset(self, preset_id: str) -> list[LayoutPreset]:
        self.presets = [p for p in self.presets if p.id != preset_id or p.is_builtin]
        return list(self.presets)

    def upsert_glossary(self, entry: GlossaryEntry) -> list[GlossaryEntry]:
        self.glossary = [g for g in self.glossary if g.id != entry.id] + [entry]
        return list(self.glossary)

    def delete_or_reset_glossary(self, entry_id: str) -> list[GlossaryEntry]:
        self.glossary = [g for g in self.glossary if g.id != entry_id or g.is_builtin]
        return list(self.glossary)

    def export_backup(self, path: Path) -> None:
        self.exported_paths.append(path)

    def preview_import(self, path: Path) -> ImportPreview:
        _ = path
        payload = BackupPayload(
            exported_at_utc="2026-01-01T00:00:00Z", presets=self.presets, glossary=self.glossary
        )
        return ImportPreview(payload=payload, new_presets=0, new_glossary=0, conflicts=[])

    def apply_import(
        self, preview: ImportPreview, decisions: dict[str, ConflictChoice]
    ) -> tuple[list[LayoutPreset], list[GlossaryEntry]]:
        _ = (preview, decisions)
        return list(self.presets), list(self.glossary)


class FakeStudioView:
    """In-memory StudioViewPort fake."""

    def __init__(self, hwnds: list[int] | None = None) -> None:
        self.hwnds = [101] if hwnds is None else hwnds
        self.state_events: list[tuple[SessionState, SafetyAlert | None]] = []
        self.mic_levels: list[float] = []
        self.cpu_lags: list[tuple[bool, int, int]] = []
        self.undo_states: list[bool] = []
        self.formatting_events: list[tuple[FormattingState, str | None]] = []

    def get_whitelisted_hwnds(self) -> list[int]:
        return list(self.hwnds)

    def on_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None:
        self.state_events.append((state, alert))

    def on_mic_level(self, rms: float) -> None:
        self.mic_levels.append(rms)

    def on_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None:
        self.cpu_lags.append((active, queue_depth, latency_ms))

    def on_undo_available(self, available: bool) -> None:
        self.undo_states.append(available)

    def on_formatting_changed(self, fmt: FormattingState, warning: str | None = None) -> None:
        self.formatting_events.append((fmt, warning))


class FakeDictationController:
    """In-memory DictationControllerPort fake."""

    def __init__(self, devices: list[str] | None = None) -> None:
        self.actions: list[str] = []
        self.commands: list[VoiceCommand] = []
        self.formatting_updates: list[FormattingState] = []
        self.applied_preset_ids: list[str] = []
        self.devices: list[str] = ["Fake USB Mic"] if devices is None else list(devices)
        self.selected_devices: list[str | None] = []
        self.state = SessionState.IDLE
        self.view: FakeStudioView | None = None

    def start_or_resume(self) -> None:
        self.actions.append("start_or_resume")
        self.state = SessionState.LISTENING
        if self.view is not None:
            self.view.on_session_state(self.state, None)

    def pause(self) -> None:
        self.actions.append("pause")
        self.state = SessionState.PAUSED
        if self.view is not None:
            self.view.on_session_state(
                self.state, SafetyAlert(level=AlertLevel.INFO, code="paused", message="Paused")
            )

    def stop(self) -> None:
        self.actions.append("stop")
        self.state = SessionState.STOPPED
        if self.view is not None:
            self.view.on_session_state(self.state, None)

    def list_input_devices(self) -> list[str]:
        return list(self.devices)

    def select_input_device(self, device_name: str | None) -> None:
        self.selected_devices.append(device_name)

    def trigger_command(self, cmd: VoiceCommand) -> None:
        self.commands.append(cmd)

    def undo_last_phrase(self) -> None:
        self.actions.append("undo_last_phrase")

    def update_formatting(self, fmt: FormattingState) -> None:
        self.formatting_updates.append(fmt)

    def apply_preset(self, preset_id: str) -> None:
        self.applied_preset_ids.append(preset_id)
