# Codebase walkthrough — Malayalam Legal Dictation Studio

> A guided tour so the owner can understand, own and explain this code. Written at handover
> by the architect.

## 1. Read these first (in order)
1. [`src/domain/ports.py`](../src/domain/ports.py) *(with `src/domain/models.py`, `src/domain/enums.py`, `src/domain/errors.py`, `src/domain/constants.py`)*: Defines all 7 `Protocol` interfaces (`AudioSourcePort`, `SpeechTranscriberPort`, `TextProcessorPort`, `WordTargetPort`, `ConfigStorePort`, `StudioViewPort`, `DictationControllerPort`), volatile RAM dataclasses (`AudioChunk`, `LastInsertionRef`), strict `extra="forbid"` Pydantic schemas, and `DomainError` subclasses. Every layer talks exclusively through these contracts.
2. [`src/app/container.py`](../src/app/container.py): The single composition root (`build_container()`, `AppFactories`, `AppContainer`). Shows how real adapters, Qt worker threads (`AsrWorker`, `AudioWorker`, STA `WordComWorker`, 150 ms `SessionTimerController`), and default `BackupDialog` refresh (`_make_default_backup_opener()`, `_apply_backup_import()`) are wired cleanly with deterministic shutdown.
3. [`src/dictation/coordinator.py`](../src/dictation/coordinator.py): Owns the `SessionState` machine (`IDLE`, `LISTENING`, `PAUSED`, `STOPPED`), 150 ms Word focus guard polling, graceful vs unsafe pause flushes, and delegation to `ChunkPipeline` (`src/dictation/pipeline.py`), `BoundedChunkQueue` (`src/dictation/chunk_queue.py`), `ConfigFormattingSync` (`src/dictation/config_sync.py`), and `WordActionHandler` (`src/dictation/word_actions.py`).
4. [`src/word/com_bridge.py`](../src/word/com_bridge.py): Enforces single-document locking (`lock_active_document()`), Win32 focus/modal/Read-Only/selection safety (`Win32FocusGuard`), Complex-Script Malayalam (`NameBi` / `SizeBi`) vs English (`Name` / `Size`) formatting, forward-only layout presets, and range-verified single-phrase Undo (`LastInsertionRef`).
5. [`src/store/backup.py`](../src/store/backup.py): Implements second-PC portable preset/glossary export (`export_backup_file()`) with scoped temporary-file cleanup (`cleanup_temp_files()`), strict validation (`read_and_validate_backup()` using `BackupPayload`), collision detection (`build_import_preview()`), and conflict-aware merging (`merge_backup_items()` with `DefaultIdSets`).

## 2. Follow one request end to end

Below is the exact runtime trace of **one spoken dictation utterance** (assuming the user has already clicked **Start Dictation**, triggering `StudioMainWindow._connect_signals()` at `src/ui/studio_window.py:129` → `DictationCoordinator.start_or_resume()` at `src/dictation/coordinator.py:106-130` → `AudioWorker.start()` → `SoundDeviceAudioSource.start()`):

1. **PortAudio microphone callback → 16 kHz RAM frame slicing**
   - PortAudio calls `SoundDeviceAudioSource._audio_callback()` (`src/audio/capture.py:169-191`).
   - `_audio_callback()` reshapes the incoming `float32` buffer to mono (`179`), computes live RMS (`182`), and calls `self._process_samples(mono)` (`src/audio/capture.py:183`, defined at `193-204`).
   - `_process_samples()` calls `feed_mono_into_segmenter()` (`src/audio/capture.py:201-203` → `src/audio/_backend.py:164-178`), slicing buffered PCM into exact `512`-sample (`32 ms`) frames.

