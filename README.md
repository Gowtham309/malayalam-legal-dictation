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

- **`src.domain`**: Core data models, enums, and domain ports (zero I/O).
- **`src.audio`**: Live 16 kHz mono PCM capture, noise gating, silence pre-roll, and unplug detection (`SoundDeviceAudioSource`, `VadSegmenter`).
- **`src.asr`**: Strictly offline `faster-whisper` (`ctranslate2` int8) speech recognition with pinned profiles and dynamic glossary hotwording.
- **`src.nlp`**: Unicode NFC normalization, legal number/date formatting, script separation, pause-isolated command matching, and stem-safe longest-match glossary substitution.
- **`src.word`**: COM automation bridge (`WordComBridge`) and robust window/focus/selection safety guard (`Win32FocusGuard`).
- **`src.store`**: Atomic JSON persistence (`JsonConfigGlossaryStore`) with temp-file writing, `fsync`, schema versioning, and crash recovery.
- **`src.ui`**: PySide6 Studio shell, non-pausing command toolbar, formatting bar, and management dialogs.

---

## Features (Milestone 1)

- **100% Offline & Private**: Runs entirely locally on CPU with zero outbound network calls, zero cloud telemetry, and zero audio/text disk logging.
- **Mixed Malayalam & English Legal Typing**: Automatically types mixed Unicode Malayalam (Unicode `U+0D00–U+0D7F`) and English legal terminology into an active Microsoft Word document.
- **Pause-Isolated Commands & Formatting**: 11 pause-delimited punctuation and structure commands (e.g., comma, full stop, new paragraph, numbered heading) plus button-only undo.
- **Legal Presets & Bilingual Glossary**: Custom layout margins, fonts, line spacing, and editable Malayalam-English glossary with atomic JSON persistence.
- **Focus Safety Guard**: Automatically halts dictation when user switches windows, focuses secondary Word documents, or interacts with modal dialogs.

*(Note: Milestone 2 items such as Second-PC Export/Import Backup and PyInstaller Windows bundles are scheduled next).*

---

## Tech Stack

- **Language**: Python 3.13+
- **GUI**: PySide6 (Qt)
- **Speech Recognition**: `faster-whisper` / `ctranslate2` (int8 quantized)
- **VAD & Audio**: `silero-vad`, `sounddevice`, `av`
- **Word Integration**: `pywin32` (COM automation)
- **Data & Linting**: `pydantic`, `ruff`, `mypy`, `import-linter`, `pytest`

---

## Setup & Installation

1. **Prerequisites**: Python 3.13+, `uv`, and Microsoft Word installed on Windows 10/11.
2. **Install Dependencies**:
   ```bash
   uv sync
   ```
3. **Configure Environment**:
   Copy `.env.example` to `.env` and adjust any required `MLDS_*` settings if necessary.
4. **Fetch Local Offline Models**:
   ```bash
   uv run python scripts/fetch_models.py
   ```

---

## How to Run

Launch the Studio application shell:
```bash
uv run python -m src.app.main
```

---

## How to Test & Verify

Run the complete validation check suite (ruff, mypy strict, radon complexity, import-linter, pytest with coverage, and secrets scan):
```bash
bash scripts/check.sh
```

---

## Project Structure

```text
├── assets/defaults/         # Starter presets and bilingual legal glossary
├── docs/                    # Architecture notes and specifications
├── scripts/                 # Model downloader & check script
├── src/                     # Source modules (app, audio, asr, domain, nlp, store, ui, word)
├── tests/                   # Unit and integration test suites
├── pyproject.toml           # Project dependencies and tool configurations
└── TASKS.md                 # Milestone task tracker
```
