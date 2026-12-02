# High-level design — Malayalam Legal Dictation Studio

> Derived from approved [`docs/SPEC.md`](SPEC.md) and stress-tested against [`docs/scenarios.md`](scenarios.md) (`S-01`–`S-13`, `G-1`–`G-12`).
> Technology-agnostic module architecture; specific runtime frameworks, speech models, and OS libraries are selected in LLD/ADR.

## Problem & goal
Enable a lawyer on a standard CPU-only Windows 10/11 PC (8–16 GB RAM, USB/headset microphone) to dictate Malayalam mixed with English legal terms live phrase-by-phrase (~2–3 seconds per phrase) directly into an already-open desktop Microsoft Word document as standard Unicode text, with zero human typist, zero subscription cost (`₹0`), zero external user accounts, offline-first client privacy (zero dictated text, transcripts, or audio saved to disk), safe Word focus/dialog/selection guards with non-pausing Studio toolbar controls, button-only single-phrase Undo, installed Malayalam Unicode & English fonts, legal layout presets, and a portable custom legal glossary via manual Export/Import backup.

## Users & main use cases
- **Primary user**: Lawyer drafting petitions, affidavits, plaints, bail applications, and court notices across multiple daily 15–45 minute sessions on Windows 10/11 desktop MS Word (optionally transferring presets and glossary to a second Windows PC via manual backup).
- **Main use cases (from `SPEC.md §4`)**:
  1. **Live mixed-script dictation into open MS Word** (`US-01`, `US-02`, `US-06`): Select the input microphone (`System Default` or a specific USB/headset/built-in mic), speak Malayalam + English legal terms with pause-delimited voice commands or clickable Studio toolbar buttons, insert formatted Unicode text at the Word cursor, safely pause on Word close/dialog/focus loss/selection, and undo the last inserted phrase via button only.
  2. **Malayalam Unicode / English font switching & legal layout presets** (`US-04`): Select installed Unicode Malayalam and English fonts, sizes, text styles, numbered headings, and court presets (`Legal Petition`, `Affidavit`, `Court Notice`) without breaking existing document formatting.
  3. **Offline default & optional zero-cost no-account online mode** (`US-03`): Start offline with zero network calls; optionally toggle a verified ₹0 no-account online mode behind an explicit online-audio privacy confirmation dialog with automatic fallback to Offline Mode (or remain strictly offline-only if no viable free no-account option exists).
  4. **Custom legal glossary, presets & manual Export/Import backup** (`US-05`): Add/edit/remove custom terms and layout presets locally, manually export/import `legal-studio-backup.json` across Windows PCs with batch conflict handling, and guarantee zero dictated text or audio on disk.

## Scope
- **In**:
  - Selectable Windows input microphone (`System Default` or specific detected USB/headset/built-in mic, with `Refresh` and per-PC local persistence), live microphone capture, and ~2–3s balanced phrase recognition for mixed Malayalam + English legal speech on CPU-only Windows 10/11 PCs (8–16 GB RAM).
  - Pause-delimited starter English & Malayalam punctuation/break/heading commands (`[pause] command [pause]`) plus clickable Studio toolbar equivalents for all starter commands.
  - Direct live phrase insertion into an already-open editable desktop MS Word document with installed Malayalam Unicode fonts, English font, font size, bold/italic/underline, alignment, numbered heading controls, and legal layout presets.
  - Whitelisted non-pausing Studio toolbar clicks, immediate pause-and-alert safety on third-party focus, Word close, blocking Word dialogs, secondary Word document switch, read-only/Protected View documents, or non-empty text selections, and button-only single-phrase Undo (`LastInsertionRef` covering the spoken phrase + trailing Studio toolbar punctuation/breaks).
  - Offline by default (`₹0`, zero accounts); conditional strictly ₹0 no-account internet mode behind explicit online-audio privacy warning and seamless offline fallback.
  - Local persistence of presets and custom legal glossary (including directional aliases and starter defaults), atomic writes, startup corruption recovery, and manual Export/Import backup across Windows PCs.
  - Hard privacy boundary: zero dictated text, transcripts, client names, or audio clips stored on disk.