2. **Silero ONNX VAD segmentation & pause isolation**
   - `feed_mono_into_segmenter()` feeds each 512-sample frame into `VadSegmenter.feed_frame()` (`src/audio/_backend.py:174` → `src/audio/vad_segmenter.py:143-153`).
   - `VadSegmenter.feed_frame()` calls `SileroOnnxVadRunner.prob()` (`src/audio/vad_segmenter.py:149` → `src/audio/vad_segmenter.py:86-102`) on CPU `onnxruntime`.
   - When speech ends after `>= 400 ms` silence (or hits a 2800–5500 ms soft/hard split), `VadSegmenter._handle_speech_frame()` (`src/audio/vad_segmenter.py:188-206`) emits a finished in-RAM `AudioChunk` (`src/domain/models.py:31-49`) via `_emit_silence_ended()` (`214-226`), `_emit_soft_split()` (`228-233`), or `_emit_hard_split()` (`235-264`) → `_build_chunk()` (`275-292`).
   - `SoundDeviceAudioSource._audio_callback()` pushes live RMS to `on_level(rms)` (`src/audio/capture.py:188`) and passes each emitted `AudioChunk` to `on_chunk(chunk)` (`src/audio/capture.py:190-191`).

3. **Bounded RAM queueing & `AsrWorker` QThread wakeup**
   - `on_chunk(chunk)` enters `_handle_chunk()` inside `AudioWorker.start()` (`src/app/workers.py:119-122`), which calls `on_chunk(chunk)` (line `120`, bound to `DictationCoordinator.on_audio_chunk()`) and then `self._on_chunk_enqueued()` (line `122`, bound to `AsrWorker.notify_chunk_available()`).
   - `DictationCoordinator.on_audio_chunk()` (`src/dictation/coordinator.py:171-176`) verifies `SessionState.LISTENING` (`173`) and calls `self._pipeline.enqueue(chunk)` (`176`) → `ChunkPipeline.enqueue()` (`src/dictation/pipeline.py:66-78`) → `BoundedChunkQueue.enqueue()` (`src/dictation/chunk_queue.py:56-75`), capping RAM depth at `3` (`CHUNK_QUEUE_MAX_SIZE`) or activating the CPU-lag badge (`src/dictation/pipeline.py:76`).
   - `AsrWorker.notify_chunk_available()` (`src/app/workers.py:66-71`) emits the queued Qt signal `self._drain_requested.emit()` (`71`), waking `AsrWorker._drain_queue()` (`src/app/workers.py:81-96`) on the dedicated ASR `QThread`.
   - `_drain_queue()` calls `self._process_next_chunk()` (`90`), wired at `src/app/container.py:160-163` to `DictationCoordinator.process_next_chunk()` (`src/dictation/coordinator.py:178-180`) → `ChunkPipeline.process_next()` (`src/dictation/pipeline.py:80-87`).

4. **Offline Whisper inference (`faster-whisper` `int8` CPU)**
   - `ChunkPipeline.process_next()` (`src/dictation/pipeline.py:80-87`) pops the oldest `(chunk, enqueued_at)` via `BoundedChunkQueue.pop_oldest()` (`src/dictation/pipeline.py:83` → `src/dictation/chunk_queue.py:81-84`) and calls `self._run_chunk(chunk, enqueued_at)` (`src/dictation/pipeline.py:86`, defined at `95-124`).
   - `ChunkPipeline._run_chunk()` calls `self._ports.asr.transcribe(chunk)` (`src/dictation/pipeline.py:98`).
   - `_CachedAsrAdapter.transcribe()` (`src/app/_adapters.py:100-101`) delegates to `OfflineWhisperEngine.transcribe()` (`src/asr/whisper_engine.py:242-262`), which snapshots `_model`, `_active_spec`, and `_hotwords` (`244-246`) and calls `_decode_segments()` (`255`, defined at `118-150`).
   - `_decode_segments()` runs `model.transcribe(..., language="ml", vad_filter=False, condition_on_previous_text=False, initial_prompt=spec.initial_prompt, prefix=None, hotwords=hotwords)` (`127-136`) and returns `NFC`-normalized text (`150`).

