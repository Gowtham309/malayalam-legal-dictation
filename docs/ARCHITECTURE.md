# Architecture (as built) — Malayalam Legal Dictation Studio

> Final, as-built description written at handover by the architect, from the code, not
> from the original plan. Deviations from the plan are listed in §7.

## 1. What it is
Malayalam Legal Dictation Studio is a strictly offline Windows 10/11 desktop application that captures live 16 kHz microphone audio in RAM, transcribes mixed Malayalam and English legal speech on CPU via `faster-whisper` (`int8`), normalizes citations/currency/glossary aliases, and types Unicode runs directly into an already-open desktop Microsoft Word document. A Win32 focus/modal guard and non-activating Qt toolbar (`WS_EX_NOACTIVATE`) prevent stray typing outside Word while writing zero dictated text, transcripts, or audio to disk or logs.

## 2. System diagram
```mermaid
flowchart LR
    LAWYER["Lawyer (Voice and Mouse)"]
    MIC["Windows Mic (16 kHz PCM)"]
    MODELS["Local models Dir (large-v3-turbo-ct2 or small)"]
    STOREFILE["studio_store.json and legal-studio-backup.json"]
    WORDAPP["Desktop MS Word (OpusApp COM)"]

    subgraph APP["Dictation Studio Process (src/app/container.py)"]
        UI["src/ui (StudioMainWindow, Widgets, Dialogs)"]
        APPW["src/app (AudioWorker, AsrWorker, WordComWorker, SessionTimerController)"]
        DICT["src/dictation (DictationCoordinator, ChunkPipeline, BoundedChunkQueue)"]
        AUD["src/audio (SoundDeviceAudioSource, VadSegmenter, SileroOnnxVadRunner)"]
        ASR["src/asr (OfflineWhisperEngine, PROFILE_CATALOG)"]
        NLP["src/nlp (TextGlossaryProcessor, GlossaryMatcher, legal_normalizer, command_parser)"]
        WRD["src/word (WordComBridge, Win32FocusGuard, PyWin32WordComClient)"]
        STR["src/store (JsonConfigGlossaryStore, backup.py, validation.py, atomic_io.py)"]
        DOM["src/domain (Ports, Models, Enums, Errors, Constants)"]
    end

    LAWYER --> UI
    MIC --> AUD
    AUD --> APPW
    APPW --> DICT
    UI --> DICT
    DICT --> UI
    DICT --> ASR
    MODELS --> ASR
    DICT --> NLP
    DICT --> WRD
    APPW --> WRD
    WRD --> WORDAPP
    UI --> STR
    STR --> STOREFILE
    STR --> DICT
    UI -. "Ports" .-> DOM
    DICT -. "Ports" .-> DOM
    AUD -. "Ports" .-> DOM
    ASR -. "Ports" .-> DOM
    NLP -. "Ports" .-> DOM
    WRD -. "Ports" .-> DOM
    STR -. "Ports" .-> DOM
```

