# Usage Scenarios & Spec Stress-Test (`docs/SPEC.md`)

> 13 realistic usage scenarios written from `docs/SPEC.md` (`US-01`–`US-05`, `Flow 1`–`Flow 4`). Each scenario uses named users, concrete legal dictation data, and edge inputs implied by the spec.

| Scenario | Focus | Edge Data / Stress | Verdict |
|---|---|---|---|
| S-01 | Live mixed Malayalam + English dictation & starter voice commands | Bilingual code-switching in one sentence | handled (`US-01`, `US-02`, `Flow 1`) |
| S-02 | Studio toolbar buttons (`Comma`, `Bold`, `Question Mark`, `Semicolon`) during live dictation | Studio vs Word focus conflict; missing toolbar buttons | GAP (`G-1`, `G-2`) |
| S-03 | Mistake to undo (`"undo"` spoken aloud vs `"Undo last phrase"` button + manual edits) | Undo after toolbar punctuation / Word edit / double Undo | GAP (`G-3`) |
| S-04 | Multiple open Word docs, focus switch, highlighted selection, Read-Only doc | Two `.docx` windows, highlighted text, Protected View | GAP (`G-4`) |
| S-05 | Legal citation numbers, fractions, odd land units, currency, `"period"` command collision | `"limitation period"`, `1/4`, `2.75 cents`, `1.11 Ares`, `₹ 2,50,000/-`, `142/2026` | GAP (`G-5`, `G-6`) |
| S-06 | 45-min session on 8 GB RAM CPU: silence, 15s unbroken phrase, Pause/Stop, mic unplug | Empty input (40s silence), huge 15s phrase, CPU lag, mic disconnect | GAP (`G-7`) |
| S-07 | Font switching & Legal Layout Preset with numbered headings mid-document | Existing 2-page formatted petition + numbered heading toggle | GAP (`G-8`, `G-9`) |
| S-08 | Applying preset/font with no Word document open or uninstalled font | Zero open Word docs, missing font fallback | handled (`US-04`, `Flow 2`) |
| S-09 | Custom legal glossary & presets: blanks, duplicates, 400 terms, transliteration aliases | Empty string, `"CrPC"`/`"crpc"`, 400 terms, `"ലോകസ് സ്റ്റാൻഡി"` -> `"locus standi"` | GAP (`G-10`) |
| S-10 | Offline default, zero network calls, privacy warning, Cancel/Confirm offline, Wi-Fi drop | No internet connection, mid-session disconnect | GAP (`G-11`) |
| S-11 | Second Windows PC transfer via Export/Import backup with missing font, corrupted file, conflicts | Second device, corrupted JSON, 40 conflicts, failed USB export | GAP (`G-12`) |
| S-12 | Wiped Windows laptop without backup & privacy zero-disk-trace audit | Wiped SSD / lost custom data, 40-min confidential dictation | handled (`US-05`, `Flow 4`, `§6`, `§13`) |
| S-13 | Power cut corrupting local settings/glossary file on startup | Corrupted local config file | handled (`Flow 4`) |

---

## S-01 — Live mixed Malayalam + English Writ Petition dictation with voice commands
- **User**: Adv. Krishnan Nair, High Court Advocate (Ernakulam), Windows 11 laptop (16 GB RAM, CPU-only, USB headset mic), desktop MS Word open on `WP_C_Draft.docx`.
- **Situation & Data**: Offline mode active, `Noto Sans Malayalam` (`12 pt`) and `Times New Roman` selected. He places the cursor in MS Word and dictates live:
  *"Bahumaanappetta High Court mumpake samarpikkunna Writ Petition prakaram Section 482 CrPC anusarichu comma Interim Stay aavashyappettukondulla Affidavit aanithu full stop puthiya khandika"*
