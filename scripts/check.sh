#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export QT_QPA_PLATFORM=offscreen

echo "[1/6] ruff lint & format check..."
uv run ruff check src tests
uv run ruff format --check src tests

echo "[2/6] mypy strict type check..."
uv run mypy --strict src

echo "[3/6] radon complexity check (CC <= 10)..."
RADON_OUT=$(uv run radon cc src -n C -s)
if [ -n "$RADON_OUT" ]; then
  printf '%s\n' "$RADON_OUT"
  echo "ERROR: Cyclomatic complexity rank C+ (>10) found." >&2
  exit 1
fi

echo "[4/6] import-linter layer contracts..."
uv run lint-imports

echo "[5/6] pytest..."
if [ "${CHECK_NO_COVERAGE:-0}" = "1" ]; then
  uv run pytest -q
else
  uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=80
fi

echo "[6/6] detect-secrets scan..."
mapfile -d '' -t SCAN_FILES < <(git ls-files -z -co --exclude-standard)
if [ "${#SCAN_FILES[@]}" -gt 0 ]; then
  uv run detect-secrets-hook --baseline .secrets.baseline "${SCAN_FILES[@]}"
fi

echo "All checks passed."
