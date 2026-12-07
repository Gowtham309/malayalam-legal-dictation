"""Pytest-qt tests for StudioMainWindow, Win32 no-activate helper, and app bootstrap."""

import ctypes
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from src.app import main as app_main
from src.domain.constants import APP_DISPLAY_NAME, OFFLINE_BADGE_TEXT
from src.domain.enums import (
    AlertLevel,
    Alignment,
    EngineProfile,
    PauseReason,
    SessionState,
    VoiceCommand,
)
from src.domain.models import (
    AppSettings,
    BackupPayload,
    FormattingState,
    GlossaryEntry,
    LayoutPreset,
    SafetyAlert,
)
from src.domain.ports import ConfigStorePort, DictationControllerPort, StudioViewPort
from src.ui import win32_style
from src.ui.studio_window import StudioMainWindow
from src.ui.theme import STUDIO_QSS
from src.ui.widgets.formatting_bar import FormattingPanel, PresetGlossaryPanel
from src.ui.widgets.session_bar import LiveMicPanel, SessionHeaderWidget
from src.ui.widgets.toolbar_panel import CommandToolbarPanel
from tests.fakes_studio import FakeConfigStore, FakeDictationController

_FORBIDDEN_ONLINE_KEYWORDS = ("online", "cloud", "login", "sign in", "api key", "internet")
_SAMPLE_FONT_SIZE = 14.0
_SAMPLE_QUEUE_DEPTH = 3
_SAMPLE_LATENCY_MS = 3500
_MID_RMS = 0.65
_MID_PCT_TEXT = "65%"
_BASE_EX_STYLE = 0x00000008
_FAKE_HWND = 12345