- **Spec Walk & Verdict**: **handled** (`US-01`, `US-02`, `Flow 1`, `Example 1`).
  - App launches offline with zero network calls (`US-03`), processes phrases at ~2–3 seconds per phrase (`US-01`), outputs standard Unicode Malayalam (`ബഹുമാനപ്പെട്ട ... മുമ്പാകെ സമർപ്പിക്കുന്ന ... പ്രകാരം ... അനുസരിച്ച്, ... ആവശ്യപ്പെട്ടുകൊണ്ടുള്ള ... ആണിത്.`) while keeping English legal terms (`High Court`, `Writ Petition`, `Section 482 CrPC`, `Interim Stay`, `Affidavit`) in English (`US-01`), applies `comma` (`,`), `full stop` (`.`), and `puthiya khandika` (paragraph break) instead of typing command words literally (`Flow 1`), and types directly into MS Word at the cursor (`US-02`).

## S-02 — Clicking Dictation Studio toolbar buttons during live dictation
- **User**: Adv. Meera Menon, District Court Advocate (Thrissur), Windows 10 PC (8 GB RAM) with desktop MS Word open on `Bail_Petition.docx` and Dictation Studio positioned beside it.
- **Situation & Data**: Mid-dictation, Meera speaks *"പ്രതിഭാഗം അഭിഭാഷകൻ ഹാജരായി"* then clicks `Comma` on the Dictation Studio toolbar, clicks `Bold` to emphasize *"URGENT INTERIM BAIL"*, dictates `"Does the prosecution oppose bail"` followed by clicking a toolbar button for `Question Mark` (`?`) and `Semicolon` (`;`) because background fan noise caused voice commands to miss.
- **Spec Walk & Verdict**: **GAP (`G-1`, `G-2`)**.
  - **What is missing (`G-1`, high)**: `US-02` and `Flow 1` require clicking Studio toolbar buttons (`Comma`, `Full Stop`, `New Line`, `New Paragraph`, `Bold`, `Undo last phrase`) during dictation, while also stating that if MS Word `"loses cursor focus (e.g., lawyer switches windows)"`, dictation immediately pauses and displays `"Paused — Microsoft Word focus lost or dialog open"`. Clicking a button inside the separate Dictation Studio window normally moves Windows foreground focus away from MS Word! The spec does not clarify that interacting with Dictation Studio's own toolbar does not count as Word focus loss—otherwise every toolbar click would pause dictation and block the flow.
  - **What is missing (`G-2`, low)**: `§7` states `"voice-command equivalents on clickable toolbar buttons"`, yet `US-02` and `§7` only name 4 punctuation/break buttons (`Comma`, `Full Stop`, `New Line`, `New Paragraph`) and omit buttons for the remaining 5 starter voice commands (`Question Mark`, `Colon`, `Semicolon`, `Open Bracket`, `Close Bracket`).

## S-03 — Mistake to undo (spoken `"undo"` vs `"Undo last phrase"` button + punctuation + manual edits)
- **User**: Adv. Rajeshwari Amma, Family Court Advocate (Thiruvananthapuram), dictating `Maintenance_OP.docx` in MS Word.
- **Situation & Data**:
  1. She dictates `"ഹർജിക്കാരിക്ക് പ്രതിമാസം പതിനായിരം രൂപ ചെലവിനു നൽകണം"`, clicks the Studio `Full Stop` button, then realizes `"പതിനായിരം"` (10,000) was misheard and should be `"ഇരുപതിനായിരം"` (20,000).
  2. Out of habit, she first says `"undo"` into the microphone.
  3. Next she clicks `"Undo last phrase"` in Dictation Studio.
  4. In a second phrase, she dictates `"പ്രതിക്ക് സ്ഥിരവരുമാനമുണ്ട്"`, manually clicks inside MS Word to fix `"സ്ഥിരവരുമാനമുണ്ട്"` to `"സ്ഥിരവരുമാനം ഉണ്ട്"` (or deletes a trailing space), and then decides to undo the phrase via `"Undo last phrase"`, clicking it twice in a row.
- **Spec Walk & Verdict**: **GAP (`G-3`)** *(partial handling for spoken `"undo"` and empty RAM undo)*.
  - Spoken `"undo"` not deleting text is **handled** (`US-02`, `Flow 1`, `§13`).
  - Clicking `"Undo last phrase"` a second time when the single RAM phrase reference is already consumed is **handled** (`Flow 1`: keep button disabled or inform cleanly).
  - **What is missing (`G-3`, high)**: Because `"Only the single most recently inserted phrase reference stays in RAM"` (`Flow 1`), the spec does not define what happens when (a) a toolbar punctuation/break button (`Full Stop`, `New Paragraph`) was clicked right after a spoken phrase—does `"Undo last phrase"` remove only `.` (leaving the wrong `"പതിനായിരം"` phrase behind!) or remove both the spoken phrase and `.`?—and (b) when the lawyer has manually edited text or moved the cursor in MS Word before clicking `"Undo last phrase"`, where blind removal could delete surrounding legal text or fail.

