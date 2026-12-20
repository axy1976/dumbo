"""Persisted conversation history (the short-term half of Dumbo's memory).

Long-term memory (``MemoryStore``) holds *durable facts*. This holds the raw
back-and-forth, so the model sees the last few turns and a restart doesn't make
Dumbo forget what you were just talking about. It lives in the same SQLite file.

A *session* is a run of turns with no gap longer than ``SESSION_GAP``; a longer
silence (or "new chat") starts a fresh one.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

SESSION_GAP = timedelta(hours=6)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ConversationStore:
    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self._conn = conn
        self._lock = lock
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    meta TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, id);
                """
            )
            self._conn.commit()

    def new_session(self) -> str:
        return uuid.uuid4().hex

    def current_session(self) -> str:
        """The latest session if it was active within ``SESSION_GAP``, else a new one."""
        with self._lock:
            row = self._conn.execute(
                "SELECT session_id, created_at FROM turns ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row:
            try:
                last = datetime.fromisoformat(row["created_at"])
                if _now() - last <= SESSION_GAP:
                    return row["session_id"]
            except ValueError:
                pass
        return self.new_session()

    def append(self, session_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO turns (session_id, role, content, created_at, meta) VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, _now().isoformat(), json.dumps(meta) if meta else None),
            )
            self._conn.commit()

    def recent(self, session_id: str, limit: int = 16, *, for_model: bool = False) -> list[dict[str, str]]:
        """The last ``limit`` messages of a session, oldest first, as chat messages.

        ``for_model=True`` marks replies the user cut off, so the model doesn't mistake a
        half-sentence for its own finished answer (a small model once "continued" an
        interrupted story instead of answering the next question).
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content, meta FROM turns WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        out = []
        for r in reversed(rows):
            content = r["content"]
            if for_model and r["meta"] and json.loads(r["meta"]).get("interrupted"):
                content += " […] (the user interrupted this reply)"
            out.append({"role": r["role"], "content": content})
        return out

    def sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT session_id, MIN(created_at) AS started, MAX(created_at) AS last, COUNT(*) AS turns"
                " FROM turns GROUP BY session_id ORDER BY MAX(id) DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_session(self, session_id: str) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
            self._conn.commit()
            return cur.rowcount