- **Out** *(copied verbatim from `SPEC.md §11`)*:
  - Pre-recorded audio file batch transcription (live microphone dictation only, per Round 1 Q1).
  - Full built-in Word-replacement document editor or pre-insertion floating text editor inside the app (types directly phrase-by-phrase into an already-open MS Word window, per Round 1 Q2 & Round 2 Q2).
  - macOS, Linux, mobile devices, and browser-based Word Online support (Windows PC with desktop MS Word only, per Round 2 Q3).
  - Paid cloud speech APIs, subscriptions, or external user accounts (strictly zero cost and no accounts, per Round 3 Q1).
  - Legacy non-Unicode Malayalam font encodings such as ML-TT, FML, or ASCII-mapped fonts (Unicode fonts only, per Round 3 Q3).
  - Storing past dictated text, searchable dictation history, or audio recordings on disk, and voice-triggered undo commands (client privacy & button-only undo safety, per Round 3 Q4 & Round 4 Q2).
  - Automatic cloud sync or user accounts across multiple PCs (second-PC sharing is manual Export/Import backup file only, per Round 5 Q1).

## Success metrics
- **Phrase latency & session stability**: Balanced end-to-end phrase delivery within **~2–3 seconds** on CPU-only Windows 10/11 (8–16 GB RAM); zero unbounded memory growth or crash across continuous **45-minute** sessions (including 40s silence gaps and 15s unbroken speech).
- **Legal output fidelity**: Mixed Malayalam Unicode + English legal script accuracy; **0%** false triggers on continuous phrases containing command words (e.g., `"limitation period"`, `"notice period"`); deterministic formatting of legal numbers, fractions, land units (`cents`, `Ares`), Indian Rupee values (`₹ 2,50,000/-`), and citations (`O.S. No. 142/2026`); accurate glossary enforcement without corrupting Malayalam inflections.
- **Document & focus safety**: **0** characters typed into non-Word apps, wrong Word windows, Protected View/Read-Only docs, or over unintended highlighted text; **100%** of Studio toolbar clicks keep live dictation active; `"Undo last phrase"` removes the latest spoken phrase + attached trailing toolbar punctuation/breaks or warns cleanly after manual Word edits.
- **Privacy, portability & cost**: **0 bytes** of dictated audio, transcripts, or client text written to disk; **0** network packets in Offline Default; **100%** backup round-trip fidelity (with safe batch conflict merge and power-cut fallback); **`₹0` cost / 0 accounts**.

