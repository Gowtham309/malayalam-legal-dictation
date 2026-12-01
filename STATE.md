conco# STATE — malayalam-legal-dictation

> Source of truth for resuming. Updated after every task.

| Field | Value |
|---|---|
| Problem | Convert Malayalam legal audio/dictation into accurate Malayalam text directly in MS Word with font, size, and formatting options. |
| Repo | Gowtham309/malayalam-legal-dictation (public) |
| Local folder | D:/MALAYALAM LEGAL DICTATION STUDIO/malayalam-legal-dictation (worktrees in D:/MALAYALAM LEGAL DICTATION STUDIO/malayalam-legal-dictation-wt/; start sessions in D:/MALAYALAM LEGAL DICTATION STUDIO) |
| Status | Active |
| Stage | 7 Build |
| Design | separate system design (external services signal counted) |
| Plugin | dev-team-setup 1.2.0 |
| Runners | off |
| Owner mode | developer |
| Size | medium · signals: AI/ML, external services · 5 stories |
| Milestone | M2 complete (2/2 tasks · 10/10 total) — Stage 8 · Handover |
| Next step | Stage 8 · Known minors sweep, Production check, Architecture/Walkthrough/Owner docs & Fresh-clone check |
| Started | 2026-11-29 17:43 +05:30 · Budget 0 |
| Last updated | 2026-12-01 23:39 +05:30 |

## Config
- Owner: Gowtham
- GitHub owner: Gowtham309
- Approval mode: batch-low-risk
- Cost mode: quality
- Visuals: installed (Playwright, Pillow, Markdown; Mermaid skipped without npm)

## Team
| Agent | Model | Why on this project |
|---|---|---|
| frontend-coder | Flash (Sonnet) | Builds M1 Studio UI, non-pausing toolbar, font/preset pickers, and glossary/backup dialogs |
| backend-coder | Flash (Sonnet) | Builds M2–M7: audio/VAD, speech router, legal normalizer/glossary, Word COM/focus bridge, atomic JSON store |
| tester | Flash (Sonnet) | Writes and runs unit, integration, zero-disk-trace, and soak tests |
| reviewer | Pro (Opus) | Read-only review for security, zero-disk privacy, focus safety, and conventions |
| debugger | Pro (Opus) | Fixes test or check failures on task branches |
| docs | Flash-Lite (Haiku) | Writes README, user guide, and architecture notes |

## Open work
- Tasks in progress live on `wip/*` branches (see `taskgit.sh list`); their step states are in each branch's TASK_PROGRESS.md.

## Open decisions (waiting for the owner)
- none

## How to run
```bash
uv sync            # python deps
# npm ci           # frontend deps
# uv run ...       # start commands
```

