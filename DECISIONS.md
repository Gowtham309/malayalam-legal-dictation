# DECISIONS — malayalam-legal-dictation

## Tier 1 — decided by the owner
| ID | Date | Decision | Chosen | Means for you · if wrong | Alternatives | Task |
|---|---|---|---|---|---|---|
| D-01 | 2026-11-29 | Online speech mode | Strictly Offline-Only (`local_files_only=True`, no online UI) | 100% private offline dictation, 0 accounts, 0 network calls · plug an adapter into `SpeechTranscriberPort` later (~1 day) | Unofficial Google Web Speech | plan |
| D-02 | 2026-11-29 | Offline CPU speech engine | `faster-whisper` (`1.2.1`) + `ctranslate2` (`4.9.1`, `int8`, `large-v3-turbo` + `small` fallback) | Best mixed Malayalam+English code-switching on CPU · swap behind `SpeechTranscriberPort` (~1–2 days) | `sherpa-onnx` (`indic-conformer`) | plan |
| D-03 | 2026-11-29 | Audio & VAD | `sounddevice` (`0.5.6`) + `silero-vad` (`6.3`) ONNX | Noise gating, `<1 ms` CPU VAD, USB unplug detection · swap `AudioSourcePort` (~1 day) | `PyAudio` + `webrtcvad-wheels` | plan |
| D-04 | 2026-11-29 | Desktop UI toolkit | `PySide6` (`6.12.0`, LGPL-3.0, `WS_EX_NOACTIVATE`) | Native HarfBuzz Malayalam shaping, toolbar won't pause Word · rebuild `src/ui/` (~3–5 days) | `PyQt6`, `customtkinter` | plan |
| D-05 | 2026-11-29 | MS Word integration | `pywin32` (`312` COM `Font.NameBi`/`SizeBi`) + `ctypes` focus guard | Direct Word typing, modal/Read-Only safety, clipboard untouched · swap `WordTargetPort` (~2 days) | `comtypes`, clipboard paste | plan |
| D-06 | 2026-11-29 | Windows app packaging | `PyInstaller --onedir --noconsole` (`6.19.0`) + local model folder | Fast app folder launch with local offline models · change build script only (~0.5 day) | `Nuitka --standalone` | plan |
| D-07 | 2026-11-29 | Runtime & toolkit | Python `3.13.2` + `uv` · `pydantic` (`2.14.4`), `numpy` (`2.5.5`), `av` (`19.0.1`) · `ruff`/`mypy`/`import-linter`/`radon`/`pytest`/`detect-secrets` | Verified `cp313` wheels, strict corruption/type/layer checks · dev-only or config change (~15 min–0.5 day) | Python `3.12` + `pip`, `flake8` | plan |
| D-08 | 2026-12-02 | Handover known-minor waiver (`_Bootstrap*` & single-instance mutex) | Waived by the owner (`_Bootstrap*` UI shell test stubs kept in `src/app/main.py:36-149`; single-instance mutex deferred) | Keeps isolated UI shell smoke tests runnable cleanly and allows multiple Studio windows unless closed manually · extract stubs & add Windows mutex (~10 min) | Refactor `tests/ui/test_studio_shell.py` + add Win32 mutex | handover |
| D-09 | 2026-12-02 | CR-1 Mic Selection Contracts (`US-06`) | Additive `AppSettings.input_device_name: str \| None = None` + `AudioSourcePort.select_input_device(name)` + `DictationControllerPort.{list_input_devices, select_input_device}` (0 new packages) | Lets you pick and remember a USB/headset mic on this PC without changing your portable backups or adding any new software · rename internal adapter methods (~1–2 hours) | New dedicated mic-selection Port | CR-1 |

## Tier 2 — decided by agents (overrule any time)
| ID | Date | Decision | Chosen | Agent | Task |
|---|---|---|---|---|---|
| D-T2-01 | 2026-11-29 | Hot-path RAM structures | `AudioChunk` & `LastInsertionRef` as `@dataclass(frozen=True, slots=True)` | architect | plan |
| D-T2-02 | 2026-11-29 | Word insertion mechanism | `Range.Text` + explicit `Font.NameBi`/`Name` over clipboard paste | architect | plan |
| D-T2-03 | 2026-11-29 | Windows check gate tooling | `detect-secrets` (`1.5.0`) + `PYTHONUTF8=1` + `*.sh text eol=lf` | architect | plan |
| D-T2-04 | 2026-11-29 | Long-speech VAD split window | Adaptive split in `[2800ms dip .. 5500ms lowest-RMS]` | architect | plan |