## S-04 — Multiple open Word windows, focus loss, highlighted selection, and Read-Only e-Courts file
- **User**: Adv. Suresh Babu, Civil Lawyer (Kozhikode), Windows 11 desktop (16 GB RAM).
- **Situation & Data**: Suresh has two MS Word windows open simultaneously: `Plaint_OS_142_2026.docx` (his active draft) and `Reference_HC_Judgment_ReadOnly.docx` (a Protected View / Read-Only file downloaded from e-Courts). During a dictation session:
  1. He clicks into `Reference_HC_Judgment_ReadOnly.docx` to check a paragraph while dictation is running.
  2. He switches to WhatsApp Desktop, then opens Word's `Save As` dialog in `Plaint_OS_142_2026.docx`.
  3. He accidentally leaves a 4-line paragraph highlighted/selected in `Plaint_OS_142_2026.docx` and speaks a new phrase.
  4. Earlier, he accidentally left the cursor in `Reference_HC_Judgment_ReadOnly.docx` and started Flow 1 live dictation.
- **Spec Walk & Verdict**: **GAP (`G-4`)** *(focus switch to third-party app / Word `Save As` dialog is handled)*.
  - Switching to WhatsApp Desktop or opening Word's `Save As` dialog pauses dictation immediately without typing elsewhere: **handled** (`US-02`, `Flow 1`, `Example 1`).
  - **What is missing (`G-4`, high)**: (1) When two Word documents are open, Flow 1 does not state whether switching to `Reference_HC_Judgment_ReadOnly.docx` pauses dictation (locked to target doc) or redirects live typing into the second Word window. (2) If text is highlighted/selected in Word when a dictated phrase arrives, standard typing overwrites and deletes the selected 4-line paragraph without warning (and `"Undo last phrase"` cannot restore deleted existing text!). (3) Flow 2 checks for Read-Only documents before applying presets, whereas Flow 1 does not check Read-Only / Protected View before attempting live dictation.

## S-05 — Legal English command collision (`"period"`), fractions, odd land units, currency, and citations
- **User**: Adv. Thomas Mathew, Property & Revenue Lawyer (Kottayam), drafting a Civil Plaint (`OS_142_2026.docx`).
- **Situation & Data**: Thomas dictates realistic property and limitation pleadings containing:
  - Literal command word: `"The suit is filed within the limitation period of three years from the notice period full stop"`
  - Fractions, odd units, currency, and case citations: `"One fourth undivided share in two point seven five cents equivalent to one point one one Ares in Survey No. four one two slash three A hyphen one valued at Rupees two lakhs fifty thousand only for O.S. No. one four two slash two zero two six"` (expecting `1/4`, `2.75 cents`, `1.11 Ares`, `412/3A-1`, `₹ 2,50,000/-` or `Rs. 2,50,000/-`, `O.S. No. 142/2026`).
- **Spec Walk & Verdict**: **GAP (`G-5`, `G-6`)**.
  - **What is missing (`G-5`, high)**: `§4 Flow 1` lists `"full stop" / "period"` as the voice command for `.`. Because `"period"` occurs constantly in legal English (`"limitation period"`, `"notice period"`, `"grace period"`, `"lock-in period"`), Thomas's sentence becomes `"The suit is filed within the limitation . of three years from the notice . ."`, corrupting legal meaning. No disambiguation or literal override exists.
  - **What is missing (`G-6`, medium)**: `SPEC.md` provides no behavioral rules for spoken numbers, fractions (`1/4`), decimal measurements with odd local units (`2.75 cents`, `1.11 Ares`), Indian rupee formatting (`2,50,000`), or spoken `"slash"` / `"hyphen"` for case numbers (`O.S. No. 142/2026`, `412/3A-1`) and dates (`15/08/2026`).

