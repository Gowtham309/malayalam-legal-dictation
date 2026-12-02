"""Build/setup-time local Whisper model downloader for offline execution."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from faster_whisper.utils import download_model  # noqa: E402

from src.asr.profile_catalog import (  # noqa: E402
    PROFILE_CATALOG,
    ModelProfileSpec,
    find_missing_model_files,
)
from src.domain.enums import EngineProfile  # noqa: E402
from src.domain.models import AppEnvSettings  # noqa: E402


def _emit(line: str) -> None:
    sys.stdout.write(f"{line}\n")


def _select_specs(profile_arg: str) -> list[ModelProfileSpec]:
    if profile_arg == "all":
        return list(PROFILE_CATALOG.values())
    return [PROFILE_CATALOG[EngineProfile(profile_arg)]]


def _describe_local_status(target_dir: Path) -> str:
    if not target_dir.is_dir():
        return "missing (directory not created)"
    missing = find_missing_model_files(target_dir)
    if missing:
        return f"incomplete (missing: {', '.join(missing)})"
    return "ready"


def _fetch_spec(
    spec: ModelProfileSpec,
    models_dir: Path,
    *,
    dry_run: bool,
    force: bool,
) -> bool:
    target_dir = models_dir / spec.dirname
    status = _describe_local_status(target_dir)
    _emit(
        f"[{spec.profile.value}] model_id={spec.model_id} dirname={spec.dirname} "
        f"compute_type={spec.compute_type} beam_size={spec.beam_size} "
        f"ram_hint_gb={spec.ram_hint_gb} prompt_v={spec.prompt_version} "
        f"target={target_dir} status={status}"
    )
    if dry_run:
        _emit(f"  dry-run: would fetch {spec.model_id} -> {target_dir} (no network call)")
        return True
    if status == "ready" and not force:
        _emit("  skip: local model files already complete")
        return True

    target_dir.mkdir(parents=True, exist_ok=True)
    _emit(f"  downloading {spec.model_id} into {target_dir} ...")
    try:
        download_model(spec.model_id, output_dir=str(target_dir), local_files_only=False)
    except Exception as exc:
        sys.stderr.write(
            f"ERROR: failed to download '{spec.model_id}' for '{spec.profile.value}': "
            f"{type(exc).__name__}: {exc}\n"
        )
        return False
    remaining = find_missing_model_files(target_dir)
    if remaining:
        sys.stderr.write(
            f"ERROR: model '{spec.dirname}' incomplete after fetch: {', '.join(remaining)}\n"
        )
        return False
    _emit(f"  verified: {spec.dirname} ready for local_files_only=True")
    return True


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for build-time offline model fetch."""
    parser = argparse.ArgumentParser(
        description="Fetch pinned offline faster-whisper models for local CPU dictation.",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=None,
        help="Destination root directory for pinned model folders (defaults to MLDS_MODELS_DIR).",
    )
    parser.add_argument(
        "--profile",
        choices=("all", *(profile.value for profile in EngineProfile)),
        default="all",
        help="Which pinned engine profile(s) to fetch.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print pinned model metadata and target paths without network or disk writes.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Download even if required local files are already present.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for build-time offline model fetch."""
    args = build_parser().parse_args(argv)
    models_dir: Path = args.models_dir or AppEnvSettings().resolve_models_dir()
    specs = _select_specs(args.profile)
    _emit(f"Offline Whisper model fetch (models_dir={models_dir}, dry_run={args.dry_run})")
    all_ok = True
    for spec in specs:
        ok = _fetch_spec(spec, models_dir, dry_run=args.dry_run, force=args.force)
        all_ok = all_ok and ok
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
