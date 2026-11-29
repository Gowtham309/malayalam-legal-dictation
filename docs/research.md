# Technology & Model Research — Malayalam Legal Dictation Studio

> Prepared for [`docs/SPEC.md`](SPEC.md) and [`docs/HLD.md`](HLD.md) (`M1`–`M7`).
> Recommendations are input for the owner's Tier 1 stack/model decisions, not final decisions.
> Target environment: Windows 10/11 (x64, CPU-only, 8–16 GB RAM, USB/headset mic, desktop MS Word installed, `₹0` cost, `0` accounts, zero dictated text/audio on disk); dev machine runs Python `3.13.2`.

---

## Summary of Recommendations (Tier 1 Input)

| Decision Point | HLD Module | Recommended Candidate | Key Reason |
|---|---|---|---|
| **1. Offline CPU Mixed ML+EN ASR** | `M4` | `faster-whisper` (`1.2.1`) + `ctranslate2` (`4.9.1`, `int8`, CPU) with `large-v3-turbo` (`deepdml/faster-whisper-large-v3-turbo-ct2` / `mobiuslabsgmbh/faster-whisper-large-v3-turbo`) default + `Systran/faster-whisper-small` low-RAM fallback | Best mixed Malayalam + English code-switching with `language="ml"`, `initial_prompt`, and `hotwords`; `int8` fits in 8–16 GB RAM (~1.5–2.8 GB peak); MIT licence; `cp313` Windows wheels available. *(Needs early CPU spike on target 8 GB PC to tune `beam_size` / model size for ~2–3s cadence.)* |
| **2. Live Windows Audio & VAD** | `M3` | `sounddevice` (`0.5.6`) + `silero-vad` (`6.3`, ONNX Runtime backend) | Pure in-RAM `numpy` PCM frames, native `cp313` Windows compatibility, `<1 ms` neural VAD per 32 ms frame without PyTorch, and clean `PortAudioError` + `sd.query_devices()` USB unplug detection. |
| **3. Optional ₹0 No-Account Online ASR** | `M4`, `M1` | **Strictly Offline-Only** (omit online adapter and online UI controls) | Every reliable online ASR option requires user accounts/keys (`Bhashini ULCA`, `Hugging Face Inference Providers`, cloud APIs); the only keyless option (`SpeechRecognition` `recognize_google()`) uses an undocumented Chrome test key (~50 req/day IP cap, no SLA, breaks production/privacy). |
| **4. Windows Desktop UI Toolkit** | `M1` | `PySide6` (`6.12.0`, LGPL-3.0) | HarfBuzz shaping for Malayalam chillu/conjuncts, `QFontDatabase.WritingSystem.Malayalam` system font enumeration, clean `winId()` HWND access for `WS_EX_NOACTIVATE`, permissive LGPL-3.0 licence, and official `cp313` Windows wheels. |
| **5. Windows Desktop MS Word Bridge** | `M6` | `pywin32` (`312`, `win32com.client`) + `ctypes.windll.user32` (`GetGUIThreadInfo`, `GetForegroundWindow`) | Full Word COM control (`Selection.Range`, `Font.NameBi`/`SizeBi` for Malayalam Complex Script + `Font.Name` for English, `PageSetup`, `LineSpacingRule`, `ListGalleries`, `ProtectedViewWindows`, `ReadOnly`), `RPC_E_CALL_REJECTED` modal detection, and range-verified `LastInsertionRef` Undo. |
| **6. Packaging & Python Runtime** | All | `uv` (`>=0.5`) + Python `3.13` (`3.13.2` verified) + `PyInstaller` (`--onedir`) | All chosen packages ship pre-built `cp313` `win_amd64` wheels on PyPI; `--onedir` avoids `--onefile` temp extraction delays on `ctranslate2`/`PySide6`/`av`; `uv` keeps `3.12` fallback trivial if needed. |

---

## 1. Offline CPU-Only Mixed Malayalam + English ASR (`M4`)

