"""Shared local data paths."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAG_CANDIDATE_COUNT = 64
DEFAULT_RAG_EMBED_BATCH_SIZE = 128


def data_directory() -> Path:
    configured = os.environ.get("TRINITITE_DATA_DIR")
    if configured:
        return Path(configured).expanduser()
    return ROOT / "data"


def download_limit_bytes() -> int:
    """Return the configured maximum response size for a source download."""
    max_megabytes = _positive_integer_setting("TRINITITE_MAX_DOWNLOAD_MB", 30)
    return max_megabytes * 1_000_000


def ignored_http_status_codes() -> frozenset[int]:
    """Return HTTP response codes that should not fail source synchronization."""
    setting = "TRINITITE_IGNORED_HTTP_STATUS_CODES"
    raw_codes = os.environ.get(setting, "403,404,526")
    try:
        codes = frozenset(
            int(code.strip())
            for code in raw_codes.split(",")
            if code.strip()
        )
    except ValueError as error:
        raise ValueError(
            f"{setting} must be a comma-separated list of HTTP status codes."
        ) from error
    if any(code < 100 or code > 599 for code in codes):
        raise ValueError(f"{setting} must contain HTTP status codes from 100 to 599.")
    return codes


def tool_limits() -> tuple[int, int]:
    """Return configured tool-round and tool-call limits."""
    return (
        _positive_integer_setting("TRINITITE_MAX_TOOL_ROUNDS", 4),
        _positive_integer_setting("TRINITITE_MAX_TOOL_CALLS", 8),
    )


@dataclass(frozen=True)
class RagSettings:
    chunk_size: int
    chunk_overlap: int
    max_results: int
    min_similarity: float
    candidate_count: int
    embedding_batch_size: int


def rag_settings() -> RagSettings:
    chunk_size = _positive_integer_setting("TRINITITE_RAG_CHUNK_SIZE", 600)
    chunk_overlap = _non_negative_integer_setting(
        "TRINITITE_RAG_CHUNK_OVERLAP", 120
    )
    if chunk_overlap >= chunk_size:
        raise ValueError(
            "TRINITITE_RAG_CHUNK_OVERLAP must be smaller than "
            "TRINITITE_RAG_CHUNK_SIZE."
        )

    raw_similarity = os.environ.get("TRINITITE_RAG_MIN_SIMILARITY", "0.5")
    try:
        min_similarity = float(raw_similarity)
    except ValueError as error:
        raise ValueError(
            "TRINITITE_RAG_MIN_SIMILARITY must be a number between -1 and 1."
        ) from error
    if not math.isfinite(min_similarity) or not -1 <= min_similarity <= 1:
        raise ValueError(
            "TRINITITE_RAG_MIN_SIMILARITY must be a number between -1 and 1."
        )

    return RagSettings(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        max_results=_positive_integer_setting("TRINITITE_RAG_MAX_RESULTS", 5),
        min_similarity=min_similarity,
        candidate_count=_positive_integer_setting(
            "TRINITITE_RAG_CANDIDATE_COUNT", DEFAULT_RAG_CANDIDATE_COUNT
        ),
        embedding_batch_size=_positive_integer_setting(
            "TRINITITE_RAG_EMBED_BATCH_SIZE", DEFAULT_RAG_EMBED_BATCH_SIZE
        ),
    )


def _positive_integer_setting(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive integer.") from error
    if parsed < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return parsed


def _non_negative_integer_setting(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a non-negative integer.") from error
    if parsed < 0:
        raise ValueError(f"{name} must be a non-negative integer.")
    return parsed
