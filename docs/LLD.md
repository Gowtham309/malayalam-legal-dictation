# Low-level design — Malayalam Legal Dictation Studio

> Self-contained, stable-numbered LLD derived from [`docs/SPEC.md`](SPEC.md), [`docs/HLD.md`](HLD.md), [`docs/research.md`](research.md), and [`docs/scenarios.md`](scenarios.md).
> **Size cap**: Medium (`<= 400` lines). **Numbers are stable**: never renumber; mark removed sections `(removed)`.

## §0 Overview

### §0.1 Stack
| Layer | Choice | Why | Rejected alternative |
|---|---|---|---|
| Runtime & Packaging | Python `3.13.2` + `uv` + `PyInstaller --onedir` | Official `cp313` `win_amd64` wheels; instant launch without temp unpacking | `Nuitka --standalone` (slow MSVC builds) |
| Desktop UI (`M1`) | `PySide6` (`6.12.0`, LGPL-3.0) | HarfBuzz Malayalam shaping, `QFontDatabase`, `winId()` `WS_EX_NOACTIVATE` | `PyQt6` (GPL), `customtkinter` (weak Indic) |
| Coordinator (`M2`) | Pure Python + `pydantic` (`2.14.4`) + Qt signal bridge | Zero-I/O state machine, bounded RAM queue (`<=3`), clean port testing | Coupled GUI-thread callbacks |
| Audio & VAD (`M3`) | `sounddevice` (`0.5.6`) + `silero-vad` (`6.3`) ONNX | Direct RAM `numpy` PCM, `<1 ms` CPU VAD, unplug polling, no PyTorch | `PyAudio` (stale device list), `webrtcvad` |
| Speech Engine (`M4`) | **Strictly Offline-Only**: `faster-whisper` (`1.2.1`) + `ctranslate2` (`4.9.1`, `int8`) | Best ML+EN code-switching, `hotwords` + `initial_prompt`; no reliable ₹0 no-account online ASR exists | `SpeechRecognition` Google key (50 req/day, no SLA), `vosk` |
| Word Bridge (`M6`) | `pywin32` (`312`) COM + `ctypes.windll.user32` | Full `Font.NameBi`/`SizeBi`, `PageSetup`, `ListGalleries`, modal & range verification | `comtypes`, `pyautogui`+clipboard |
| Store (`M7`) | Local atomic JSON (`pydantic` `extra="forbid"`) | Zero text/audio stored; crash-safe `os.replace`; portable backup | SQLite (unneeded for `<1 MB` config) |

### §0.2 Folder structure
```
malayalam-legal-dictation/
├── pyproject.toml · uv.lock · .env.example · .secrets.baseline · .gitattributes
├── .github/workflows/ci.yml       # Windows CI: build_exe --dry-run + scripts/check.sh
├── packaging/
│   └── malayalam_legal_dictation.spec  # PyInstaller --onedir --noconsole spec
├── scripts/
│   ├── check.sh                   # Windows-safe quality/test gate
│   ├── fetch_models.py            # Build/setup-time offline Whisper model downloader
│   └── build_exe.py               # Windows PyInstaller bundle builder & --dry-run validator
├── assets/defaults/
│   ├── starter_presets.json       # Built-in Legal Petition, Affidavit, Court Notice
│   └── starter_glossary.json      # Built-in bilingual legal terms & directional aliases
├── src/
│   ├── domain/                    # §1 Shared models, enums, errors, ports, constants (FROZEN)
│   ├── ui/                        # §2 M1 StudioUI: studio_window.py, _studio_hwnds.py, _studio_layout.py, theme.py, win32_style.py, widgets/, dialogs/
│   ├── dictation/                 # §3 M2 DictationCoordinator: coordinator.py, pipeline.py, chunk_queue.py, config_sync.py, word_actions.py, alerts.py
│   ├── audio/                     # §4 M3 AudioCaptureVAD: capture.py, vad_segmenter.py, _backend.py
│   ├── asr/                       # §5 M4 OfflineWhisperEngine: whisper_engine.py, profile_catalog.py
│   ├── nlp/                       # §6 M5 TextGlossaryProcessor: command_parser.py, legal_normalizer.py, glossary_matcher.py, processor.py
│   ├── word/                      # §7 M6 WordBridge: focus_guard.py, formatting.py, com_client.py, com_bridge.py
│   ├── store/                     # §8 M7 ConfigGlossaryStore: atomic_io.py, validation.py, json_store.py, backup.py
│   └── app/                       # §9 Composition root & QThreads: container.py, _adapters.py, workers.py, _word_worker.py, main.py
└── tests/
    ├── conftest.py · fakes_pipeline.py · fakes_studio.py · test_smoke.py
    └── domain/ · ui/ · dictation/ · audio/ · asr/ · nlp/ · word/ · store/ · e2e/
```

### §0.3 Layer map and module dependencies
Dependencies point strictly inward toward `§1` (`src/domain/`). `§2`–`§8` never import each other and depend solely on `§1` Protocols/models; `§9` (`src/app/`) is the single composition root wiring concrete adapters.
```ini
[tool.importlinter]
root_package = "src"
[[tool.importlinter.contracts]]
name = "Inward layer hierarchy"
type = "layers"
layers = ["src.app", "src.ui : src.dictation : src.audio : src.asr : src.nlp : src.word : src.store", "src.domain"]
[[tool.importlinter.contracts]]
name = "Sibling modules independent"
type = "independence"
modules = ["src.ui", "src.dictation", "src.audio", "src.asr", "src.nlp", "src.word", "src.store"]
[[tool.importlinter.contracts]]
name = "UI isolated from OS audio, ASR, and Word COM"
type = "forbidden"
source_modules = ["src.ui"]
forbidden_modules = ["sounddevice", "faster_whisper", "ctranslate2", "win32com", "pythoncom"]
```

