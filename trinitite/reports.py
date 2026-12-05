"""Local SQLite storage for operator-created incident notes."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class ReportStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reports (
                        id INTEGER PRIMARY KEY,
                        created_at TEXT NOT NULL,
                        content TEXT NOT NULL
                    )
                    """
                )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path)

    def save(self, content: str) -> int:
        if not content.strip():
            raise ValueError("Report content must not be empty")
        created_at = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as connection:
            with connection:
                cursor = connection.execute(
                    "INSERT INTO reports (created_at, content) VALUES (?, ?)",
                    (created_at, content.strip()),
                )
                return int(cursor.lastrowid)

    def list_recent(self, *, limit: int = 20) -> list[tuple[int, str, str]]:
        if limit < 1:
            raise ValueError("Limit must be positive")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT id, created_at, content
                FROM reports
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [(int(row[0]), str(row[1]), str(row[2])) for row in rows]