### Requirements from `SPEC.md` & `HLD.md`
- Mixed Malayalam Unicode + English legal script (code-switching without transliterating English terms like `Writ Petition`, `Section 482 CrPC`, `Interim Stay` into Malayalam script).
- CPU-only Windows 10/11 (8–16 GB RAM); target **~2–3 seconds per phrase** cadence.
- Vocabulary biasing from custom glossary (`M7` → `M4`), `₹0` cost, zero accounts, zero audio saved to disk (in-memory `numpy` audio arrays).

### Candidate Comparison

| Candidate | Latest Version | Maintenance | Licence | CPU RAM & Latency (`int8` / CPU) | Mixed ML+EN & Glossary Biasing | Fit & Known Issues |
|---|---|---|---|---|---|---|
| **`faster-whisper` (`SYSTRAN/faster-whisper`) + `large-v3-turbo` (`int8`)** *(with `small` `int8` fallback)* | `faster-whisper` `1.2.1` + `ctranslate2` `4.9.1` | Very active (CTranslate2 `4.6+` added `cp313` Windows wheels) | **MIT** (code & OpenAI Whisper weights) | `large-v3-turbo` `int8`: ~1.5–1.8 GB static, **~2.0–2.8 GB peak RAM**; `small` `int8`: **~1.4–1.5 GB RAM**. **Padding caveat:** Whisper pads 2–3s clips to 30s mel frames; `large-v3-turbo` `int8` takes **~3.0–5.8s** on typical multi-core CPUs (`cpu_threads=4`), while `small` `int8` runs ~6–7x real-time (~1–2s). | **Strongest code-switching:** `large-v3-turbo` (809M params, 4 decoder layers) preserves both Malayalam & English tokens when forced to `language="ml"`. Supports **both** `initial_prompt` (anchors mixed ML+EN legal style) and `hotwords` (decoding bias, active when `prefix=None`). | **Best overall fit.** Known issues: (1) Must force `language="ml"` so short clips don't misdetect as Tamil/Hindi; (2) On slower 8 GB dual/quad-core CPUs, `large-v3-turbo` may exceed 3s per phrase due to 30s encoder padding—needs early benchmark vs `small` `int8` & `beam_size=1..3`. |
| **`faster-whisper` + Malayalam Fine-Tunes (`thennal/whisper-medium-ml` / `vrclc/Whisper-medium-Malayalam`)** | Model checkpoints converted via `ct2-transformers-converter` | Community checkpoints (periodic updates) | **MIT / Apache-2.0** (Whisper base MIT) | `medium` `int8`: **~2.5–3.0 GB RAM**; slower than `large-v3-turbo` (~3x real-time on CPU because `medium` has 24 decoder layers vs 4 in `turbo`). | Good monolingual Malayalam (~38–42% raw / ~11.4% normalized Common Voice WER for `thennal/whisper-medium-ml`), **but weak code-switching**: monolingual fine-tuning tends to over-correct English words into Malayalam script. | **Poorer fit for legal code-switching.** Requires manual CTranslate2 conversion, higher RAM/CPU latency than `turbo`, and risks mangling English citations/terms. |
| **`sherpa-onnx` (`k2-fsa`) + `ai4bharat/indic-conformer-600m-multilingual` (or Whisper ONNX)** | `sherpa-onnx` `2.0.x` (e.g., `2.0.3`; also `1.10.x` channel) | Very active (`k2-fsa`), `cp313` Windows wheels published | **Apache-2.0** (`sherpa-onnx`), **MIT** (`indic-conformer`) | Fast non-autoregressive CTC/RNNT CPU inference without 30s padding overhead; lightweight ONNX Runtime footprint. | `IndicConformer` is strong on monolingual Indic speech (and community Malayalam NeMo-CTC exports like `jeswinjestin/sherpa-onnx-nemo-ctc-indicconformer-malayalam` exist), **but** treats spontaneous ML+EN code-switching as out-of-distribution and lacks Whisper's `initial_prompt` + `hotwords` mixed-script prompting. | **Moderate fit.** `sherpa-onnx` Whisper mode also lacks `faster-whisper`'s `hotwords` parameter. On Windows, `sherpa-onnx` can hit DLL load errors if a conflicting `onnxruntime.dll` exists in `C:\Windows\System32`. |
| **`vosk` (`vosk-api`) + Community Kaldi Malayalam Model** | `vosk` `0.3.45` | Low/maintenance-mode bindings; no official Alpha Cephei Malayalam model | **Apache-2.0** | Very low RAM (<500 MB) and fast CPU streaming. | Community Kaldi Malayalam model (Kavya Manohar, Common Voice) is **monolingual Malayalam**; no built-in mixed English legal vocabulary or `initial_prompt`/`hotwords` biasing. | **Poor fit.** No official Malayalam model; poor mixed-script handling; `libvosk.dll` Python 3.13 Windows stability is unverified (docs recommend Python 3.10–3.12). |