## 3. Components
| Component | Path | Responsibility | Depends on |
|---|---|---|---|
| Domain Contracts | `src/domain/` (`src/domain/enums.py`, `src/domain/models.py`, `src/domain/errors.py`, `src/domain/ports.py`, `src/domain/constants.py`) | Pure Pydantic v2 strict models (`extra="forbid"`, `frozen=True`), RAM dataclasses (`AudioChunk`, `LastInsertionRef`), 7 `Protocol` ports, `DomainError` hierarchy, constants; zero I/O | `pydantic`, `pydantic-settings`, `numpy` |
| Studio UI & Toolbar | `src/ui/` (`src/ui/studio_window.py`, `src/ui/_studio_hwnds.py`, `src/ui/_studio_layout.py`, `src/ui/theme.py`, `src/ui/win32_style.py`, `src/ui/widgets/`, `src/ui/dialogs/`) | Non-activating (`WS_EX_NOACTIVATE`) compact desktop shell (`StudioMainWindow`), static `Offline · Local CPU` badge, `Input Microphone` + `Refresh` and `Speech Engine` selectors (`LiveMicPanel`, locked while `LISTENING`), 11 toolbar command buttons + `"Undo last phrase"`, Unicode font/preset pickers, modal CRUD/backup dialogs, `_PopupHwndFilter` HWND sync | `src/domain/`, `PySide6`, `shiboken6`, `ctypes` |
| Dictation Coordinator | `src/dictation/` (`src/dictation/coordinator.py`, `src/dictation/pipeline.py`, `src/dictation/chunk_queue.py`, `src/dictation/config_sync.py`, `src/dictation/word_actions.py`, `src/dictation/alerts.py`) | Session state machine (`IDLE`, `LISTENING`, `PAUSED`, `STOPPED`), 150 ms Word guard polling, bounded RAM queue (`CHUNK_QUEUE_MAX_SIZE` = 3), CPU-lag detection (`< 3200 ms`), `pause()`/`stop()` flushes, per-PC mic selection (`list_input_devices()`, `select_input_device()`), `ConfigFormattingSync` reload of `input_device_name` & `engine_profile`, structured telemetry without text/audio | `src/domain/` |
| Audio & Silero VAD | `src/audio/` (`src/audio/capture.py`, `src/audio/vad_segmenter.py`, `src/audio/_backend.py`) | 16 kHz mono `float32` PortAudio stream (`SoundDeviceAudioSource`), `list_input_device_names()` & name-based `resolve_input_device()` (`MicUnavailableError` without silent fallback), 500 ms `mlds-mic-alive-poll` unplug monitor (`check_device_present()`), ONNX `SileroOnnxVadRunner`, `VadSegmenter` (250 ms pre-roll, 2800–5500 ms adaptive/hard splits, 350 ms pre / 400 ms post / 1800 ms max pause isolation) | `src/domain/`, `sounddevice`, `onnxruntime`, `silero_vad`, `numpy` |
| Offline CPU ASR | `src/asr/` (`src/asr/whisper_engine.py`, `src/asr/profile_catalog.py`) | Strictly offline `faster-whisper` (`ctranslate2` `int8`) inference (`local_files_only=True`), pinned `BALANCED` (`large-v3-turbo-ct2`) and `FAST_LOW_RAM` (`small`) profiles, versioned `LEGAL_INITIAL_PROMPT` (`1.0.0`), `_fit_hotwords_to_budget()` (`180`-token budget + `448`-token fallback), deterministic decoding (`temperature=0.0`, `without_timestamps=True`, `suppress_blank=True`, `repetition_penalty=1.15`, `no_repeat_ngram_size=3`, `max_new_tokens=96`), `_is_valid_segment()`, `_sanitize_transcript_text()` | `src/domain/`, `faster_whisper`, `numpy` |
| NLP & Legal Glossary | `src/nlp/` (`src/nlp/processor.py`, `src/nlp/command_parser.py`, `src/nlp/legal_normalizer.py`, `src/nlp/glossary_matcher.py`) | Pause-isolated `VoiceCommand` matching (blocking spoken `"undo"`), longest-first stem-safe `GlossaryMatcher` (ZWNJ/ZWJ aware), deterministic fractions/land-units/INR/dates/citations normalizer, `ScriptKind` span splitter | `src/domain/` |
| MS Word COM & Focus Bridge | `src/word/` (`src/word/com_bridge.py`, `src/word/com_client.py`, `src/word/focus_guard.py`, `src/word/formatting.py`) | Single editable doc locking (`lock_active_document()`), Win32 `Win32FocusGuard` (third-party focus, secondary Word window, modal `#32770` / `GetGUIThreadInfo` / `MODAL_HRESULTS`, Read-Only/Protected View, active selection), complex-script vs Latin runs, forward-only presets, range-verified single `LastInsertionRef` Undo | `src/domain/`, `pywin32`, `ctypes` |
| Local Store & Backup | `src/store/` (`src/store/json_store.py`, `src/store/atomic_io.py`, `src/store/validation.py`, `src/store/backup.py`) | Crash-safe *studio_store.json* (`PersistedStore` schema v2, v0/v1 migration, corruption recovery from `assets/defaults/*.json`), NFC/dot/space-insensitive key uniqueness, portable `BackupPayload` (schema v1) export/import with `DefaultIdSets` and conflict preview | `src/domain/`, `pydantic` |
| Composition Root & Workers | `src/app/` (`src/app/main.py`, `src/app/container.py`, `src/app/_adapters.py`, `src/app/workers.py`, `src/app/_word_worker.py`), `scripts/build_exe.py`, `scripts/fetch_models.py`, `packaging/malayalam_legal_dictation.spec` | `build_container()` wiring all 7 ports, `AsrWorker` `QThread`, `AudioWorker` (forwarding `list_input_devices()` / `select_input_device()`), dedicated STA COM `WordComWorker`/`StaWordProxy`, 150 ms `SessionTimerController`, `_CachedAsrAdapter`, `_UnavailableAudioSource`, default `BackupDialog` refresh, PyInstaller `--onedir --noconsole` packaging | `src/domain/`, `src/ui/`, `src/dictation/`, `src/audio/`, `src/asr/`, `src/nlp/`, `src/word/`, `src/store/`, `PySide6`, `pythoncom` |