### §0.4 Packages
| Package | Version | Purpose | Alternative rejected |
|---|---|---|---|
| `PySide6` | `6.12.0` | Windows Qt6 GUI, HarfBuzz ML shaping, `QFontDatabase`, `winId()` | `PyQt6` (GPL), `customtkinter` |
| `faster-whisper` | `1.2.1` | Offline mixed ML+EN ASR (`int8`, `initial_prompt`, `hotwords`) | `sherpa-onnx` (weak code-switch) |
| `ctranslate2` | `4.9.1` | CPU `int8` Whisper execution (`cp313` wheel) | `openai-whisper` (PyTorch bloat) |
| `av` | `19.0.1` | PyAV runtime dependency required by `faster-whisper` | `ffmpeg-python` (external exe) |
| `sounddevice` | `0.5.6` | 16 kHz mono RAM PCM stream + dynamic device list | `PyAudio` (stale USB cache) |
| `silero-vad` | `6.3` | `<1 ms` neural VAD & pause segmentation | `webrtcvad-wheels` (noise-prone) |
| `onnxruntime` | `1.31.1` | CPU ONNX inference for `silero-vad` (zero PyTorch) | `torch` (~2 GB overhead) |
| `numpy` | `2.5.5` | In-RAM `float32` PCM arrays (`AudioChunk`) | Python `array` (no vector ops) |
| `pywin32` | `312` | Desktop MS Word COM (`win32com`, `pythoncom`, `win32gui`) | `comtypes` (more boilerplate) |
| `pydantic` / `pydantic-settings` | `2.14.4` / `2.16.3` | Strict JSON store/backup schema (`extra="forbid"`) & config | `marshmallow` / manual dicts |
| `pyinstaller` | `6.19.0` | `--onedir --noconsole` Windows distribution bundle | `Nuitka` (slow MSVC compiles) |
| `ruff` / `mypy` / `types-pywin32` | `0.17.4` / `2.4.1` / `312.0.0.20261104` | Lint/format/complexity (`C901<=10`) + strict typing | `flake8`+`black` / `pyright` |
| `import-linter` / `radon` | `2.17` / `6.0.1` | Layer contract checks + cyclomatic complexity gate | Custom AST scripts |
| `pytest` / `pytest-cov` / `pytest-qt` | `9.2.0` / `7.1.0` / `4.5.0` | Unit/E2E/Qt tests + `>=80%` coverage gate | `unittest` |
| `detect-secrets` | `1.5.0` | Pure-Python secret scanning in `scripts/check.sh` | `gitleaks` (extra Windows binary) |

### §0.5 Config and secrets
Zero secrets, zero accounts, zero network calls at runtime (`local_files_only=True`). `.env.example` documents optional path/debug overrides read via `AppEnvSettings(BaseSettings)`:
- `MLDS_DATA_DIR` (default `%LOCALAPPDATA%\MalayalamLegalDictation\data`)
- `MLDS_MODELS_DIR` (default `<exe_dir>\models`, fallback `%LOCALAPPDATA%\MalayalamLegalDictation\models`)
- `MLDS_LOG_LEVEL` (`INFO` default; **never** logs dictated text, audio, or `expected_text`)

### Frozen after the foundation
`pyproject.toml`, `uv.lock`, `.env.example`, `.secrets.baseline`, `.gitattributes`, `scripts/check.sh`, `src/domain/__init__.py`, `src/domain/enums.py`, `src/domain/models.py`, `src/domain/errors.py`, `src/domain/ports.py`, `src/domain/constants.py`, `assets/defaults/starter_presets.json`, `assets/defaults/starter_glossary.json`, `tests/conftest.py`.

---

## §1 Domain Models, Errors & Ports
- **Responsibility:** Own pure value objects, volatile RAM contracts, domain exceptions, and Protocols shared by `§2`–`§9`.
- **Path(s):** `src/domain/`
- **Depends on:** none (stdlib, `pydantic`, `numpy.typing` only).

