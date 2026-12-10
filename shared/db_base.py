from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator


class BaseDB:
    """Thread-safe SQLite wrapper that always closes connections cleanly on Windows."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_slug TEXT NOT NULL,
                    public_token TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'new',
                    client_name TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    estimated_total INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    consent_given_at TEXT NOT NULL DEFAULT ''
                );
                """
            )

    def create_record(
        self,
        *,
        app_slug: str,
        public_token: str,
        client_name: str,
        phone: str,
        estimated_total: int,
        payload: dict[str, Any],
        consent_given: bool,
        status: str = "new",
    ) -> dict[str, Any]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        consent_at = now if consent_given else ""
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO records (
                    app_slug, public_token, created_at, status,
                    client_name, phone, estimated_total, payload_json, consent_given_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    app_slug,
                    public_token,
                    now,
                    status,
                    client_name,
                    phone,
                    int(estimated_total),
                    json.dumps(payload, ensure_ascii=False),
                    consent_at,
                ),
            )
            rid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM records WHERE id = ?", (rid,)).fetchone()
            return self._hydrate(row)

    def get_by_token(self, token: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM records WHERE public_token = ?", (token,)).fetchone()
            return self._hydrate(row) if row else None

    def get_by_id(self, record_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
            return self._hydrate(row) if row else None

    def list_records(self, app_slug: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM records WHERE app_slug = ? ORDER BY id DESC LIMIT ?",
                (app_slug, limit),
            ).fetchall()
            return [self._hydrate(r) for r in rows]

    def update_status(self, record_id: int, status: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute("UPDATE records SET status = ? WHERE id = ?", (status, record_id))
            row = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
            return self._hydrate(row) if row else None

    @staticmethod
    def _hydrate(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "app_slug": row["app_slug"],
            "public_token": row["public_token"],
            "created_at": row["created_at"],
            "status": row["status"],
            "client_name": row["client_name"],
            "phone": row["phone"],
            "estimated_total": row["estimated_total"],
            "payload": json.loads(row["payload_json"]),
            "consent_given_at": row["consent_given_at"],
        }
