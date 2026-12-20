# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir --noconsole specification for Malayalam Legal Dictation Studio."""

import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT_DIR = Path(SPECPATH).resolve().parent  # noqa: F821
APP_NAME = "MalayalamLegalDictation"


def _collect_optional_libs(package_name: str) -> list[tuple[str, str]]:
    if importlib.util.find_spec(package_name) is None:
        return []
    return collect_dynamic_libs(package_name)


datas = [
    (str(ROOT_DIR / "assets" / "defaults" / "*.json"), "assets/defaults"),
    *collect_data_files("silero_vad"),
    *collect_data_files("faster_whisper"),
    *collect_data_files("_sounddevice_data"),
]

binaries = [
    *collect_dynamic_libs("ctranslate2"),
    *collect_dynamic_libs("onnxruntime"),
    *_collect_optional_libs("nvidia.cublas"),
    *_collect_optional_libs("nvidia.cuda_nvrtc"),
]

hiddenimports = [
    "faster_whisper",
    "ctranslate2",
    "silero_vad",
    "silero_vad.data",
    "onnxruntime",
    "sounddevice",
    "_sounddevice_data",
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "pydantic",
    "pydantic_settings",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
]

excludes = [
    "detect_secrets",
    "importlinter",
    "mypy",
    "pytest",
    "pytest_cov",
    "pytestqt",
    "radon",
    "ruff",
    "tkinter",
]

a = Analysis(  # noqa: F821
    [str(ROOT_DIR / "src" / "app" / "main.py")],
    pathex=[str(ROOT_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
