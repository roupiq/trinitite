"""Shared local data paths."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def data_directory() -> Path:
    configured = os.environ.get("TRINITITE_DATA_DIR")
    if configured:
        return Path(configured).expanduser()
    return ROOT / "data"


def tool_limits() -> tuple[int, int]:
    """Return configured tool-round and tool-call limits."""
    return (
        _positive_integer_setting("TRINITITE_MAX_TOOL_ROUNDS", 4),
        _positive_integer_setting("TRINITITE_MAX_TOOL_CALLS", 8),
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
