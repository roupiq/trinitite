#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -gt 1 ]]; then
  printf 'Usage: %s [model-tag]\n' "$0" >&2
  exit 2
fi

MODEL="${1:-${TRINITITE_MODEL:-llama3.2:1b}}"

if ! command -v ollama >/dev/null 2>&1; then
  printf 'Ollama is not installed or is not on PATH.\n' >&2
  printf 'Install Ollama, then run `make model` again.\n' >&2
  exit 127
fi

printf 'Pulling Ollama model %s...\n' "$MODEL"
exec ollama pull "$MODEL"