## Modules
| Module | Responsibility | Talks to |
|---|---|---|
| **M1 · Studio UI & Non-Pausing Toolbar (`StudioUI`)** | Compact Windows control shell: Mic `Start`/`Pause`/`Stop`, input microphone selector + `Refresh` button (`System Default` or specific OS input device, locked while `Listening`), live audio level meter, CPU-lag & Word safety banners, Offline/Optional Online toggle + privacy warning dialog, clickable toolbar equivalents for **all** starter punctuation/break commands, `Numbered Heading` / `Body Text` control, `"Undo last phrase"` button, installed Malayalam Unicode & English font pickers, font size/style buttons, preset manager, and glossary + Export/Import backup dialogs (with batch conflict picker). Exposes its window handle (`studio_hwnd`) so Studio interactions never trigger Word focus-loss pause. | `M2 (DictationCoordinator)`, `M7 (ConfigGlossaryStore)` |
| **M2 · Dictation Session Coordinator (`DictationCoordinator`)** | Owns the live dictation state machine (`Idle`, `Listening`, `Paused`, `Stopped`), coordinates the bounded in-RAM phrase queue (`max 3` phrases, zero disk spill) and CPU-lag status alerts, syncs selected input microphone preference into `M3` and exposes device list refresh to `M1`, routes spoken output and Studio toolbar command/style actions uniformly into `M6`, handles `Pause`/`Stop` graceful in-flight flush, and executes immediate pause transitions on `M6` safety alerts or `M3` mic disconnect. | `M1 (StudioUI)`, `M3 (AudioCaptureVAD)`, `M4 (SpeechEngineRouter)`, `M5 (TextGlossaryProcessor)`, `M6 (WordBridge)` |
| **M3 · Audio Capture & Pause/VAD Segmenter (`AudioCaptureVAD`)** | Enumerates OS input microphones, selects and captures 16 kHz mono PCM from the chosen Windows microphone (or `System Default`) strictly in RAM, emits live mic level metrics, detects missing/unavailable selected mic, permission denial, or mid-session unplug, applies a noise-gated silence filter (ignoring extended silence such as 40s pauses), segments speech at natural pauses into ~2–3s phrases (with hard max-window splitting at ~4–6s low-energy frames for long unbroken utterances), and tags pre/post-pause isolated segments for command parsing. | Local Windows Microphone Input (external), `M2 (DictationCoordinator)` |
| **M4 · Speech Engine Router & ASR Adapters (`SpeechEngineRouter`)** | Defaults at startup to the local **Offline CPU Speech Engine** (zero network calls, zero accounts, glossary vocabulary biasing). Optionally hosts a **Zero-Cost No-Account Online ASR Adapter** *only* if verified reliable at ₹0 with no accounts (otherwise omitted with no dead UI controls); enforces explicit privacy confirmation before switching, bounds online requests with a ~4s timeout, holds the active phrase's raw PCM in RAM until recognized, and automatically falls back to Offline Mode and locally re-processes any interrupted in-flight phrase on connection drop. | `M2 (DictationCoordinator)`, `M7 (ConfigGlossaryStore)`, Optional Free No-Account Online ASR (external, gated) |
| **M5 · Command Parser, Legal Normalizer & Glossary (`TextGlossaryProcessor`)** | Transforms raw ASR text + pause metadata into structured Malayalam/English spans and commands: (1) matches starter punctuation/break/heading commands **only** on pause-isolated segments while leaving continuous words literal and strictly blocking voice-triggered Undo; (2) normalizes spoken legal numbers, fractions, decimal land units, Indian currency, dates, and slash/hyphen citations; (3) applies longest-match-first directional glossary aliases and stem-safe canonical spellings preserving valid Malayalam inflections; (4) tags each span as Malayalam Unicode or English script. | `M2 (DictationCoordinator)`, `M7 (ConfigGlossaryStore)` |
| **M6 · MS Word Focus Guard & Formatting Bridge (`WordBridge`)** | Interfaces with local desktop MS Word: locks onto the active editable Word document (`target_doc_id` / HWND) when dictation starts, whitelists `studio_hwnd` so Studio toolbar clicks keep dictation live, and immediately triggers `Pause` on focus switch to third-party apps or secondary Word windows, Word close, modal dialogs, Read-Only/Protected View docs, or non-empty highlighted text selections. Types mixed-script Unicode spans with selected fonts/sizes/styles/headings (gracefully falling back to installed default Unicode font if missing), applies legal layout presets non-destructively forward from cursor, and maintains **one** in-RAM `LastInsertionRef` for button-only Undo (verifying no manual edits occurred). | `M2 (DictationCoordinator)`, Desktop MS Word Process (external) |
| **M7 · Local Config, Presets & Backup Store (`ConfigGlossaryStore`)** | Persists **only** PC-local Studio preferences (including selected `input_device_name`, speech engine profile, active formatting), presets (`Legal Petition`, `Affidavit`, `Court Notice` defaults + user presets), and custom bilingual legal glossary (`spoken_variants -> canonical` aliases + starter terms) using atomic temp-file writes and startup corruption recovery to built-in defaults. Enforces blank rejection, normalized duplicate detection, and starter override/reset. Executes manual Export/Import backup (`legal-studio-backup.json` — presets & glossary only, excluding PC-local mic hardware preferences) with clean Export I/O error alerts, strict Import schema validation, and batch conflict summary (`Update All / Skip Conflicts / Review`). Structurally excludes all dictated text, transcripts, and audio. | `M1 (StudioUI)`, `M4 (SpeechEngineRouter)`, `M5 (TextGlossaryProcessor)`, Local Windows Filesystem & Backup Path (external) |