def _build_window(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> StudioMainWindow:
    window = StudioMainWindow(fake_controller, fake_config_store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    return window


def test_studio_shell_displays_offline_badge_and_zero_online_controls(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """StudioMainWindow shows static Offline badge and contains zero online/login controls."""
    window = _build_window(qtbot, fake_config_store, fake_controller)

    assert isinstance(window, StudioViewPort)
    assert window.windowTitle() == APP_DISPLAY_NAME

    offline_badge = window.findChild(QLabel, "offline_badge")
    assert offline_badge is not None
    assert offline_badge.text() == OFFLINE_BADGE_TEXT

    for widget in window.findChildren(QWidget):
        if isinstance(widget, QPushButton | QLabel):
            lowered = widget.text().lower()
            for forbidden in _FORBIDDEN_ONLINE_KEYWORDS:
                if forbidden == "online":
                    assert "offline" in lowered or forbidden not in lowered
                else:
                    assert forbidden not in lowered


def test_studio_shell_lifecycle_controls_mic_and_cpu_lag(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """Lifecycle buttons route to controller and StudioViewPort updates status/mic/CPU badges."""
    window = _build_window(qtbot, fake_config_store, fake_controller)
    mic_panel = window.findChild(LiveMicPanel)
    header = window.findChild(SessionHeaderWidget)
    assert mic_panel is not None
    assert header is not None

    qtbot.mouseClick(mic_panel.start_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.actions[-1] == "start_or_resume"

    window.on_session_state(SessionState.LISTENING, None)
    qtbot.waitUntil(lambda: not mic_panel.start_btn.isEnabled())
    assert mic_panel.pause_btn.isEnabled()
    assert mic_panel.stop_btn.isEnabled()
    assert "Listening" in header.session_badge.text()
    assert not header.safety_banner.isVisible()

    qtbot.mouseClick(mic_panel.pause_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.actions[-1] == "pause"

    alert = SafetyAlert(
        level=AlertLevel.WARNING,
        code="focus_lost",
        message="Paused: switched away from MS Word",
        pause_reason=PauseReason.THIRD_PARTY_FOCUS,
    )
    window.on_session_state(SessionState.PAUSED, alert)
    qtbot.waitUntil(lambda: mic_panel.start_btn.text() == "Resume")
    assert header.safety_banner.isVisible()
    assert header.safety_banner.text() == alert.message

    qtbot.mouseClick(mic_panel.stop_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.actions[-1] == "stop"
    window.on_session_state(SessionState.STOPPED, None)
    qtbot.waitUntil(lambda: not mic_panel.stop_btn.isEnabled())
    assert not header.safety_banner.isVisible()

    window.on_mic_level(_MID_RMS)
    qtbot.waitUntil(lambda: mic_panel.mic_level_label.text() == _MID_PCT_TEXT)
    window.on_mic_level(2.0)
    qtbot.waitUntil(lambda: mic_panel.mic_level_label.text() == "100%")
    window.on_mic_level(-0.5)
    qtbot.waitUntil(lambda: mic_panel.mic_level_label.text() == "0%")

    window.on_cpu_lag(True, _SAMPLE_QUEUE_DEPTH, _SAMPLE_LATENCY_MS)
    qtbot.waitUntil(header.cpu_lag_badge.isVisible)
    assert str(_SAMPLE_QUEUE_DEPTH) in header.cpu_lag_badge.text()
    assert str(_SAMPLE_LATENCY_MS) in header.cpu_lag_badge.text()
    window.on_cpu_lag(False, 0, 0)
    qtbot.waitUntil(lambda: not header.cpu_lag_badge.isVisible())


def test_studio_shell_command_toolbar_and_undo(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """Toolbar buttons emit VoiceCommand and honor Undo availability state."""
    window = _build_window(qtbot, fake_config_store, fake_controller)
    toolbar = window.findChild(CommandToolbarPanel)
    assert toolbar is not None
    assert not toolbar.undo_btn.isEnabled()

    comma_btn = window.findChild(QPushButton, f"cmd_{VoiceCommand.COMMA.value}_button")
    heading_btn = window.findChild(QPushButton, f"cmd_{VoiceCommand.NUMBERED_HEADING.value}_button")
    assert comma_btn is not None
    assert heading_btn is not None

    qtbot.mouseClick(comma_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(heading_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.commands == [VoiceCommand.COMMA, VoiceCommand.NUMBERED_HEADING]

    window.on_undo_available(True)
    qtbot.waitUntil(toolbar.undo_btn.isEnabled)
    qtbot.mouseClick(toolbar.undo_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.actions[-1] == "undo_last_phrase"

    window.on_undo_available(False)
    qtbot.waitUntil(lambda: not toolbar.undo_btn.isEnabled())


def test_studio_shell_formatting_and_preset_controls(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """Formatting and Preset panels sync state, emit edits, and display warnings."""
    fake_config_store.warnings.append("Recovered default settings")
    window = _build_window(qtbot, fake_config_store, fake_controller)
    header = window.findChild(SessionHeaderWidget)
    fmt_panel = window.findChild(FormattingPanel)
    preset_panel = window.findChild(PresetGlossaryPanel)
    assert header is not None
    assert fmt_panel is not None
    assert preset_panel is not None
    assert header.safety_banner.text() == "Recovered default settings"

    custom_fmt = FormattingState(
        malayalam_font="AnjaliOldLipi",
        english_font="Garamond",
        font_size_pt=15.0,
        bold=True,
        italic=True,
        underline=True,
        alignment=Alignment.CENTER,
        heading_mode=True,
    )
    window.on_formatting_changed(custom_fmt, "Font fallback active")
    qtbot.waitUntil(lambda: fmt_panel.ml_font_combo.currentText() == "AnjaliOldLipi")
    assert fmt_panel.en_font_combo.currentText() == "Garamond"
    assert fmt_panel.size_combo.currentText() == "15 pt"
    assert fmt_panel.bold_btn.isChecked()
    assert fmt_panel.align_buttons[Alignment.CENTER].isChecked()
    assert header.safety_banner.text() == "Font fallback active"

    qtbot.mouseClick(fmt_panel.bold_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.formatting_updates[-1].bold is False

    qtbot.mouseClick(fmt_panel.align_buttons[Alignment.JUSTIFY], Qt.MouseButton.LeftButton)
    assert fake_controller.formatting_updates[-1].alignment is Alignment.JUSTIFY

    size_idx = fmt_panel.size_combo.findData(_SAMPLE_FONT_SIZE)
    fmt_panel.size_combo.setCurrentIndex(size_idx)
    assert fake_controller.formatting_updates[-1].font_size_pt == _SAMPLE_FONT_SIZE

    affidavit_idx = preset_panel.preset_combo.findData("builtin-affidavit")
    assert affidavit_idx >= 0
    preset_panel.preset_combo.setCurrentIndex(affidavit_idx)
    qtbot.mouseClick(preset_panel.apply_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.applied_preset_ids == ["builtin-affidavit"]

    preset_panel.set_presets([], "")
    assert preset_panel.preset_summary_label.text() == "No preset selected"

    mic_panel = window.findChild(LiveMicPanel)
    assert mic_panel is not None
    fast_idx = mic_panel.engine_profile_combo.findData(EngineProfile.FAST_LOW_RAM.value)
    assert fast_idx >= 0
    mic_panel.engine_profile_combo.setCurrentIndex(fast_idx)
    assert fake_config_store.settings.engine_profile == EngineProfile.FAST_LOW_RAM


def test_studio_shell_whitelisted_hwnds_includes_visible_top_level_popups(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """get_whitelisted_hwnds returns main window and visible top-level popups without duplicates."""
    window = _build_window(qtbot, fake_config_store, fake_controller)
    popup = QWidget(None, Qt.WindowType.Popup)
    qtbot.addWidget(popup)
    popup.show()
    qtbot.waitExposed(popup)

    hwnds = window.get_whitelisted_hwnds()
    assert int(window.winId()) in hwnds
    assert int(popup.winId()) in hwnds
    assert len(hwnds) == len(set(hwnds))


def test_win32_apply_noactivate_toolbar_guards_and_user32_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """apply_noactivate_toolbar safely skips offscreen/invalid HWNDs and sets WS_EX_NOACTIVATE."""
    win32_style.apply_noactivate_toolbar(0)
    win32_style.apply_noactivate_toolbar(_FAKE_HWND)

    calls: list[tuple[str, tuple[object, ...]]] = []

    def _fake_get_long(hwnd: object, idx: int) -> int:
        calls.append(("GetWindowLongPtrW", (hwnd.value, idx)))  # type: ignore[attr-defined]
        return _BASE_EX_STYLE

    def _fake_set_long(hwnd: object, idx: int, val: int) -> int:
        calls.append(("SetWindowLongPtrW", (hwnd.value, idx, val)))  # type: ignore[attr-defined]
        return val

    class _FakeUser32:
        def __init__(self, is_valid: int = 1) -> None:
            self._is_valid = is_valid
            self.GetWindowLongPtrW = _fake_get_long
            self.SetWindowLongPtrW = _fake_set_long
            self.GetWindowLongW = _fake_get_long
            self.SetWindowLongW = _fake_set_long

        def IsWindow(self, hwnd: object) -> int:  # noqa: N802
            calls.append(("IsWindow", (hwnd.value,)))  # type: ignore[attr-defined]
            return self._is_valid

        def SetWindowPos(self, *args: object) -> int:  # noqa: N802
            calls.append(("SetWindowPos", args))
            return 1

    fake_user32 = _FakeUser32()

    monkeypatch.setattr(win32_style, "_is_offscreen_qt", lambda: False)
    monkeypatch.setattr(win32_style.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_user32), raising=False)

    win32_style.apply_noactivate_toolbar(_FAKE_HWND, always_on_top=True)
    set_long_call = next(c for c in calls if c[0] == "SetWindowLongPtrW")
    assert set_long_call[1][2] == (_BASE_EX_STYLE | win32_style.WS_EX_NOACTIVATE)
    set_pos_call = next(c for c in calls if c[0] == "SetWindowPos")
    expected_top = ctypes.wintypes.HWND(win32_style.HWND_TOPMOST).value
    assert set_pos_call[1][1].value == expected_top  # type: ignore[attr-defined]

    calls.clear()
    win32_style.apply_noactivate_toolbar(_FAKE_HWND, always_on_top=False)
    set_pos_call = next(c for c in calls if c[0] == "SetWindowPos")
    expected_notop = ctypes.wintypes.HWND(win32_style.HWND_NOTOPMOST).value
    assert set_pos_call[1][1].value == expected_notop  # type: ignore[attr-defined]

    calls.clear()
    invalid_user32 = _FakeUser32(is_valid=0)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=invalid_user32), raising=False)
    win32_style.apply_noactivate_toolbar(_FAKE_HWND)
    assert [c[0] for c in calls] == ["IsWindow"]

    monkeypatch.setattr(ctypes, "windll", None, raising=False)
    win32_style.apply_noactivate_toolbar(_FAKE_HWND)


def test_app_bootstrap_store_controller_and_main(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Bootstrap store/controller and src.app.main launch StudioMainWindow cleanly."""
    store = app_main._BootstrapConfigStore()
    assert isinstance(store, ConfigStorePort)
    settings, presets, glossary, warnings = store.load_all()
    assert settings == AppSettings()
    assert presets
    assert glossary
    assert warnings == []

    custom_preset = LayoutPreset(
        id="custom-1",
        name="Custom",
        is_builtin=False,
        formatting=FormattingState(),
    )
    assert any(p.id == "custom-1" for p in store.upsert_preset(custom_preset))
    assert all(p.id != "custom-1" for p in store.delete_or_reset_preset("custom-1"))

    custom_term = GlossaryEntry(id="g-custom", canonical="Vakil", script="en", is_builtin=False)
    assert any(g.id == "g-custom" for g in store.upsert_glossary(custom_term))
    assert all(g.id != "g-custom" for g in store.delete_or_reset_glossary("g-custom"))
    store.export_backup(tmp_path / "b.json")
    preview = store.preview_import(tmp_path / "b.json")
    assert isinstance(preview.payload, BackupPayload)
    assert store.apply_import(preview, {})[0]
    assert app_main._load_json_list(tmp_path / "missing.json", LayoutPreset) == []

    controller = app_main._BootstrapController(store)
    assert isinstance(controller, DictationControllerPort)
    window = StudioMainWindow(controller, store)
    qtbot.addWidget(window)
    controller.attach_view(window)
    controller.start_or_resume()
    controller.pause()
    controller.trigger_command(VoiceCommand.FULL_STOP)
    controller.undo_last_phrase()
    controller.update_formatting(FormattingState(bold=True))
    controller.apply_preset("builtin-affidavit")
    controller.apply_preset("nonexistent-id")
    controller.stop()

    app = QApplication.instance()
    assert app is not None
    monkeypatch.setattr(app, "exec", lambda: 0)
    assert app_main.main() == 0
    assert app_main._load_studio_window_cls() is StudioMainWindow


def test_app_bootstrap_controller_input_device_selection() -> None:
    """_BootstrapController lists [] and persists input_device_name only outside LISTENING."""
    store = app_main._BootstrapConfigStore()
    controller = app_main._BootstrapController(store)
    assert controller.list_input_devices() == []
    controller.select_input_device("  USB Mic  ")
    assert store.load_all()[0].input_device_name == "USB Mic"
    controller.start_or_resume()
    controller.select_input_device("Other Mic")
    assert store.load_all()[0].input_device_name == "USB Mic"
    controller.stop()


def test_studio_shell_light_theme_palette_qss_and_unclipped_layout(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """Studio theme forces light QPalette, dark QSS text/popups, and unclipped button rows."""
    assert "QLabel { color: #111827; }" in STUDIO_QSS
    assert "QComboBox QAbstractItemView" in STUDIO_QSS
    assert "min-height: 24px;" in STUDIO_QSS

    window = _build_window(qtbot, fake_config_store, fake_controller)
    assert window.width() >= window.minimumSizeHint().width()
    assert window.height() >= window.minimumSizeHint().height()

    preset_panel = window.findChild(PresetGlossaryPanel)
    assert preset_panel is not None
    summary_pal = preset_panel.preset_summary_label.palette()
    assert summary_pal.color(QPalette.ColorRole.WindowText).name() == "#111827"

    for combo in window.findChildren(QComboBox):
        view_pal = combo.view().palette()
        assert view_pal.color(QPalette.ColorRole.Text).name() == "#111827"
        assert view_pal.color(QPalette.ColorRole.Base).name() == "#ffffff"

    for button in window.findChildren(QPushButton):
        if button.isVisible():
            assert button.height() >= button.minimumSizeHint().height()