## S-06 — 45-minute drafting session: 40s silence, 15s unbroken phrase, Pause/Stop, CPU lag, mic unplug
- **User**: Adv. Lakshmi Narayanan, Criminal Defense Advocate (Palakkad), Windows 10 laptop (8 GB RAM, CPU-only, USB headset mic).
- **Situation & Data**: During a 45-minute bail + schedule drafting session:
  1. **Empty input**: Lakshmi starts dictation, then stays silent for 40 seconds while reading paper exhibits (with office ceiling fan noise).
  2. **Huge unbroken phrase**: She reads an unbroken 15-second Malayalam property boundary description (`"കിഴക്ക് രാജൻ വക വസ്തുവും തെക്ക് പഞ്ചായത്ത് റോഡും പടിഞ്ഞാറ് തോട്ടുവരമ്പും വടക്ക് സർക്കാർ പുറമ്പോക്കും..."`) without pausing for breath, while Windows Defender briefly spikes CPU and delays processing past the ~2–3s target.
  3. **Pause/Stop mid-thought**: She clicks `Pause` (and later `Stop`) on the Studio toolbar while the last 2 seconds of her sentence are still being recognized.
  4. **Mid-session hardware glitch**: Her USB headset mic plug loosens 25 minutes into the session.
- **Spec Walk & Verdict**: **GAP (`G-7`)** *(mic absent at start is handled by `Flow 1` error path; zero memory growth across 45-min session is specified in `Flow 1` & `§6`)*.
  - **What is missing (`G-7`, medium)**: `SPEC.md` specifies a `"balanced ~2–3 second per-phrase cadence"` (`US-01`, `§9`), but does not define user-visible behavior for: (a) whether a 15s continuous utterance splits automatically mid-sentence at ~2–3s or buffers until a pause; (b) whether clicking `Pause` or `Stop` flushes the in-progress ~2–3s phrase into Word or discards it (and whether `Stop` clears `"Undo last phrase"`); (c) what happens if CPU lag makes recognition fall behind live speech (queue with growing delay vs warn user vs drop audio); and (d) whether mid-session USB mic disconnection cleanly pauses dictation while preserving resume/undo state.

## S-07 — Font switching & Legal Layout Preset with numbered headings mid-document
- **User**: Adv. Deepa Varghese, High Court Advocate (Kochi), editing an existing 2-page `Writ_Petition.docx` in MS Word.
- **Situation & Data**: The document already contains a centered 16 pt bold court cause-title and 4 introductory paragraphs in `Noto Sans Malayalam` (`12 pt`). Mid-document, Deepa switches Malayalam font to `Rachana` (`13 pt`), keeps English font `Times New Roman`, selects the `Legal Petition` layout preset (margins `1.5 in` left, `1.0 in` top/bottom/right, `1.5` line spacing, numbered headings), and wants to dictate a numbered heading (`1. BRIEF FACTS OF THE CASE`) followed by two unnumbered body paragraphs, then heading `2. GROUNDS`.
- **Spec Walk & Verdict**: **GAP (`G-8`, `G-9`)** *(switching fonts for subsequent text is handled by `US-04`, `Flow 2`, `Example 2`)*.
  - **What is missing (`G-8`, high)**: `US-04`, `Flow 2`, `Example 2`, `§6`, and `§12 DoD` require legal layout presets to configure `"numbered headings"` in MS Word, yet `§4 Flow 1` and `§7` define zero voice commands and zero toolbar buttons to enter a numbered heading, advance to the next heading, or return to normal body text! Clicking inside MS Word's Ribbon to change paragraph style breaks Word cursor focus / triggers pause.
  - **What is missing (`G-9`, medium)**: Applying `Legal Petition` mid-document (`Flow 2`) does not clarify whether line spacing, font/size, and numbered heading settings overwrite the existing 2 pages and 16 pt centered cause-title or apply only from the cursor onward.