## Known minors
Minor review findings shown on cards and not fixed yet. At handover every one of ≈5 min or less is
fixed; any left needs the owner's waiver.
| Task | Where | Fix | Size |
|---|---|---|---|
| T-01 | `src/ui/studio_window.py:106-107` | Apply `SessionState.IDLE` before formatting/warnings so initial warning isn't cleared | ≈2 min |
| T-01 | `src/ui/widgets/formatting_bar.py:121-126` | Add exclusive `QButtonGroup` to alignment buttons | ≈3 min |
| T-01 | `src/app/main.py:162-177` | Import `StudioMainWindow` directly instead of catching `ModuleNotFoundError` | ≈3 min |
| T-01 | `src/app/main.py:152` | Validate JSON array elements without `# type: ignore[valid-type]` | ≈2 min |
| T-01 | `src/ui/widgets/formatting_bar.py:138,250` | Format `font_size_pt` with `:g` instead of `int()` | ≈1 min |
| T-03 | `src/asr/whisper_engine.py:71-85` | Catch `OSError` in local dir validation and raise `ModelLoadError` | ≈2 min |
| T-03 | `src/asr/whisper_engine.py:137-227` | Extract `_decode_segments` so `load_profile`/`transcribe` stay `<=40` lines | ≈2 min |
| T-03 | `src/asr/whisper_engine.py:152-168` | Release prior `_model` after dir validation before loading new profile | ≈2 min |
| T-03 | `src/asr/whisper_engine.py:182` | Return exact `(hotwords, count)` from `_select_hotwords` | ≈1 min |
| T-03 | `src/asr/whisper_engine.py:187,200` | Snapshot `_model` & `_active_spec` locally in `transcribe` | ≈1 min |
| T-03 | `src/asr/whisper_engine.py:221-225` | Drop `duration_ms` from debug log (log `latency_ms` & `seq_id` only) | ≈1 min |
| T-03 | `scripts/fetch_models.py:66,90` | Add clean error handling in `download_model` & derive choices from enum | ≈2 min |
| T-02 | `src/audio/vad_segmenter.py:248-252` | Track actual trailing non-speech frames in `_emit_hard_split` | ≈5 min |
| T-02 | `src/audio/vad_segmenter.py:223-228` | Preserve prior silence frames in `_emit_soft_split` | ≈2 min |
| T-02 | `src/audio/__init__.py:3-13` | Drop internal protocols from `__all__` | ≈2 min |
| T-02 | `src/audio/capture.py:120-149` | Clear `_active_device_name` on teardown | ≈2 min |
| T-02 | `src/audio/vad_segmenter.py:155-166` | Reset Silero RNN state inside `flush()` | ≈2 min |
| T-04 | `src/nlp/legal_normalizer.py:90-96` | Require dots/spaces/uppercase on `O.S.`/`C.C.`/`O.P.` etc. | ≈3 min |
| T-04 | `src/nlp/legal_normalizer.py:60-64` | Support spoken-decimal currency phrases | ≈3 min |
| T-04 | `src/nlp/legal_normalizer.py:229-248` | Guard single-segment backtrack in `_normalize_slash_hyphen` | ≈2 min |
| T-05 | `src/word/com_bridge.py:52-270` | Extract undo/guard helpers so `WordComBridge` `<=200` lines | ≈4 min |
| T-05 | `src/word/focus_guard.py:63-111` | Configure `ctypes` `argtypes`/`restype` & `wintypes.HWND` | ≈3 min |
| T-05 | `src/word/com_bridge.py:105,149,184` | Reuse snapshot between `check_guard` and `_require_snapshot` | ≈3 min |
| T-05 | `src/word/com_client.py:124-130` | Re-raise `MODAL_HRESULTS` in `_try_protected_view_snapshot` | ≈1 min |
| T-07 | `src/dictation/config_sync.py:93-98` | Pass live `on_alert` callback instead of stale `state` snapshot in `apply_preset` | ≈2 min |
| T-07 | `src/dictation/coordinator.py:209-211` | Guard losing `_pause_with_reason` branch from emitting paused banner after stop/error | ≈2 min |
| T-08 | `src/app/container.py:214-215` | Update `ConfigFormattingSync` metadata ahead of `load_profile()` when models missing | ≈5 min |
| T-08 | `src/app/_word_worker.py:97-101` | Call `self.shutdown()` if `com_init` raises in `start()` | ≈2 min |
| T-08 | `src/ui/_studio_hwnds.py:48-51` | Guard `_is_watched_widget` with `shiboken6.isValid(watched)` | ≈1 min |
| T-08 | `src/app/main.py:36-149` | Move unused `_Bootstrap*` stubs to test helpers & review LLD §9 single-instance guard | ≈10 min |

## Context additions
Context gaps agents reported (`Context gap:` in a REPORT). The Orchestrator adds these to the
`Read:` field for that role on top of the per-role defaults in brief-template.md.
| Role | Also read | Why (from gap report) |
|---|---|---|
| frontend-coder | `src/domain/constants.py` | UI labels (`OFFLINE_BADGE_TEXT`, `APP_DISPLAY_NAME`, default fonts) |
| reviewer | `pyproject.toml`, `.env.example`, `.gitattributes`, `.secrets.baseline`, `scripts/check.sh` | Needed for config/secret gate verification |

## Notes for the next session
-