5. **Command parsing, glossary replacement, legal normalization & script spans**
   - For non-blank `raw_text`, `ChunkPipeline._run_chunk()` (`src/dictation/pipeline.py:100-101`) calls `self._ports.nlp.process(raw_text, chunk.is_pause_isolated)` → `TextGlossaryProcessor.process()` (`src/nlp/processor.py:59-72`).
   - `TextGlossaryProcessor.process()` normalizes to `NFC` (`61`), checks `parse_isolated_command()` (`65` → `src/nlp/command_parser.py:56-69`, matching commands only when `is_pause_isolated=True` and never matching `"undo"`), applies longest-first stem-safe aliases via `GlossaryMatcher.apply()` (`69` → `src/nlp/glossary_matcher.py:65-70`), formats legal numbers/INR/citations via `normalize_legal_text()` (`70` → `src/nlp/legal_normalizer.py:290-297`), splits contiguous runs via `_split_script_spans()` (`71` → `src/nlp/processor.py:24-46`), and returns `ProcessedOutput` (`72`).

6. **STA COM marshaling, Win32 focus guard & MS Word insertion**
   - `ChunkPipeline._run_chunk()` calls `self._insert_processed(processed)` (`src/dictation/pipeline.py:102`, defined at `155-165`), which checks `self._ports.word.check_guard()` (`156`) and invokes `self._ports.word.insert_spans()` (`162`).
   - `StaWordProxy.insert_spans()` (`src/app/_word_worker.py:177-183`) calls `self._worker.invoke(...)` (`181`) → `WordComWorker.invoke()` (`src/app/_word_worker.py:121-138`), emitting `_invoke_sig.emit(req)` (`129`) across to `WordComWorker._on_invoke()` (`140-158`) on `_StaComThread` (`42-64`, where `pythoncom.CoInitialize()` ran).
   - `WordComBridge.insert_spans()` (`src/word/com_bridge.py:140-156`) calls `self._prepare_insertion()` (`143`, defined at `217-231`), executing `self._check_guard_with_snapshot()` (`220`, defined at `233-244`) → `Win32FocusGuard.check()` (`src/word/focus_guard.py:149-164`) + `PyWin32WordComClient.get_snapshot()` (`src/word/com_client.py:100-122`) + `_check_snapshot_guard()` (`src/word/com_bridge.py:52-61`), and resolving missing fonts via `resolve_formatting()` (`src/word/com_bridge.py:225` → `src/word/formatting.py:98-118`).
   - Each span is typed via `self._com.insert_text_run()` (`src/word/com_bridge.py:149` → `PyWin32WordComClient.insert_text_run()` at `src/word/com_client.py:142-153`), assigning `rng.Text = text` (`149`), applying Complex-Script (`NameBi`/`SizeBi`/`BoldBi`) or Latin (`Name`/`Size`/`Bold`) formatting via `apply_range_formatting()` (`150` → `src/word/formatting.py:166-174`), and collapsing `sel.SetRange(end, end)` (`152`).
   - `WordComBridge.insert_spans()` verifies inserted text with `self._com.read_range_text()` (`src/word/com_bridge.py:155`) and updates the single volatile `LastInsertionRef` via `self._record_ref()` (`156`, defined at `261-268`).

7. **Cross-thread UI refresh (Undo & CPU-lag status)**
   - `ChunkPipeline._insert_processed()` emits `self._ports.view.on_undo_available(self._ports.word.can_undo())` (`src/dictation/pipeline.py:165`), and `_run_chunk()` checks `self._queue.record_completion(latency_ms)` (`108`) to clear CPU lag (`116`).
   - `_ViewProxy` (`src/app/_adapters.py:48-80`) forwards both calls to `StudioMainWindow` (`src/ui/studio_window.py`), whose `on_undo_available()` (`260-262`) emits `_undo_available_sig` across threads to `CommandToolbarPanel.set_undo_available()` (`src/ui/widgets/toolbar_panel.py:70-72`, connected at `src/ui/studio_window.py:140`) without stealing focus from Word (`WS_EX_NOACTIVATE` applied at `src/ui/studio_window.py:235` via `src/ui/win32_style.py:27-51`).