### §1.1 Interfaces / signatures
```python
# src/domain/enums.py
class SessionState(StrEnum): IDLE = "idle"; LISTENING = "listening"; PAUSED = "paused"; STOPPED = "stopped"
class ScriptKind(StrEnum): MALAYALAM = "ml"; ENGLISH = "en"; PUNCTUATION = "punct"
class EngineProfile(StrEnum): BALANCED = "balanced"; FAST_LOW_RAM = "fast_low_ram"
class Alignment(StrEnum): LEFT = "left"; CENTER = "center"; RIGHT = "right"; JUSTIFY = "justify"
class ConflictChoice(StrEnum): UPDATE = "update"; SKIP = "skip"
class AlertLevel(StrEnum): INFO = "info"; WARNING = "warning"; ERROR = "error"
class VoiceCommand(StrEnum):
    COMMA = "comma"; FULL_STOP = "full_stop"; QUESTION_MARK = "question_mark"
    COLON = "colon"; SEMICOLON = "semicolon"; OPEN_BRACKET = "open_bracket"
    CLOSE_BRACKET = "close_bracket"; NEW_LINE = "new_line"; NEW_PARAGRAPH = "new_paragraph"
    NUMBERED_HEADING = "numbered_heading"; BODY_TEXT = "body_text"
class PauseReason(StrEnum):
    USER_CLICK = "user_click"; THIRD_PARTY_FOCUS = "third_party_focus"
    SECONDARY_WORD_WINDOW = "secondary_word_window"; WORD_CLOSED = "word_closed"
    WORD_MODAL_DIALOG = "word_modal_dialog"; WORD_READ_ONLY = "word_read_only"
    WORD_SELECTION_ACTIVE = "word_selection_active"; MIC_DISCONNECTED = "mic_disconnected"
    MIC_UNAVAILABLE = "mic_unavailable"

# src/domain/models.py (all Pydantic models use ConfigDict(extra="forbid", frozen=True))
@dataclass(frozen=True, slots=True)
class AudioChunk:
    pcm: NDArray[np.float32]; duration_ms: int; is_pause_isolated: bool; is_forced_split: bool; seq_id: int

@dataclass(frozen=True, slots=True)
class LastInsertionRef:
    doc_id: str; start_pos: int; end_pos: int; expected_text: str; has_trailing_toolbar: bool = False

class TextSpan(BaseModel): text: str; script: ScriptKind
class ProcessedOutput(BaseModel): spans: list[TextSpan]; commands: list[VoiceCommand]
class FormattingState(BaseModel):
    malayalam_font: str = "Noto Sans Malayalam"; english_font: str = "Times New Roman"
    font_size_pt: float = 12.0; bold: bool = False; italic: bool = False
    underline: bool = False; alignment: Alignment = Alignment.LEFT; heading_mode: bool = False
class LayoutPreset(BaseModel):
    id: str; name: str; is_builtin: bool = False; formatting: FormattingState
    margin_left_in: float = 1.5; margin_right_in: float = 1.0; margin_top_in: float = 1.0
    margin_bottom_in: float = 1.0; line_spacing: float = 1.5; heading_numbering_enabled: bool = True
class GlossaryEntry(BaseModel):
    id: str; canonical: str; spoken_variants: list[str] = Field(default_factory=list)
    script: Literal["ml", "en"]; is_builtin: bool = False
class BackupPayload(BaseModel):
    schema_version: Literal[1] = 1; exported_at_utc: str; presets: list[LayoutPreset]; glossary: list[GlossaryEntry]
class ImportConflict(BaseModel): key: str; kind: Literal["preset", "glossary"]; name: str; existing: str; incoming: str
class ImportPreview(BaseModel): payload: BackupPayload; new_presets: int; new_glossary: int; conflicts: list[ImportConflict]
class AppSettings(BaseModel):
    """Persisted local Studio preferences (PC-local only; excluded from BackupPayload)."""

    engine_profile: EngineProfile = EngineProfile.BALANCED; cpu_threads: int = 4
    active_preset_id: str = "builtin-legal-petition"; formatting: FormattingState = Field(default_factory=FormattingState)
    input_device_name: str | None = None  # None = "System Default"
class SafetyAlert(BaseModel): level: AlertLevel; code: str; message: str; pause_reason: PauseReason | None = None

# src/domain/ports.py (Protocols)
class AudioSourcePort(Protocol):
    def list_input_devices(self) -> list[str]: ...
    def select_input_device(self, device_name: str | None) -> None: ...
    def start(self, on_chunk: Callable[[AudioChunk], None], on_level: Callable[[float], None], on_error: Callable[[DomainError], None]) -> None: ...
    def stop_and_flush(self) -> AudioChunk | None: ...
    def discard_buffers(self) -> None: ...

class SpeechTranscriberPort(Protocol):
    def load_profile(self, profile: EngineProfile, cpu_threads: int) -> None: ...
    def update_bias(self, glossary: Sequence[GlossaryEntry]) -> None: ...
    def transcribe(self, chunk: AudioChunk) -> str: ...

class TextProcessorPort(Protocol):
    def set_glossary(self, entries: Sequence[GlossaryEntry]) -> None: ...
    def process(self, raw_text: str, is_pause_isolated: bool) -> ProcessedOutput: ...

class WordTargetPort(Protocol):
    def set_whitelisted_hwnds(self, hwnds: Sequence[int]) -> None: ...
    def lock_active_document(self) -> str: ...
    def check_guard(self) -> PauseReason | None: ...
    def insert_spans(self, spans: Sequence[TextSpan], fmt: FormattingState, *, attach_to_last: bool) -> LastInsertionRef | None: ...
    def insert_command(self, cmd: VoiceCommand, fmt: FormattingState, *, attach_to_last: bool) -> LastInsertionRef | None: ...
    def apply_layout_preset(self, preset: LayoutPreset) -> tuple[FormattingState, list[str]]: ...
    def undo_last_insertion(self) -> bool: ...
    def can_undo(self) -> bool: ...
    def clear_undo_ref(self) -> None: ...

class ConfigStorePort(Protocol):
    def load_all(self) -> tuple[AppSettings, list[LayoutPreset], list[GlossaryEntry], list[str]]: ...
    def save_settings(self, settings: AppSettings) -> None: ...
    def upsert_preset(self, preset: LayoutPreset) -> list[LayoutPreset]: ...
    def delete_or_reset_preset(self, preset_id: str) -> list[LayoutPreset]: ...
    def upsert_glossary(self, entry: GlossaryEntry) -> list[GlossaryEntry]: ...
    def delete_or_reset_glossary(self, entry_id: str) -> list[GlossaryEntry]: ...
    def export_backup(self, path: Path) -> None: ...
    def preview_import(self, path: Path) -> ImportPreview: ...
    def apply_import(self, preview: ImportPreview, decisions: dict[str, ConflictChoice]) -> tuple[list[LayoutPreset], list[GlossaryEntry]]: ...

class StudioViewPort(Protocol):
    def get_whitelisted_hwnds(self) -> list[int]: ...
    def on_session_state(self, state: SessionState, alert: SafetyAlert | None) -> None: ...
    def on_mic_level(self, rms: float) -> None: ...
    def on_cpu_lag(self, active: bool, queue_depth: int, latency_ms: int) -> None: ...
    def on_undo_available(self, available: bool) -> None: ...
    def on_formatting_changed(self, fmt: FormattingState, warning: str | None = None) -> None: ...

class DictationControllerPort(Protocol):
    def start_or_resume(self) -> None: ...
    def pause(self) -> None: ...
    def stop(self) -> None: ...
    def list_input_devices(self) -> list[str]: ...
    def select_input_device(self, device_name: str | None) -> None: ...
    def trigger_command(self, cmd: VoiceCommand) -> None: ...
    def undo_last_phrase(self) -> None: ...
    def update_formatting(self, fmt: FormattingState) -> None: ...
    def apply_preset(self, preset_id: str) -> None: ...
```
### §1.5 Errors and edge cases
- `DomainError(Exception)` subclasses (`code`, `user_message`): `AudioError`, `MicUnavailableError`, `MicDisconnectedError`, `ModelLoadError`, `WordFocusError`, `WordReadOnlyError`, `WordDialogError`, `WordSelectionError`, `UndoConflictError`, `ValidationError`, `StoreCorruptError`, `BackupError`.
- `AppSettings.input_device_name` normalizes blank/whitespace strings to `None` (`"System Default"`). Missing/unplugged explicit `input_device_name` raises `MicUnavailableError` naming the unavailable device (never silently falls back to another mic).

---

## §2 M1 · Studio UI & Non-Pausing Toolbar
- **Responsibility:** Render the non-activating compact Windows Studio shell, toolbar equivalents for all starter commands, font/preset/glossary/backup dialogs, and safety banners.
- **Path(s):** `src/ui/` (`studio_window.py`, `_studio_hwnds.py`, `_studio_layout.py`, `theme.py`, `win32_style.py`, `widgets/{session_bar,_session_parts,toolbar_panel,formatting_bar}.py`, `dialogs/{_common,_preset_form,presets_dialog,glossary_dialog,backup_dialog}.py`)
- **Depends on:** `§1` (`models`, `enums`, `errors`, `ports`).

