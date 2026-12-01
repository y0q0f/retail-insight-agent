import fcntl
import json
import sqlite3
from pathlib import Path
from threading import Lock
from time import time

from .models import HistoryItem


class SessionMetaStore:
    """Persist local ChatBI session metadata, custom titles, and rendered history."""

    def __init__(self, path: Path):
        self.path = path.resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        self._init_schema()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=5.0)
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with (
            self._lock,
            self.path.with_suffix(".init.lock").open("a") as lock_file,
        ):
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS chatbi_sessions (
                        session_id TEXT PRIMARY KEY,
                        session_token TEXT NOT NULL,
                        title TEXT NOT NULL DEFAULT '',
                        history_json TEXT NOT NULL DEFAULT '[]',
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.commit()

    def load_all(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id, session_token, title, history_json, updated_at
                FROM chatbi_sessions
                ORDER BY updated_at ASC
                """
            ).fetchall()
        records = []
        for session_id, token, title, history_json, updated_at in rows:
            try:
                raw_items = json.loads(history_json)
                history = [HistoryItem.model_validate(item) for item in raw_items]
            except Exception:  # noqa: BLE001 - skip corrupted row history safely
                history = []
            records.append(
                {
                    "session_id": session_id,
                    "session_token": token,
                    "title": title,
                    "history": history,
                    "updated_at": updated_at,
                }
            )
        return records

    def save_session(
        self, session_id: str, token: str, title: str, history: list[HistoryItem]
    ) -> None:
        payload = json.dumps(
            [item.model_dump(mode="json") for item in history], ensure_ascii=False
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chatbi_sessions (session_id, session_token, title, history_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    session_token = excluded.session_token,
                    title = CASE
                        WHEN excluded.title <> '' THEN excluded.title
                        ELSE chatbi_sessions.title
                    END,
                    history_json = excluded.history_json,
                    updated_at = excluded.updated_at
                """,
                [session_id, token, title, payload, time()],
            )
            conn.commit()

    def rename_session(self, session_id: str, title: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE chatbi_sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                [title, time(), session_id],
            )
            conn.commit()

    def delete_session(self, session_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM chatbi_sessions WHERE session_id = ?",
                [session_id],
            )
            conn.commit()
