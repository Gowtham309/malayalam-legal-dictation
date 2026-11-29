# CONVENTIONS — Malayalam Legal Dictation Studio

> Written by the Architect with `docs/LLD.md`. Every coder reads this before every task; Tester enforces section 6 (`scripts/check.sh`); Reviewer enforces sections 2–5.

## 1. Stack-specific style & ownership
- **Python `3.13` (`uv`)**: PEP 8 via `ruff`; strict type annotations on every public function (`mypy --strict` + `types-pywin32`).
- **Validation & hot RAM types**: `pydantic` `BaseModel` (`extra="forbid"`, `frozen=True`) at JSON/config I/O boundaries (`src/store/`, `src/domain/models.py`); `@dataclass(frozen=True, slots=True)` for high-frequency in-RAM `AudioChunk` and volatile `LastInsertionRef`.
- **Unicode & Windows**: Always normalize Malayalam text to Unicode `NFC` (`U+0D00–U+0D7F`); never use legacy non-Unicode encodings (`ML-TT`/`FML`). Always open JSON files with `encoding="utf-8"`.
- **Parallel workspace ownership**:
  - `frontend-coder` owns `src/ui/**` and `tests/ui/**` (PySide6 desktop UI only).
  - `backend-coder` owns `src/dictation/**`, `src/audio/**`, `src/asr/**`, `src/nlp/**`, `src/word/**`, `src/store/**`, `src/app/**`, `assets/defaults/**`, and backend `tests/**`.
  - Frozen foundation (`src/domain/**`, `scripts/check.sh`, `pyproject.toml`, `tests/conftest.py`) is read-only after the foundation task.

## 2. Layering (dependencies point inward only)
```
src/app (composition root & QThread workers)
   ↓
src/ui | src/dictation | src/audio | src/asr | src/nlp | src/word | src/store
   ↓
src/domain (models, enums, errors, Protocols, constants — zero I/O)
```
- **Enforced by `import-linter`**:
  - `src/domain` imports nothing else in `src/`.
  - `src/ui`, `src/dictation`, `src/audio`, `src/asr`, `src/nlp`, `src/word`, `src/store` never import each other; all cross-module collaboration passes through `src/domain/ports.py` Protocols wired in `src/app/container.py`.
  - `src/ui` never imports `sounddevice`, `faster_whisper`, `ctranslate2`, `win32com`, or `pythoncom`.
  - All Word COM calls (`win32com`, `pythoncom`) live strictly inside `src/word/` on a single STA thread (`pythoncom.CoInitialize()`).

## 3. SOLID & Variation Points

| Principle | Rule here |
|---|---|
| **S**ingle responsibility | One reason to change per module/class (e.g. `VadSegmenter`, `LegalNormalizer`, `Win32FocusGuard`, `JsonConfigGlossaryStore` — no `Manager`/`Utils` catch-alls). |
| **O**pen/closed | Variation points below get `Protocol` interfaces in `src/domain/ports.py`; new profiles/engines/stores are new classes, never `elif` chains across layers. |
| **L**iskov substitution | Every adapter honors its `Protocol` completely (exact return types, documented `DomainError` exceptions, zero `NotImplementedError` stubs). |
| **I**nterface segregation | Keep `AudioSourcePort`, `SpeechTranscriberPort`, `TextProcessorPort`, `WordTargetPort`, `ConfigStorePort`, `StudioViewPort`, `DictationControllerPort` narrow and client-specific. |
| **D**ependency inversion | `DictationCoordinator` (`src/dictation`) and `StudioMainWindow` (`src/ui`) receive Ports via constructor injection from `src/app/container.py`. |

**Required variation points (Protocols in `src/domain/ports.py`)**: `AudioSourcePort`, `SpeechTranscriberPort`, `TextProcessorPort`, `WordTargetPort`, `ConfigStorePort`, `StudioViewPort`, `DictationControllerPort`. Internal helpers inside one module (e.g. `atomic_io.py`, `legal_normalizer.py`) remain plain functions/classes.

## 4. Limits & Privacy Invariants
- Function `<= 40` lines; cyclomatic complexity `<= 10`; parameters `<= 5` (bundle beyond 5 into a dataclass/model).
- File `<= 300` lines; class `<= 200` lines.
- No commented-out code, no `print()`, no TODOs without task ID (`TODO(T-XX)`).
- **Hard privacy rule**: Dictated text, ASR transcripts, `expected_text`, client names, and audio PCM must **never** be written to disk, temp files, or log files.

## 5. Errors, logging, config, tests
- **Errors**: Raise domain-specific `DomainError` subclasses (`src/domain/errors.py`); translate to non-crashing `SafetyAlert` UI banners in `DictationCoordinator` / `StudioMainWindow`. Never swallow COM `com_error` silently.
- **Logging**: Structured `logging` (`key=value`); log state transitions, latencies (`ms`), queue depth, and error codes ONLY—never raw/processed dictated text or audio metadata.
- **Config**: `AppEnvSettings(BaseSettings)` (`MLDS_*` env vars, documented in `.env.example`) + `AppSettings` JSON; zero magic constants outside `src/domain/constants.py`.
- **Tests**: Arrange-Act-Assert, one behavior per test, named `test_<unit>_<condition>_<expected>`; fake hardware/Word/Whisper strictly via `src/domain/ports.py` fakes in `tests/conftest.py` (never deep-patch internals).

## 6. Automated checks (`scripts/check.sh`, Windows-safe)
Coders run `CHECK_NO_COVERAGE=1 scripts/check.sh`; Tester runs `scripts/check.sh` (coverage included).
**Windows-safe script conventions**:
1. `.gitattributes` enforces `*.sh text eol=lf` so Git Bash on Windows never fails on CRLF.
2. `scripts/check.sh` starts with `set -euo pipefail` and exports `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`, `QT_QPA_PLATFORM=offscreen`.
3. Runs pure-Python/uv tools exclusively via `uv run` (no Unix-only `grep -P`, `awk` quirks, or external `gitleaks` PATH assumption).

| Check | Command (`uv run ...`) | Threshold / Rule |
|---|---|---|
| Lint + Format | `uv run ruff check src tests && uv run ruff format --check src tests` | Rules `E,F,W,I,N,UP,B,SIM,C90,PL,RUF` |
| Types | `uv run mypy --strict src` | Strict mode + `types-pywin32` |
| Complexity | `uv run ruff check` (`C901`, `PLR0913`, `PLR0915`) + `uv run radon cc src -n C -s` | Zero functions with CC `> 10` (rank C+) |
| Layers | `uv run lint-imports` | All contracts in `pyproject.toml` pass |
| Tests + Cov | `CHECK_NO_COVERAGE=1`: `uv run pytest -q`; full: `uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=80` | `>= 80%` coverage |
| Secrets | `uv run detect-secrets-hook --baseline .secrets.baseline` (or `detect-secrets scan` check) | Zero unbaselined secrets |
