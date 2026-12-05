#!/usr/bin/env bash
set -euo pipefail

if [[ ! -r /etc/os-release ]]; then
  printf 'Dependency installation currently supports Debian/Ubuntu and WSL only.\n' >&2
  exit 1
fi

. /etc/os-release
PYTHON="${PYTHON:-python3}"
apt_based=false
case " ${ID:-} ${ID_LIKE:-} " in
  *" debian "*|*" ubuntu "*)
    apt_based=true
    ;;
esac

run_as_root() {
  if [[ "${EUID}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

if [[ "$apt_based" == true ]]; then
  if [[ "${EUID}" -ne 0 ]] && ! command -v sudo >/dev/null 2>&1; then
    printf 'Installing system dependencies requires root. Run as root or install sudo.\n' >&2
    exit 1
  fi

  run_as_root apt-get update
  run_as_root apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    make \
    python3 \
    python3-venv
else
  missing=()
  if ! command -v "$PYTHON" >/dev/null 2>&1; then
    missing+=("Python 3.10+")
  else
    if ! "$PYTHON" -m venv --help >/dev/null 2>&1; then
      missing+=("python3-venv")
    fi
    if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
      missing+=("Python 3.10+")
    fi
  fi
  for dependency in make curl ollama; do
    if ! command -v "$dependency" >/dev/null 2>&1; then
      missing+=("$dependency")
    fi
  done
  if (( ${#missing[@]} > 0 )); then
    printf 'Cannot install system dependencies in this runtime (%s).\n' \
      "${ID:-unknown}" >&2
    printf 'Install these on the host system, then rerun: %s\n' \
      "$(IFS=', '; printf '%s' "${missing[*]}")" >&2
    exit 1
  fi
  printf 'Required system tools are already available; skipping OS package installation.\n'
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
