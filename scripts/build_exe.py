"""Build CLI for packaging Malayalam Legal Dictation Studio with PyInstaller."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.domain.constants import APP_NAME  # noqa: E402
from src.domain.models import AppEnvSettings  # noqa: E402

_SPEC_REL = Path("packaging") / "malayalam_legal_dictation.spec"
_ENTRY_REL = Path("src") / "app" / "main.py"
_PRESETS_REL = Path("assets") / "defaults" / "starter_presets.json"
_GLOSSARY_REL = Path("assets") / "defaults" / "starter_glossary.json"

_MODELS_README_TEXT = (
    "Malayalam Legal Dictation Studio - External Offline Speech Models\n"
    "=================================================================\n\n"
    "Place pinned offline CTranslate2 Whisper model folders in a models/ folder\n"
    "beside MalayalamLegalDictation.exe:\n"
    "  - models/large-v3-turbo-ct2/  (Balanced default profile)\n"
    "  - models/small/               (Fast low-RAM 8 GB profile)\n\n"
    "Or set MLDS_MODELS_DIR to point to your local models folder\n"
    "(default fallback: %LOCALAPPDATA%\\MalayalamLegalDictation\\models).\n"
    "To download models during setup, run:\n"
    "  uv run python scripts/fetch_models.py\n"
)


@dataclass(frozen=True, slots=True)
class BuildPlan:
    """Resolved PyInstaller build configuration and target output paths."""

    spec_path: Path
    entrypoint_path: Path
    dist_dir: Path
    work_dir: Path
    exe_path: Path
    models_target_dir: Path
    include_models_dir: Path | None
    pyinstaller_version: str


def _emit(line: str) -> None:
    sys.stdout.write(f"{line}\n")


def _emit_err(line: str) -> None:
    sys.stderr.write(f"ERROR: {line}\n")


def _check_spec_syntax(spec_path: Path) -> str | None:
    try:
        spec_text = spec_path.read_text(encoding="utf-8")
        compile(spec_text, str(spec_path), "exec")
    except (OSError, SyntaxError) as exc:
        return f"Invalid PyInstaller spec '{spec_path}': {exc}"
    required_tokens = ("console=False", "exclude_binaries=True", APP_NAME)
    missing = [tok for tok in required_tokens if tok not in spec_text]
    if missing:
        return f"Spec '{spec_path}' missing expected settings: {', '.join(missing)}"
    return None


def _detect_pyinstaller_version() -> str | None:
    if importlib.util.find_spec("PyInstaller") is None:
        return None
    try:
        mod = importlib.import_module("PyInstaller")
    except Exception:
        return None
    version = getattr(mod, "__version__", None)
    return str(version) if version is not None else "unknown"


def _validate_inputs(
    spec_path: Path,
    include_models_dir: Path | None,
) -> tuple[list[str], str | None]:
    errors: list[str] = []
    required_files = (
        spec_path,
        REPO_ROOT / _ENTRY_REL,
        REPO_ROOT / _PRESETS_REL,
        REPO_ROOT / _GLOSSARY_REL,
    )
    for path in required_files:
        if not path.is_file():
            errors.append(f"Required build file not found: {path}")
    if spec_path.is_file() and (spec_err := _check_spec_syntax(spec_path)) is not None:
        errors.append(spec_err)
    if include_models_dir is not None and not include_models_dir.is_dir():
        errors.append(f"Models source directory not found: {include_models_dir}")
    pyinstaller_version = _detect_pyinstaller_version()
    if pyinstaller_version is None:
        errors.append("PyInstaller is not installed in the current environment.")
    return errors, pyinstaller_version


def _resolve_include_models_dir(raw_arg: str | None) -> Path | None:
    if raw_arg is None:
        return None
    if raw_arg.strip():
        return Path(raw_arg)
    return AppEnvSettings().resolve_models_dir()


def _create_plan(args: argparse.Namespace, pyinstaller_version: str) -> BuildPlan:
    dist_dir: Path = args.dist_dir
    work_dir: Path = args.work_dir
    app_dist_dir = dist_dir / APP_NAME
    return BuildPlan(
        spec_path=args.spec,
        entrypoint_path=REPO_ROOT / _ENTRY_REL,
        dist_dir=dist_dir,
        work_dir=work_dir,
        exe_path=app_dist_dir / f"{APP_NAME}.exe",
        models_target_dir=app_dist_dir / "models",
        include_models_dir=_resolve_include_models_dir(args.include_models),
        pyinstaller_version=pyinstaller_version,
    )


def _print_plan(plan: BuildPlan, *, dry_run: bool) -> None:
    _emit(
        f"PyInstaller build plan (dry_run={dry_run}, mode=--onedir --noconsole, "
        f"pyinstaller={plan.pyinstaller_version})"
    )
    _emit(f"  spec: {plan.spec_path}")
    _emit(f"  entrypoint: {plan.entrypoint_path}")
    _emit(f"  dist_exe: {plan.exe_path}")
    _emit(f"  work_dir: {plan.work_dir}")
    _emit(f"  models_dir: {plan.models_target_dir}")
    if plan.include_models_dir is not None:
        _emit(f"  include_models_from: {plan.include_models_dir}")
    else:
        _emit("  include_models_from: none (external models placeholder only)")


def _prepare_models_dir(plan: BuildPlan) -> None:
    app_dist_dir = plan.dist_dir / APP_NAME
    app_dist_dir.mkdir(parents=True, exist_ok=True)
    (app_dist_dir / "MODELS_README.txt").write_text(_MODELS_README_TEXT, encoding="utf-8")
    src_dir = plan.include_models_dir
    if src_dir is None or src_dir.resolve() == plan.models_target_dir.resolve():
        return
    for entry in sorted(src_dir.iterdir()):
        target = plan.models_target_dir / entry.name
        if entry.is_dir():
            plan.models_target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(entry, target, dirs_exist_ok=True)
        elif entry.is_file():
            plan.models_target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(entry, target)


def _run_pyinstaller(plan: BuildPlan) -> int:
    pyinstaller_main = importlib.import_module("PyInstaller.__main__")
    run_fn = getattr(pyinstaller_main, "run", None)
    if not callable(run_fn):
        _emit_err("PyInstaller.__main__.run is unavailable.")
        return 1
    run_fn(
        [
            "--clean",
            "--noconfirm",
            "--distpath",
            str(plan.dist_dir),
            "--workpath",
            str(plan.work_dir),
            str(plan.spec_path),
        ]
    )
    _prepare_models_dir(plan)
    _emit(f"Build complete: {plan.exe_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for Windows PyInstaller distribution builds."""
    parser = argparse.ArgumentParser(
        description="Build the Windows --onedir --noconsole Malayalam Legal Dictation bundle."
    )
    parser.add_argument("action", nargs="?", choices=("build",), default="build")
    parser.add_argument("--spec", type=Path, default=REPO_ROOT / _SPEC_REL, help="Spec path.")
    parser.add_argument(
        "--distpath",
        "--dist-dir",
        dest="dist_dir",
        type=Path,
        default=REPO_ROOT / "dist",
        help="Destination directory for the --onedir bundle.",
    )
    parser.add_argument(
        "--workpath",
        "--work-dir",
        dest="work_dir",
        type=Path,
        default=REPO_ROOT / "build" / "pyinstaller",
        help="Temporary PyInstaller build work directory.",
    )
    parser.add_argument(
        "--include-models",
        nargs="?",
        const="",
        default=None,
        help="Copy local Whisper models into dist/MalayalamLegalDictation/models/.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs without compiling.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for PyInstaller packaging validation and execution."""
    args = build_parser().parse_args(argv)
    include_models_dir = _resolve_include_models_dir(args.include_models)
    errors, pyinstaller_version = _validate_inputs(args.spec, include_models_dir)
    if errors or pyinstaller_version is None:
        for err in errors:
            _emit_err(err)
        return 1
    plan = _create_plan(args, pyinstaller_version)
    _print_plan(plan, dry_run=bool(args.dry_run))
    if args.dry_run:
        _emit("Dry-run validation passed.")
        return 0
    return _run_pyinstaller(plan)


if __name__ == "__main__":
    raise SystemExit(main())
