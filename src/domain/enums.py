"""Domain enumerations shared across all Studio layers."""

from enum import StrEnum


class SessionState(StrEnum):
    """Lifecycle states of a live dictation session."""

    IDLE = "idle"
    LISTENING = "listening"
    PAUSED = "paused"
    STOPPED = "stopped"


class ScriptKind(StrEnum):
    """Script classification for rendered MS Word runs."""

    MALAYALAM = "ml"
    ENGLISH = "en"
    PUNCTUATION = "punct"


class EngineProfile(StrEnum):
    """Supported offline faster-whisper CPU execution profiles."""

    BALANCED = "balanced"
    FAST_LOW_RAM = "fast_low_ram"


class Alignment(StrEnum):
    """Paragraph alignment options mirrored in MS Word."""

    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"
    JUSTIFY = "justify"


class ConflictChoice(StrEnum):
    """User resolution choice during backup import conflicts."""

    UPDATE = "update"
    SKIP = "skip"


class AlertLevel(StrEnum):
    """Severity level for non-blocking Studio safety banners."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class VoiceCommand(StrEnum):
    """Supported punctuation, break, and heading commands (no undo)."""

    COMMA = "comma"
    FULL_STOP = "full_stop"
    QUESTION_MARK = "question_mark"
    COLON = "colon"
    SEMICOLON = "semicolon"
    OPEN_BRACKET = "open_bracket"
    CLOSE_BRACKET = "close_bracket"
    NEW_LINE = "new_line"
    NEW_PARAGRAPH = "new_paragraph"
    NUMBERED_HEADING = "numbered_heading"
    BODY_TEXT = "body_text"


class PauseReason(StrEnum):
    """Explicit safety or user reasons why dictation paused."""

    USER_CLICK = "user_click"
    THIRD_PARTY_FOCUS = "third_party_focus"
    SECONDARY_WORD_WINDOW = "secondary_word_window"
    WORD_CLOSED = "word_closed"
    WORD_MODAL_DIALOG = "word_modal_dialog"
    WORD_READ_ONLY = "word_read_only"
    WORD_SELECTION_ACTIVE = "word_selection_active"
    MIC_DISCONNECTED = "mic_disconnected"
    MIC_UNAVAILABLE = "mic_unavailable"