### Boundary contracts & critic gap resolutions
All high, medium, and low critic gaps from `docs/scenarios.md` (`G-1`–`G-12`) are enforced cleanly at module boundaries:
- **Studio toolbar focus whitelist & complete command set (`G-1`, `G-2` · `M1` ↔ `M6`)**: `M1` exposes its `studio_hwnd` to `M6`; foreground transitions into `studio_hwnd` do not trigger Word focus-loss pause. `M1` exposes primary toolbar buttons (`Comma`, `Full Stop`, `Question Mark`, `New Line`, `New Paragraph`, `Numbered Heading` / `Body Text`, text styles, `"Undo last phrase"`) and compact secondary buttons (`Colon`, `Semicolon`, `Open Bracket`, `Close Bracket`) so all starter voice commands have clickable equivalents dispatched through `M2` → `M6`.
- **Single in-RAM Undo with trailing toolbar punctuation & edit check (`G-3` · `M2` ↔ `M6`)**: `M6` stores at most one volatile `LastInsertionRef` (doc ID, range/text snapshot, and trailing Studio punctuation/break flag). Clicking a toolbar punctuation/break button right after a spoken phrase appends to that same `LastInsertionRef`. Clicking `"Undo last phrase"` checks target focus and verifies the trailing Word text still matches the snapshot; if untouched, it deletes the entire spoken phrase plus attached trailing punctuation/breaks and clears `LastInsertionRef` (making consecutive Undo clicks a clean no-op / disabled button). If manual Word edits altered the span, `M6` aborts deletion and alerts via `M1` to use Word `Ctrl+Z`.
- **Target Word lock, Read-Only & selection protection (`G-4` · `M6`)**: `M6` binds to one active editable `.docx` window at `Start`/`Resume`. Focus moving to another Word window (e.g., an e-Courts Read-Only reference), a third-party app, or a Word modal dialog immediately pauses dictation; Read-Only / Protected View blocks start/presets; non-empty highlighted selections trigger a pause-and-alert before overwriting existing text.
- **Pause-delimited commands & legal text normalization (`G-5`, `G-6` · `M3` → `M5`)**: `M3` tags segments bordered by brief pre/post pauses (`[pause] command [pause]`). `M5` resolves starter punctuation/break/heading commands only on isolated segments (leaving `"limitation period"` / `"notice period"` literal) and explicitly refuses any voice undo. `M5` then applies a deterministic **Legal Text Normalizer** for fractions (`1/4`), local land units (`2.75 cents`, `1.11 Ares`), Indian Rupee grouping (`Rs. 2,50,000/-` / `₹ 2,50,000/-`), dates (`15/08/2026`), survey IDs (`412/3A-1`), and case numbers (`O.S. No. 142/2026`).
- **Long sessions, silence, max-window split, Pause/Stop flush & mic unplug (`G-7` · `M3` ↔ `M2`)**: `M3` noise-gates extended silence (dropping 40s quiet gaps with zero ASR load), segments at ~2–3s pauses, and forces a low-energy boundary split (~4–6s) on continuous 15s utterances. `M2` caps its in-RAM queue at `<= 3` chunks and surfaces a non-blocking CPU-lag badge if inference lags. `Pause` flushes the in-flight phrase to Word and preserves `LastInsertionRef`; `Stop` flushes the in-flight phrase, clears audio buffers, and clears `LastInsertionRef`. Mid-session mic disconnect transitions cleanly to `Paused` with alert while keeping `LastInsertionRef` and settings intact.
- **Numbered headings & non-destructive mid-document presets (`G-8`, `G-9` · `M1` ↔ `M6`)**: `M1` provides a `Numbered Heading` / `Body Text` toolbar toggle (and optional pause-delimited command in `M5`) so `M6` toggles paragraph numbering without leaving Studio. Applying a legal layout preset configures page margins at section level while applying font, size, line spacing, and heading style strictly forward from the cursor onward (preserving existing formatted paragraphs and centered cause-titles).
- **Glossary aliases, duplicate keys, Malayalam inflections & starter policy (`G-10` · `M7` ↔ `M5`)**: `M7` supports standalone canonical entries (`CrPC`, `ഹർജി`) and directional alias mappings (`["ലോകസ് സ്റ്റാൻഡി"] -> "locus standi"`), validates uniqueness on case/whitespace/period-normalized keys (`"CrPC"` == `"crpc"`, `"I.A."` == `"IA"`), and marks built-in starters editable/resettable. `M5` matches longest-first on token/stem-safe boundaries so Malayalam suffixes (`ഹർജിയിൽ`, `ഹർജിക്കാരൻ`) remain intact.
- **Mid-session online drop recovery (`G-11` · `M4`)**: `M4` retains the active phrase's PCM bytes in RAM until recognition returns; if an optional online request times out (~4s) or drops, `M4` switches to Offline Mode, emits the fallback banner via `M2` → `M1`, and re-processes that same in-RAM PCM phrase through the local Offline CPU Engine so zero spoken words are lost.
- **Backup export safety & batch conflict merge (`G-12` · `M7` ↔ `M1`)**: `M7` writes config/backup JSON via temp-file + atomic replace (cleaning up temp files and surfacing clear alerts if Export fails on a full/write-protected/unplugged USB drive), validates Import JSON strictly before mutating local state, and presents a single batch conflict choice (`Update All Existing` / `Skip Conflicts` / `Review Individually`) when importing conflicting presets or glossary terms.

