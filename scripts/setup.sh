#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
VENV_DIR="${VENV_DIR:-$ROOT_DIR/.venv}"

if [[ "$VENV_DIR" != /* ]]; then
  VENV_DIR="$ROOT_DIR/$VENV_DIR"
fi

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  printf 'Python was not found: %s\n' "$PYTHON" >&2
  printf 'Install Python 3.10 or newer, then retry.\n' >&2
  exit 127
fi

"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10 or newer is required.")'
if ! "$PYTHON" -m venv "$VENV_DIR"; then
  printf 'Could not create the Python virtual environment.\n' >&2
  printf 'On Debian/Ubuntu/WSL, install venv support with: sudo apt install python3-venv\n' >&2
  exit 1
fi
"$VENV_DIR/bin/python" -m pip install --editable "$ROOT_DIR"

printf '\nSetup complete. Build a wheel with `make build` or run the UI with `make ui`.\n'
