# TASKS — malayalam-legal-dictation

Status: Backlog → In progress → Review → Needs you → Done

A task is one user-visible feature slice end to end (data, logic, UI, tests), never one layer.
Only the first task may be a foundation task (the app starts and shows its first screen; shared
helpers). Caps by size: small 8, medium 15, large 30; an extra task carries `Why separate:`.

Every task needs `Owner:`, `Depends on:` (real data or interface dependencies only, never a
preferred order; `—` for none) and `Files:` (paths or globs it will create or change): the build
schedules from them (`taskgraph.py`), running tasks with no dependency and no shared files at
the same time.

`Files:` is the task's **claim**: while it runs, no other task's agent may write those paths (the
scope guard enforces it). `Frozen:` lists the shared code the foundation builds; after it, only a
task that claims a frozen path itself may change it. Work that touches every feature is one
wire-up task at the end, not an edit inside each feature.

Frozen: pyproject.toml, uv.lock, .env.example, .secrets.baseline, .gitattributes, scripts/check.sh, src/domain/__init__.py, src/domain/enums.py, src/domain/models.py, src/domain/errors.py, src/domain/ports.py, src/domain/constants.py, assets/defaults/starter_presets.json, assets/defaults/starter_glossary.json, tests/conftest.py

`Context:` lists exactly what the task's agents need to read: spec stories, LLD sections
(by number) and file globs. The Orchestrator builds every brief's `Read:` field from it.

## M1 · Offline End-to-End Live Dictation, Word Safety & Local Data Foundation