## Data flow
```mermaid
flowchart LR
    USER["Lawyer (Voice and Mouse)"]
    MIC["USB or Headset Mic (Windows Audio)"]
    ONLINE["Optional Free No-Account Online ASR (Gated, 0-Cost)"]
    WORD["Desktop MS Word (Locked .docx Window)"]
    DISK["Local Config/Glossary and Backup JSON (Zero Text or Audio)"]

    subgraph STUDIO["Dictation Studio (Windows Desktop App - Volatile RAM Pipeline)"]
        M1["M1: Studio UI and Non-Pausing Toolbar"]
        M2["M2: Dictation Session Coordinator"]
        M3["M3: Audio Capture and Pause/VAD Segmenter"]
        M4["M4: Speech Engine Router (Offline CPU Default)"]
        M5["M5: Command, Legal Normalizer and Glossary"]
        M6["M6: MS Word Focus Guard and Bridge"]
        M7["M7: Config, Presets and Backup Store"]
    end

    USER -- "Controls, toolbar clicks, presets" --> M1
    MIC -- "16 kHz mono PCM (RAM only)" --> M3
    M1 -- "Start/Pause/Stop, toolbar cmds, styles" --> M2
    M2 -- "Session status, CPU lag and pause alerts" --> M1
    M3 -- "2-3s chunks, pause tags, mic level/unplug" --> M2
    M2 -- "In-RAM phrase PCM" --> M4
    M4 -. "Audio (only after privacy confirm)" .-> ONLINE
    ONLINE -. "Text or 4s timeout fallback" .-> M4
    M4 -- "Raw phrase text" --> M5
    M7 -- "Bias vocabulary" --> M4
    M7 -- "Glossary aliases and rules" --> M5
    M5 -- "Tagged ML/EN spans and parsed cmds" --> M2
    M2 -- "Insertions, styles, undo, presets" --> M6
    M6 -- "Focus alerts and Undo availability" --> M2
    M1 -- "Manage presets/glossary and Export/Import" --> M7
    M7 -- "Atomic JSON write (presets/glossary only)" --> DISK
    DISK -- "Load defaults or import backup JSON" --> M7
    M6 -- "Live Unicode typing, styles, undo" --> WORD
    WORD -- "Focus, dialog, read-only and selection state" --> M6
```
*(Visual standalone architecture & data-flow diagram: [`docs/diagrams/hld-dataflow.html`](diagrams/hld-dataflow.html); Mermaid source: [`.results/hld/hld.mmd`](../.results/hld/hld.mmd).)*