## 3. How the layers fit
- **Layer map & `import-linter` contracts (`pyproject.toml:75-111`)**:
  - **Contract 1 — `"Inward layer hierarchy"` (`layers`)**: `src/app/` → `src/ui/`, `src/dictation/`, `src/audio/`, `src/asr/`, `src/nlp/`, `src/word/`, `src/store/` → `src/domain/`. Dependencies point strictly inward; `src/domain/` imports nothing else in `src/`.
  - **Contract 2 — `"Sibling modules independent"` (`independence`)**: None of the 7 middle-layer packages (`src/ui/`, `src/dictation/`, `src/audio/`, `src/asr/`, `src/nlp/`, `src/word/`, `src/store/`) may import each other. All cross-module calls go through `src/domain/ports.py` Protocols.
  - **Contract 3 — `"UI isolated from OS audio, ASR, and Word COM"` (`forbidden`)**: `src/ui/` is forbidden from importing `sounddevice`, `faster_whisper`, `ctranslate2`, `win32com`, or `pythoncom`.
- **Composition root**: `src/app/container.py` (`build_container()`, `AppFactories`, `AppContainer`) instantiates concrete adapters, wraps `SpeechTranscriberPort` in `_CachedAsrAdapter` (`src/app/_adapters.py`), wraps `WordTargetPort` in `StaWordProxy` + `WordComWorker` (`src/app/_word_worker.py`), wraps `AudioSourcePort` in `AudioWorker` (`src/app/workers.py`), and attaches `StudioMainWindow` (`src/ui/studio_window.py`) via `_ViewProxy` and `_WhitelistRelay`.

## 4. How to extend it
| I want to… | Touch these files | Pattern to copy |
|---|---|---|
| add a voice command & toolbar button | `src/domain/enums.py` (`VoiceCommand`), `src/nlp/command_parser.py` (`_COMMAND_ALIASES`), `src/word/formatting.py` (`COMMAND_TEXT_MAP`) or `src/word/com_bridge.py`, `src/ui/widgets/toolbar_panel.py` (`_COMMAND_SPECS`) | Add enum value, pause-isolated aliases, Word COM symbol/paragraph handler, and `_COMMAND_SPECS` tuple |
| add a dialog or UI panel | `src/ui/dialogs/` (new `QDialog`), `src/ui/dialogs/_common.py` (`init_dialog_shell()`), `src/ui/studio_window.py`, `src/app/container.py` | Copy `BackupDialog` (`src/ui/dialogs/backup_dialog.py`) + `_make_default_backup_opener()` (`src/app/container.py`); `_PopupHwndFilter` automatically whitelists visible `QDialog` HWNDs |
| swap an audio, ASR, NLP, Word, or store adapter | `src/domain/ports.py` (target `Protocol`), new adapter in `src/audio/`, `src/asr/`, `src/nlp/`, `src/word/`, or `src/store/`, `src/app/container.py` (`build_container()` / `AppFactories`) | Copy `OfflineWhisperEngine` (`SpeechTranscriberPort`) or `WordComBridge` (`WordTargetPort`) and inject via `AppFactories` |
| add an ASR profile or legal normalizer rule | `src/domain/enums.py` (`EngineProfile`), `src/asr/profile_catalog.py` (`PROFILE_CATALOG`), `src/nlp/legal_normalizer.py` | Add `ModelProfileSpec` entry in `PROFILE_CATALOG` or a pure helper pass chained inside `normalize_legal_text()` |

## 5. Tests
- **Where tests live**:
  - Shared Protocol fakes: `tests/conftest.py` (fixtures loading `assets/defaults/*.json` + re-exports), `tests/fakes_pipeline.py` (`FakeAudioSource`, `FakeSpeechTranscriber`, `FakeTextProcessor`, `FakeWordTarget`), `tests/fakes_studio.py` (`FakeConfigStore`, `FakeStudioView`, `FakeDictationController`), and `tests/word/conftest.py` (`FakeWin32Backend`, `FakeWordComClient`).
  - Unit & scenario suites: `tests/domain/`, `tests/audio/`, `tests/asr/`, `tests/nlp/`, `tests/word/`, `tests/store/`, `tests/dictation/`, `tests/ui/`, `tests/test_smoke.py`.
  - End-to-end & M2 readiness suites: `tests/e2e/test_m1_live_dictation.py` (real `AppContainer`, QThreads, `StudioMainWindow`, `S-01`–`S-08`, privacy audit) and `tests/e2e/test_m2_readiness.py` (`S-06` 45-min soak, `S-10` blocked-network audit, `S-11` second-PC backup + missing-font fallback, `S-12` 40-min confidential trace audit, `G-M1` integrated ASR+NLP eval, packaging dry-run).