### §2.1 Interfaces / signatures
```python
# src/ui/win32_style.py
def apply_noactivate_toolbar(hwnd: int, always_on_top: bool = True) -> None: ... # WS_EX_NOACTIVATE (0x08000000)

# src/ui/studio_window.py, _studio_hwnds.py, _studio_layout.py, widgets/{_session_parts,session_bar}.py, dialogs/backup_dialog.py
class LiveMicPanel(QFrame):  # _session_parts.py & SessionBar: input_device_combo + refresh_devices_btn + engine_profile_combo
    # set_input_devices(devices, selected_name), set_selected_input_device(name), set_engine_profile(profile);
    # emits input_device_changed(object) [str | None], refresh_devices_clicked, engine_profile_changed(object); disables selectors while LISTENING
class StudioMainWindow(QMainWindow):  # implements StudioViewPort; delegates layout/device/profile helpers to _studio_layout.py
    def __init__(self, controller: DictationControllerPort, store: ConfigStorePort, parent: QWidget | None = None, *, on_open_backup: Callable[[QWidget], None] | None = None) -> None: ...
    def get_whitelisted_hwnds(self) -> list[int]: ...  # _collect_whitelisted_hwnds + _PopupHwndFilter; shared theme.unique_fonts()
class BackupDialog(QDialog):  # backup_dialog.py: emits backup_imported(presets, glossary); Update All / Skip / Review Individually
```
### §2.2 Contracts
| Control / Signal | Action | Target Port Call | Notes / Errors |
|---|---|---|---|
| Mic `Start` / `Pause` / `Stop` | Lifecycle click | `controller.start_or_resume/pause/stop()` | Shows banner on `WordFocusError` / `MicUnavailableError` |
| `Input Microphone` + `Refresh` | Select mic or refresh OS list | `controller.list_input_devices()` / `select_input_device(name)` | `"System Default"` (`None`), OS mics, or `"{name} (Unavailable)"`; locked while `LISTENING`; popup whitelisted |
| `Speech Engine` selector | Persist profile & reload ASR | `persist_engine_profile()` -> `store.save_settings()` + `controller.reload_config()` | `Fast · Live CPU (~1.3s)` (`small`) / `Balanced · Accurate (~5.5s)` (`large-v3-turbo-ct2`); locked while `LISTENING`; popup whitelisted |
| Punctuation & Heading buttons | `Comma`, `.`, `?`, `:`, `;`, `(`, `)`, `NL`, `NP`, `Heading`/`Body` | `controller.trigger_command(cmd)` | `WS_EX_NOACTIVATE` + `studio_hwnd` keeps dictation `LISTENING` |
| `Undo last phrase` | Single-phrase delete | `controller.undo_last_phrase()` | Disabled when `can_undo=False`; alerts on `UndoConflictError` |
| Font / Style / Preset pickers | `QFontDatabase(Malayalam)`, EN font, size, B/I/U/align | `controller.update_formatting(fmt)` / `apply_preset(id)` | Unicode filtering via `theme.unique_fonts()`; zero online controls |
| Backup Export / Import | `BackupDialog` via `on_open_backup` hook | `store.export_backup` / `preview_import` / `apply_import` | `Update All Existing`, `Skip Conflicts`, `Review Individually`; inline `BackupError` banner |
### §2.5 Errors and edge cases
- `QComboBox` popups steal temporary activation without `WS_EX_NOACTIVATE`; `_PopupHwndFilter` (`weakref` + `QTimer.singleShot(0)`) coalesces visible top-level HWNDs via `get_whitelisted_hwnds()` so dropdowns (including `input_device_combo` and `engine_profile_combo`) never pause dictation.
- `input_device_combo` and `engine_profile_combo` both use `Qt.FocusPolicy.NoFocus`. `studio_window.py` (`233` lines) delegates panel/chrome/device/profile helpers (`build_studio_panels`, `setup_studio_chrome`, `sync_and_track_devices`, `apply_input_device_selection`, `persist_engine_profile`, `refresh_store_and_devices`) to `_studio_layout.py`; `_apply_session_state` preserves `_last_mic_warning` across `IDLE` refreshes and `_alert_seq` guards `_on_input_device_changed`.
- Always displays static `"Offline · Local CPU"` badge; zero network controls.

---

## §3 M2 · Dictation Session Coordinator
- **Responsibility:** Own session state machine (`Idle`/`Listening`/`Paused`/`Stopped`), bounded RAM chunk queue (`max=3`), CPU-lag detection, safety pause transitions, and command/span routing.
- **Path(s):** `src/dictation/` (`coordinator.py`, `pipeline.py`, `chunk_queue.py`, `config_sync.py`, `word_actions.py`, `alerts.py`)
- **Depends on:** `§1` (`ports`, `models`, `enums`, `errors`, `constants`).

### §3.1 Interfaces / signatures
```python
class DictationCoordinator:  # implements DictationControllerPort; delegates to ChunkPipeline, ConfigFormattingSync, WordActionHandler
    def __init__(
        self, audio: AudioSourcePort, asr: SpeechTranscriberPort, nlp: TextProcessorPort,
        word: WordTargetPort, store: ConfigStorePort, view: StudioViewPort, *, clock: Callable[[], float] = time.monotonic,
    ) -> None: ...
    def on_audio_chunk(self, chunk: AudioChunk) -> None: ...       # BoundedChunkQueue (max=3)
    def poll_word_guard(self) -> None: ...                         # triggered every 150ms while LISTENING
    def process_next_chunk(self) -> bool: ...                      # AsrWorker drain -> ChunkPipeline (ASR -> NLP -> Word)
    def process_queued_chunk(self, chunk: AudioChunk) -> None: ... # single-chunk ASR -> NLP -> Word
    def list_input_devices(self) -> list[str]: ...                 # delegates to AudioSourcePort.list_input_devices()
    def select_input_device(self, device_name: str | None) -> None: ... # persists AppSettings.input_device_name + syncs AudioSourcePort
```
### §3.4 Key sequence (state transitions)
`IDLE` --(`start_or_resume`, `reload_config()` syncs `input_device_name` -> `audio.select_input_device()`, `word.lock_active_document()` ok)--> `LISTENING` --(`poll_word_guard` returns `PauseReason` or `MicDisconnectedError`)--> `PAUSED` (preserves `LastInsertionRef`). `LISTENING`/`PAUSED` --(`stop`: `audio.stop_and_flush()`, drain queue, `word.clear_undo_ref()`)--> `STOPPED`. *(CR-1 mic flow: `.results/CR-1/cr1-mic-flow.mmd`.)*
### §3.5 Errors and edge cases
- **Queue cap (`<= 3`):** If `BoundedChunkQueue.depth >= 3` (`CHUNK_QUEUE_MAX_SIZE`) under CPU spike, drops incoming chunk and marks CPU-lag badge active (`view.on_cpu_lag(True, 3, ms)`); never spills audio to disk. Clears lag badge once latency `< 3200 ms` and queue `<= 1`.
- **Graceful vs unsafe pause flush:** `USER_CLICK`/mic pause calls `audio.stop_and_flush()` and drains guarded chunks into Word keeping `LastInsertionRef`; unsafe Word pauses (`UNSAFE_WORD_PAUSE_REASONS`) clear queue & `audio.discard_buffers()`; `stop()` flushes then clears buffers and `LastInsertionRef`.
- **Mic switching while `LISTENING`:** `select_input_device()` refuses changes while `LISTENING` with a warning banner; otherwise `ConfigFormattingSync.update_input_device()` saves `AppSettings.input_device_name` and updates `AudioSourcePort`.

---

## §4 M3 · Audio Capture & Pause/VAD Segmenter
- **Responsibility:** Capture 16 kHz mono PCM strictly in RAM, gate extended silence, segment 2–3s phrases (with 4.5–5.5s max split), tag pause-isolated chunks, and detect mic unplug.
- **Path(s):** `src/audio/` (`capture.py`, `vad_segmenter.py`, `_backend.py`)
- **Depends on:** `§1` (`AudioChunk`, `AudioSourcePort`, `MicUnavailableError`, `MicDisconnectedError`).

