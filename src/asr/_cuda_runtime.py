"""Windows CUDA DLL directory discovery, device detection, and GPU label helpers."""

from __future__ import annotations

import logging
import os
import re
import site
import subprocess
import sys
from pathlib import Path

import ctranslate2

LOGGER = logging.getLogger(__name__)
DEFAULT_CUDA_GPU_LABEL = "NVIDIA CUDA GPU"
_NVIDIA_SMI_TIMEOUT_S = 2.0
_REGISTERED_HANDLES: dict[str, object] = {}


def _candidate_roots() -> list[Path]:
    """Collect unique candidate roots that may contain an ``nvidia/*/bin`` tree."""
    raw_candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass.strip():
        raw_candidates.append(Path(meipass))
    raw_candidates.append(Path(sys.executable).resolve().parent)
    if hasattr(site, "getsitepackages"):
        raw_candidates.extend(Path(entry) for entry in site.getsitepackages() if entry)
    raw_candidates.extend(Path(entry) for entry in sys.path if entry)

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in raw_candidates:
        norm = os.path.normcase(os.path.normpath(str(candidate)))
        if norm not in seen:
            seen.add(norm)
            unique.append(candidate)
    return unique


def _discover_nvidia_bin_dirs() -> list[str]:
    """Find normalized ``nvidia/*/bin`` directories across runtime and site-packages roots."""
    discovered: list[str] = []
    seen: set[str] = set()
    for root in _candidate_roots():
        nvidia_dir = root / "nvidia"
        try:
            if not nvidia_dir.is_dir():
                continue
            children = sorted(nvidia_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for child in children:
            bin_dir = child / "bin"
            try:
                is_bin = bin_dir.is_dir()
            except OSError:
                continue
            if not is_bin:
                continue
            norm = os.path.normpath(str(bin_dir))
            key = os.path.normcase(norm)
            if key not in seen:
                seen.add(key)
                discovered.append(norm)
    return discovered


def _add_dll_dir_once(bin_dir: str, key: str) -> None:
    if hasattr(os, "add_dll_directory") and key not in _REGISTERED_HANDLES:
        try:
            _REGISTERED_HANDLES[key] = os.add_dll_directory(bin_dir)
        except OSError as exc:
            LOGGER.debug("cuda_dll_dir_register_failed path=%s error=%s", bin_dir, exc)


def register_cuda_dll_directories() -> list[str]:
    """Idempotently register ``nvidia/*/bin`` directories via add_dll_directory and PATH."""
    bin_dirs = _discover_nvidia_bin_dirs()
    if not bin_dirs:
        return []

    current_path = os.environ.get("PATH", "")
    existing_parts = [part for part in current_path.split(os.pathsep) if part]
    existing_keys = {os.path.normcase(os.path.normpath(part)) for part in existing_parts}

    missing_for_path: list[str] = []
    for bin_dir in bin_dirs:
        key = os.path.normcase(bin_dir)
        if key not in existing_keys:
            existing_keys.add(key)
            missing_for_path.append(bin_dir)
        _add_dll_dir_once(bin_dir, key)

    if missing_for_path:
        os.environ["PATH"] = os.pathsep.join([*missing_for_path, *existing_parts])
    return bin_dirs


def is_cuda_available() -> bool:
    """Register CUDA DLL paths and return whether CTranslate2 detects >= 1 CUDA device."""
    register_cuda_dll_directories()
    try:
        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def normalize_gpu_label(raw_name: str) -> str:
    """Normalize raw nvidia-smi GPU name into a compact Studio badge label."""
    for line in raw_name.splitlines():
        cleaned = " ".join(line.split())
        if cleaned:
            normalized = re.sub(r"\bGeForce\s+", "", cleaned).strip()
            return normalized or DEFAULT_CUDA_GPU_LABEL
    return DEFAULT_CUDA_GPU_LABEL


def detect_cuda_gpu_label() -> str:
    """Query nvidia-smi for the primary GPU name without flashing a console window."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=_NVIDIA_SMI_TIMEOUT_S,
            check=False,
            creationflags=creationflags,
        )
    except (OSError, subprocess.SubprocessError):
        return DEFAULT_CUDA_GPU_LABEL
    if proc.returncode != 0 or not proc.stdout.strip():
        return DEFAULT_CUDA_GPU_LABEL
    return normalize_gpu_label(proc.stdout)
