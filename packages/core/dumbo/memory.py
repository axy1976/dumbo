"""Local memory store: vector embeddings + SQLite.

Tiers:
- working: current conversation window
- episodic: past conversations
- semantic: facts about the user / world
- procedural: preferences & how-to knowledge
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class MemoryItem:
    id: str
    tier: str  # working | episodic | semantic | procedural
    content: str
    embedding: list[float] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class MemoryStore:
    def __init__(self, db_path: str = "~/.dumbo/memory.db", embedding_model: str = "all-MiniLM-L6-v2") -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False allows the connection to be used across threads
        # (needed for FastAPI sidecar which runs endpoints in a thread pool)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()  # thread-safe access to SQLite
        self._embedding_model = None
        self._embedding_model_name = embedding_model
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                tier TEXT NOT NULL,
                content TEXT NOT NULL,
                embedding BLOB,
                metadata TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_memories_tier ON memories(tier);
            CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
            """
        )
        self.conn.commit()

    @property
    def embedding_model(self):
        if self._embedding_model is None:
            from sentence_transformers import SentenceTransformer
            self._embedding_model = SentenceTransformer(self._embedding_model_name)
        return self._embedding_model

    def __init_subclass__(cls, **kwargs):  # noqa: D401
        super().__init_subclass__(**kwargs)

    # embedding model name stored in __init__

    def _embed(self, text: str) -> list[float]:
        return self.embedding_model.encode(text).tolist()

    def add(self, tier: str, content: str, metadata: dict[str, Any] | None = None) -> MemoryItem:
        item = MemoryItem(
            id=str(uuid.uuid4()),
            tier=tier,
            content=content,
            embedding=self._embed(content),
            metadata=metadata or {},
        )
        try:
            import sqlite_vec  # noqa: F401  (enables vector search when installed)
        except ModuleNotFoundError:
            pass  # vector search falls back to keyword/tier filtering

        with self._lock:
            self.conn.execute(
                "INSERT INTO memories (id, tier, content, embedding, metadata, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.tier,
                    item.content,
                    None,  # store as JSON for simplicity without sqlite-vec extension
                    json.dumps(item.metadata),
                    item.created_at,
                ),
            )
            self.conn.commit()
        return item

    def search(self, query: str, tier: str | None = None, top_k: int = 5) -> list[MemoryItem]:
        # Simple keyword + tier filter without vector extension for portability.
        # Replace with sqlite-vec KNN when you enable the extension.
        q = "SELECT id, tier, content, metadata, created_at FROM memories"
        params: list[Any] = []
        conditions = []
        if tier:
            conditions.append("tier = ?")
            params.append(tier)
        if query:
            conditions.append("content LIKE ?")
            params.append(f"%{query}%")
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY created_at DESC LIMIT ?"
        params.append(top_k)

        with self._lock:
            rows = self.conn.execute(q, params).fetchall()
        return [
            MemoryItem(
                id=r["id"],
                tier=r["tier"],
                content=r["content"],
                metadata=json.loads(r["metadata"] or "{}"),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_recent(self, tier: str = "working", limit: int = 10) -> list[MemoryItem]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, tier, content, metadata, created_at FROM memories WHERE tier = ? ORDER BY created_at DESC LIMIT ?",
                (tier, limit),
            ).fetchall()
        return [
            MemoryItem(
                id=r["id"],
                tier=r["tier"],
                content=r["content"],
                metadata=json.loads(r["metadata"] or "{}"),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def close(self) -> None:
        with self._lock:
            self.conn.close()