### §4.1 Interfaces / signatures
```python
class VadSegmenter:  # paired with SileroOnnxVadRunner (OnnxVadRunner, CPUExecutionProvider)
    def __init__(self, vad_model: OnnxVadRunner, sample_rate: int = 16000) -> None: ...
    def feed_frame(self, frame_512: NDArray[np.float32]) -> AudioChunk | None: ...
    def flush(self) -> AudioChunk | None: ...
    def reset(self) -> None: ...

class SoundDeviceAudioSource:  # implements AudioSourcePort via _backend.py PortAudio helpers
    def __init__(self, segmenter: VadSegmenter, device_index: int | None = None, *, device_name: str | None = None, sd_backend: SoundDeviceBackend | None = None) -> None: ...
    def select_input_device(self, device_name: str | None) -> None: ...
    def check_device_alive(self) -> bool: ...  # polls PortAudio every 500ms on mlds-mic-alive-poll thread
```
### §4.5 Errors and edge cases
- **Device enumeration & name resolution (`US-06`):** `list_input_device_names()` returns deduplicated OS input device names in order. `select_input_device(name)` stores `None` (`"System Default"`) or target name; at `start()`, `_backend.resolve_input_device()` resolves non-empty `device_name` to a PortAudio input index (preferring default host API when duplicated) and records `(active_device_index, active_device_name)` for `check_device_alive()`. Missing/unplugged selected mic raises `MicUnavailableError` naming the unavailable device without silently falling back to another mic.
- **40s silence (`S-06`):** `VadSegmenter` keeps only `250 ms` pre-roll circular buffer when Silero prob `< 0.50`; emits zero chunks during silence.
- **Pause isolation (`S-05`):** Sets `is_pause_isolated = True` iff pre-speech silence `>= 350 ms` AND post-speech silence `>= 400 ms` AND speech duration `<= 1800 ms` (so `"limitation period"` never isolates `"period"`).
- **15s unbroken speech (`S-06`):** After `2800 ms`, splits on first low-energy dip (`prob < 0.35`); hard splits at lowest-RMS frame in `[4500, 5500] ms` with `is_forced_split=True`.
- **Unplug (`S-06`):** `PortAudioError`, stream status flags, or `check_device_alive() == False` triggers `on_error(MicDisconnectedError(...))`.

---

## §5 M4 · Speech Engine (Strictly Offline-Only CPU ASR)
- **Responsibility:** Transcribe in-RAM `AudioChunk` PCM offline using `faster-whisper` (`ctranslate2` `int8`) with glossary biasing and zero network calls.
- **Path(s):** `src/asr/` (`whisper_engine.py`, `profile_catalog.py`)
- **Depends on:** `§1` (`SpeechTranscriberPort`, `AudioChunk`, `EngineProfile`, `GlossaryEntry`, `ModelLoadError`).

### §5.1 Interfaces / signatures
```python
@dataclass(frozen=True, slots=True)
class ModelProfileSpec: profile: EngineProfile; dirname: str; beam_size: int; ram_hint_gb: float; model_id: str = ""; compute_type: str = "int8"; prompt_version: str = ...; initial_prompt: str = ...

class OfflineWhisperEngine:  # implements SpeechTranscriberPort (variation point)
    def __init__(self, models_dir: Path, model_factory: WhisperModelFactory | None = None) -> None: ...
    def load_profile(self, profile: EngineProfile, cpu_threads: int = 4) -> None: ...
    def update_bias(self, glossary: Sequence[GlossaryEntry]) -> None: ...
    def transcribe(self, chunk: AudioChunk) -> str: ...
```
### §5.5 Errors and edge cases
- **Strictly offline (`US-03`):** Validates local files (`find_missing_model_files`) and always passes `local_files_only=True` to `WhisperModel`; missing/corrupt local weights raise `ModelLoadError` (never fetches from Hugging Face at runtime).
- **Biasing & deterministic decoding:** `_fit_hotwords_to_budget()` trims trailing `hotwords` (`_MAX_PROMPT_HOTWORDS_TOKENS = 180`) so prompt + hotwords fit Whisper's 448-token decoder budget (falling back in `_decode_segments()` to `initial_prompt=None, hotwords=None` on `448`/`position encodings` `RuntimeError`). `_run_transcribe()` passes `language="ml"`, `beam_size=spec.beam_size`, `temperature=0.0`, `vad_filter=False`, `condition_on_previous_text=False`, `prefix=None`, `without_timestamps=True`, `suppress_blank=True`, `no_speech_threshold=0.6`, `log_prob_threshold=-1.0`, `compression_ratio_threshold=2.2`, `repetition_penalty=1.15`, `no_repeat_ngram_size=3`, and `max_new_tokens=96` (`_MAX_NEW_TOKENS`), then filters segments via `_is_valid_segment()` (`no_speech_prob < 0.7`, `compression_ratio <= 2.4`, `avg_logprob >= -1.2`) and `_sanitize_transcript_text()` (NFC + Malayalam/ASCII/legal symbol filter).
- **Pinned profiles:** `PROFILE_CATALOG` pins `BALANCED` (`large-v3-turbo-ct2`, `int8`, `beam_size=1`) and `FAST_LOW_RAM` (`small`, `int8`, `beam_size=2`) with `LEGAL_INITIAL_PROMPT` (`v1.0.0`); deterministic eval in `tests/asr/` and integrated eval/soak in `tests/e2e/test_m2_readiness.py`.

---

## §6 M5 · Command Parser, Legal Normalizer & Glossary
- **Responsibility:** Parse pause-isolated commands (blocking voice undo), normalize legal numbers/units/INR/citations, apply longest-match-first stem-safe glossary aliases, and tag ML/EN script spans.
- **Path(s):** `src/nlp/` (`command_parser.py`, `legal_normalizer.py`, `glossary_matcher.py`, `processor.py`)
- **Depends on:** `§1` (`TextProcessorPort`, `GlossaryEntry`, `ProcessedOutput`, `TextSpan`, `VoiceCommand`).

### §6.1 Interfaces / signatures
```python
def parse_isolated_command(text: str, is_pause_isolated: bool) -> VoiceCommand | None: ...
def normalize_legal_text(text: str) -> str: ...  # fractions, cents/Ares, INR 2,50,000/-, O.S. No. 142/2026
class GlossaryMatcher:
    def rebuild(self, entries: Sequence[GlossaryEntry]) -> None: ...
    def apply(self, text: str) -> str: ...
class TextGlossaryProcessor:  # implements TextProcessorPort
    def __init__(self, initial_entries: Sequence[GlossaryEntry] = ()) -> None: ...
    def set_glossary(self, entries: Sequence[GlossaryEntry]) -> None: ...
    def process(self, raw_text: str, is_pause_isolated: bool) -> ProcessedOutput: ...
```
### §6.5 Errors and edge cases
- **NFC & Voice-Undo block:** Normalizes Whisper text to Unicode `NFC`. `parse_isolated_command` matches exact stripped token only when `is_pause_isolated=True`; `"undo"` is absent from `VoiceCommand` so spoken `"undo"` never deletes text (`S-03`).
- **Inflection safety (`S-09`):** `GlossaryMatcher` sorts variants longest-first, applies trailing boundary on English/non-ML targets and leading-boundary `(?<![\u0D00-\u0D7FA-Za-z0-9_\u200C\u200D])` for Malayalam stems so `"ഹർജ്ജിയിൽ"` -> `"ഹർജിയിൽ"` while `"ഹർജി"` leaves `"ഹർജിയിൽ"` / `"ഹർജിക്കാരൻ"` intact.

---

