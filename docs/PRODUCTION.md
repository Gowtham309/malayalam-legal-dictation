# PRODUCTION — malayalam-legal-dictation

> The production gate. At stage 6 the planner copies the **All projects** section plus the
> section for each project type that applies, marks each item **Applies** (with the task whose
> acceptance criterion proves it, tagged `(G-xx)`) or **N/A** (with a one-line reason), and
> deletes the other sections. At handover every applicable item must be **Built + tested**
> (the proof below passed) or **Waived by the owner** (consequence stated, logged in
> DECISIONS.md). Handover can't be approved while any item is open.

Status values: `Open` · `Built + tested (<test or capture>)` · `Waived by the owner (D-xx: <consequence>)` · `N/A (<reason>)`

## All projects

| ID | Item | Proven by | Task | Status |
|---|---|---|---|---|
| G-01 | Errors reach the user in plain words; no stack traces or raw codes | a test that triggers each error path the spec names and checks the message | T-02, T-03, T-05, T-06, T-07, T-09, T-11 | Built + tested (tests/audio/test_sounddevice_capture.py::test_selected_missing_mic_raises_mic_unavailable_without_fallback, tests/audio/test_sounddevice_capture.py::test_g01_missing_mic_and_permission_denied_raise_plain_mic_unavailable_error, tests/dictation/test_coordinator.py::test_coordinator_syncs_input_device_on_reload_and_start_and_alerts_missing_mic, tests/dictation/test_coordinator.py::test_coordinator_select_input_device_persists_and_refuses_while_listening, tests/e2e/test_cr1_mic_selection.py::test_us06_cr1_mic_selection_persistence_backup_exclusion_and_capture, tests/e2e/test_cr1_mic_selection.py::test_us06_cr1_missing_unplugged_mic_alerts_refresh_recovery_and_system_default, tests/asr/test_whisper_engine.py, tests/word/test_word_scenarios.py, tests/store/test_json_store.py, tests/store/test_backup.py, tests/dictation/test_chunk_queue_and_alerts.py, tests/e2e/test_m1_live_dictation.py) |
| G-02 | Saved data survives a restart of the app | a test that saves, restarts (or reopens the store) and reads it back | T-06, T-11 | Built + tested (tests/store/test_json_store.py::test_store_persists_input_device_name_and_excludes_from_backup, tests/e2e/test_cr1_mic_selection.py::test_us06_cr1_mic_selection_persistence_backup_exclusion_and_capture, tests/store/test_json_store.py::test_s12_store_persists_settings_presets_glossary_and_never_stores_transcripts, tests/ui/test_presets_glossary_dialogs.py::test_presets_dialog_preserves_alignment_on_save_and_reload) |
| G-03 | The SPEC §13 data-safety choice is built (backup/export, undo), or "no backup" is stated in the README | a test of the export/backup/undo path, or the README line | T-05, T-09, T-10, T-11 | Built + tested (tests/store/test_json_store.py::test_store_persists_input_device_name_and_excludes_from_backup, tests/e2e/test_cr1_mic_selection.py::test_us06_cr1_mic_selection_persistence_backup_exclusion_and_capture, tests/store/test_backup.py, tests/word/test_word_scenarios.py, tests/e2e/test_m1_live_dictation.py, tests/e2e/test_m2_readiness.py::test_s11_default_backup_dialog_wiring_and_second_pc_preset_import) |
| G-04 | No secrets in the repo; every key the app reads is listed in `.env.example` | the `check.sh` secret scan + the reviewer's check of config reads | T-01 | Built + tested (tests/domain/test_domain_models.py::test_env_example_and_gitattributes_cover_all_settings_and_eol, scripts/check.sh detect-secrets-hook) |
| G-05 | Every user input is validated (empty, too long, wrong type) | one test per input the spec names | T-06, T-09, T-11 | Built + tested (tests/store/test_json_store.py::test_store_persists_input_device_name_and_excludes_from_backup, tests/store/test_json_store.py::test_store_v2_without_input_device_name_is_backwards_compatible, tests/store/test_json_store.py::test_store_rejects_control_chars_and_oversized_input_device_name, tests/audio/test_sounddevice_capture.py::test_select_input_device_normalizes_unicode_nfc_when_resolving, tests/dictation/test_coordinator.py::test_coordinator_select_input_device_persists_and_refuses_while_listening, tests/ui/test_presets_glossary_dialogs.py, tests/store/test_backup.py) |
| G-06 | A fresh clone installs and runs with the README's commands | the handover tester's fresh-clone run | T-10 | Built + tested (handover fresh-clone run of git clone, uv sync, scripts/fetch_models.py --help, scripts/build_exe.py --dry-run, and scripts/check.sh — 319 passed, 93.76% cov; .results/handover/fresh_clone.png) |

