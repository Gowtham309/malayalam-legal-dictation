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
| Size | Small (CR-1 M3 change alone · 0 signals · 1 story `US-06`) · medium overall |
| Milestone | M3 · Microphone Device Selection (CR-1) |
| Next step | T-11 · Input microphone selector, local persistence, device switching & error handling |
| Started | 2026-11-29 17:43 +05:30 · Budget 0 |
| Last updated | 2026-12-02 15:36 +05:30 |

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

> *(All `<= 5 min` known minors were resolved in Stage 8 Handover; `T-08` `src/app/main.py:36-149` was explicitly waived by the owner as [`D-08`](DECISIONS.md).)*

## Context additions
Context gaps agents reported (`Context gap:` in a REPORT). The Orchestrator adds these to the
`Read:` field for that role on top of the per-role defaults in brief-template.md.
| Role | Also read | Why (from gap report) |
|---|---|---|
| frontend-coder | `src/domain/constants.py` | UI labels (`OFFLINE_BADGE_TEXT`, `APP_DISPLAY_NAME`, default fonts) |
| reviewer | `pyproject.toml`, `.env.example`, `.gitattributes`, `.secrets.baseline`, `scripts/check.sh` | Needed for config/secret gate verification |
| planner | `src/domain/models.py`, `src/domain/ports.py`, `src/audio/_backend.py`, `src/ui/widgets/session_bar.py`, `src/ui/studio_window.py` | Needed to map ports and UI/audio wiring for CR impact |
| architect | `src/app/workers.py`, `src/app/_adapters.py`, `src/ui/widgets/session_bar.py` | Needed to check all `AudioSourcePort` and `SessionBar` forwarding contracts |

## Notes for the next session
-