### Primary runtime flows
1. **Live phrase & toolbar flow**: `MIC` → `M3` (noise-gated, 2–3s / max-split PCM in RAM) → `M2` (bounded queue) → `M4` (Offline CPU default) → `M5` (pause-only commands, legal normalizer, stem-safe glossary, ML/EN script tag) → `M2` → `M6` (verifies locked writable `WORD` doc & collapsed selection) → `WORD`. Studio toolbar clicks follow `USER` → `M1` (whitelisted `studio_hwnd`) → `M2` → `M6` → `WORD` without pausing dictation.
2. **Focus/safety pause & Undo flow**: `WORD` state change (third-party focus, second Word doc, modal dialog, close) → `M6` immediately pauses `M2` → alerts `M1` with zero stray typing. Clicking `"Undo last phrase"` routes `M1` → `M2` → `M6` to verify unmodified text and delete `LastInsertionRef` (phrase + trailing Studio punctuation/breaks) in `WORD`.
3. **Config & second-PC backup flow**: `USER` → `M1` → `M7` ↔ `DISK` (atomic JSON save, Export/Import with batch conflict merge, power-cut default recovery). Zero dictated text or audio ever enters `M7` or `DISK`.

## Milestones
*(Medium-risk desktop AI/ML + external Word/optional-service project: 2 risk-checkpoint milestones.)*

| # | Milestone | Outcome |
|---|---|---|
| **M1** | **Offline End-to-End Live Dictation, Word Safety & Local Data Foundation** *(Checkpoint: first end-to-end live speech-to-Word pipeline + locked local preset/glossary schema)* | Lawyer launches Studio offline with zero network calls, speaks mixed Malayalam + English legal sentences into an already-open desktop MS Word document at ~2–3s per phrase with pause-delimited voice commands and full clickable Studio toolbar controls (keeping dictation live on Studio clicks), switches Malayalam Unicode & English fonts, styles, numbered headings, and non-destructive legal layout presets, uses button-only single-phrase Undo safely, pauses cleanly on Word focus/dialog/Read-Only/selection guards or mic unplug, and persists custom glossary/presets locally across restarts with power-cut default recovery (`US-01`, `US-02`, `US-04`, core `US-05`). |
| **M2** | **Optional Zero-Cost Online Fallback, Second-PC Backup & 45-Min Stability Readiness** *(Checkpoint: external optional speech integration + portability & pre-release privacy/CPU soak)* | Optional free no-account online mode (if verified reliable; otherwise clean offline-only UI) enforces the explicit privacy confirmation warning, falls back seamlessly to Offline Mode on disconnect with zero lost in-flight phrases (`US-03`); manual Export/Import transfers presets and glossary cleanly to a second Windows PC with batch conflict resolution and export/corrupt-file error guards (`US-05`); and a 45-minute soak test on 8 GB RAM CPU-only Windows confirms flat memory, ~2–3s latency target, and zero dictated text or audio on disk. |
| **M3** | **Microphone Device Selection (`CR-1`)** *(Post-handover change request)* | Lawyer views, refreshes, and selects which Windows input microphone (or `"System Default"`) Dictation Studio captures from; selection persists locally across restarts (excluded from portable second-PC backup), locks while actively `Listening`, captures live 16 kHz mono PCM from the chosen device, and alerts clearly without crashing or silently recording from an unintended mic if the chosen device is missing or unplugged (`US-06`). |