- **Commands**:
  - **Full gate + coverage (`>= 80%`)**: `bash scripts/check.sh` *(or `uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=80` with `QT_QPA_PLATFORM=offscreen`)*
  - **Fast gate (skip coverage)**: `CHECK_NO_COVERAGE=1 bash scripts/check.sh` *(or `uv run pytest -q`)*
  - **Targeted test / file**:
    ```powershell
    $env:QT_QPA_PLATFORM = "offscreen"
    uv run pytest tests/dictation/test_coordinator.py -k test_pause
    ```
  - **Packaging validation**: `uv run python scripts/build_exe.py --dry-run`

## 6. Talking points
- **Three key design decisions & trade-offs**:
  1. **Strictly Offline-Only CPU ASR (`D-01`, `D-02`)**: Choosing `faster-whisper` (`ctranslate2` `int8`) + `silero-vad` ONNX over unofficial Google Web Speech or PyTorch avoids API accounts, ~50 req/day IP caps, privacy leaks, and ~2 GB PyTorch overhead while keeping speech transcription swappable behind `SpeechTranscriberPort`.
  2. **Dedicated STA COM thread + Win32 focus guard + Word Range typing (`D-05`)**: Running `PyWin32WordComClient` inside `WordComWorker` (`pythoncom.CoInitialize()`) paired with `Win32FocusGuard` and Complex-Script `NameBi`/Latin `Name` range formatting prevents cross-thread COM crashes, protects user clipboards, and blocks stray typing into dialogs, Read-Only docs, or third-party apps.
  3. **Zero-disk-trace volatile RAM contracts (`D-T2-01`)**: `AudioChunk`, `BoundedChunkQueue` (max 3), and single-phrase `LastInsertionRef` stay strictly in RAM; only `PersistedStore` (*studio_store.json*) and portable `BackupPayload` (*legal-studio-backup.json*) touch disk via atomic `os.replace`, guaranteeing zero leaked transcripts or audio.
- **Hardest bug solved (`GlossaryDialog` `deleteLater()` access violation in `_PopupHwndFilter`)**:
  - When `StudioMainWindow._run_dialog()` (`src/ui/studio_window.py:187-192`) called `dialog.deleteLater()` after `GlossaryDialog.exec()`, Qt emitted synchronous `Hide`/`Close`/`DeferredDelete` events through the application-wide event filter while child widgets and the dialog wrapper were mid-teardown. Querying `isWindow()`, `winId()`, or `topLevelWidgets()` synchronously inside `eventFilter()` risked touching deleted C++/Shiboken objects (Windows access violation).
  - **Fix (`src/ui/_studio_hwnds.py:16-123`)**: `_PopupHwndFilter` tracks `owner` via weakref (weakref.ref, `weakref.WeakMethod`, and `weakref.finalize`), connects `owner.destroyed` to `mark_deleting()`, checks `shiboken6.isValid()` on both `_is_valid_top_level()` and `_is_watched_widget()` (`48-53`), catches `DeferredDelete` on `owner` (`119-120`), and defers all HWND scans out of synchronous teardown via `QTimer.singleShot(0, self._flush)` (`98-110`), while `StudioMainWindow.closeEvent()` calls `self._popup_filter.detach()` (`src/ui/studio_window.py:241`).
- **What we would do next with more time**:
  - Run an on-device benchmark comparing `large-v3-turbo-ct2` (`beam_size=1`) vs `small` (`beam_size=2`) on real Malayalam legal courtroom recordings using an 8 GB RAM CPU-only Windows 10/11 laptop.
  - Extract `_BootstrapConfigStore` and `_BootstrapController` (`src/app/main.py:36-149`) into test utilities and add an OS single-instance mutex so launching a second instance focuses the existing Studio toolbar.
  - Add a manual/self-hosted Windows runner smoke script exercising `PyWin32WordComClient` against an installed desktop MS Word process and wrap the PyInstaller `--onedir` output in a Windows installer.