## S-08 — Missing open MS Word document and uninstalled font fallback
- **User**: Adv. Vineeth Kumar, Junior Advocate (Kollam), Windows 11 laptop.
- **Situation & Data**:
  1. Vineeth launches Dictation Studio before opening MS Word (zero Word windows open) and clicks the `Affidavit` layout preset.
  2. After opening `Affidavit.docx`, he selects a preset referencing `"Meera"` font, which is not installed on his Windows 11 PC (only `Nirmala UI` and `Noto Sans Malayalam` are installed).
- **Spec Walk & Verdict**: **handled** (`US-04`, `Flow 2` error paths).
  - `Flow 2` explicitly alerts clearly without discarding Studio settings when no Word document is open, and alerts clearly while falling back to the default installed Unicode Malayalam font when the selected font is not installed.

## S-09 — Custom Legal Glossary & Presets: blanks, duplicates, 400 terms, transliteration aliases
- **User**: Adv. Harishankar, Tax & Commercial Advocate (Ernakulam), managing the Glossary & Presets controls.
- **Situation & Data**:
  1. **Empty & duplicate inputs**: Harishankar tries saving a blank glossary entry (`""`), a blank preset name (`"   "`), and adding `"CrPC"` when `"CrPC"` (and `"crpc"` / `"I.A."`) already exists.
  2. **Misrecognition / wrong-script fix**: Dictation repeatedly outputs `"ലോകസ് സ്റ്റാൻഡി"` (Malayalam script) instead of `"locus standi"`, `"അഫിഡവിറ്റ്"` instead of `"Affidavit"`, and `"ഹർജ്ജി"` instead of `"ഹർജി"`. He opens the glossary to fix these and also adds a huge list of ~400 tax/company terms including a 120-character tribunal name (`"Customs, Excise and Service Tax Appellate Tribunal, South Zonal Bench, Bengaluru"`), expecting Malayalam inflections (`ഹർജിയിൽ`, `ഹർജിക്കാരൻ`) not to break.
  3. **Built-in starter edits**: He attempts to edit or delete a built-in starter legal term (`"CrPC"`) or starter preset (`"Affidavit"`).
- **Spec Walk & Verdict**: **GAP (`G-10`)** *(blank/duplicate error handling and <1 MB ~hundreds-of-terms persistence are handled by `Flow 4` & `§6`)*.
  - Blank/duplicate validation without overwriting existing items is **handled** (`Flow 4` error path).
  - **What is missing (`G-10`, medium)**: `§6` says glossary entries store `"preferred spellings/aliases"` whereas `Example 4` shows bare single terms (`CrPC`, `I.A.`, `വക്കാലത്ത്`, `ഹർജി`). The spec does not clarify: (a) how a user maps a misheard/Malayalam-transliterated phrase (`"ലോകസ് സ്റ്റാൻഡി"` -> `"locus standi"`) vs adding a standalone preferred spelling; (b) whether duplicate checks are case/punctuation-insensitive (`"crpc"` vs `"CrPC"`, `"IA"` vs `"I.A."`); (c) how glossary matching handles suffixed Malayalam words (`ഹർജി` vs `ഹർജിയിൽ`); and (d) whether built-in starter terms and layout presets can be edited/deleted or are locked.

## S-10 — Offline default, no connection, online privacy confirmation, and mid-session Wi-Fi drop
- **User**: Adv. Fathima Beevi, Magistrate Court Advocate (Malappuram), drafting on a Windows 10 laptop.
- **Situation & Data**:
  1. She starts Dictation Studio with Wi-Fi disabled (`No connection`): verifies zero network traffic and zero sign-in/billing prompts.
  2. Assuming a strictly zero-cost, no-account online speech mode is available, she toggles `Internet Mode` to see the warning (`"Dictation audio will be sent over the internet. Avoid dictating confidential client information. Switch to Internet Mode?"`), clicks **Cancel**, and verifies she stays in Offline Mode.
  3. She toggles `Internet Mode` again while Wi-Fi is still disconnected and clicks **Confirm**.
  4. She enables Wi-Fi, confirms `Internet Mode` for a non-confidential public notice (`"Internet Mode — Audio Sent Online"` banner shown), and mid-sentence the office Wi-Fi router loses power.
