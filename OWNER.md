# Malayalam Legal Dictation Studio: for the owner

> One screen, plain words, no code. Written at handover from what was built and tested.

**What it does:** For a lawyer dictating Malayalam mixed with English legal terms directly into an open Microsoft Word document on Windows 10 or 11, working 100% offline on your PC CPU with zero internet or cloud dependency.

**How to start it:** Double-click "MalayalamLegalDictation.exe" (or run `uv run python -m src.app.main` from source), open a Microsoft Word document, choose your **Input Microphone** (`System Default` or your USB/headset mic — click **Refresh** if you just plugged one in) and **Speech Engine** (`Fast · Live CPU (~1.3s)` or `Balanced · Accurate (~5.5s)`), and click **Start Dictation**. Both selectors lock while listening and stay saved on this PC.

**What it can't do (yet):**
- Strictly offline-only: no cloud speech services, external API keys, or user accounts.
- No support for phone, macOS, Linux, or Google Docs / non-Word editors.
- Voice command "undo" does not delete typed text — use the Studio "Undo last phrase" button or Microsoft Word `Ctrl+Z`.
- Microsoft Word must remain open, unlocked, and editable (dictation halts automatically if Word is closed or read-only).

**What could lose your data:** Custom formatting presets and your custom bilingual legal glossary live locally on your PC (your chosen microphone stays specific to this PC and is not included in backups). Reinstalling Windows or wiping app data without exporting via **Backup / Restore...** first will reset your custom presets and glossary to built-in defaults. Dictated client text and audio are NEVER saved anywhere on disk or logged.

**If something goes wrong:** Make sure your Word document is not Read-Only or in Protected View, close any open Word popups or dialogs, verify your selected microphone is plugged in and click **Refresh** (or switch to `System Default`), click **Resume**, or export a fresh backup and restore defaults. To request a fix, run `/devteam fix <what happened>`.

**What it costs to run:** Nothing (`₹0`) — runs 100% offline on your Windows PC with zero subscriptions, cloud accounts, or internet API keys.