## §7 M6 · MS Word Focus Guard & Formatting Bridge
- **Responsibility:** Lock active editable Word doc, whitelist `studio_hwnd`, pause on focus loss/modals/Read-Only/selections, type mixed-script Unicode runs, apply forward-only presets, and verify single in-RAM Undo.
- **Path(s):** `src/word/` (`focus_guard.py`, `formatting.py`, `com_client.py`, `com_bridge.py`)
- **Depends on:** `§1` (`WordTargetPort`, `LastInsertionRef`, `FormattingState`, `LayoutPreset`, `PauseReason`, `errors`).

### §7.1 Interfaces / signatures
```python
class Win32FocusGuard:  # wraps Win32Backend / CtypesWin32Backend
    def check(self, word_hwnd: int, word_pid: int, whitelisted: set[int]) -> PauseReason | None: ...

class WordComBridge:  # implements WordTargetPort via WordComClient / PyWin32WordComClient (STA thread)
    def __init__(self, guard: Win32FocusGuard, installed_ml_fonts: set[str], installed_en_fonts: set[str], com_client: WordComClient | None = None) -> None: ...
    # implements all WordTargetPort methods (§1.1); delegates font/margin logic to formatting.py
```
### §7.4 Key sequence (Insert + Toolbar + Undo)
```mermaid
sequenceDiagram
    participant C as §3 Coordinator
    participant W as §7 WordComBridge
    participant D as MS Word COM
    C->>W: insert_spans(spans, fmt, attach_to_last=False)
    W->>D: check_guard() + verify Selection.Start == Selection.End
    W->>D: Range.Text = span; Font.NameBi / Font.Name; collapse Selection
    W-->>C: LastInsertionRef(doc_id, start, end, expected_text)
    C->>W: insert_command(FULL_STOP, fmt, attach_to_last=True)
    W->>D: verify Range == expected_text -> append "." -> extend LastInsertionRef
    C->>W: undo_last_insertion()
    W->>D: verify Range == expected_text & cursor == end -> Range.Delete()
```
### §7.5 Errors and edge cases
- **Complex-script fonts:** Sets `Range.Font.NameBi`/`SizeBi`/`BoldBi` on `ScriptKind.MALAYALAM` and `Name`/`Size`/`Bold` on `ENGLISH`. Missing font (`"Meera"`, `"Rachana"`) falls back to `Noto Sans Malayalam` -> `Nirmala UI` (`Times New Roman` -> `Calibri`) with non-blocking warning (`S-08`).
- **Modal / Protected View / Selection (`S-04`):** `not IsWindowEnabled(word_hwnd)`, `GetGUIThreadInfo` flags, `#32770` popup on `word_pid`, or `MODAL_HRESULTS` (`RPC_E_CALL_REJECTED` / `RPC_E_SERVERCALL_RETRYLATER`) triggers `WORD_MODAL_DIALOG`; `ProtectedViewWindows` or `ReadOnly` triggers `WORD_READ_ONLY`; `Selection.Start != Selection.End` triggers `WORD_SELECTION_ACTIVE`.
- **Manual-edit Undo guard (`S-03`):** If `doc.Range(start, end).Text != expected_text` or cursor moved away, raises `UndoConflictError` (`"Use Word Ctrl+Z"`) and clears `LastInsertionRef` without deleting.
- **Forward-only presets (`S-07`):** Configures `PageSetup` margins at section level and applies line spacing/font/numbering strictly from `Selection.Range` forward, preserving existing cause-titles.

---

## §8 M7 · Local Config, Presets & Backup Store
- **Responsibility:** Persist presets and glossary locally via atomic writes, recover defaults on startup corruption, validate/normalize keys, and export/import portable JSON backups with batch conflict preview.
- **Path(s):** `src/store/` (`atomic_io.py`, `validation.py`, `json_store.py`, `backup.py`)
- **Depends on:** `§1` (`ConfigStorePort`, `models`, `errors`).

### §8.3 Data / schema owned (Zero dictated text or audio ever stored)
```mermaid
erDiagram
    STUDIO_STORE ||--|| APP_SETTINGS : contains
    STUDIO_STORE ||--o{ LAYOUT_PRESET : persists
    STUDIO_STORE ||--o{ GLOSSARY_ENTRY : persists
    APP_SETTINGS {
        string engine_profile
        string input_device_name "nullable, PC-local"
        string active_preset_id
    }
    LAYOUT_PRESET {
        string id PK
        string name UK
        bool is_builtin
        float margin_left_in
        float line_spacing
        string malayalam_font
    }
    GLOSSARY_ENTRY {
        string id PK
        string normalized_key UK
        string canonical
        string[] spoken_variants
        string script
        bool is_builtin
    }
```
### §8.1 Interfaces / signatures
```python
# src/store/atomic_io.py, validation.py, json_store.py
def atomic_write_json(path: Path, data: BaseModel) -> None: ... # write tmp -> fsync -> os.replace; cleanup_temp_files()
def normalize_key(value: str) -> str: ...                        # NFC + re.sub(r"[.\s]+", "", ...).casefold()
class JsonConfigGlossaryStore:  # implements ConfigStorePort (studio_store.json, PersistedStore schema_version=2)
    def __init__(self, data_dir: Path, defaults_dir: Path) -> None: ...

# src/store/backup.py
@dataclass(frozen=True, slots=True)
class DefaultIdSets: presets: AbstractSet[str] = frozenset(); glossary: AbstractSet[str] = frozenset()
def cleanup_temp_files(target_path: Path) -> None: ...           # scoped to .{target_path.name}.*.tmp in parent dir
def export_backup_file(path: Path, presets: Sequence[LayoutPreset], glossary: Sequence[GlossaryEntry]) -> None: ...
def read_and_validate_backup(path: Path) -> BackupPayload: ...   # BackupPayload(extra="forbid") + uniqueness checks
def build_import_preview(payload: BackupPayload, existing_presets: Sequence[LayoutPreset], existing_glossary: Sequence[GlossaryEntry]) -> ImportPreview: ...
def merge_backup_items(preview: ImportPreview, decisions: dict[str, ConflictChoice], existing_presets: Sequence[LayoutPreset], existing_glossary: Sequence[GlossaryEntry], default_ids: DefaultIdSets | None = None) -> tuple[list[LayoutPreset], list[GlossaryEntry]]: ...
```
### §8.5 Errors and edge cases
- **Corruption & migration (`S-13`):** `parse_and_migrate_store()` upgrades v0/v1 schemas to `v2`; invalid JSON/schema on `load_all()` loads `assets/defaults/*.json`, writes clean store, and returns warning string. `AppSettings.input_device_name` defaults to `None` (`"System Default"`), remaining backwards-compatible with existing `v2` `studio_store.json` files and excluded from `BackupPayload` (`legal-studio-backup.json`).
- **Duplicates, blanks & built-in reset (`S-09`):** Blank/control-char inputs or matching `normalize_key` (`"CrPC"` == `"crpc"`, `"I.A."` == `"IA"`) raise `ValidationError` without overwriting; resetting a built-in validates its default name/key against remaining items to block custom collisions.
- **USB / Corrupt backup (`S-11`):** `export_backup_file` atomically writes `BackupPayload` (`schema_version=1`, presets & glossary only), removes scoped `.{name}.*.tmp` files via `backup.cleanup_temp_files` on `OSError`, and raises `BackupError`. `read_and_validate_backup` + `build_import_preview` reject corrupt/extra-field JSON cleanly leaving local state intact; `merge_backup_items` resolves collisions using `ConflictChoice` and preserves `is_builtin` only for known `DefaultIdSets` IDs.

