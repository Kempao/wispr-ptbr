from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class HistoryStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transcriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    text TEXT NOT NULL,
                    duration_seconds REAL,
                    model TEXT,
                    language TEXT,
                    pasted INTEGER NOT NULL DEFAULT 0,
                    source_audio TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_transcriptions_created_at
                ON transcriptions(created_at DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_transcriptions_text
                ON transcriptions(text)
                """
            )

    @staticmethod
    def _iso_now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _to_iso(value: datetime | str | None) -> str:
        if value is None:
            return HistoryStore._iso_now()
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc).isoformat(timespec="seconds")
        return str(value)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["pasted"] = bool(data.get("pasted"))
        return data

    def add(
        self,
        *,
        text: str,
        duration_seconds: float | None,
        model: str | None,
        language: str | None,
        source_audio: str | None,
        pasted: bool,
        created_at: datetime | str | None = None,
    ) -> int:
        clean_text = " ".join((text or "").split())
        if not clean_text:
            raise ValueError("text is required")
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO transcriptions (
                    created_at, text, duration_seconds, model, language, pasted, source_audio
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._to_iso(created_at),
                    clean_text,
                    duration_seconds,
                    model,
                    language,
                    1 if pasted else 0,
                    source_audio,
                ),
            )
            return int(cursor.lastrowid)

    def list(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 5000))
        safe_offset = max(0, int(offset))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, created_at, text, duration_seconds, model, language, pasted, source_audio
                FROM transcriptions
                ORDER BY created_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (safe_limit, safe_offset),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def search(self, query: str, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        clean_query = (query or "").strip().lower()
        if not clean_query:
            return self.list(limit=limit, offset=offset)
        safe_limit = max(1, min(int(limit), 5000))
        safe_offset = max(0, int(offset))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, created_at, text, duration_seconds, model, language, pasted, source_audio
                FROM transcriptions
                WHERE lower(text) LIKE ?
                ORDER BY created_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (f"%{clean_query}%", safe_limit, safe_offset),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def update_text(self, row_id: int, text: str) -> bool:
        clean_text = " ".join((text or "").split())
        if not clean_text:
            raise ValueError("text is required")
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE transcriptions
                SET text = ?
                WHERE id = ?
                """,
                (clean_text, int(row_id)),
            )
            return cursor.rowcount > 0

    def export_csv(self, path: str | Path, *, query: str | None = None) -> Path:
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        rows = self.search(query, limit=5000) if query else self.list(limit=5000)
        with out_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["created_at", "text", "duration_seconds", "model", "language", "pasted", "source_audio"],
            )
            writer.writeheader()
            for row in rows:
                writer.writerow({name: row.get(name) for name in writer.fieldnames})
        return out_path

    def count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM transcriptions").fetchone()[0])
