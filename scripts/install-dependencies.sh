#!/usr/bin/env bash
set -euo pipefail

if [[ ! -r /etc/os-release ]]; then
  printf 'Dependency installation currently supports Debian/Ubuntu and WSL only.\n' >&2
  exit 1
fi

. /etc/os-release
if [[ "${ID:-}" != "debian" && "${ID:-}" != "ubuntu" ]]; then
  printf 'Unsupported Linux distribution: %s. Install Python 3.10+, python3-venv, make, curl, and Ollama manually.\n' "${ID:-unknown}" >&2
  exit 1
fi

if [[ "${EUID}" -ne 0 ]] && ! command -v sudo >/dev/null 2>&1; then
  printf 'Installing system dependencies requires root. Run as root or install sudo.\n' >&2
  exit 1
fi

run_as_root() {
  if [[ "${EUID}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

run_as_root apt-get update
run_as_root apt-get install -y --no-install-recommends \
  ca-certificates \
  curl \
  make \
  python3 \
  python3-venv

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  printf 'Python was not found: %s\n' "$PYTHON" >&2
  exit 127
fi
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10 or newer is required.")'

if ! command -v ollama >/dev/null 2>&1; then
  installer="$(mktemp)"
  trap 'rm -f "$installer"' EXIT
  curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 \
    --output "$installer" https://ollama.com/install.sh
  bash "$installer"
fi

if ! command -v ollama >/dev/null 2>&1; then
  printf 'Ollama installation finished, but the ollama command is not on PATH.\n' >&2
  exit 1
fi

printf '\nSystem dependencies and Ollama are installed.\n'