- **Spec Walk & Verdict**: **GAP (`G-11`)** *(offline start, zero accounts/cost, Cancel behavior, Confirm-while-offline fallback `"No internet connection — using Offline Mode"`, and mid-session alert `"Internet mode unavailable — switched back to Offline Mode"` are handled by `US-03`, `Flow 3`, `Example 3`)*.
  - **What is missing (`G-11`, low)**: On mid-session connection loss during active dictation (`Flow 3`), the spec does not specify whether dictation continues uninterrupted in Offline Mode (and whether the interrupted in-flight phrase is re-processed offline or lost) or auto-pauses with the fallback alert until Fathima clicks Resume.

## S-11 — Second Windows PC transfer via Manual Export/Import with conflicts & corrupted file
- **User**: Adv. Krishnan Nair (second device workflow), transferring his Office PC setup (`"High Court Writ"` preset using `Rachana` `13 pt`, `"Affidavit"` customized with `1.5` spacing, and 150 custom legal terms) to a second Windows 11 laptop (which only has `Nirmala UI` and `Noto Sans Malayalam`, plus 40 overlapping glossary terms and its own `"Affidavit"` preset).
- **Situation & Data**:
  1. On Office PC, he first tries exporting to a USB drive he accidentally left write-protected / unplugged mid-save, then exports `legal-studio-backup.json` cleanly to `Documents`.
  2. On the second Windows laptop, he first mistakenly selects a corrupted/truncated `.json` file (`broken-notes.json`), verifying his 40 existing terms stay intact.
  3. Next he imports the valid `legal-studio-backup.json`, hitting **40 conflicting preset/glossary names**, and then activates `"High Court Writ"` (referencing missing font `Rachana`).
- **Spec Walk & Verdict**: **GAP (`G-12`)** *(corrupted backup rejection on Import and missing `Rachana` font fallback on selection are handled by `Flow 4` & `Flow 2`)*.
  - Invalid/corrupted backup file alert preserving existing local data: **handled** (`Flow 4` error path).
  - Uninstalled `Rachana` font on second PC: **handled** at selection time (`Flow 2` error path).
  - **What is missing (`G-12`, medium)**: (1) `Flow 4` states `"asks confirmation before updating any matching existing preset or glossary term name (assumed)"`, without defining batch conflict choices (`Update all / Skip all / Review`)—confirming 40 conflicting terms one-by-one would be painful. (2) `Flow 4` specifies error handling for Import failures, but omits an error path when **Export** fails (e.g., unplugged USB stick, full disk, or read-only directory).

## S-12 — Wiped Windows PC without backup & zero disk traces privacy audit
- **User**: Adv. Anitha Raj, Senior Advocate (Alappuzha), drafting confidential divorce & criminal bail affidavits (`Client: Mathew Joseph, Crime No. 88/2026`).
- **Situation & Data**: Anitha dictates sensitive client facts for 40 minutes into MS Word and closes Dictation Studio without ever exporting a backup. Two weeks later, her laptop SSD fails; Windows 11 and Dictation Studio are reinstalled fresh on a new SSD (wiped device, no backup file). She also checks whether any past client names, dictated transcripts, or audio clips remained anywhere on the old/new disk.
- **Spec Walk & Verdict**: **handled** (`US-05`, `Flow 4`, `§6`, `§13`).
  - Spec explicitly establishes zero disk storage of past dictated text, transcripts, client names, or audio recordings (`US-05`, `§6`), and explicitly defines wiped-device behavior without a backup (`§13`): custom presets and glossary entries are lost and the app resets cleanly to built-in defaults (`Legal Petition`, `Affidavit`, `Court Notice`, starter terms) with zero leaked client dictations.

## S-13 — Power cut corrupting local settings/glossary file on startup
- **User**: Adv. Gopalakrishnan, Labour Court Advocate (Ernakulam), on an office desktop PC without a UPS.
- **Situation & Data**: While saving a new custom glossary term (`"Retrenchment"`), a sudden power outage cuts power mid-write and corrupts the local settings/glossary file on disk. The next morning, Gopalakrishnan launches Dictation Studio to draft a Labour Court claim statement.
- **Spec Walk & Verdict**: **handled** (`Flow 4` error path).
  - `Flow 4` explicitly covers this: `"Corrupted local settings/glossary file on startup → warn clearly and fall back to built-in defaults without crashing"`.