## 4. Key flows (as implemented)

### Live Dictation into MS Word
```mermaid
sequenceDiagram
    participant Mic as sounddevice Stream
    participant Audio as SoundDeviceAudioSource and VadSegmenter
    participant Worker as AudioWorker and AsrWorker
    participant Coord as DictationCoordinator and ChunkPipeline
    participant ASR as OfflineWhisperEngine
    participant NLP as TextGlossaryProcessor
    participant STA as StaWordProxy and WordComWorker
    participant Word as WordComBridge and MS Word COM
    participant UI as StudioMainWindow

    Mic->>Audio: _audio_callback(indata)
    Audio->>Audio: feed_mono_into_segmenter() -> VadSegmenter.feed_frame()
    Audio-->>Worker: on_chunk(AudioChunk)
    Worker->>Coord: DictationCoordinator.on_audio_chunk() -> BoundedChunkQueue.enqueue()
    Worker->>Worker: AsrWorker.notify_chunk_available() -> _drain_queue()
    Worker->>Coord: process_next_chunk() -> ChunkPipeline._run_chunk()
    Coord->>ASR: _CachedAsrAdapter.transcribe() -> _decode_segments() -> _run_transcribe()
    ASR-->>Coord: Filtered & sanitized NFC raw_text
    Coord->>NLP: TextGlossaryProcessor.process(raw_text, is_pause_isolated)
    NLP-->>Coord: ProcessedOutput(spans, commands)
    Coord->>STA: StaWordProxy.insert_spans() -> WordComWorker.invoke()
    STA->>Word: WordComBridge.insert_spans() -> Win32FocusGuard.check()
    Word->>Word: PyWin32WordComClient.insert_text_run() + _record_ref()
    Word-->>Coord: LastInsertionRef
    Coord-->>UI: _ViewProxy.on_undo_available() -> StudioMainWindow._undo_available_sig
```
Files involved, in order: `src/audio/capture.py` → `src/audio/_backend.py` → `src/audio/vad_segmenter.py` → `src/app/workers.py` → `src/dictation/coordinator.py` → `src/dictation/pipeline.py` → `src/dictation/chunk_queue.py` → `src/app/_adapters.py` → `src/asr/whisper_engine.py` → `src/nlp/processor.py` → `src/nlp/command_parser.py` → `src/nlp/glossary_matcher.py` → `src/nlp/legal_normalizer.py` → `src/app/_word_worker.py` → `src/word/com_bridge.py` → `src/word/focus_guard.py` → `src/word/com_client.py` → `src/word/formatting.py` → `src/ui/studio_window.py` → `src/ui/widgets/toolbar_panel.py`.

