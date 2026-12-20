# Malayalam Legal Dictation Studio

Offline Malayalam & English legal dictation studio for Microsoft Word on Windows 10/11.
Types mixed Malayalam and English legal dictation directly into an active Microsoft Word document with zero dictated text or audio ever saved or logged.

---

## Architecture

```mermaid
graph TD
    Mic[Microphone] --> Audio[SoundDeviceAudioSource]
    Audio --> VAD[VadSegmenter / Silero VAD]
    VAD --> ASR[OfflineWhisperEngine / faster-whisper]
    ASR --> NLP[Normalizer & GlossaryMatcher]
    NLP --> Word[WordComBridge & Win32FocusGuard]
    Word --> MSWord[Active MS Word Document]
    Store[(JSON Config & Glossary Store)] --> NLP
    Store --> UI[PySide6 Studio UI]
```

- **`src/domain/`**: Core data models, enums, errors, and protocols (`src/domain/ports.py`) for audio, ASR, NLP, Word COM bridge, and store.
- **`src/ui/`**: PySide6 Studio shell, non-pausing command toolbar (`WS_EX_NOACTIVATE`), `LiveMicPanel` (`Input Microphone` + `Refresh` and `Speech Engine` selectors, locked while `LISTENING`), formatting bar, and backup/preset/glossary management dialogs.
- **`src/dictation/`**: Session state machine, bounded RAM chunk queue, CPU-lag monitor, per-PC mic/profile sync (`ConfigFormattingSync`), and thread worker coordinator (`build_container` in `src/app/container.py`).
- **`src/audio/`**: Live 16 kHz mono PCM capture, per-device selection (`list_input_devices()`, name-based `resolve_input_device()` without silent fallback), noise gating, silence pre-roll, and unplug detection (`SoundDeviceAudioSource`, `VadSegmenter`).
- **`src/asr/`**: Strictly offline `faster-whisper` (`ctranslate2` int8) speech recognition with switchable CPU profiles (`BALANCED` / `FAST_LOW_RAM`) and dynamic glossary hotwording.
- **`src/nlp/`**: Unicode NFC normalization, legal number/date formatting, script separation, pause-isolated command matching, and stem-safe longest-match glossary substitution.
- **`src/word/`**: COM automation bridge (`WordComBridge`) and robust window/focus/selection safety guard (`Win32FocusGuard`).
- **`src/store/`**: Atomic JSON persistence (`JsonConfigGlossaryStore`, schema v2) with temp-file writing, `fsync`, schema migration/crash recovery, PC-local `input_device_name` storage, and second-PC JSON Backup/Restore (presets & glossary only).
- **`src/app/`**: Composition root (`src/app/container.py`), QThreads, and application entrypoint (`src/app/main.py`).

*See [`docs/LLD.md`](docs/LLD.md), [`docs/HLD.md`](docs/HLD.md), [`docs/CONVENTIONS.md`](docs/CONVENTIONS.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md) for full design and architecture notes.*

---

## Screenshots

### Main Studio Interface
![Main Studio Interface](docs/images/studio-main.png)

### Glossary Management Dialog
![Glossary Management Dialog](docs/images/glossary-dialog.png)

### Backup & Restore Dialog
![Backup & Restore Dialog](docs/images/backup-dialog.png)

### Verification & Test Suite
![Verification Suite](docs/images/check-suite.png)

---

## Features

- **100% Offline Privacy Guarantee**: Runs entirely locally on CPU (`Offline · Local CPU`) with zero outbound network calls, zero cloud telemetry, and zero dictated text, transcripts, client names, or audio recordings ever written to disk or logged.
- **Selectable Input Microphone (`USB` / `Headset` / `System Default`)**: Lists available Windows input microphones with a `Refresh` button, persists your chosen device locally per PC across restarts (excluded from second-PC portable backups), locks device switching while `Listening`, and raises a clear alert without silent fallback if a saved microphone is missing or unplugged.
- **Switchable Offline Speech Engine**: Switch between `Fast · Live CPU (~1.3s)` (`small`) and `Balanced · Accurate (~5.5s)` (`large-v3-turbo-ct2`) local CPU profiles while idle or paused, persisted locally across restarts.
- **Mixed Malayalam & English Legal Typing**: Automatically types mixed Unicode Malayalam (Unicode `U+0D00–U+0D7F`) and English legal terminology into an active Microsoft Word document.
- **Pause-Isolated Commands & Formatting**: 11 pause-delimited punctuation and structure commands (comma, full stop, question mark, colon, semicolon, open bracket, close bracket, new line, new paragraph, numbered heading, body text) plus button-only undo.
- **Legal Presets & Bilingual Glossary**: Built-in layout margins, fonts, line spacing, and editable Malayalam-English glossary with atomic JSON persistence.
- **Second-PC Backup & Wiped-Device Behavior**: Manual Export/Import via **Backup / Restore...** ("legal-studio-backup.json" contains presets & custom glossary ONLY — excludes PC-specific microphone selection and contains zero dictated text/audio; supports `Update All Existing`, `Skip Conflicts`, and `Review Individually`). If wiped or reinstalled without backup, resets cleanly to built-in defaults with zero leaked data.
- **Focus Safety Guard**: Automatically halts dictation when user switches windows, focuses secondary Word documents, or interacts with modal dialogs or read-only states.