### Recommendation (`M4`)
- **Primary choice**: **`faster-whisper` (`1.2.1`) + `ctranslate2` (`4.9.1`) with `compute_type="int8"` on CPU**, defaulting to **`large-v3-turbo` (`deepdml/faster-whisper-large-v3-turbo-ct2` or `mobiuslabsgmbh/faster-whisper-large-v3-turbo`)**, and shipping **`Systran/faster-whisper-small` (`int8`)** as a selectable low-spec/faster-cadence fallback profile.
- **Configuration pins for LLD**:
  - Pass `numpy` `float32` 16 kHz mono array directly from RAM (`model.transcribe(audio_np, language="ml", vad_filter=False, ...)` — zero disk files, and `M3` already performs Silero VAD).
  - Always set `language="ml"` to prevent Tamil/Hindi script flips.
  - Seed `initial_prompt` with a mixed Malayalam Unicode + English legal anchor sentence and pass top custom glossary terms via `hotwords` (keeping `prefix=None` so `hotwords` remains active).
  - Cap `cpu_threads=4` on 8 GB laptops so the Windows desktop & MS Word UI stay responsive (`HLD §Risks #1`).
  - **Required M1 Spike**: Benchmark `large-v3-turbo` `int8` (`beam_size=1` vs `5`) vs `small` `int8` on a 3s legal clip on the target CPU-only Windows PC to pin the exact default `beam_size`/model balance for the ~2–3s phrase target.