*(Background safety: every `150 ms` while `LISTENING`, `SessionTimerController` calls `DictationCoordinator.poll_word_guard()` via `StaWordProxy.check_guard()`; any `PauseReason` in `UNSAFE_WORD_PAUSE_REASONS` clears `BoundedChunkQueue`, discards audio buffers, preserves `LastInsertionRef`, and emits `SessionState.PAUSED` with a `SafetyAlert`.)*

### Input Microphone & Speech Engine Selection (`T-11` & Post-Handover)
- **Input Microphone (`LiveMicPanel.input_device_combo` / `refresh_devices_btn`):** `StudioMainWindow` delegates device sync (`sync_and_track_devices()`, `refresh_devices_from_store()`) and switching (`apply_input_device_selection()`) via `src/ui/_studio_layout.py` to `DictationCoordinator.list_input_devices()` / `select_input_device()`. When not `LISTENING`, `ConfigFormattingSync.update_input_device()` normalizes and persists `AppSettings.input_device_name` (`None` = `"System Default"`, excluded from `BackupPayload`), then calls `AudioWorker.select_input_device()` → `SoundDeviceAudioSource.select_input_device()`. On `start_or_resume()`, `reload_config()` re-syncs the saved microphone and `SoundDeviceAudioSource.start()` resolves it via `resolve_input_device()` (raising `MicUnavailableError` if missing, without silent fallback).
- **Speech Engine (`LiveMicPanel.engine_profile_combo`):** Selecting `Fast · Live CPU (~1.3s)` or `Balanced · Accurate (~5.5s)` while not `LISTENING` triggers `persist_engine_profile()` (`src/ui/_studio_layout.py`), saving `AppSettings.engine_profile` via `ConfigStorePort.save_settings()` and calling `DictationCoordinator.reload_config()`, which loads the requested `ModelProfileSpec` in `OfflineWhisperEngine.load_profile()` via `_CachedAsrAdapter`.

Files involved: `src/ui/widgets/_session_parts.py` → `src/ui/studio_window.py` → `src/ui/_studio_layout.py` → `src/dictation/coordinator.py` → `src/dictation/config_sync.py` → `src/store/json_store.py` → `src/app/workers.py` → `src/audio/capture.py` → `src/audio/_backend.py` / `src/asr/whisper_engine.py`.

### Second-PC Backup Export and Import
```mermaid
sequenceDiagram
    participant User as Lawyer
    participant UI as StudioMainWindow and BackupDialog
    participant Root as container.py (_make_default_backup_opener)
    participant Store as JsonConfigGlossaryStore and backup.py
    participant Disk as legal-studio-backup.json and studio_store.json
    participant Pipe as NLP, ASR, and DictationCoordinator

    User->>UI: Click Backup / Restore... -> open_backup_dialog()
    UI->>Root: _on_open_backup(parent) -> BackupDialog.exec()
    User->>UI: Select file -> load_import_preview(path)
    UI->>Store: preview_import(path) -> read_and_validate_backup() + build_import_preview()
    Store->>Disk: Read UTF-8 JSON (BackupPayload extra="forbid")
    Store-->>UI: ImportPreview(new_presets, new_glossary, conflicts)
    User->>UI: Update All / Skip / Review -> _on_apply_clicked()
    UI->>Store: apply_import(preview, decisions) -> merge_backup_items(DefaultIdSets)
    Store->>Disk: atomic_write_json(studio_store.json)
    UI->>Root: backup_imported.emit(presets, glossary) -> _apply_backup_import()
    Root->>Pipe: nlp.set_glossary(), asr.update_bias(), PresetGlossaryPanel, coordinator.reload_config()
    UI->>UI: _refresh_from_store() + _reload_controller() + _popup_filter.schedule_flush()
```
Files involved, in order: `src/ui/studio_window.py` → `src/app/container.py` → `src/ui/dialogs/backup_dialog.py` → `src/store/json_store.py` → `src/store/backup.py` → `src/store/validation.py` → `src/store/atomic_io.py` → `src/nlp/processor.py` → `src/asr/whisper_engine.py` → `src/dictation/coordinator.py` → `src/ui/widgets/formatting_bar.py`.