## Local app (desktop, CLI or single-device mobile)

| ID | Item | Proven by | Task | Status |
|---|---|---|---|---|
| G-L1 | Works with no network connection | a test run with the network disabled (or no network calls in the code, per the reviewer) | T-03, T-10 | Built + tested (tests/e2e/test_m2_readiness.py::test_s10_blocked_network_offline_audit_and_zero_online_controls, tests/asr/test_whisper_engine.py::test_s10_offline_engine_zero_network_calls_even_when_network_disabled) |
| G-L2 | An update keeps the user's existing data (schema changes migrate) | a migration test on data saved by the previous version | T-06, T-09 | Built + tested (tests/store/test_json_store.py::test_g_l2_schema_v0_and_v1_migration_preserves_user_data, tests/store/test_backup.py::test_preview_import_rejects_invalid_backup_without_mutating_local_store) |
| G-L3 | Starts with one documented command or a packaged build | the handover tester's run of that command | T-10 | Built + tested (handover fresh-clone smoke launch of uv run python -m src.app.main exiting 0 & build_exe.py --dry-run passing; .results/handover/fresh_clone.png) |

## AI/ML service

| ID | Item | Proven by | Task | Status |
|---|---|---|---|---|
| G-M1 | Quality is measured on a fixed eval set and meets the agreed metric against a baseline | the evaluator's report on the eval set | T-03, T-10 | Built + tested (tests/asr/test_fetch_models_and_eval.py::test_asr_eval_benchmark_mixed_malayalam_english_legal_quality_and_latency, tests/e2e/test_m2_readiness.py::test_g_m1_integrated_asr_and_nlp_legal_eval_benchmark) |
| G-M2 | The model and prompt versions in use are recorded and pinned | the reviewer's check of config + a test that reads them | T-03 | Built + tested (tests/asr/test_profile_catalog.py balanced/fast_low_ram/legal_initial_prompt tests) |
| G-M3 | A model error or timeout gives the user a fallback, not a crash | a test with the model call failing | T-03, T-07 | Built + tested (tests/asr/test_whisper_engine.py, tests/dictation/test_coordinator.py, tests/e2e/test_m1_live_dictation.py::test_build_container_surfaces_missing_model_safety_alert) |
| G-M4 | Spend is capped (per request and per day) | a test that hits the cap | — | N/A (strictly zero-cost offline CPU execution; zero paid APIs, keys, or metered spend) |
| G-M5 | Personal data isn't logged or sent where the owner didn't approve | the reviewer's check of logging and outbound calls | T-07, T-10 | Built + tested (tests/e2e/test_m2_readiness.py::test_s12_40_minute_confidential_zero_disk_and_log_trace_audit, tests/e2e/test_m1_live_dictation.py::test_privacy_zero_dictated_text_on_disk_or_in_logs, tests/audio/test_sounddevice_capture.py::test_audio_package_writes_zero_files_to_disk) |
| G-M6 | User text can't override the system's instructions (prompt injection) | an eval or test with injection attempts | — | N/A (no LLM prompt execution; Whisper ASR outputs raw text and deterministic parser blocks voice Undo) |