---

## §9 App Composition Root & Threading
- **Responsibility:** Initialize UTF-8, logging, high-DPI Qt app, `QThread` workers (`AudioWorker`, `AsrWorker`, STA `WordComWorker` / `StaWordProxy`), wire `§2`–`§8` + default `BackupDialog` in `AppContainer`, and package Windows `--onedir --noconsole` builds.
- **Path(s):** `src/app/` (`container.py`, `_adapters.py`, `workers.py`, `_word_worker.py`, `main.py`), `packaging/malayalam_legal_dictation.spec`, `scripts/build_exe.py`
- **Depends on:** `§1`–`§8` (concrete composition root).

### §9.1 Interfaces / signatures
```python
class WordComWorker(QObject): ...  # _word_worker.py: _StaComThread runs CoInitialize/CoUninitialize; StaWordProxy marshals WordTargetPort
class AsrWorker(QObject): ...      # workers.py: queued ASR/NLP drain; paired with AudioWorker & SessionTimerController (150ms QTimer)
class _CachedAsrAdapter: ...       # _adapters.py: caches (profile, cpu_threads) load + _UnavailableAudioSource (no-op select_input_device) / _ViewProxy / _WhitelistRelay
# AudioWorker (workers.py) forwards list_input_devices() and select_input_device(device_name) to inner source; _BootstrapController (main.py) implements both for shell smoke tests
def _make_default_backup_opener(p: _ResolvedPorts, coordinator: DictationCoordinator, view_ref: list[StudioViewPort]) -> Callable[[QWidget], None]: ...
def _apply_backup_import(p: _ResolvedPorts, coordinator: DictationCoordinator, target_view: object, presets: list[LayoutPreset], glossary: list[GlossaryEntry]) -> None: ...
def build_container(env: AppEnvSettings | None = None, *, backup_opener: Callable[[QWidget], None] | None = None, factories: AppFactories | None = None) -> AppContainer: ...
def main() -> int: ...             # src/app/main.py: sets PYTHONUTF8=1, PassThrough high-DPI QApplication, deterministic container.shutdown()
# scripts/build_exe.py + packaging/malayalam_legal_dictation.spec: build_parser(), main(argv) -> --onedir --noconsole, --dry-run, optional --include-models
```

---

## Needs the owner's approval

| # | Decision | Kind | Options | Recommended | Why | For the owner (plain words) | If wrong |
|---|---|---|---|---|---|---|---|
| 1 | Online speech mode | `trade-off` | A) **Strictly Offline-Only** (no online toggle/warning UI); B) Unofficial Google Web Speech fallback | **A** | Zero reliable ₹0 no-account online ASR exists (`research.md #3`: unofficial key caps at ~50 phrases/day, breaks privacy) | Dictation runs 100% on your PC with zero internet needed, zero accounts, and no broken online button | Adding an online service later only requires plugging one new speech adapter into the existing interface (~1 day, zero UI rewrite if added later) |
| 2 | Offline CPU speech engine | `trade-off` | A) **`faster-whisper` (`1.2.1`) + `ctranslate2` (`4.9.1`, `int8`)** (`large-v3-turbo` default + `small` 8GB fallback); B) `sherpa-onnx` (`indic-conformer`) | **A** | Best mixed Malayalam + English legal code-switching via `initial_prompt` and `hotwords` | Gives the best accuracy when mixing Malayalam sentences with English legal terms on a normal laptop without a graphics card | Switching speech engines later only touches one isolated speech module (~1–2 days) |
| 3 | Microphone & pause VAD | `trade-off` | A) **`sounddevice` (`0.5.6`) + `silero-vad` (`6.3`) ONNX**; B) `PyAudio` + `webrtcvad-wheels` | **A** | Accurate office-noise gating, `<1 ms` CPU VAD, reliable USB unplug detection | Filters out ceiling-fan noise, spots brief command pauses accurately, and pauses cleanly if your headset mic comes loose | Swapping audio capture/VAD affects only the audio module (~1 day) |
| 4 | Desktop UI toolkit | `trade-off` | A) **`PySide6` (`6.12.0`, LGPL-3.0)**; B) `PyQt6` (GPL) or `customtkinter` | **A** | Native HarfBuzz Malayalam conjunct rendering, system font list, non-activating toolbar support | Malayalam letters render cleanly and clicking toolbar buttons never steals typing focus from MS Word | Rewriting the UI framework later requires rebuilding the Studio window screens (~3–5 days) |
| 5 | MS Word integration | `trade-off` | A) **`pywin32` (`312`) COM + Win32 `ctypes` focus/dialog guard**; B) `comtypes` or clipboard paste | **A** | Sets Complex-Script Malayalam fonts (`Font.NameBi`), protects Read-Only/dialogs, preserves clipboard | Types directly at your Word cursor with separate Malayalam/English fonts, never overwrites your clipboard, and pauses on Word dialogs | Replacing Word integration is isolated to one bridge module (~2 days) |
| 6 | Windows app packaging | `trade-off` | A) **`PyInstaller --onedir --noconsole`** (`6.19.0`) + local model folder; B) `Nuitka --standalone` | **A** | Fast startup (no temp unpacking of large speech libraries), simple build on Windows | Starts quickly as a single Windows app folder with the offline speech model bundled locally | Switching packager affects only the build script, zero app code change (~0.5 day) |
| 7 | Runtime & package tool | `toolkit` | A) **Python `3.13.2` + `uv`**; B) Python `3.12` + `pip` | **A** | Verified Windows `cp313` wheels across the entire stack and fast reproducible lockfile | Standard modern Windows runtime tools with zero licensing cost | Pinning to Python 3.12 is a one-line config change (~15 mins) |
| 8 | Schema & audio libraries | `toolkit` | A) **`pydantic` (`2.14.4`), `pydantic-settings` (`2.16.3`), `numpy` (`2.5.5`), `av` (`19.0.1`)**; B) Manual dicts | **A** | Strict corruption-proof backup validation and zero-copy RAM audio buffers | Protects your saved presets and glossary from corrupt backup files | Isolated internal choice (~0.5 day) |
| 9 | Lint, type & test suite | `toolkit` | A) **`ruff`, `mypy`, `types-pywin32`, `import-linter`, `radon`, `pytest`, `pytest-cov`, `pytest-qt`, `detect-secrets`**; B) `flake8`/`black` | **A** | Enforces strict typing, layer boundaries, complexity caps, and `>=80%` coverage automatically | Automated safety checks catch bugs before any update reaches your PC | Dev-only check tools; zero impact on end users (~0.5 day) |
| 10 | CR-1 Mic Selection Contracts (`US-06`) | `interface` | A) **Additive `AppSettings.input_device_name: str \| None = None` + `AudioSourcePort.select_input_device(name)` + `DictationControllerPort.{list_input_devices, select_input_device}`** (zero new packages); B) New dedicated mic-selection Port | **A** | Preserves existing `v2` `studio_store.json` & `BackupPayload` (`schema_version=1`), respects UI/audio layer isolation, and adds zero new dependencies | Lets you pick and remember a USB/headset mic on this PC without changing your portable backups or adding any new software | Changing these method names later touches only internal adapters (~1–2 hours) |