## 5. Data model
```mermaid
erDiagram
    PERSISTED_STORE ||--|| APP_SETTINGS : contains
    PERSISTED_STORE ||--o{ LAYOUT_PRESET : persists
    PERSISTED_STORE ||--o{ GLOSSARY_ENTRY : persists
    APP_SETTINGS ||--|| FORMATTING_STATE : defaults
    LAYOUT_PRESET ||--|| FORMATTING_STATE : defines
    BACKUP_PAYLOAD ||--o{ LAYOUT_PRESET : exports
    BACKUP_PAYLOAD ||--o{ GLOSSARY_ENTRY : exports

    PERSISTED_STORE {
        int schema_version "v2 in studio_store.json"
    }
    APP_SETTINGS {
        string engine_profile "balanced | fast_low_ram"
        int cpu_threads
        string active_preset_id FK
        string input_device_name "nullable, PC-local (excluded from BackupPayload)"
    }
    FORMATTING_STATE {
        string malayalam_font
        string english_font
        float font_size_pt
        bool bold
        bool italic
        bool underline
        string alignment
        bool heading_mode
    }
    LAYOUT_PRESET {
        string id PK
        string name UK
        bool is_builtin
        float margin_left_in
        float margin_right_in
        float margin_top_in
        float margin_bottom_in
        float line_spacing
        bool heading_numbering_enabled
    }
    GLOSSARY_ENTRY {
        string id PK
        string canonical UK
        string[] spoken_variants
        string script "ml | en"
        bool is_builtin
    }
    BACKUP_PAYLOAD {
        int schema_version "v1 in legal-studio-backup.json"
        string exported_at_utc
    }
```

**Volatile RAM contracts (never serialized to disk or written to logs):**
- `AudioChunk` (`@dataclass(frozen=True, slots=True)` in `src/domain/models.py`): `pcm` (`float32` 16 kHz mono array), `duration_ms`, `is_pause_isolated`, `is_forced_split`, `seq_id`. Held in `BoundedChunkQueue` (`CHUNK_QUEUE_MAX_SIZE` = 3) in `src/dictation/chunk_queue.py`.
- `LastInsertionRef` (`@dataclass(frozen=True, slots=True)` in `src/domain/models.py`): `doc_id`, `start_pos`, `end_pos`, `expected_text`, `has_trailing_toolbar`. Held solely on `WordComBridge` (`src/word/com_bridge.py`) and cleared on Undo, manual-edit `UndoConflictError`, or `DictationCoordinator.stop()`.
- Transient processing models (`ProcessedOutput`, `TextSpan`, `ImportPreview`, `ImportConflict`, `SafetyAlert`): live strictly in RAM during phrase processing, backup conflict preview, and banner rendering.