### T-01 · Foundation domain contracts, starter defaults, check gate & launchable Studio shell
- Owner: backend-coder, frontend-coder
- Depends on: —
- Files: pyproject.toml, uv.lock, .env.example, .secrets.baseline, .gitattributes, scripts/check.sh, src/__init__.py, src/domain/*, assets/defaults/*, src/ui/__init__.py, src/ui/theme.py, src/ui/win32_style.py, src/ui/studio_window.py, src/ui/widgets/__init__.py, src/ui/widgets/formatting_bar.py, src/ui/widgets/session_bar.py, src/ui/widgets/toolbar_panel.py, src/ui/dialogs/__init__.py, src/app/__init__.py, src/app/main.py, tests/conftest.py, tests/fakes_pipeline.py, tests/fakes_studio.py, tests/domain/*, tests/ui/test_studio_shell.py
- Context: SPEC US-01..US-05, §6, §10, §13 · LLD §0, §1, §2, §9 · files: docs/CONVENTIONS.md, assets/defaults/*
- Status: Done
- Acceptance criteria:
  - [x] `pyproject.toml`, `uv.lock`, `src/domain/` (`enums.py`, `models.py`, `errors.py`, `ports.py`, `constants.py`), `assets/defaults/` (`Legal Petition`, `Affidavit`, `Court Notice` + starter bilingual legal terms & directional aliases), and `tests/conftest.py` fakes match LLD §0–§1 exact signatures with zero I/O in `src/domain/`.
  - [x] `.env.example` documents every `MLDS_*` setting read by `AppEnvSettings`, `.secrets.baseline` has zero unbaselined secrets, `.gitattributes` enforces LF on `*.sh`, and Windows-safe `scripts/check.sh` passes `ruff`, `mypy --strict`, `radon`, `lint-imports`, `detect-secrets`, and `pytest` `(G-04)`.
  - [x] Running `uv run python -m src.app.main` (and `tests/ui/test_studio_shell.py` under `QT_QPA_PLATFORM=offscreen`) launches `StudioMainWindow` showing the compact Studio shell, static `"Offline · Local CPU"` badge (zero online/login controls), `WS_EX_NOACTIVATE` styling helper, and `get_whitelisted_hwnds()`.
  - [x] Domain model unit tests confirm Pydantic `extra="forbid"`, `frozen=True` contracts, `AudioChunk`, and `LastInsertionRef` invariants.
- Result: ✅ 4/4 goals · 27/27 tests (97.94% cov) · 0 major, 5 minor · Cost: not tracked on Antigravity

### T-02 · Live microphone capture, silence gating, pause isolation & unplug detection
- Owner: backend-coder
- Depends on: T-01
- Files: src/audio/*, tests/audio/*
- Context: SPEC US-01, US-02 · LLD §1, §4 · files: docs/CONVENTIONS.md, src/domain/*, src/audio/*, tests/conftest.py, tests/audio/*
- Status: Done
- Acceptance criteria:
  - [x] `SoundDeviceAudioSource` captures 16 kHz mono `float32` PCM strictly in RAM (zero audio files written to disk), emits live RMS levels (`on_level`), and translates missing mic or permission denial into plain-word `MicUnavailableError` alerts without crashing `(G-01)`.
  - [x] `VadSegmenter` noise-gates extended silence (40s quiet input retains only a 250 ms pre-roll circular buffer and emits 0 chunks) and detects mid-session unplug via `PortAudioError` / `check_device_alive()` raising `MicDisconnectedError` `(S-06)`.
  - [x] Continuous 15s unbroken speech splits on a low-energy dip after 2800 ms or hard-splits at lowest-RMS frame within `[4500, 5500] ms` (`is_forced_split=True`) without unbounded memory growth `(S-06)`.
  - [x] Sets `is_pause_isolated=True` iff pre-speech silence `>= 350 ms`, post-speech silence `>= 400 ms`, and speech duration `<= 1800 ms`, leaving continuous phrases such as `"limitation period"` and `"notice period"` untagged `(S-05)`.
- Result: ✅ 4/4 goals · 48/48 tests (96.72% cov) · 0 major, 6 minor · Cost: not tracked on Antigravity

### T-03 · Strictly offline CPU Malayalam + English speech engine, pinned models & eval benchmark
- Owner: backend-coder
- Depends on: T-01
- Files: src/asr/*, scripts/fetch_models.py, tests/asr/*
- Context: SPEC US-01, US-03 · LLD §0.1, §0.5, §1, §5 · files: docs/CONVENTIONS.md, src/domain/*, src/asr/*, scripts/fetch_models.py, assets/defaults/starter_glossary.json, tests/conftest.py, tests/asr/*
- Status: Done
- Acceptance criteria:
  - [x] `OfflineWhisperEngine` initializes `faster-whisper` (`ctranslate2` `int8`) strictly with `local_files_only=True`, makes zero outbound network calls even when network is disabled, writes zero audio/text to disk, and surfaces plain-word `ModelLoadError` alerts (no crash) if local model files are missing/corrupt `(S-10) (S-12) (G-01) (G-L1) (G-M3)`.
  - [x] `profile_catalog.py` records and pins `BALANCED` (`large-v3-turbo-ct2`, `int8`, `beam_size=1`) and `FAST_LOW_RAM` (`small`, `int8`, `beam_size=2`) model identifiers plus versioned Malayalam+English legal `initial_prompt`, verified by unit tests reading the pinned config `(G-M2)`.
  - [x] `update_bias(glossary)` injects up to 60 top canonical glossary terms into `hotwords` and transcribes in-RAM `AudioChunk` PCM with `language="ml"`, `vad_filter=False`, and `condition_on_previous_text=False` `(S-01)`.
  - [x] `scripts/fetch_models.py` supports build-time local model fetch (`--dry-run` tested), and a deterministic eval benchmark test in `tests/asr/` measures mixed Malayalam+English legal quality and latency on a fixed eval fixture set against the baseline `(G-M1)`.
- Result: ✅ 4/4 goals · 25/25 new ASR tests (98% cov) · 0 major, 7 minor · Cost: not tracked on Antigravity

### T-04 · Pause-delimited commands, legal text normalizer & stem-safe glossary processor
- Owner: backend-coder
- Depends on: T-01
- Files: src/nlp/*, tests/nlp/*
- Context: SPEC US-01, US-02, US-05 · LLD §1, §6 · files: docs/CONVENTIONS.md, src/domain/*, src/nlp/*, assets/defaults/starter_glossary.json, tests/conftest.py, tests/nlp/*
- Status: Done
- Acceptance criteria:
  - [x] Normalizes text to Unicode `NFC` (`U+0D00–U+0D7F`), matches all 11 starter English & Malayalam punctuation/break/heading commands only when `is_pause_isolated=True`, keeps `"limitation period"` and `"notice period"` literal, and never matches/triggers Undo on spoken `"undo"` `(S-01) (S-03) (S-05)`.
  - [x] Deterministically formats legal numbers, fractions (`1/4`), decimal land units (`2.75 cents`, `1.11 Ares`), Indian Rupee values (`₹ 2,50,000/-`), dates (`15/08/2026`), survey IDs (`412/3A-1`), and case citations (`O.S. No. 142/2026`), and tags spans as `ScriptKind.MALAYALAM` or `ScriptKind.ENGLISH` `(S-01) (S-05)`.
  - [x] `GlossaryMatcher` enforces longest-match-first directional aliases (`"ലോകസ് സ്റ്റാൻഡി"` → `"locus standi"`, `"അഫിഡവിറ്റ്"` → `"Affidavit"`, `"ഹർജ്ജി"` → `"ഹർജി"`) on boundary/stem-safe rules so Malayalam suffixes (`"ഹർജിയിൽ"`, `"ഹർജിക്കാരൻ"`) remain intact and 400+ terms including 120-character names process accurately `(S-09)`.
- Result: ✅ 3/3 goals · 72/72 tests (96.76% cov) · 0 major, 3 minor · Cost: not tracked on Antigravity

### T-05 · MS Word focus guard, live formatting bridge, non-pausing toolbar & button-only Undo
- Owner: backend-coder, frontend-coder
- Depends on: T-01
- Files: src/word/*, src/ui/studio_window.py, src/ui/theme.py, src/ui/widgets/toolbar_panel.py, src/ui/widgets/formatting_bar.py, tests/word/*, tests/ui/test_toolbar_formatting.py
- Context: SPEC US-02, US-04 · LLD §1, §2, §7 · files: docs/CONVENTIONS.md, src/domain/*, src/word/*, src/ui/widgets/toolbar_panel.py, src/ui/widgets/formatting_bar.py, tests/conftest.py, tests/word/*, tests/ui/test_toolbar_formatting.py
- Status: Done
- Acceptance criteria:
  - [x] `WordComBridge` locks one editable `.docx` window (`target_doc_id`) and `Win32FocusGuard` immediately returns a `PauseReason` (typing 0 stray characters) on third-party focus, secondary Word doc switch, Word close, modal dialogs (`IsWindowEnabled` / `#32770` / `RPC_E_CALL_REJECTED`), Read-Only/Protected View docs, or non-empty selections—while whitelisting `studio_hwnd` and Qt popups so Studio toolbar/dropdown clicks stay `LISTENING` `(S-02) (S-04) (S-08) (G-01)`.
  - [x] Types mixed Unicode spans using `Font.NameBi`/`SizeBi`/`BoldBi` (Malayalam) and `Name`/`Size`/`Bold` (English), falls back cleanly when `"Meera"` or `"Rachana"` is uninstalled (`Noto Sans Malayalam` → `Nirmala UI`; `Times New Roman` → `Calibri`) with a plain-word non-blocking warning, and alerts without discarding settings if zero Word docs are open `(S-01) (S-08) (G-01)`.
  - [x] Applies `LayoutPreset` page margins at section level while applying font, size, line spacing, and `Numbered Heading`/`Body Text` forward from the cursor only, preserving earlier formatted paragraphs and centered court cause-titles `(S-07)`.
  - [x] `ToolbarPanel` exposes clickable controls for all 11 starter commands (`Comma`, `Full Stop`, `Question Mark`, `Colon`, `Semicolon`, `Open Bracket`, `Close Bracket`, `New Line`, `New Paragraph`, `Numbered Heading`/`Body Text`) plus `"Undo last phrase"`, and `FormattingBar` exposes installed Malayalam Unicode (`QFontDatabase`) & English font pickers, size, B/I/U, alignment, and preset selector `(S-02) (S-07)`.
  - [x] `LastInsertionRef` holds at most one volatile in-RAM reference (extending with trailing Studio toolbar punct/breaks when `attach_to_last=True`); clicking `"Undo last phrase"` removes the spoken phrase plus trailing punct/breaks and clears the ref, or raises `UndoConflictError` (`"Use Word Ctrl+Z"`) without deleting if manual Word edits or cursor moves occurred `(S-03) (G-03)`.
- Result: ✅ 5/5 goals · 52/52 new Word/UI tests (98% cov) · 0 major, 4 minor · Cost: not tracked on Antigravity

### T-06 · Local legal glossary & layout presets manager with atomic JSON & crash recovery
- Owner: backend-coder, frontend-coder
- Depends on: T-01
- Files: src/store/__init__.py, src/store/atomic_io.py, src/store/validation.py, src/store/json_store.py, src/ui/theme.py, src/ui/widgets/formatting_bar.py, src/ui/dialogs/_common.py, src/ui/dialogs/_preset_form.py, src/ui/dialogs/presets_dialog.py, src/ui/dialogs/glossary_dialog.py, tests/store/test_json_store.py, tests/ui/test_presets_glossary_dialogs.py
- Context: SPEC US-04, US-05, §13 · LLD §1, §2, §8 · files: docs/CONVENTIONS.md, src/domain/*, src/store/*, src/ui/dialogs/presets_dialog.py, src/ui/dialogs/glossary_dialog.py, assets/defaults/*, tests/conftest.py, tests/store/test_json_store.py, tests/ui/test_presets_glossary_dialogs.py
- Status: Done
- Acceptance criteria:
  - [x] `JsonConfigGlossaryStore` persists `AppSettings`, `LayoutPreset`s, and `GlossaryEntry`s (standalone terms and directional `spoken_variants -> canonical` aliases, with editable/resettable built-in starters) via temp-file + `fsync` + `os.replace`, surviving reopen/restart while never storing dictated text or audio `(S-09) (S-12) (G-02)`.
  - [x] Supports schema-versioned loading/migration that preserves existing user presets and glossary entries across version updates without data loss `(G-L2)`.
  - [x] Rejects blank/whitespace-only or oversized/invalid entries (`ValidationError`) and normalized duplicate keys (`normalize_key`: `"CrPC"` == `"crpc"`, `"I.A."` == `"IA"`) without overwriting existing items, displaying inline validation warnings in `PresetsDialog` and `GlossaryDialog` `(S-09) (G-05)`.
  - [x] On startup JSON/schema corruption (simulated power outage), falls back cleanly to `assets/defaults/*.json`, writes a clean store, and surfaces a plain-word warning alert without crashing `(S-13) (G-01)`.
- Result: ✅ 4/4 goals · 52/52 new store/UI tests (195/195 passed, 96.23% cov) · 0 critical, 0 major · Cost: not tracked on Antigravity

### T-07 · Dictation session coordinator, bounded RAM queue, CPU-lag badge & SessionBar UI
- Owner: backend-coder, frontend-coder
- Depends on: T-01
- Files: src/dictation/*, src/ui/widgets/session_bar.py, src/ui/widgets/_session_parts.py, tests/dictation/*, tests/ui/test_session_bar.py
- Context: SPEC US-01, US-02, US-03 · LLD §1, §2, §3 · files: docs/CONVENTIONS.md, src/domain/*, src/dictation/*, src/ui/widgets/session_bar.py, tests/conftest.py, tests/dictation/*, tests/ui/test_session_bar.py
- Status: Done
- Acceptance criteria:
  - [x] `DictationCoordinator` manages `IDLE` → `LISTENING` → `PAUSED` → `STOPPED`, locks the active Word document on `Start`/`Resume`, runs 150 ms `poll_word_guard()`, pauses cleanly (preserving `LastInsertionRef`) on any `PauseReason` or `MicDisconnectedError`, flushes in-flight audio on `Pause`, flushes then clears audio buffers and `LastInsertionRef` on `Stop`, and refreshes glossary/presets into ASR/NLP on session start/reload `(S-04) (S-06) (G-01)`.
  - [x] Caps the in-RAM chunk queue at `<= 3`, surfaces the non-blocking CPU-lag badge (`view.on_cpu_lag(True, 3, ms)`) during CPU spikes, clears it once latency `< 3200 ms` and queue `<= 1`, and catches ASR/Word `DomainError`s as plain-word `SafetyAlert`s without crashing `(S-06) (G-01) (G-M3)`.
  - [x] Emits structured `logging` (`key=value` for state, latencies, queue depth, error codes only) with zero dictated text, ASR transcripts, `expected_text`, or audio logged or spilled to disk `(S-12) (G-M5)`.
  - [x] `SessionBar` widget renders `Start`/`Pause`/`Stop` buttons, live mic RMS indicator, static `"Offline · Local CPU"` badge (zero online toggles/login prompts), CPU-lag badge, and clear safety alert banners `(S-06) (S-10)`.
- Result: ✅ 4/4 goals · 73/73 new dictation/UI tests (216/216 passed, 96.88% cov) · 0 major, 2 minor · Cost: not tracked on Antigravity

### T-08 · M1 end-to-end composition root, QThread workers & live offline dictation wire-up
- Owner: backend-coder, frontend-coder
- Depends on: T-02, T-03, T-04, T-05, T-06, T-07
- Files: src/app/_word_worker.py, src/app/_adapters.py, src/app/workers.py, src/app/container.py, src/app/main.py, src/ui/_studio_hwnds.py, src/ui/studio_window.py, tests/e2e/test_m1_live_dictation.py
- Context: SPEC US-01..US-05 · LLD §2, §3, §9 · files: docs/CONVENTIONS.md, src/domain/*, src/app/*, src/ui/studio_window.py, src/ui/widgets/*, src/ui/dialogs/*, tests/conftest.py, tests/e2e/test_m1_live_dictation.py
- Status: Done
- Acceptance criteria:
  - [x] `src/app/workers.py` (`AudioWorker`, `AsrWorker`, STA `WordComWorker` with `pythoncom.CoInitialize()`/`CoUninitialize()`) and `build_container(env)` wire `§2`–`§8` exclusively via `§1` Protocols and preserve backward-compatible `StudioMainWindow` launch while exposing an optional backup opener hook.
  - [x] `StudioMainWindow` mounts `SessionBar`, `ToolbarPanel`, `FormattingBar`, and opens `PresetsDialog` / `GlossaryDialog` inside the non-activating window while propagating all visible child dialog & combo-box HWNDs into `WordComBridge.set_whitelisted_hwnds()`.
  - [x] E2E suite `tests/e2e/test_m1_live_dictation.py` verifies live mixed ML+EN writ petition dictation with pause-delimited commands `(S-01)`, non-pausing Studio toolbar clicks `(S-02)`, button-only Undo + trailing punct & manual-edit warning `(S-03)`, Word focus/Read-Only/selection pause `(S-04)`, `"period"` collision & legal normalizer `(S-05)`, mid-doc preset & numbered headings `(S-07)`, and no-doc/missing-font alerts `(S-08)`.
  - [x] `CHECK_NO_COVERAGE=1 scripts/check.sh` passes with zero `import-linter` violations across all 9 packages.
- Result: ✅ 4/4 goals · 17/17 E2E tests (285/285 passed, 93.69% cov) · 0 critical, 0 major, 4 minor · Cost: not tracked on Antigravity

## M2 · Optional Zero-Cost Online Fallback, Second-PC Backup & 45-Min Stability Readiness

### T-09 · Second-PC manual Export/Import backup & batch conflict resolution
- Owner: backend-coder, frontend-coder
- Depends on: T-06
- Files: src/store/backup.py, src/store/json_store.py, src/ui/dialogs/backup_dialog.py, tests/store/test_json_store.py, tests/store/test_backup.py, tests/ui/test_backup_dialog.py
- Context: SPEC US-05, §13 · LLD §1, §2, §8 · files: docs/CONVENTIONS.md, src/domain/*, src/store/backup.py, src/store/json_store.py, src/ui/dialogs/backup_dialog.py, tests/conftest.py, tests/store/test_backup.py, tests/ui/test_backup_dialog.py
- Status: Done
- Acceptance criteria:
  - [x] `src/store/backup.py` + `JsonConfigGlossaryStore` atomically export `BackupPayload` (`schema_version=1`, presets + custom glossary only, zero dictated text or audio); on simulated USB unplug / read-only / full-disk `OSError`, deletes any `.tmp` artifact and raises plain-word `BackupError` `(S-11) (G-01) (G-03)`.
  - [x] `preview_import` validates `BackupPayload(extra="forbid")` rejecting corrupted/truncated/wrong-type files (`broken-notes.json`) cleanly while leaving existing local presets and glossary intact `(S-11) (G-05) (G-L2)`.
  - [x] Computes normalized `ImportPreview` conflicts (e.g., 40 overlapping terms + `"Affidavit"`) and `BackupDialog` provides batch `Update All Existing`, `Skip Conflicts`, and `Review Individually` choices `(S-11)`.
  - [x] Tests prove second-PC export/import round-trip fidelity (with `BackupPayload` excluding any client text/audio) and clean reset to built-in defaults on a wiped PC without backup `(S-11) (S-12) (G-03)`.
- Result: ✅ 4/4 goals · 27/27 new backup/dialog tests (312/312 passed, 94.13% cov) · 0 critical, 0 major · Cost: not tracked on Antigravity

### T-10 · Windows packaging (`PyInstaller`), fresh-install README, M2 backup wiring, 45-min soak & offline privacy audit
- Owner: backend-coder
- Depends on: T-08, T-09
- Files: src/app/container.py, packaging/*, scripts/build_exe.py, README.md, tests/e2e/test_m2_readiness.py
- Context: SPEC US-01..US-05, §9, §12, §13 · LLD §0, §5, §9 · files: docs/CONVENTIONS.md, src/domain/*, src/app/container.py, src/asr/profile_catalog.py, src/ui/dialogs/backup_dialog.py, tests/conftest.py, tests/e2e/test_m2_readiness.py
- Status: Done
- Acceptance criteria:
  - [x] `src/app/container.py` wires `BackupDialog` into `StudioMainWindow` and refreshes ASR `update_bias`, NLP `set_glossary`, and `FormattingBar` presets immediately after backup import (verifying missing `"Rachana"` font fallback on second-PC preset selection) `(S-11)`.
  - [x] `packaging/` (`PyInstaller --onedir --noconsole` spec) and `scripts/build_exe.py` bundle the Windows desktop app cleanly (`--dry-run`/spec test verified), and `README.md` documents exact fresh-clone install/launch commands, packaged start command, offline privacy guarantee, and SPEC §13 backup/wipe behavior `(G-03) (G-06) (G-L3)`.
  - [x] Accelerated 45-minute soak test in `tests/e2e/test_m2_readiness.py` exercises 40s silence gaps, 15s unbroken speech splits, `Pause`/`Stop` flushes, CPU-lag bursts, and mic unplug/replug with flat memory (`queue <= 3`), and runs the integrated ASR+NLP fixed eval check `(S-06) (G-M1)`.
  - [x] Blocked-network audit (`socket` outbound guard) proves strictly offline startup/runtime with zero dead online controls (`S-10`) `(G-L1)`, and disk + log audit after 40-minute confidential dictation confirms 0 bytes of client names, transcripts, `expected_text`, or audio written anywhere on disk or logs `(S-12) (G-M5)`.
  - [x] Full `scripts/check.sh` passes with `>= 80%` test coverage across `src`.
- Result: ✅ 5/5 goals · 7/7 M2 readiness tests (319/319 passed, 94.00% cov) · 0 critical, 0 major · Cost: not tracked on Antigravity

## M3 · Microphone Device Selection

### T-11 · Input microphone selector, local persistence, device switching & error handling
- Owner: backend-coder, frontend-coder
- Depends on: T-08
- Files: src/domain/models.py, src/domain/ports.py, src/audio/_backend.py, src/audio/capture.py, src/dictation/config_sync.py, src/dictation/coordinator.py, src/app/workers.py, src/app/_adapters.py, src/app/container.py, src/app/main.py, src/ui/_studio_hwnds.py, src/ui/widgets/_session_parts.py, src/ui/widgets/session_bar.py, src/ui/studio_window.py, tests/conftest.py, tests/fakes_pipeline.py, tests/fakes_studio.py, tests/audio/test_sounddevice_capture.py, tests/dictation/test_coordinator.py, tests/store/test_json_store.py, tests/ui/test_session_bar.py, tests/e2e/test_cr1_mic_selection.py
- Context: SPEC US-06, §4, §6, §12 · LLD §0.3, §1, §2, §3, §4, §8, §9 · files: docs/CONVENTIONS.md, src/domain/*, src/audio/*, src/dictation/*, src/store/*, src/app/*, src/ui/_studio_hwnds.py, src/ui/widgets/session_bar.py, src/ui/widgets/_session_parts.py, src/ui/studio_window.py, tests/conftest.py, tests/fakes_pipeline.py, tests/fakes_studio.py
- Status: Done
- Acceptance criteria:
  - [x] `AppSettings.input_device_name: str | None = None` (`None` = `"System Default"`, blank/whitespace strings normalized to `None`) persists locally in `studio_store.json` (backwards-compatible with existing `v2` store files) and is excluded from `BackupPayload` (`legal-studio-backup.json`) `(G-02) (G-03) (G-05)`.
  - [x] `AudioSourcePort.select_input_device(device_name: str | None) -> None` and `DictationControllerPort.{list_input_devices, select_input_device}` are defined in `src/domain/ports.py`; `SoundDeviceAudioSource` + `src/audio/_backend.py` list deduplicated OS input device names in order, resolve non-`None` names to PortAudio input indices at `start()` / `check_device_alive()`, raise plain-word `MicUnavailableError` naming the unavailable device if missing/unplugged (never silently falling back to another mic), and `AudioWorker` / `_UnavailableAudioSource` / test fakes (`tests/fakes_pipeline.py`, `tests/fakes_studio.py`) implement the updated ports `(G-01)`.
  - [x] `DictationCoordinator` / `ConfigFormattingSync` syncs `settings.input_device_name` to `AudioSourcePort` on `reload_config()` / `start_or_resume()`, delegates `list_input_devices()` and `select_input_device(device_name)` (refusing mid-session switches while `SessionState.LISTENING` with a warning banner), and persists valid changes via `ConfigStorePort.save_settings(...)` `(G-01) (G-02)`.
  - [x] `LiveMicPanel` / `SessionBar` / `StudioMainWindow` render an `"Input Microphone"` `QComboBox` (`Qt.FocusPolicy.NoFocus`; `"System Default"`, detected OS microphones, or `"{name} (Unavailable)"` when a saved mic is disconnected) and a `"Refresh"` button, both disabled while `SessionState.LISTENING`, with dropdown popups whitelisted via `_PopupHwndFilter` and `src/ui/studio_window.py` staying `<= 300` lines.
  - [x] Unit, UI, and E2E tests (`tests/e2e/test_cr1_mic_selection.py`) pass and full `scripts/check.sh` passes (`>= 80%` coverage, zero `import-linter` violations).
- Result: ✅ 5/5 goals · 344/344 tests (93.32% cov) · 0 critical, 0 major · Cost: not tracked on Antigravity

## Fixes after handover

### FIX-1 · Filter confusing Windows PortAudio mic clutter and refresh device list dynamically
- Owner: debugger
- Files: src/audio/_devices.py, src/audio/_backend.py, src/audio/capture.py, tests/audio/test_sounddevice_capture.py
- Status: Done
- Summary: Filtered Windows PortAudio clutter (`MME`/`WDM-KS`/virtual mappers/`Stereo Mix`/`* ()`), deduplicated real mics preserving 16 kHz-capable DirectSound endpoints, handled 31-char MME truncation, and added locked idle PortAudio re-init on `list_input_devices()` so newly connected headsets/earpods appear on refresh without restart.
- Result: ✅ 361/361 tests (93.53% cov) · 0 critical, 0 major · Cost: not tracked on Antigravity
