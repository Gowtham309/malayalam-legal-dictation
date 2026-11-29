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
| G-01 | Errors reach the user in plain words; no stack traces or raw codes | a test that triggers each error path the spec names and checks the message | T-02, T-03, T-05, T-06, T-07, T-09 | Applies |
| G-02 | Saved data survives a restart of the app | a test that saves, restarts (or reopens the store) and reads it back | T-06 | Applies |
| G-03 | The SPEC §13 data-safety choice is built (backup/export, undo), or "no backup" is stated in the README | a test of the export/backup/undo path, or the README line | T-05, T-09, T-10 | Applies |
| G-04 | No secrets in the repo; every key the app reads is listed in `.env.example` | the `check.sh` secret scan + the reviewer's check of config reads | T-01 | Applies |
| G-05 | Every user input is validated (empty, too long, wrong type) | one test per input the spec names | T-06, T-09 | Applies |
| G-06 | A fresh clone installs and runs with the README's commands | the handover tester's fresh-clone run | T-10 | Applies |

## Local app (desktop, CLI or single-device mobile)

| ID | Item | Proven by | Task | Status |
|---|---|---|---|---|
| G-L1 | Works with no network connection | a test run with the network disabled (or no network calls in the code, per the reviewer) | T-03, T-10 | Applies |
| G-L2 | An update keeps the user's existing data (schema changes migrate) | a migration test on data saved by the previous version | T-06, T-09 | Applies |
| G-L3 | Starts with one documented command or a packaged build | the handover tester's run of that command | T-10 | Applies |

## AI/ML service

| ID | Item | Proven by | Task | Status |
|---|---|---|---|---|
| G-M1 | Quality is measured on a fixed eval set and meets the agreed metric against a baseline | the evaluator's report on the eval set | T-03, T-10 | Applies |
| G-M2 | The model and prompt versions in use are recorded and pinned | the reviewer's check of config + a test that reads them | T-03 | Applies |
| G-M3 | A model error or timeout gives the user a fallback, not a crash | a test with the model call failing | T-03, T-07 | Applies |
| G-M4 | Spend is capped (per request and per day) | a test that hits the cap | — | N/A (strictly zero-cost offline CPU execution; zero paid APIs, keys, or metered spend) |
| G-M5 | Personal data isn't logged or sent where the owner didn't approve | the reviewer's check of logging and outbound calls | T-07, T-10 | Applies |
| G-M6 | User text can't override the system's instructions (prompt injection) | an eval or test with injection attempts | — | N/A (no LLM prompt execution; Whisper ASR outputs raw text and deterministic parser blocks voice Undo) |