## 6. Design decisions
| Decision | Chosen | Why | Alternative rejected | Ref |
|---|---|---|---|---|
| Online speech mode | Strictly Offline-Only (`local_files_only=True`, static `OFFLINE_BADGE_TEXT`, zero online UI) | No reliable zero-cost no-account online Malayalam+English ASR exists; eliminates privacy/throttling failures while staying swappable behind `SpeechTranscriberPort` | Unofficial Google Web Speech (`~50 req/day`, no SLA), Bhashini/HF accounts | `D-01` |
| Offline CPU speech engine | `faster-whisper` (`1.2.1`) + `ctranslate2` (`4.9.1`, `int8`, `large-v3-turbo` + `small`) | Strongest mixed Malayalam+English legal code-switching using `initial_prompt` (`1.0.0`) and up to 60 `hotwords` | `sherpa-onnx` (`indic-conformer`, weak code-switching), `vosk` | `D-02` |
| Audio & VAD | `sounddevice` (`0.5.6`) + `silero-vad` (`6.3`) ONNX (`CPUExecutionProvider`) | Direct RAM `float32` PCM, `<1 ms` CPU VAD without PyTorch, dynamic PortAudio unplug detection (`mlds-mic-alive-poll`) | `PyAudio` (stale USB list), `webrtcvad` | `D-03` |
| Desktop UI toolkit | `PySide6` (`6.12.0`, LGPL-3.0, `WS_EX_NOACTIVATE`) | Native HarfBuzz Malayalam shaping, `QFontDatabase` script filtering, non-activating toolbar via `winId()` | `PyQt6` (GPL), `customtkinter` | `D-04` |
| MS Word integration | `pywin32` (`312` COM Complex-Script `NameBi` and Latin `Name`) + `ctypes` `user32` guard on STA `WordComWorker` | Complex-script Malayalam typography, modal/Read-Only/Protected View/selection guards, preserves user clipboard | `comtypes`, `pyautogui` + clipboard paste | `D-05` |
| Windows packaging | `PyInstaller` `--onedir --noconsole` (`6.19.0`) + external local `models` folder | Fast startup without `%TEMP%` unpacking of `ctranslate2`/`PySide6`/`av` binaries on every run | `Nuitka --standalone` (slow MSVC builds) | `D-06` |
| Runtime, schemas & gates | Python `3.13.2` + `uv`, `pydantic` (`2.14.4`), `numpy` (`2.5.5`), `av` (`19.0.1`), `ruff`/`mypy`/`import-linter`/`radon`/`pytest`/`detect-secrets` | Verified Windows `cp313` wheels, strict corruption-proof JSON schemas (`extra="forbid"`), automated layer/complexity/secret gates | Python `3.12` + `pip`, manual dicts | `D-07` |

## 7. Deviations from the original design
| Planned (LLD v1) | Built | Why | Ref |
|---|---|---|---|
| Conditional online toggle + privacy warning dialog if a free no-account ASR option worked (`SPEC §3 US-03`) | **Strictly Offline-Only** (`local_files_only=True` in `src/asr/whisper_engine.py`, static `OFFLINE_BADGE_TEXT` in `src/ui/widgets/session_bar.py`, zero online controls) | Research proved every reliable service required accounts/keys and unofficial Google Web Speech capped at ~50 phrases/day with privacy risk | `D-01`, `docs/research.md` |
| Fewer, larger per-module files (`src/ui/studio_window.py`, `src/dictation/coordinator.py`, `src/audio/capture.py`, `src/word/com_bridge.py`, `src/app/workers.py`, `src/app/container.py`) | Split focused internal/private helper modules: `src/audio/_backend.py`, `src/word/com_client.py`, `src/dictation/alerts.py`, `src/dictation/chunk_queue.py`, `src/dictation/config_sync.py`, `src/dictation/pipeline.py`, `src/dictation/word_actions.py`, `src/ui/_studio_hwnds.py`, `src/ui/_studio_layout.py`, `src/ui/widgets/_session_parts.py`, `src/ui/dialogs/_common.py`, `src/ui/dialogs/_preset_form.py`, `src/app/_adapters.py`, `src/app/_word_worker.py` | Enforce `docs/CONVENTIONS.md` limits (`<=300` lines/file, `<=200` lines/class, `<=40` lines/fn, `CC<=10`) and isolate OS/COM bindings for pure-Python unit testing | `T-01`..`T-08`, Handover, `T-11` |
| `AppContainer` wires `OfflineWhisperEngine` directly into `DictationCoordinator` | Added `_CachedAsrAdapter` (plus `_UnavailableAudioSource`, `_ViewProxy`, `_WhitelistRelay`) in `src/app/_adapters.py` | Avoid reloading `WhisperModel` twice between `init_asr_audio()` and `reload_config()`, survive missing local models/VAD safely on startup, and break container construction cycles | `T-08` |
| Simple `studio_hwnd` whitelisting in `StudioMainWindow.get_whitelisted_hwnds()` | Added `_PopupHwndFilter` (`src/ui/_studio_hwnds.py`) using weak references (`weakref`), `weakref.finalize`, `shiboken6.isValid`, and `QTimer.singleShot(0)` coalescing | Prevent mid-teardown C++/Qt access violations (`deleteLater()`) while keeping `QComboBox` dropdowns and modal dialogs whitelisted so they never pause Word dictation | `T-08`, Handover |
| Empty `models` placeholder folder alongside bundled executable | `scripts/build_exe.py` writes *MODELS_README.txt* and omits creating an empty `models` directory unless `--include-models` is passed; `resolve_app_dirs()` (`src/app/_adapters.py`) checks bundled `models` directories before falling back to `%LOCALAPPDATA%\MalayalamLegalDictation\models` | Prevent an empty packaged `models` directory from shadowing already-fetched Whisper weights in `%LOCALAPPDATA%` | `T-10` |
| Single-version store JSON schema & `RPC_E_CALL_REJECTED` modal check | Upgraded `PersistedStore` to schema v2 (`parse_and_migrate_store()` in `src/store/validation.py` migrating v0/v1), added `RPC_E_SERVERCALL_RETRYLATER` to `MODAL_HRESULTS` (`src/word/com_client.py`), and added `.github/workflows/ci.yml` | Preserve older user stores across upgrades, catch Word server-busy rejections as `WORD_MODAL_DIALOG`, and run automated Windows CI | `T-05`, `T-06`, Handover |
| Default Whisper `model.transcribe` & fixed startup-only engine/mic binding | Added deterministic Whisper decoding + token-budget hotword fitting (`_fit_hotwords_to_budget()`, `_run_transcribe()`, `_is_valid_segment()`, `_sanitize_transcript_text()` in `src/asr/whisper_engine.py`), `Speech Engine` profile selector (`LiveMicPanel.engine_profile_combo`, `persist_engine_profile()`), and `Input Microphone` selector (`AppSettings.input_device_name`, `list_input_devices()`/`select_input_device()`, name-based `resolve_input_device()`) | Prevent decoder hallucinations/repetitions/448-token overflows, allow switching speech engine profiles without editing JSON, and support per-PC USB/headset mic selection (`US-06`) while keeping `BackupPayload` portable | Post-handover, `T-11` (`D-09`) |