## Story & Scenario Mapping

### User Story Mapping (`US-01`–`US-06`)
| User Story | Primary Module(s) | Supporting Module(s) | Milestone |
|---|---|---|---|
| `US-01` · Live mixed Malayalam + English dictation & pause-delimited commands (~2–3s) | `M3`, `M4`, `M5` | `M2`, `M7` | `M1` |
| `US-02` · Direct MS Word typing, non-pausing toolbar, Word safety guards & button-only Undo | `M1`, `M2`, `M6` | `M5` | `M1` |
| `US-03` · Offline default (`₹0`, no accounts), optional online warning gate & fallback | `M4`, `M1` | `M2` | `M2` |
| `US-04` · Installed Malayalam Unicode & English fonts, styles & legal layout presets | `M6`, `M1` | `M7`, `M2` | `M1` |
| `US-05` · Persistent glossary/presets, manual Export/Import backup & zero disk traces | `M7`, `M5` | `M1`, `M6` | `M1` (local) / `M2` (backup & audit) |
| `US-06` · Select, refresh & persist input microphone device (`CR-1`) | `M1`, `M3` | `M2`, `M7` | `M3` |

### Scenario Mapping (`S-01`–`S-13`)
| Scenario | Primary Module(s) | Supporting Module(s) | Boundary / Gap Handling |
|---|---|---|---|
| `S-01` · Live mixed writ petition dictation + voice commands | `M3`, `M4`, `M5`, `M6` | `M1`, `M2`, `M7` | Offline ~2–3s chunks, pause-isolated commands, mixed Unicode ML + EN insertion in Word |
| `S-02` · Studio toolbar clicks (`Comma`, `Bold`, `?`, `;`) live (`G-1`, `G-2`) | `M1`, `M6` | `M2`, `M5` | `M6` whitelists `M1.studio_hwnd`; `M1` provides clickable controls for all starter commands |
| `S-03` · Spoken `"undo"` vs `"Undo last phrase"` + punct + manual edit (`G-3`) | `M6`, `M5` | `M1`, `M2` | `M5` blocks voice undo; `M6` tracks phrase + trailing toolbar punct in `LastInsertionRef`, aborts & suggests `Ctrl+Z` on manual edit |
| `S-04` · Multiple Word docs, focus loss, selection, Read-Only doc (`G-4`) | `M6` | `M1`, `M2` | `M6` locks `target_doc_id`, pauses on 2nd Word doc / 3rd-party focus / modal dialog / non-empty selection, blocks Read-Only/Protected View |
| `S-05` · `"period"` collision, fractions, land units, INR, citations (`G-5`, `G-6`) | `M5`, `M3` | `M2`, `M7` | `M3` pause tags prevent `"limitation period"` split; `M5` Legal Text Normalizer formats `1/4`, `2.75 cents`, `1.11 Ares`, `₹ 2,50,000/-`, `O.S. No. 142/2026` |
| `S-06` · 45-min session: 40s silence, 15s speech, Pause/Stop, lag, unplug (`G-7`) | `M3`, `M2` | `M1`, `M6` | `M3` silence gate, max-window split, unplug pause; `M2` queue cap `<=3`, CPU-lag badge, `Pause`/`Stop` flush policy |
| `S-07` · Mid-doc font switch, preset & numbered headings (`G-8`, `G-9`) | `M6`, `M1` | `M2`, `M5`, `M7` | `M1`+`M6` handle `Numbered Heading`/`Body Text` in-session; `M6` applies spacing/font/headings forward from cursor, preserving cause-title |
| `S-08` · No Word doc open & missing installed font fallback | `M6`, `M1` | `M7` | `M6` checks active editable doc before applying presets and falls back gracefully when `"Meera"` is uninstalled |
| `S-09` · Glossary blanks, dupes, 400 terms, aliases, inflections (`G-10`) | `M7`, `M5` | `M1`, `M4` | `M7` rejects blanks, normalizes dupe keys, supports `spoken -> canonical` aliases & starter override/reset; `M5` uses stem-safe matching |
| `S-10` · Offline start, privacy gate, offline confirm & Wi-Fi drop (`G-11`) | `M4`, `M1` | `M2` | Offline default (`0` network calls); `M4` keeps in-flight PCM in RAM, switches to Offline on drop, re-processes phrase locally |
| `S-11` · 2nd PC Export/Import, USB write fail, corrupt JSON, 40 conflicts (`G-12`) | `M7`, `M1` | `M6` | `M7` guards Export I/O errors cleanly, rejects broken JSON, shows batch `Update All / Skip / Review`; `M6` falls back on missing `Rachana` |
| `S-12` · Wiped laptop without backup & zero disk trace audit | `M7`, `M2`, `M3`, `M6` | `M1`, `M4` | Only presets/glossary persist in `M7`; audio/text/`LastInsertionRef` stay strictly in RAM -> 0 client traces, clean reset on fresh install |
| `S-13` · Power cut corrupting local config/glossary file on startup | `M7` | `M1` | `M7` writes atomically via temp file; on startup corruption warns clearly via `M1` and falls back to built-in defaults |