### Sources
- `SYSTRAN/faster-whisper` repository & `hotwords` / `transcribe.py` behavior: https://github.com/SYSTRAN/faster-whisper
- PyPI stats & Python 3.13 Windows wheel status for `faster-whisper` (`1.2.1`) and `ctranslate2` (`4.9.1`, `cp313` since `4.6.0`): search results from `pypi.org` / `pypistats.org` / `SYSTRAN/faster-whisper`
- `openai/whisper-large-v3-turbo` (809M params, 4 decoder layers, MIT) & CTranslate2 conversions (`deepdml/faster-whisper-large-v3-turbo-ct2`, `mobiuslabsgmbh/faster-whisper-large-v3-turbo`), CPU RAM/latency & 30s mel-padding benchmarks: Hugging Face model cards & `faster-whisper` / `tesseraai.cloud` / `spheron.network` CPU benchmarks
- `thennal/whisper-medium-ml`, `vrclc/Whisper-medium-Malayalam`, `ai4bharat/indic-conformer-600m-multilingual` (MIT), Vistaar Malayalam WER & code-switching evaluations: Hugging Face model cards & AI4Bharat Vistaar / Manglish benchmarks
- `sherpa-onnx` (`2.0.x`, Apache-2.0, Windows `onnxruntime.dll` note) & `vosk` (`0.3.45`, https://alphacephei.com/vosk/models, https://github.com/alphacep/vosk-api/tree/master/training): PyPI & official repos

---

## 2. Live Windows Audio Capture & VAD (`M3`)

### Requirements from `SPEC.md` & `HLD.md`
- Capture 16 kHz mono PCM from Windows USB/headset mic strictly in RAM.
- Detect missing mic, permission denial, and **mid-session USB mic unplug** cleanly.
- Ignore long silence (e.g., 40s pauses) with near-zero CPU, segment phrases at brief natural pauses (~2–3s), split long unbroken utterances (~4–6s low-energy boundary), and tag `[pause] command [pause]` segments for `M5`.

### Candidate Comparison — Audio Capture

| Candidate | Latest Version | Maintenance | Licence | Python 3.13 Windows | USB Unplug & Ergonomics | Fit & Known Issues |
|---|---|---|---|---|---|---|
| **`sounddevice` (`spatialaudio/python-sounddevice`)** | `0.5.6` | Active | **MIT** | **Yes** (`CFFI` + bundled PortAudio DLL; clean install) | Returns `numpy` arrays directly in callback/stream; `sd.query_devices()` dynamically inspects current PortAudio device list; raises `PortAudioError` / callback `status` on unplug. | **Best fit.** Neither `sounddevice` nor `PyAudio` has a native PortAudio hotplug event callback on Windows, so `M3` must catch `PortAudioError` on the active stream and poll `sd.query_devices()` (or listen to Windows `WM_DEVICECHANGE`) to detect unplug/replug. |
| **`PyAudio`** | `0.2.14` (PortAudio v19) | Low/periodic | **MIT** | Pre-built wheels exist, though historically slower on new ABI builds | Returns raw `bytes` (requires manual `np.frombuffer`); **caches host API device list** at `PyAudio()` init—detecting USB mic changes requires `p.terminate()` + recreating `PyAudio()`. | **Inferior ergonomics** for dynamic USB mic detection and `numpy` pipeline integration. |

### Candidate Comparison — Voice Activity Detection (VAD)

| Candidate | Latest Version | Maintenance | Licence | Python 3.13 Windows | Accuracy & CPU Footprint | Fit & Known Issues |
|---|---|---|---|---|---|---|
| **`silero-vad` (`snakers4/silero-vad`) via `onnxruntime`** | `6.3` | Very active | **MIT** | **Yes** (pure Python + `onnxruntime` official `cp313` Windows wheels; **zero PyTorch dependency**) | Continuous speech probability (`0.0–1.0`); **<1 ms per 512-sample (32 ms @ 16 kHz) frame** on 1 CPU thread; ~1–2 MB model; robust against office fans, AC hum, and mouse clicks. | **Best fit.** Supports tuning silence hangover duration (for 2–3s phrase segmentation vs brief command pauses) and low-energy boundary splitting on 15s continuous speech. |
| **`webrtcvad` / `webrtcvad-wheels`** | `2.0.10` (`webrtcvad-wheels` fork) | Original `webrtcvad` **unmaintained**; fork maintained for wheels | **BSD-3-Clause** (WebRTC) | Original fails to compile on Python 3.12/3.13; requires community `webrtcvad-wheels` fork | Ultra-fast pure C DSP/GMM, **but** binary `True/False` output struggles with office/headset background noise and strictly requires exact 10/20/30 ms `int16` frames. | **Weaker noise immunity**, causing false triggers during 40s silence gaps or mis-splitting continuous legal phrases. |

### Recommendation (`M3`)
- Use **`sounddevice` (`0.5.6`)** with a 16 kHz mono `InputStream` feeding an in-RAM ring/frame buffer to **`silero-vad` (`6.3`) on `onnxruntime`** (CPU provider, zero PyTorch).
- Detect USB mic unplug via active stream `PortAudioError` / stream error callback + periodic `sd.query_devices()` availability check while `Listening`, immediately transitioning `M2` to `Paused` and alerting via `M1`.

### Sources
- `spatialaudio/python-sounddevice` (`0.5.6`, MIT): https://github.com/spatialaudio/python-sounddevice
- `snakers4/silero-vad` (`6.3`, MIT, `<1 ms` CPU latency, ONNX support): https://github.com/snakers4/silero-vad
- `onnxruntime` & `webrtcvad-wheels` PyPI Python 3.13 Windows wheel availability: `pypi.org` search results

---

## 3. Optional Strictly Zero-Cost, No-Account Online ASR (`M4`)

### Requirements from `SPEC.md §3 US-03` & `HLD.md`
- Strictly **`₹0` cost**, **zero user accounts**, **zero API keys**, and **reliable, legal/non-fragile** operation.
- `SPEC §3 US-03` explicitly states: *"if no reliable free no-account option works, the app operates strictly offline-only with no dead online controls."*

### Candidate Verification

| Candidate | Cost & Account Requirement | Legal / Reliability / Operational Limits | Mixed Malayalam + English Suitability | Verdict |
|---|---|---|---|---|
| **`SpeechRecognition` `recognize_google()`** (Google Web Speech unofficial wrapper) | `₹0`, no user sign-up (uses a hardcoded default Chromium test key in the library) | **Not legal/reliable for daily drafting:** undocumented internal endpoint with **no SLA**, prohibited for automated/production loads, **~50 requests/day per IP cap** (a lawyer speaking ~20 phrases/min exhausts 50 requests in ~2.5 minutes!), ~1 min max clip, consumer audio logging risk. | `ml-IN` only; weak legal/code-switched accuracy and fails silently/throws HTTP 403/429 once throttled. | **Rejected** — fails reliability and terms-of-service requirements. |
| **Bhashini (ULCA) Government ASR API** | `₹0` tier exists, **but requires developer portal registration (`bhashini.gov.in/ulca/user/register`), approval, `UserID`, and `ulcaApiKey`** | Authenticated production API; anonymous/tokenless calls are not supported. | Good Indic coverage, but violates the strict **0-account / no-API-key** constraint. | **Rejected** — requires account & API key. |
| **Hugging Face Inference API / Groq / Cloud STT (Google, Azure, AWS, Deepgram)** | **Accounts & tokens mandatory.** HF deprecated free no-credit serverless inference (returns HTTP 402 without paid credits/PRO); all cloud STT providers require account sign-up + API keys. | N/A without accounts. | N/A without accounts. | **Rejected** — requires accounts/keys/billing. |

### Recommendation (`M4`, `M1`)
- **Strictly Offline-Only.** No reliable, non-fragile, legal, `₹0`, zero-account online ASR service exists for daily Malayalam + English legal dictation.
- Per `SPEC §3 US-03` and `HLD §Risks #2`, omit the optional online adapter from `M4` and omit online toggle / privacy-warning controls from `M1` so the UI has zero dead or rate-limited controls.

### Sources
- `SpeechRecognition` `recognize_google()` hardcoded key, ~50 req/day limit, and no-SLA/non-commercial caveats: `realpython.com` & `github.com/Uberi/speech_recognition` references
- Bhashini ULCA registration & `ulcaApiKey` requirement: https://bhashini.gov.in/ulca/user/register
- Hugging Face Inference Providers deprecation of free no-token/no-credit serverless inference (HTTP 402): search results referencing Hugging Face Inference Providers updates

---

## 4. Windows Desktop UI Toolkit (`M1 · StudioUI`)

### Requirements from `SPEC.md` & `HLD.md`
- Accurate **Malayalam Unicode complex-script rendering** (chillu letters, stacked conjuncts, vowel signs).
- Enumerate **installed Malayalam Unicode fonts** (`Noto Sans Malayalam`, `Rachana`, `Meera`, `Nirmala UI`, etc.) and English fonts dynamically on Windows.
- Expose `studio_hwnd` and support **non-activating window/toolbar behavior** (`WS_EX_NOACTIVATE`) so clicking Studio toolbar buttons (`Comma`, `Full Stop`, `Bold`, font pickers, `"Undo last phrase"`) never steals foreground focus from MS Word or triggers a Word focus-loss pause.

### Candidate Comparison

| Candidate | Latest Version | Maintenance | Licence | Malayalam Unicode Shaping | Font Enumeration & `WS_EX_NOACTIVATE` | Fit & Known Issues |
|---|---|---|---|---|---|---|
| **`PySide6` (Qt for Python)** | `6.12.0` | Very active (The Qt Company; official `cp313` Windows wheels) | **LGPL-3.0** (also GPL/Commercial) | **Excellent** — Qt uses HarfBuzz text shaping natively for Indic conjuncts & chillu glyphs. | **Native:** `QFontDatabase.families(QFontDatabase.WritingSystem.Malayalam)` lists installed Malayalam fonts; `int(self.winId())` gives native Win32 `HWND` for `SetWindowLongW(..., GWL_EXSTYLE, ex_style | WS_EX_NOACTIVATE)` via `ctypes`. | **Best fit.** Permissive LGPL-3.0 licence; clean `QThread`/`Signal` architecture keeps GUI responsive while `faster-whisper` runs in background worker threads. Requires careful DPI/Win32 `showEvent` styling for `WS_EX_NOACTIVATE` (note: modal dialogs like Glossary/Export still need normal activation when explicitly opened, or focus-whitelisting via `studio_hwnd` + child dialog HWNDs). |
| **`PyQt6` (Riverbank Computing)** | `6.12.1` | Active | **GPL-3.0** or paid Commercial | **Excellent** (same Qt 6 / HarfBuzz engine). | **Identical** Qt API (`QFontDatabase`, `.winId()`). | **Licence downside:** PyPI wheels are GPL-3.0 only (forces GPL copyleft on distributed binaries unless a paid Riverbank commercial licence is bought). |
| **`customtkinter` (`6.0.0`) / `tkinter`** | `6.0.0` | Moderate | **MIT** (`customtkinter`) / **PSF** (`tkinter`) | **Variable** — relies on Tcl/Tk Windows DirectWrite/Uniscribe; weaker typography & DPI consistency on complex Indic UIs. | **No writing-system font filter** (`tkinter.font.families()` mixes all fonts without script filtering); `WS_EX_NOACTIVATE` requires brittle `Tk()` internal HWND hacks. | **Poor fit** for reliable `WS_EX_NOACTIVATE` non-pausing toolbar behavior and Malayalam font filtering. |

### Recommendation (`M1`)
- Use **`PySide6` (`6.12.0`, LGPL-3.0)**.
- Use `QFontDatabase.families(QFontDatabase.WritingSystem.Malayalam)` for the Malayalam Unicode font picker, HarfBuzz-backed Qt widgets for Malayalam glossary/preview labels, `QThread` workers for audio/ASR, and `int(win.winId())` (`studio_hwnd`) with `WS_EX_NOACTIVATE` (for the main floating toolbar) + `M6` HWND whitelisting (so Studio popups/combo dropdowns also stay whitelisted).

### Sources
- `PySide6` (`6.12.0`, LGPL-3.0) & `QFontDatabase` docs: `pypi.org` & `qt.io`
- `PyQt6` (`6.12.1`, GPL-3.0 / Commercial): `pypi.org` & `riverbankcomputing.com`
- `customtkinter` (`6.0.0`, MIT): `pypi.org`

---

## 5. Windows Desktop MS Word Bridge (`M6 · WordBridge`)

### Requirements from `SPEC.md` & `HLD.md`
- Attach to an already-open desktop MS Word document (`target_doc_id` / HWND lock).
- Insert mixed Malayalam Unicode + English text directly at the cursor with separate Malayalam & English fonts, sizes, bold/italic/underline, alignment, numbered headings (`Numbered Heading` / `Body Text`), and non-destructive forward layout presets (margins, line spacing).
- Immediately pause on third-party focus, secondary Word window focus, Word close, **blocking Word modal dialogs**, Read-Only / Protected View documents, or non-empty highlighted selections — while whitelisting `M1.studio_hwnd`.
- Maintain one in-RAM `LastInsertionRef` for button-only Undo and warn/abort if manual Word edits altered the inserted span.

### Candidate Comparison

| Candidate | Latest Version | Maintenance | Licence | Word Formatting & Range Control | Focus / Dialog / Protected View Safety | Fit & Known Issues |
|---|---|---|---|---|---|---|
| **`pywin32` (`win32com.client`) + Win32 `ctypes` (`user32`)** | `312` | Active (`mhammond/pywin32`, `cp313` Windows wheels) | **PSF-2.0** | **Complete Word Object Model:** `GetActiveObject("Word.Application")`, `Selection.Range`, **`Font.NameBi` / `Font.SizeBi` / `Font.BoldBi`** (essential for Malayalam Complex Script!) alongside `Font.Name` / `Size` / `Bold` (English), `PageSetup` margins, `ParagraphFormat.LineSpacingRule`, `ListGalleries` numbered headings. | **Complete safety:** `win32gui`/`win32process` + `ctypes` `GetForegroundWindow()` + **`GetGUIThreadInfo()`** detect active modal dialogs/menus; `RPC_E_CALL_REJECTED` (`-2147418111`) flags busy/dialog-blocked COM states; `Document.ReadOnly` & `ProtectedViewWindows` detect non-editable docs; `doc.Range(start, end).Text` verifies `LastInsertionRef` before Undo. | **Best fit.** Known quirks: (1) COM calls must run on an STA-initialized thread (`pythoncom.CoInitialize()`); (2) Word uses `Font.NameBi`/`SizeBi` for complex scripts—setting only `Font.Name` fails to change Malayalam font! |
| **`comtypes`** | `1.5.0` | Moderate (`cp313` supported since `1.4.8+`) | **MIT** | Pure-Python COM access to the same Word object model. | Lacks built-in `win32gui` / `win32process` wrappers (must write extra `ctypes` bindings for all Win32 focus/PID/dialog checks) and has a smaller Python Word-COM troubleshooting base. | **Viable fallback**, but more boilerplate than `pywin32`. |
| **`uiautomation` / `pyautogui` + Clipboard (`Ctrl+V`)** | Various | Varies | MIT / Apache-2.0 | **Cannot** reliably set `Font.NameBi` vs `Font.Name`, `PageSetup` margins, `LineSpacingRule`, or `ListGalleries` without brittle menu keystrokes; **overwrites user's clipboard**. | **Cannot** inspect `Document.ReadOnly`, `ProtectedViewWindows`, or `doc.Range(start, end).Text` for manual-edit detection before Undo. | **Rejected** — violates formatting, safety, clipboard, and Undo requirements. |

### Recommendation (`M6`)
- Use **`pywin32` (`312`, PSF-2.0)** for `Word.Application` COM automation + **`ctypes.windll.user32`** (`GetForegroundWindow`, `GetGUIThreadInfo`, `GetWindowThreadProcessId`) for focus/modal-dialog guarding.
- **Key implementation notes for LLD**:
  - Apply Malayalam fonts via **both** `Font.NameBi` / `Font.SizeBi` (Complex Script) and `Font.Name` / `Font.Size` where appropriate so mixed Malayalam Unicode and English runs render in their respective chosen fonts.
  - Lock `target_doc_id` (HWND + `Document.FullName`/object identity) on `Start`/`Resume`; treat `RPC_E_CALL_REJECTED` (`-2147418111`), `GetGUIThreadInfo` modal indicators (`hwndCapture`, `hwndMenuOwner`, or child popup HWND on Word's PID), `ProtectedViewWindows` active window, `Document.ReadOnly`, or `Selection.Start != Selection.End` as immediate `Paused` triggers.
  - Store `LastInsertionRef` as `(doc_id, start_pos, end_pos, expected_text)` in RAM; verify `doc.Range(start_pos, end_pos).Text == expected_text` before deleting on `"Undo last phrase"`.

### Sources
- `mhammond/pywin32` (`312`, PSF-2.0): https://github.com/mhammond/pywin32
- Microsoft Learn Word VBA reference (`Font.NameBi`, `Font.SizeBi`, `ProtectedViewWindows`): `learn.microsoft.com` search results
- Word COM `RPC_E_CALL_REJECTED` (`-2147418111`) & Win32 `GetGUIThreadInfo` modal dialog detection: `learn.microsoft.com` & `stackoverflow.com` references
- `comtypes` (`1.5.0`, MIT, Python 3.13 support): `pypi.org`

---

## 6. Packaging & Python Runtime on Windows (`uv` + Python 3.13.2)

### Requirements from `SPEC.md` & Environment
- Dev machine runs **Python `3.13.2`** on Windows.
- Single-process desktop Windows 10/11 distribution (`₹0`, offline-capable, zero external runtime setup for the lawyer).

### Python `3.13` (`win_amd64`) Wheel Verification

| Package | Latest Version | Licence | Python 3.13 Windows Wheel (`cp313`) | Notes |
|---|---|---|---|---|
| `faster-whisper` | `1.2.1` | MIT | ✅ Pure Python (`py3-none-any`) | Depends on `ctranslate2` and `av`. |
| `ctranslate2` | `4.9.1` | MIT | ✅ Official `cp313` `win_amd64` wheels (since `4.6.0`) | Requires Visual C++ Redistributable (`vc_redist.x64.exe`) on target PCs. |
| `av` (PyAV) | PyPI latest | BSD-3-Clause | ✅ Official `cp313` `win_amd64` wheels (FFmpeg bundled) | Must be collected explicitly by bundlers (`--collect-all av`). |
| `onnxruntime` | PyPI latest (`>=1.16.1`) | MIT | ✅ Official `cp313` `win_amd64` wheels | Used by `silero-vad`. |
| `silero-vad` | `6.3` | MIT | ✅ Pure Python (`onnxruntime` backend) | Avoids installing PyTorch (~2 GB saved). |
| `sounddevice` | `0.5.6` | MIT | ✅ Pure Python + `cffi` + PortAudio DLL | No compiler needed. |
| `PySide6` | `6.12.0` | LGPL-3.0 | ✅ Official `cp313` `win_amd64` wheels | Qt6 + HarfBuzz bundled. |
| `pywin32` | `312` | PSF-2.0 | ✅ Official `cp313` `win_amd64` wheels | Run `pywin32_postinstall` / verify COM DLLs in packaged builds. |

*(Packages avoided that lack smooth `cp313` Windows wheels: `webrtcvad`, `pywhispercpp`, `vosk`.)*

### Candidate Comparison — Environment & Desktop Bundler

| Candidate | Licence | Strengths | Known Issues / Trade-offs |
|---|---|---|---|
| **`uv` (`astral-sh/uv`) + Python `3.13.2` + `PyInstaller --onedir`** | MIT / Apache-2.0 (`uv`); GPL-2.0-or-later with bootloader exception (`PyInstaller`) | Fast deterministic lockfile (`uv.lock`); `cp313` wheels verified for entire stack; `--onedir` starts instantly without unpacking huge `ctranslate2`/`av`/`PySide6` binaries to `%TEMP%` on every launch; trivial `uv python pin 3.12` escape hatch if any future dep lags. | Requires `--collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all PySide6` and keeping Whisper model weights in local app data (not embedded in `.exe`). PyInstaller bootloaders can occasionally trigger Windows Defender heuristics. |
| **`uv` + `Nuitka --standalone`** | Apache-2.0 (`Nuitka`) | Compiles Python to C/C++, fewer Windows Defender false positives, ~10–20% Python-layer speedup. | Very slow Windows compile times with `PySide6` + `ctranslate2` + `av` and requires MSVC toolchain on build machine. |
| **Plain `uv run` launcher (unbundled)** | MIT / Apache-2.0 | Zero bundling complexity during development and testing. | Poor UX for non-technical end-user lawyer on a second Windows PC unless wrapped in a script/installer. |

### Recommendation (Packaging & Runtime)
- Use **`uv`** with **Python `3.13` (`3.13.2`)** during development and lock all dependencies in `uv.lock` (keeping `uv python pin 3.12` as a zero-code fallback if needed).
- Package end-user Windows builds with **`PyInstaller --onedir --noconsole`** (collecting `faster_whisper`, `ctranslate2`, `av`, `onnxruntime`, `silero_vad`, `PySide6`, `pywin32`), shipping model weights separately in local app storage (zero dictated text/audio) and documenting the Microsoft VC++ Redistributable (`x64`) prerequisite. Evaluate `Nuitka --standalone` only if Windows Defender false positives impact target deployment.

### Sources
- `astral-sh/uv`: https://github.com/astral-sh/uv
- PyPI `cp313` Windows wheels for `ctranslate2` (`4.9.1`), `av`, `onnxruntime`, `PySide6` (`6.12.0`), `pywin32` (`312`), `sounddevice` (`0.5.6`), `silero-vad` (`6.3`): `pypi.org` & `onnxruntime.ai`
- `uv` + `PyInstaller` (`--onedir`, `--collect-all av`) vs `Nuitka` (`--standalone`) bundling notes for `PySide6` + `faster-whisper`: `dev.to` & `runcell.dev` packaging guides