## 8. Quality gates
- **Automated gate (`scripts/check.sh`)** runs 6 steps with `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`, and `QT_QPA_PLATFORM=offscreen`:
  1. `uv run ruff check src tests` (`E,F,W,I,N,UP,B,SIM,C90,PL,RUF`, `max-complexity=10`, `max-args=5`, `max-statements=40`) + `uv run ruff format --check src tests` (**99 files formatted, 0 errors**).
  2. `uv run mypy --strict src` (**0 issues across 58 source files**, using `types-pywin32`).
  3. `uv run radon cc src -n C -s` (**0 functions rank C+ / CC > 10**).
  4. `uv run lint-imports` across **91 files / 404 dependencies** (**3/3 contracts kept**: inward hierarchy, sibling independence, UI isolation).
  5. `uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=80` (**319/319 tests passed in 25.99s**, **93.74% total branch+statement coverage**: `4984` statements, `203` missed, `930` branches, `135` partial).
  6. `uv run detect-secrets-hook --baseline .secrets.baseline` (**0 unbaselined secrets**).
- **CI workflow (`.github/workflows/ci.yml`)**: Runs on `windows-latest` / Python `3.13.2` (`uv sync`, `uv run python scripts/build_exe.py --dry-run`, `bash scripts/check.sh`).
- **Known limitations & tech debt**:
  - Automated CI validates `SoundDeviceAudioSource`, `OfflineWhisperEngine`, and `WordComBridge` against Protocol fakes and deterministic stubs (`tests/fakes_pipeline.py`, `tests/word/conftest.py`, `tests/e2e/`); live hardware mic capture, real MS Word COM automation, and real CPU Whisper inference latency on 8 GB RAM hardware require on-device verification after fetching models via `scripts/fetch_models.py`.
  - `_BootstrapConfigStore` and `_BootstrapController` (`src/app/main.py`) remain alongside `build_container()` for isolated shell smoke tests (`tests/ui/test_studio_shell.py`), and an OS single-instance mutex remains deferred (`STATE.md`).