## Changes since last milestone
| Milestone | Section | Change | Why | Ref |
|---|---|---|---|---|
| M1 | §0.2, §2–§4, §7, §9 | Split internal/private helper modules (`audio/_backend.py`, `word/com_client.py`, `dictation/{alerts,chunk_queue,config_sync,pipeline,word_actions}.py`, `ui/_studio_hwnds.py`, `ui/widgets/_session_parts.py`, `ui/dialogs/{_common,_preset_form}.py`, `app/{_word_worker,_adapters}.py`) | Keep modules focused, testable, and within strict complexity/statement caps | T-01..T-08 |
| M1 | §2 | Added `_PopupHwndFilter` (`weakref` + `shiboken6.isValid` + `QTimer.singleShot(0)` coalescing) and `StudioMainWindow(..., *, on_open_backup=None)` hook | Prevent mid-teardown child access while syncing popup HWNDs and keeping `BackupDialog` hook ready for M2 | T-01, T-05, T-08 |
| M1 | §2 | Shared Unicode font filtering (`is_unicode_font_name`, `unique_fonts`, `ensure_combo_text`) and offscreen font loading in `src/ui/theme.py` | Filter legacy `ML-TT`/`FML-` fonts consistently across `FormattingPanel` and `PresetsDialog` (`_preset_form.py`) | T-05, T-06 |
| M1 | §3 | Split coordinator helpers and discarded queued/buffered audio on `UNSAFE_WORD_PAUSE_REASONS` (`pause()` drains only safe/user pauses) | Prevent buffered audio from draining into an unfocused, modal, Read-Only, or closed Word window | T-07 |
| M1 | §5, §6 | Pinned `PROFILE_CATALOG` (`v1.0.0` prompt, `find_missing_model_files`) and added ZWNJ/ZWJ (`\u200C\u200D`) to `GlossaryMatcher` boundary chars | Validate local weights strictly offline and preserve Malayalam conjunct/chillu inflections | T-03, T-04 |
| M1 | §7 | Isolated `pywin32` COM calls into `PyWin32WordComClient` (`com_client.py`) and added `RPC_E_SERVERCALL_RETRYLATER` to `MODAL_HRESULTS` | Enable pure-Python `WordComClient` tests and pause cleanly on Word server-busy modal rejections | T-05 |
| M1 | §8 | Upgraded `PersistedStore` to `schema_version=2` (`parse_and_migrate_store`), enforced built-in reset collision validation, and kept `backup.py`/`backup_dialog.py` deferred | Migrate v0/v1 stores cleanly, block built-in reset collisions with custom entries, and keep backup scoped to M2 `T-09` | T-06 |
| M1 | §9 | Added `_CachedAsrAdapter`, `_UnavailableAudioSource`, `_ViewProxy`, `_WhitelistRelay`, and `AppFactories` in `src/app/`; deferred single-instance mutex | Prevent duplicate Whisper startup loads, survive missing local models/VAD safely, and wire deterministic shutdown | T-01, T-08 |
| M2 | §2, §8 | Added `src/store/backup.py` (`export_backup_file`, `read_and_validate_backup`, `build_import_preview`, `merge_backup_items`, `DefaultIdSets`, scoped `cleanup_temp_files`) and `src/ui/dialogs/backup_dialog.py` (`BackupDialog`) | Deliver second-PC portable preset/glossary transfer with atomic USB error cleanup, strict `BackupPayload` checks, and `Update All`/`Skip`/`Review` conflict handling | T-09 |
| M2 | §0.2, §9 | Wired default `BackupDialog` + `_apply_backup_import` in `src/app/container.py` (`_make_default_backup_opener`); added `packaging/malayalam_legal_dictation.spec` and `scripts/build_exe.py` (keeping `models/` external without an empty dist placeholder) | Refresh ASR `update_bias`, NLP `set_glossary`, and UI presets immediately after import, and ship Windows `--onedir --noconsole` builds cleanly | T-10 |
| Handover | §0.2, §2–§7, §9 | Added `.github/workflows/ci.yml`; hardened `whisper_engine.py` (`_decode_segments`, `OSError` -> `ModelLoadError`), `vad_segmenter.py` (`_seed_pre_roll`, `flush()` RNN reset), `capture.py` teardown, `legal_normalizer.py` citations/chains, `com_bridge.py` (`_check_snapshot_guard`, `_is_last_ref_intact`, `_build_insertion_ref`), `focus_guard.py` (`_configure_user32`), `com_client.py` modal propagation, `config_sync.py`/`coordinator.py` callbacks, `_word_worker.py` cleanup, and `_studio_hwnds.py` `shiboken6.isValid` | Resolve M1/M2 minor review findings, eliminate `WordComBridge` class-length/ctypes gaps, and automate Windows CI verification (`scripts/build_exe.py --dry-run` + `scripts/check.sh`) | Handover |
| Post-handover | §2, §5 | Enforced deterministic Whisper decoding (`_fit_hotwords_to_budget`, `_run_transcribe` `temperature=0.0`/`without_timestamps=True`/`repetition_penalty=1.15`/`no_repeat_ngram_size=3`/`max_new_tokens=96`, `_is_valid_segment`, `_sanitize_transcript_text`) and added `Speech Engine` profile selector (`LiveMicPanel.engine_profile_combo`, `persist_engine_profile`) | Prevent Whisper hallucinations/repetitions/448-token overflows and let users switch between `Fast · Live CPU (~1.3s)` and `Balanced · Accurate (~5.5s)` directly in Studio | post-handover |
| M3 (CR-1) | §0.2, §1–§4, §8, §9 | Added `AppSettings.input_device_name` (`None` = `"System Default"`), `AudioSourcePort.select_input_device`, `DictationControllerPort.{list_input_devices, select_input_device}`, name-based PortAudio resolution in `src/audio/`, `src/ui/_studio_layout.py` helper split, `AudioWorker` forwarding, and `Input Microphone` selector + `Refresh` in `LiveMicPanel` | Enable `US-06` per-PC microphone selection, local persistence (excluded from `BackupPayload`), `LISTENING` lock, explicit `MicUnavailableError` alerts, and keep `studio_window.py` under 300 lines | T-11 |
