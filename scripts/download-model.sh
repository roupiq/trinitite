#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -gt 2 ]]; then
  printf 'Usage: %s [chat-model-tag] [embedding-model-tag]\n' "$0" >&2
  exit 2
fi

MODEL="${1:-${TRINITITE_MODEL:-llama3.2:1b}}"
EMBEDDING_MODEL="${2:-${TRINITITE_EMBEDDING_MODEL:-nomic-embed-text}}"

if ! command -v ollama >/dev/null 2>&1; then
  printf 'Ollama is not installed or is not on PATH.\n' >&2
  printf 'Install Ollama, then run `make model` again.\n' >&2
  exit 127
fi

printf 'Pulling Ollama model %s...\n' "$MODEL"
ollama pull "$MODEL"
printf 'Pulling Ollama embedding model %s...\n' "$EMBEDDING_MODEL"
exec ollama pull "$EMBEDDING_MODEL"
