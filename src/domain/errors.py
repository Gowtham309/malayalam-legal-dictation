"""Domain-specific exception hierarchy carrying codes and safe user messages."""

from typing import ClassVar


class DomainError(Exception):
    """Base domain exception with a stable error code and safe UI message."""

    default_code: ClassVar[str] = "domain_error"

    def __init__(self, user_message: str, code: str | None = None) -> None:
        self.code = code or self.default_code
        self.user_message = user_message
        super().__init__(user_message)


class AudioError(DomainError):
    """Base exception for local microphone capture failures."""

    default_code: ClassVar[str] = "audio_error"


class MicUnavailableError(AudioError):
    """Raised when no usable input microphone is available or accessible."""

    default_code: ClassVar[str] = "mic_unavailable"


class MicDisconnectedError(AudioError):
    """Raised when the active input microphone unplugs or drops mid-session."""

    default_code: ClassVar[str] = "mic_disconnected"


class ModelLoadError(DomainError):
    """Raised when required local offline ASR or VAD model files are missing or invalid."""

    default_code: ClassVar[str] = "model_load_error"


class WordFocusError(DomainError):
    """Raised when desktop MS Word is missing, unfocused, or not ready for insertion."""

    default_code: ClassVar[str] = "word_focus_error"


class WordReadOnlyError(WordFocusError):
    """Raised when the target MS Word document is Read-Only or in Protected View."""

    default_code: ClassVar[str] = "word_read_only"


class WordDialogError(WordFocusError):
    """Raised when MS Word is blocked by an open modal dialog."""

    default_code: ClassVar[str] = "word_dialog"


class WordSelectionError(WordFocusError):
    """Raised when MS Word has an active non-collapsed selection instead of a caret."""

    default_code: ClassVar[str] = "word_selection_active"


class UndoConflictError(DomainError):
    """Raised when manual edits in Word conflict with the volatile undo reference."""

    default_code: ClassVar[str] = "undo_conflict"


class ValidationError(DomainError):
    """Raised when user-supplied preset or glossary data fails domain validation."""

    default_code: ClassVar[str] = "validation_error"


class StoreCorruptError(DomainError):
    """Raised when local configuration or glossary storage cannot be parsed cleanly."""

    default_code: ClassVar[str] = "store_corrupt"


class BackupError(DomainError):
    """Raised when exporting or importing a portable backup file fails."""

    default_code: ClassVar[str] = "backup_error"
