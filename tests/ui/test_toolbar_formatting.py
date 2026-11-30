"""Pytest-qt tests for ToolbarPanel, FormattingBar, and PresetGlossaryPanel (S-02, S-07)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QPushButton
from pytestqt.qtbot import QtBot

from src.domain.enums import Alignment, SessionState, VoiceCommand
from src.domain.models import FormattingState, GlossaryEntry, LayoutPreset
from src.ui.studio_window import StudioMainWindow
from src.ui.widgets.formatting_bar import FormattingBar, PresetGlossaryPanel
from src.ui.widgets.toolbar_panel import ToolbarPanel
from tests.fakes_studio import FakeConfigStore, FakeDictationController

_EXPECTED_COMMAND_COUNT = 11
_SIZE_13_PT = 13.0
_SIZE_16_PT = 16.0
_GLOSSARY_COUNT = 3


def test_toolbar_panel_exposes_all_11_starter_commands_and_undo(qtbot: QtBot) -> None:
    """ToolbarPanel exposes clickable controls for all 11 VoiceCommands plus Undo last phrase."""
    panel = ToolbarPanel()
    qtbot.addWidget(panel)
    panel.show()

    assert set(panel.command_buttons) == set(VoiceCommand)
    assert len(panel.command_buttons) == _EXPECTED_COMMAND_COUNT
    assert panel.undo_btn.text() == "Undo last phrase"
    assert not panel.undo_btn.isEnabled()

    emitted: list[VoiceCommand] = []
    panel.command_triggered.connect(emitted.append)
    for cmd in VoiceCommand:
        btn = panel.findChild(QPushButton, f"cmd_{cmd.value}_button")
        assert btn is not None
        assert btn.focusPolicy() == Qt.FocusPolicy.NoFocus
        qtbot.mouseClick(btn, Qt.MouseButton.LeftButton)

    assert emitted == list(VoiceCommand)

    undo_clicks: list[bool] = []
    panel.undo_clicked.connect(lambda: undo_clicks.append(True))
    panel.set_undo_available(True)
    assert panel.undo_btn.isEnabled()
    qtbot.mouseClick(panel.undo_btn, Qt.MouseButton.LeftButton)
    assert undo_clicks == [True]

    panel.set_heading_active(True)
    assert panel.command_buttons[VoiceCommand.NUMBERED_HEADING].property("variant") == "primary"
    panel.set_heading_active(False)
    assert panel.command_buttons[VoiceCommand.NUMBERED_HEADING].property("variant") == "secondary"


def test_formatting_bar_filters_legacy_fonts_and_emits_style_changes(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FormattingBar queries QFontDatabase, drops legacy non-Unicode fonts, and emits edits."""
    monkeypatch.setattr(
        QFontDatabase,
        "families",
        staticmethod(
            lambda system=QFontDatabase.WritingSystem.Any: (
                ["ML-TTKarthika", "FML-Indulekha", "AnjaliOldLipi", "Meera"]
                if system == QFontDatabase.WritingSystem.Malayalam
                else ["Times New Roman", "Calibri", "Garamond"]
            )
        ),
    )

    bar = FormattingBar()
    qtbot.addWidget(bar)
    bar.show()

    ml_items = [bar.ml_font_combo.itemText(i) for i in range(bar.ml_font_combo.count())]
    assert "AnjaliOldLipi" in ml_items
    assert "Meera" in ml_items
    assert "ML-TTKarthika" not in ml_items
    assert "FML-Indulekha" not in ml_items
    assert bar.ml_font_combo.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert bar.en_font_combo.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert bar.size_combo.focusPolicy() == Qt.FocusPolicy.NoFocus

    emitted: list[FormattingState] = []
    bar.formatting_changed.connect(emitted.append)

    # Syncing via apply_formatting must not emit formatting_changed
    bar.apply_formatting(FormattingState(malayalam_font="Meera", font_size_pt=_SIZE_16_PT))
    assert emitted == []

    # User changes font, size, B/I/U, and alignment
    bar.ml_font_combo.setCurrentText("AnjaliOldLipi")
    assert emitted[-1].malayalam_font == "AnjaliOldLipi"

    bar.en_font_combo.setCurrentText("Garamond")
    assert emitted[-1].english_font == "Garamond"

    size_idx = bar.size_combo.findData(_SIZE_13_PT)
    assert size_idx >= 0
    bar.size_combo.setCurrentIndex(size_idx)
    assert emitted[-1].font_size_pt == _SIZE_13_PT

    qtbot.mouseClick(bar.bold_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(bar.italic_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(bar.underline_btn, Qt.MouseButton.LeftButton)
    assert emitted[-1].bold is True
    assert emitted[-1].italic is True
    assert emitted[-1].underline is True

    qtbot.mouseClick(bar.align_buttons[Alignment.CENTER], Qt.MouseButton.LeftButton)
    assert emitted[-1].alignment is Alignment.CENTER


def test_preset_glossary_panel_displays_summary_and_emits_apply(
    qtbot: QtBot,
    starter_presets: list[LayoutPreset],
    starter_glossary: list[GlossaryEntry],
) -> None:
    """PresetGlossaryPanel populates presets and glossary and emits selected preset ID."""
    panel = PresetGlossaryPanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.set_presets(starter_presets, "builtin-legal-petition")
    panel.set_glossary(starter_glossary[:_GLOSSARY_COUNT])
    assert "Legal Petition" in panel.preset_summary_label.text()
    assert f"{_GLOSSARY_COUNT} legal terms" in panel.glossary_summary_label.text()

    applied: list[str] = []
    panel.apply_preset_requested.connect(applied.append)
    court_idx = panel.preset_combo.findData("builtin-court-notice")
    assert court_idx >= 0
    panel.preset_combo.setCurrentIndex(court_idx)
    qtbot.mouseClick(panel.apply_btn, Qt.MouseButton.LeftButton)
    assert applied == ["builtin-court-notice"]


def test_s02_toolbar_panel_all_11_commands_and_bold_during_listening(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """S-02: Clicking all 11 starter commands and Bold keeps Studio LISTENING and whitelisted."""
    window = StudioMainWindow(fake_controller, fake_config_store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    fake_controller.start_or_resume()
    window.on_session_state(SessionState.LISTENING, None)
    assert int(window.winId()) in window.get_whitelisted_hwnds()

    toolbar = window.findChild(ToolbarPanel)
    fmt_bar = window.findChild(FormattingBar)
    assert toolbar is not None
    assert fmt_bar is not None

    for cmd in VoiceCommand:
        qtbot.mouseClick(toolbar.command_buttons[cmd], Qt.MouseButton.LeftButton)
    qtbot.mouseClick(fmt_bar.bold_btn, Qt.MouseButton.LeftButton)

    assert fake_controller.commands == list(VoiceCommand)
    assert fake_controller.formatting_updates[-1].bold is True
    assert fake_controller.state is SessionState.LISTENING


def test_s07_formatting_bar_font_switch_and_legal_petition_preset(
    qtbot: QtBot,
    fake_config_store: FakeConfigStore,
    fake_controller: FakeDictationController,
) -> None:
    """S-07: Selecting Rachana 13pt and applying Legal Petition preset routes to controller."""
    window = StudioMainWindow(fake_controller, fake_config_store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    fmt_bar = window.findChild(FormattingBar)
    preset_panel = window.findChild(PresetGlossaryPanel)
    assert fmt_bar is not None
    assert preset_panel is not None

    fmt_bar.ml_font_combo.setCurrentText("Rachana")
    size_idx = fmt_bar.size_combo.findData(_SIZE_13_PT)
    assert size_idx >= 0
    fmt_bar.size_combo.setCurrentIndex(size_idx)
    assert fake_controller.formatting_updates[-1].malayalam_font == "Rachana"
    assert fake_controller.formatting_updates[-1].font_size_pt == _SIZE_13_PT

    petition_idx = preset_panel.preset_combo.findData("builtin-legal-petition")
    assert petition_idx >= 0
    preset_panel.preset_combo.setCurrentIndex(petition_idx)
    qtbot.mouseClick(preset_panel.apply_btn, Qt.MouseButton.LeftButton)
    assert fake_controller.applied_preset_ids == ["builtin-legal-petition"]