## Risks & assumptions
- **Key architectural risks & mitigations**:
  1. **Mixed Malayalam + English CPU-only accuracy & ~2–3s cadence on 8 GB RAM**: Code-switched legal Malayalam speech on CPU-only laptops can miss domain terms or spike RAM. *Mitigation*: `M3` segments strictly into short 2–3s (max-capped) chunks and suppresses silence; `M4` restricts to CPU-feasible offline models with glossary vocabulary biasing; `M5` repairs recurring transliteration errors via directional aliases; `M2` caps RAM queue (`<= 3`) and warns on CPU spikes.
  2. **Availability of a strictly ₹0, no-account online ASR option**: Free anonymous online endpoints frequently throttle, break, or require keys/accounts. *Mitigation*: `M4` isolates any optional online adapter behind a strict feature gate; if no reliable ₹0 no-account option passes verification during LLD/spike, the adapter is excluded cleanly and `M1` hides online controls (strictly offline-only per `SPEC §3 US-03`).
  3. **Windows foreground focus & MS Word UI/modal variability**: Different Windows 10/11 and MS Word builds handle modal dialogs, Protected View, and focus transitions subtly differently, risking either false pauses on Studio clicks or unsafe typing during dialogs. *Mitigation*: `M6` explicitly whitelists `M1.studio_hwnd`, locks `target_doc_id`, checks editability/modal state and collapsed cursor before every insertion, and treats ambiguous state as `Paused` (fail-safe).
  4. **Malayalam agglutinative suffix sensitivity in glossary matching**: Naive string replacement could corrupt inflected words (`ഹർജിയിൽ`). *Mitigation*: `M5` performs longest-match-first replacement using boundary/stem-safe matching rules and preserves valid suffixes.
  5. **Power loss / USB failure during persistence or backup**: Unclean power cuts or unplugged USB drives can truncate files. *Mitigation*: `M7` uses write-to-temp + atomic swap, cleans partial exports on I/O error, and falls back to built-in defaults on startup JSON failure.
- **Architectural assumptions**:
  - Single-process Windows desktop application integrating locally with the user's running desktop MS Word instance and Windows audio input (zero separate background servers or cloud storage).
  - Starter voice command list, built-in legal layout presets (`Legal Petition`, `Affidavit`, `Court Notice`), starter bilingual terms, batch backup conflict prompt (`Update All / Skip / Review`), and forward-only mid-document preset application represent the agreed behavioral defaults from `SPEC.md` and `scenarios.md`.
  - Specific Python/desktop GUI toolkit, offline speech model family, and MS Word bridge mechanism (e.g., COM/UI Automation) will be finalized in `docs/LLD.md` / ADRs with Tier 1 owner approval where required.
