"""Atomic UTF-8 JSON file persistence helpers (write tmp -> fsync -> os.replace)."""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path

from pydantic import BaseModel


def atomic_write_json(path: Path, data: BaseModel) -> None:
    """Atomically persist a Pydantic model as UTF-8 JSON via temp, fsync, and replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.model_dump_json(indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
        raise


def cleanup_temp_files(directory: Path) -> None:
    """Remove leftover `.tmp` files in the store directory after an unclean shutdown."""
    if not directory.exists():
        return
    for candidate in directory.glob(".*.tmp"):
        if candidate.is_file():
            with contextlib.suppress(OSError):
                candidate.unlink(missing_ok=True)