---

## Tech Stack

- **Runtime & Packaging**: Python 3.13+, `uv`, PyInstaller (`--onedir --noconsole`)
- **GUI**: PySide6 (`6.12.0`, LGPL-3.0)
- **Speech Recognition**: `faster-whisper` / `ctranslate2` (`int8` quantized)
- **VAD & Audio**: `silero-vad`, `sounddevice`, `av`
- **Word Integration**: `pywin32` (COM automation)
- **Data & Linting**: `pydantic`, `ruff`, `mypy`, `import-linter`, `pytest`

---

## Setup & Fresh-Clone Installation (Windows 10/11)

1. **Prerequisites**: Python 3.13+, `uv`, and Microsoft Word installed on Windows 10/11.
2. **Install Dependencies**:
   ```bash
   uv sync
   ```
3. **Configure Environment**:
   `AppEnvSettings` reads process environment variables directly. If custom paths or debug logging are needed, set `MLDS_DATA_DIR`, `MLDS_MODELS_DIR`, or `MLDS_LOG_LEVEL` as Windows or PowerShell environment variables (referencing `.env.example` for valid key names and descriptions):
   ```powershell
   $env:MLDS_LOG_LEVEL = "DEBUG"
   ```
4. **Fetch Local Offline Models**:
   Download offline speech (Faster-Whisper) models locally (`silero-vad` ONNX is already bundled inside the `silero-vad` package):
   ```bash
   uv run python scripts/fetch_models.py
   ```
   *(Stores locally under `%LOCALAPPDATA%\MalayalamLegalDictation\models` or `MLDS_MODELS_DIR`)*

---

## How to Run

### Development Mode (Studio Shell)
```bash
uv run python -m src.app.main
```

### Windows Packaged App (`PyInstaller --onedir --noconsole`)
1. **Dry-run spec validation**:
   ```bash
   uv run python scripts/build_exe.py --dry-run
   ```
   (Uses `packaging/malayalam_legal_dictation.spec`)
2. **Build executable bundle**:
   ```bash
   uv run python scripts/build_exe.py
   ```
   *(Optionally pass `--include-models <path>` to bundle models directly into the distribution; omitting `--include-models` keeps `<dist>\MalayalamLegalDictation\` clean, falling back to `%LOCALAPPDATA%\MalayalamLegalDictation\models`).*
3. **Packaged start command**:
   ```cmd
   .\dist\MalayalamLegalDictation\MalayalamLegalDictation.exe
   ```

---

## How to Test & Verify

Run the verification suite (`ruff`, `mypy --strict`, `radon`, `import-linter`, `pytest` `>=80%` coverage, and `detect-secrets`):
```bash
bash scripts/check.sh
```
*(Note: On Windows, run via Git Bash with `QT_QPA_PLATFORM=offscreen` configured inside `scripts/check.sh`).*

---

## How to Extend

See [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md) for step-by-step developer guides on adding new commands, glossary terms, formatting presets, or extending ports (`src/domain/ports.py`) and composition wiring (`build_container` in `src/app/container.py`).

---

## Project Structure

```text
├── assets/defaults/         # Starter presets and bilingual legal glossary
├── docs/                    # Architecture notes and specifications
├── scripts/                 # Model downloader (`scripts/fetch_models.py`), build script (`scripts/build_exe.py`), and check scripts
├── src/                     # Source modules (app, audio, asr, dictation, domain, nlp, store, ui, word)
├── tests/                   # Unit and integration test suites
├── pyproject.toml           # Project dependencies and tool configurations
└── TASKS.md                 # Milestone task tracker
```
