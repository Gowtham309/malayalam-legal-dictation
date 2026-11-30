"""Non-pausing punctuation, break, heading, and single-phrase undo toolbar."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from src.domain.enums import VoiceCommand
from src.ui.theme import init_panel, make_button, set_variant

_TOOLBAR_COLUMNS = 4

_COMMAND_SPECS: tuple[tuple[VoiceCommand, str, str, str], ...] = (
    (VoiceCommand.COMMA, ", Comma", "default", "Insert Comma (,)"),
    (VoiceCommand.FULL_STOP, ". Full Stop", "default", "Insert Full Stop (.)"),
    (VoiceCommand.QUESTION_MARK, "? Question", "default", "Insert Question Mark (?)"),
    (VoiceCommand.COLON, ": Colon", "default", "Insert Colon (:)"),
    (VoiceCommand.SEMICOLON, "; Semicolon", "default", "Insert Semicolon (;)"),
    (VoiceCommand.OPEN_BRACKET, "( Open", "default", "Insert Open Bracket (()"),
    (VoiceCommand.CLOSE_BRACKET, ") Close", "default", "Insert Close Bracket ())"),
    (VoiceCommand.NEW_LINE, "New Line", "secondary", "Insert New Line"),
    (VoiceCommand.NEW_PARAGRAPH, "New Paragraph", "secondary", "Insert New Paragraph"),
    (VoiceCommand.NUMBERED_HEADING, "Heading", "secondary", "Switch to Numbered Heading"),
    (VoiceCommand.BODY_TEXT, "Body Text", "secondary", "Switch to Body Text"),
)


class CommandToolbarPanel(QFrame):
    """Toolbar offering one-click command insertion and button-only phrase undo."""

    command_triggered = Signal(object)
    undo_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = init_panel(self, "2. Punctuation, Heading & Undo", "Click without pausing")

        grid = QGridLayout()
        grid.setSpacing(6)
        self.command_buttons: dict[VoiceCommand, QPushButton] = {}
        self._heading_btn: QPushButton | None = None
        for idx, (cmd, label, variant, tooltip) in enumerate(_COMMAND_SPECS):
            btn = make_button(label, f"cmd_{cmd.value}_button", variant)
            btn.setToolTip(tooltip)
            btn.setAccessibleName(tooltip)
            btn.clicked.connect(lambda _checked=False, c=cmd: self.command_triggered.emit(c))
            self.command_buttons[cmd] = btn
            if cmd is VoiceCommand.NUMBERED_HEADING:
                self._heading_btn = btn
            grid.addWidget(btn, idx // _TOOLBAR_COLUMNS, idx % _TOOLBAR_COLUMNS)
        layout.addLayout(grid)

        undo_row = QHBoxLayout()
        self.undo_btn = make_button("Undo last phrase", "undo_button", "primary")
        self.undo_btn.setToolTip("Delete only the single most recently inserted phrase")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self.undo_clicked.emit)
        undo_note = QLabel('Button-only undo · Spoken "undo" never deletes text')
        undo_note.setObjectName("muted_note")
        undo_note.setWordWrap(True)
        undo_row.addWidget(self.undo_btn)
        undo_row.addWidget(undo_note, 1)
        layout.addLayout(undo_row)

    def set_undo_available(self, available: bool) -> None:
        """Enable or disable the Undo last phrase button."""
        self.undo_btn.setEnabled(available)

    def set_heading_active(self, active: bool) -> None:
        """Highlight the Heading button when numbered heading mode is active."""
        if self._heading_btn is not None:
            set_variant(self._heading_btn, "primary" if active else "secondary")


ToolbarPanel = CommandToolbarPanel
