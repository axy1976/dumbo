"""Local memory store — one SQLite file, hybrid retrieval, no server.

Tiers
-----
- ``working``   raw chat turns (kept for history; **not** searched by default —
                 they were the noise that drowned real recall in v1)
- ``episodic``  summaries of past conversations/events
- ``semantic``  durable facts about the user and the world
- ``procedural`` preferences and how-to knowledge
- ``knowledge`` ingested documents (notes, files)

Retrieval (``search``)
----------------------
1. **Vector** channel: cosine similarity over stored, L2-normalised embeddings
   (numpy; fine to ~100k memories — ``sqlite-vec`` can't be loaded in every
   Python build, so this works everywhere).
2. **Lexical** channel: SQLite FTS5 / BM25 (names, numbers, rare words).
3. Scored by a **magnitude-aware blend** — cosine is the base, normalised BM25
   adds a bounded lexical bonus — behind a **relevance floor** (so unrelated
   questions retrieve *nothing*), plus small recency / importance / pinned
   priors. (Pure reciprocal-rank fusion was tried first: it throws away score
   magnitude, so a 0.03 cosine gap became a whole rank and the priors could
   never break near-ties — BUILD_LOG Entry 21.)

Updates: facts are never silently retired by a heuristic (an early version tried
and hid a valid memory — BUILD_LOG Entry 21). ``supersede()`` is an explicit,
reversible primitive for a *judged* decision; until then both versions are
retrievable and queries with temporal intent ("now", "these days") weight
recency, so the newer statement surfaces first.

Schema is versioned with ``PRAGMA user_version`` and migrated in place; the
original file is copied to ``<db>.bak-pre-v2`` first.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Protocol

import numpy as np

from dumbo.config import bundled_resource

SCHEMA_VERSION = 2

TIERS = ("working", "episodic", "semantic", "procedural", "knowledge")
# Tiers searched when the caller doesn't ask for a specific one.
DURABLE_TIERS = ("episodic", "semantic", "procedural", "knowledge")

CANDIDATES = 50
LEXICAL_BONUS = 0.20                # max score added by a perfect BM25 match
DEFAULT_MIN_RELEVANCE = 0.30        # cosine floor for models we haven't calibrated
# Cosine scales differ by model, so the "is this relevant at all?" floor is per model.
# Calibrated by sweeping on evals/memory_recall.py (see evals/results/embedding-bakeoff-*.json).
MODEL_FLOORS: dict[str, float] = {
    "all-MiniLM-L6-v2": 0.25,
    "hash-256": 0.35,
}
DEDUPE_COSINE = 0.95                # same tier, this similar ⇒ duplicate
RECENCY_HALF_LIFE_DAYS = 60.0
RECENCY_WEIGHT = 0.10
RECENCY_WEIGHT_TEMPORAL = 0.40      # when the query asks about the present ("now", "these days")

# "Where do I live now?", "what editor do I use these days" → prefer the newest statement.
_TEMPORAL_RE = re.compile(
    r"\b(now|currently|these days|nowadays|at the moment|latest|lately|recently|still|anymore|today|current)\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9']+")
_STOPWORDS = frozenset(
    """a an and are as at be but by can could did do does for from had has have how i if in into is it its
    me my of on or our so than that the their them then there these they this to us was we were what when
    where which who whom why will with would you your about tell""".split()
)


# ── data ─────────────────────────────────────────────────────────────────

@dataclass
class MemoryItem:
    id: str
    tier: str
    content: str
    embedding: list[float] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    score: float = 0.0           # relevance of this hit for the last search (0 for non-search reads)
    importance: float = 0.5
    pinned: bool = False
    superseded_by: str | None = None
    access_count: int = 0


# ── embedders ────────────────────────────────────────────────────────────

class Embedder(Protocol):
    name: str

    def encode(self, texts: list[str]) -> np.ndarray:
        """Embed *stored* passages → (n, d) float32, L2-normalised rows."""

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        """Embed *search queries* (some models want a different prefix than passages)."""


# Models that need instruction prefixes to work well for retrieval.
EMBEDDER_PREFIXES: dict[str, dict[str, str]] = {
    "BAAI/bge-small-en-v1.5": {"query": "Represent this sentence for searching relevant passages: "},
    "BAAI/bge-base-en-v1.5": {"query": "Represent this sentence for searching relevant passages: "},
    "Snowflake/snowflake-arctic-embed-s": {"query": "Represent this sentence for searching relevant passages: "},
    "intfloat/e5-small-v2": {"query": "query: ", "passage": "passage: "},
    "intfloat/e5-base-v2": {"query": "query: ", "passage": "passage: "},
}


class HashingEmbedder:
    """Deterministic, dependency-free embedder (hashed words + char trigrams).

    Far weaker than a real sentence model — it is lexical, not semantic — but
    it needs no download, is instant, and keeps Dumbo working when
    sentence-transformers isn't installed. Also used to keep unit tests fast.
    """

    name = "hash-256"
    dim = 256

    def encode(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            words = [w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS] or _WORD_RE.findall(text.lower())
            feats: list[tuple[str, float]] = [(f"w:{w.rstrip('s')}", 1.0) for w in words]
            for w in words:
                padded = f"^{w}$"
                feats.extend((f"c:{padded[i:i + 3]}", 0.3) for i in range(len(padded) - 2))
            for feat, weight in feats:
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                out[row, h % self.dim] += weight * (1.0 if (h >> 63) & 1 else -1.0)
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        return self.encode(texts)


class _SentenceEmbedder:
    def __init__(self, model_name: str) -> None:
        from sentence_transformers import SentenceTransformer

        shipped = bundled_resource("models", model_name)
        if shipped is not None:
            # The packaged app carries its own copy: it must work on a machine that has never seen the
            # Hugging Face cache, and without the network. (``name`` below stays the model's name, not
            # this path — memories remember which embedder made them, and a path would re-embed them all.)
            self._model = SentenceTransformer(str(shipped), local_files_only=True)
        else:
            try:
                # Local cache only: no network calls once the model has been downloaded.
                self._model = SentenceTransformer(model_name, local_files_only=True)
            except Exception:
                # Not cached yet (first run only): download once, then it's local forever.
                self._model = SentenceTransformer(model_name)
        self.name = model_name
        prefixes = EMBEDDER_PREFIXES.get(model_name, {})
        self._query_prefix = prefixes.get("query", "")
        self._passage_prefix = prefixes.get("passage", "")
        self._lock = threading.Lock()

    def _encode(self, texts: list[str], prefix: str) -> np.ndarray:
        with self._lock:
            vecs = self._model.encode(
                [prefix + t for t in texts],
                normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False,
            )
        return np.asarray(vecs, dtype=np.float32)

    def encode(self, texts: list[str]) -> np.ndarray:
        return self._encode(texts, self._passage_prefix)

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        return self._encode(texts, self._query_prefix)


_EMBEDDERS: dict[str, Embedder] = {}
_EMBEDDERS_LOCK = threading.Lock()


def get_embedder(model_name: str) -> Embedder:
    """Process-wide embedder cache (loading a model costs seconds and ~100 MB).

    ``"hash"`` selects the dependency-free embedder; if sentence-transformers
    can't be loaded we fall back to it rather than failing to start.
    """
    with _EMBEDDERS_LOCK:
        if model_name in _EMBEDDERS:
            return _EMBEDDERS[model_name]
        if model_name == "hash":
            emb: Embedder = HashingEmbedder()
        else:
            try:
                emb = _SentenceEmbedder(model_name)
            except Exception as exc:  # not installed / no cache and offline / bad name
                print(f"[dumbo.memory] embedding model {model_name!r} unavailable "
                      f"({type(exc).__name__}: {str(exc)[:300]}); using the lexical fallback", flush=True)
                emb = HashingEmbedder()
        _EMBEDDERS[model_name] = emb
        return emb


# ── vector index ─────────────────────────────────────────────────────────

def _tier_code(tier: str) -> int:
    return TIERS.index(tier) if tier in TIERS else len(TIERS)


class VectorIndex:
    """In-memory brute-force cosine index with amortised O(1) appends.

    Each row carries a tier code and a "superseded" flag so the tier/active
    filter is applied *before* ranking (otherwise bulky raw chat turns could
    crowd durable memories out of the candidate pool).

    A seam: replace with sqlite-vec / hnswlib behind the same methods if a
    store ever outgrows ~100k vectors.
    """

    def __init__(self, dim: int) -> None:
        self.dim = dim
        self._mat = np.zeros((1024, dim), dtype=np.float32)
        self._tier = np.zeros(1024, dtype=np.int8)
        self._sup = np.zeros(1024, dtype=bool)
        self._ids: list[str] = []
        self._pos: dict[str, int] = {}

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, item_id: str, vec: np.ndarray, tier: str, superseded: bool = False) -> None:
        pos = self._pos.get(item_id)
        if pos is None:
            pos = len(self._ids)
            if pos == self._mat.shape[0]:
                self._mat = np.vstack([self._mat, np.zeros_like(self._mat)])
                self._tier = np.concatenate([self._tier, np.zeros_like(self._tier)])
                self._sup = np.concatenate([self._sup, np.zeros_like(self._sup)])
            self._ids.append(item_id)
            self._pos[item_id] = pos
        self._mat[pos] = vec
        self._tier[pos] = _tier_code(tier)
        self._sup[pos] = superseded

    def set_superseded(self, item_id: str, superseded: bool) -> None:
        pos = self._pos.get(item_id)
        if pos is not None:
            self._sup[pos] = superseded

    def remove(self, item_id: str) -> None:
        pos = self._pos.pop(item_id, None)
        if pos is None:
            return
        last = len(self._ids) - 1
        if pos != last:  # swap-remove keeps the arrays dense
            moved = self._ids[last]
            self._mat[pos] = self._mat[last]
            self._tier[pos] = self._tier[last]
            self._sup[pos] = self._sup[last]
            self._ids[pos] = moved
            self._pos[moved] = pos
        self._ids.pop()

    def vector(self, item_id: str) -> np.ndarray | None:
        pos = self._pos.get(item_id)
        return None if pos is None else self._mat[pos]

    def similarities(
        self, query: np.ndarray, tiers: Iterable[str], include_superseded: bool = False
    ) -> tuple[list[str], np.ndarray]:
        """Cosine similarity of ``query`` to every eligible row: (ids, sims)."""
        n = len(self._ids)
        if n == 0:
            return [], np.zeros(0, dtype=np.float32)
        mask = np.isin(self._tier[:n], [_tier_code(t) for t in tiers])
        if not include_superseded:
            mask &= ~self._sup[:n]
        rows = np.nonzero(mask)[0]
        if rows.size == 0:
            return [], np.zeros(0, dtype=np.float32)
        return [self._ids[i] for i in rows], self._mat[rows] @ query


# ── helpers ──────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm_text(text: str) -> str:
    return " ".join(text.lower().split())


def _terms(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 1]


def _stem(word: str) -> str:
    return word[:-1] if word.endswith("s") and len(word) > 3 else word


def _fts_query(text: str) -> str | None:
    terms = list(dict.fromkeys(_terms(text)))
    if not terms:
        return None
    return " OR ".join('"' + t.replace('"', "") + '"' for t in terms[:24])


def _age_days(created_at: str, now: datetime) -> float:
    try:
        created = datetime.fromisoformat(created_at)
    except ValueError:
        return 0.0
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return max(0.0, (now - created).total_seconds() / 86400.0)


# ── the store ────────────────────────────────────────────────────────────

class MemoryStore:
    def __init__(
        self,
        db_path: str = "~/.dumbo/memory.db",
        embedding_model: str = "all-MiniLM-L6-v2",
        *,
        embedder: Embedder | None = None,
        min_relevance: float | None = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: the sidecar serves requests from a thread pool.
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._embedding_model_name = embedding_model
        self._embedder: Embedder | None = embedder
        env_floor = os.getenv("DUMBO_MIN_RELEVANCE")
        self._min_relevance: float | None = (
            min_relevance if min_relevance is not None else float(env_floor) if env_floor else None
        )
        self._index: VectorIndex | None = None
        self._closed = False
        self._migrate()

    # ── embedder / index ────────────────────────────────────────────────

    @property
    def embedder(self) -> Embedder:
        if self._embedder is None:
            self._embedder = get_embedder(self._embedding_model_name)
        return self._embedder

    @property
    def min_relevance(self) -> float:
        """Cosine floor below which a vector hit is "not relevant". Explicit value
        (argument / ``DUMBO_MIN_RELEVANCE``) wins, else the model's calibrated floor."""
        if self._min_relevance is not None:
            return self._min_relevance
        return MODEL_FLOORS.get(self.embedder.name, DEFAULT_MIN_RELEVANCE)

    @min_relevance.setter
    def min_relevance(self, value: float | None) -> None:
        self._min_relevance = value

    @property
    def embedding_model(self) -> Embedder:  # backwards-compatible alias
        return self.embedder

    def _embed(self, text: str) -> np.ndarray:
        return self.embedder.encode([text])[0]

    def _embed_query(self, text: str) -> np.ndarray:
        return self.embedder.encode_queries([text])[0]

    def _get_index(self) -> VectorIndex:
        """Build the in-memory index lazily from rows embedded with the *current* model."""
        if self._index is not None:
            return self._index
        emb = self.embedder
        dim = int(emb.encode(["dim probe"]).shape[1])
        with self._lock:
            if self._index is not None:
                return self._index
            index = VectorIndex(dim)
            rows = self.conn.execute(
                "SELECT id, tier, embedding, superseded_by FROM memories"
                " WHERE embedding IS NOT NULL AND embedding_model = ?",
                (emb.name,),
            ).fetchall()
            for row in rows:
                vec = np.frombuffer(row["embedding"], dtype=np.float32)
                if vec.shape[0] == dim:
                    index.add(row["id"], vec, row["tier"], superseded=row["superseded_by"] is not None)
            self._index = index
            return index

    # ── schema / migration ──────────────────────────────────────────────

    def _migrate(self) -> None:
        with self._lock:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            has_table = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'"
            ).fetchone()
            if version < SCHEMA_VERSION and has_table:
                self._backup_before_migration()

            self.conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=NORMAL;
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    tier TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding BLOB,
                    metadata TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            existing = {r["name"] for r in self.conn.execute("PRAGMA table_info(memories)")}
            for col, ddl in (
                ("importance", "REAL NOT NULL DEFAULT 0.5"),
                ("pinned", "INTEGER NOT NULL DEFAULT 0"),
                ("superseded_by", "TEXT"),
                ("access_count", "INTEGER NOT NULL DEFAULT 0"),
                ("last_accessed_at", "TEXT"),
                ("embedding_model", "TEXT"),
            ):
                if col not in existing:
                    self.conn.execute(f"ALTER TABLE memories ADD COLUMN {col} {ddl}")

            self.conn.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_memories_tier ON memories(tier);
                CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
                CREATE INDEX IF NOT EXISTS idx_memories_superseded ON memories(superseded_by);

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
                    USING fts5(id UNINDEXED, content, tokenize='porter unicode61');

                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(id, content) VALUES (new.id, new.content);
                END;
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    DELETE FROM memories_fts WHERE id = old.id;
                END;
                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE OF content ON memories BEGIN
                    DELETE FROM memories_fts WHERE id = old.id;
                    INSERT INTO memories_fts(id, content) VALUES (new.id, new.content);
                END;
                """
            )
            if version < SCHEMA_VERSION:
                # Index rows that pre-date the FTS table.
                self.conn.execute("DELETE FROM memories_fts")
                self.conn.execute("INSERT INTO memories_fts(id, content) SELECT id, content FROM memories")
                self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.conn.commit()

    def _backup_before_migration(self) -> None:
        backup = self.db_path.with_name(self.db_path.name + ".bak-pre-v2")
        if backup.exists():
            return
        dest = sqlite3.connect(str(backup))
        try:
            self.conn.backup(dest)
        finally:
            dest.close()

    # ── writes ──────────────────────────────────────────────────────────

    def add(
        self,
        tier: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        *,
        importance: float = 0.5,
        pinned: bool = False,
        dedupe: bool = True,
        created_at: str | None = None,
    ) -> MemoryItem:
        """Store a memory. Returns the existing item if it is a duplicate.

        ``created_at`` (ISO-8601) is for imports and tests; it defaults to now.
        """
        content = content.strip()
        if not content:
            raise ValueError("memory content must not be empty")

        vec = self._embed(content)
        index = self._get_index()

        with self._lock:
            if dedupe:
                dup = self._find_duplicate(tier, content, vec, index)
                if dup is not None:
                    self.conn.execute(
                        "UPDATE memories SET access_count = access_count + 1, last_accessed_at = ? WHERE id = ?",
                        (_now(), dup.id),
                    )
                    self.conn.commit()
                    dup.access_count += 1
                    return dup

            item = MemoryItem(
                id=str(uuid.uuid4()),
                tier=tier,
                content=content,
                metadata=metadata or {},
                importance=float(importance),
                pinned=bool(pinned),
            )
            if created_at:
                item.created_at = created_at
            self.conn.execute(
                "INSERT INTO memories (id, tier, content, embedding, metadata, created_at, importance, pinned, embedding_model)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id, tier, content, vec.astype(np.float32).tobytes(),
                    json.dumps(item.metadata), item.created_at, item.importance,
                    int(item.pinned), self.embedder.name,
                ),
            )
            self.conn.commit()
            index.add(item.id, vec, tier)
        return item

    def _find_duplicate(self, tier: str, content: str, vec: np.ndarray, index: VectorIndex) -> MemoryItem | None:
        row = self.conn.execute(
            "SELECT * FROM memories WHERE tier = ? AND superseded_by IS NULL AND lower(trim(content)) = ?",
            (tier, _norm_text(content)),
        ).fetchone()
        if row:
            return self._row_to_item(row)
        if tier == "working":
            return None  # raw turns are not deduplicated
        ids, sims = index.similarities(vec, [tier])
        for i in np.argsort(-sims)[:3]:
            if sims[i] < DEDUPE_COSINE:
                break
            row = self.conn.execute("SELECT * FROM memories WHERE id = ?", (ids[i],)).fetchone()
            if row:
                return self._row_to_item(row)
        return None

    def supersede(self, old_id: str, new_id: str) -> bool:
        index = self._get_index()
        with self._lock:
            cur = self.conn.execute(
                "UPDATE memories SET superseded_by = ? WHERE id = ? AND id != ?", (new_id, old_id, new_id)
            )
            self.conn.commit()
            if cur.rowcount > 0:
                index.set_superseded(old_id, True)
            return cur.rowcount > 0

    def update(
        self,
        item_id: str,
        *,
        content: str | None = None,
        importance: float | None = None,
        pinned: bool | None = None,
    ) -> MemoryItem | None:
        vec = self._embed(content.strip()) if content is not None else None
        index = self._get_index()
        with self._lock:
            row = self.conn.execute("SELECT * FROM memories WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                return None
            if content is not None:
                self.conn.execute(
                    "UPDATE memories SET content = ?, embedding = ?, embedding_model = ? WHERE id = ?",
                    (content.strip(), vec.astype(np.float32).tobytes(), self.embedder.name, item_id),
                )
                index.add(item_id, vec, row["tier"], superseded=row["superseded_by"] is not None)
            if importance is not None:
                self.conn.execute("UPDATE memories SET importance = ? WHERE id = ?", (float(importance), item_id))
            if pinned is not None:
                self.conn.execute("UPDATE memories SET pinned = ? WHERE id = ?", (int(pinned), item_id))
            self.conn.commit()
            return self.get(item_id)

    def delete(self, item_id: str) -> bool:
        index = self._get_index()
        with self._lock:
            reactivated = [
                r["id"] for r in self.conn.execute("SELECT id FROM memories WHERE superseded_by = ?", (item_id,))
            ]
            cur = self.conn.execute("DELETE FROM memories WHERE id = ?", (item_id,))
            # Anything that pointed at it as its replacement becomes active again.
            self.conn.execute("UPDATE memories SET superseded_by = NULL WHERE superseded_by = ?", (item_id,))
            self.conn.commit()
            index.remove(item_id)
            for rid in reactivated:
                index.set_superseded(rid, False)
            return cur.rowcount > 0

    # ── reads ───────────────────────────────────────────────────────────

    def _row_to_item(self, row: sqlite3.Row, score: float = 0.0) -> MemoryItem:
        return MemoryItem(
            id=row["id"],
            tier=row["tier"],
            content=row["content"],
            metadata=json.loads(row["metadata"] or "{}"),
            created_at=row["created_at"],
            score=score,
            importance=row["importance"],
            pinned=bool(row["pinned"]),
            superseded_by=row["superseded_by"],
            access_count=row["access_count"],
        )

    def get(self, item_id: str) -> MemoryItem | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM memories WHERE id = ?", (item_id,)).fetchone()
        return self._row_to_item(row) if row else None

    def get_recent(self, tier: str = "working", limit: int = 10) -> list[MemoryItem]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM memories WHERE tier = ? ORDER BY created_at DESC LIMIT ?", (tier, limit)
            ).fetchall()
        return [self._row_to_item(r) for r in rows]

    def list_items(
        self,
        tier: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
        include_superseded: bool = False,
    ) -> list[MemoryItem]:
        """Browse memories newest-first (for the "what do you know about me" view)."""
        where, params = [], []
        if tier:
            where.append("tier = ?")
            params.append(tier)
        else:
            where.append(f"tier IN ({','.join('?' * len(DURABLE_TIERS))})")
            params.extend(DURABLE_TIERS)
        if not include_superseded:
            where.append("superseded_by IS NULL")
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM memories WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [self._row_to_item(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            by_tier = {r["tier"]: r["n"] for r in self.conn.execute("SELECT tier, COUNT(*) AS n FROM memories GROUP BY tier")}
            total = sum(by_tier.values())
            embedded = self.conn.execute(
                "SELECT COUNT(*) FROM memories WHERE embedding IS NOT NULL AND embedding_model = ?",
                (self.embedder.name,),
            ).fetchone()[0]
            superseded = self.conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NOT NULL").fetchone()[0]
        return {
            "total": total, "by_tier": by_tier, "embedded": embedded,
            "superseded": superseded, "embedding_model": self.embedder.name,
        }

    def search(
        self,
        query: str,
        tier: str | None = None,
        top_k: int = 5,
        *,
        tiers: Iterable[str] | None = None,
        include_superseded: bool = False,
        min_relevance: float | None = None,
    ) -> list[MemoryItem]:
        """Hybrid search. Returns best-first (newest-first for present-tense queries).

        ``tier`` (single) or ``tiers`` (several) restrict the search; by default only
        durable tiers are searched. Returns ``[]`` when nothing is relevant enough —
        that is a feature: a confident wrong memory is worse than no memory.
        """
        query = (query or "").strip()
        wanted = {tier} if tier else set(tiers) if tiers else set(DURABLE_TIERS)
        if not query:
            return self.list_items(tier, limit=top_k)

        floor = self.min_relevance if min_relevance is None else min_relevance
        qvec = self._embed_query(query)
        index = self._get_index()
        now = datetime.now(timezone.utc)
        recency_weight = RECENCY_WEIGHT_TEMPORAL if _TEMPORAL_RE.search(query) else RECENCY_WEIGHT

        with self._lock:
            # ── channel 1: vector (tier / active filter applied before ranking) ──
            ids, sims = index.similarities(qvec, wanted, include_superseded)
            vec_rank: dict[str, int] = {}
            if len(ids):
                for rank, i in enumerate(np.argsort(-sims)[:CANDIDATES]):
                    vec_rank[ids[i]] = rank + 1
            # ── channel 2: lexical (FTS5/BM25), same filters ──
            lex_rank: dict[str, int] = {}
            fts = _fts_query(query)
            if fts:
                tier_marks = ",".join("?" * len(wanted))
                sup_clause = "" if include_superseded else " AND m.superseded_by IS NULL"
                try:
                    rows = self.conn.execute(
                        "SELECT memories_fts.id AS id, bm25(memories_fts) AS bm FROM memories_fts"
                        " JOIN memories m ON m.id = memories_fts.id"
                        f" WHERE memories_fts MATCH ? AND m.tier IN ({tier_marks}){sup_clause}"
                        " ORDER BY bm25(memories_fts) LIMIT ?",
                        (fts, *wanted, CANDIDATES),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                # bm25() is negative, more negative = better → normalise to (0, 1].
                best = max((-r["bm"] for r in rows), default=0.0)
                lex_score = {r["id"]: ((-r["bm"]) / best if best > 0 else 0.0) for r in rows}
                lex_rank = {r["id"]: i + 1 for i, r in enumerate(rows)}

            candidate_ids = list(dict.fromkeys([*vec_rank, *lex_rank]))
            if not candidate_ids:
                return []
            marks = ",".join("?" * len(candidate_ids))
            rows = self.conn.execute(f"SELECT * FROM memories WHERE id IN ({marks})", candidate_ids).fetchall()

            q_terms = {_stem(t) for t in _terms(query)}
            temporal = bool(_TEMPORAL_RE.search(query))
            scored: list[MemoryItem] = []
            for row in rows:
                cid = row["id"]
                vec = index.vector(cid)
                cos = float(vec @ qvec) if vec is not None else 0.0
                # Relevance gate: semantically close enough, or lexically strong (>=2 shared terms).
                shared = len(q_terms & {_stem(t) for t in _terms(row["content"])})
                if cos < floor and not (cid in lex_rank and shared >= 2):
                    continue
                recency = math.exp(-_age_days(row["created_at"], now) / RECENCY_HALF_LIFE_DAYS)
                score = (
                    cos
                    + LEXICAL_BONUS * lex_score.get(cid, 0.0)
                    + recency_weight * recency
                    + 0.10 * row["importance"]
                    + (0.15 if row["pinned"] else 0.0)
                )
                scored.append(self._row_to_item(row, score=score))

            scored.sort(key=lambda m: m.created_at, reverse=True)  # ties → newest first (stable sort)
            scored.sort(key=lambda m: -m.score)
            top = scored[:top_k]
            if temporal:  # "…now / these days": the point is what is true *currently* → newest first
                top.sort(key=lambda m: m.created_at, reverse=True)
            if top:
                stamp = _now()
                self.conn.executemany(
                    "UPDATE memories SET access_count = access_count + 1, last_accessed_at = ? WHERE id = ?",
                    [(stamp, m.id) for m in top],
                )
                self.conn.commit()
            return top

    # ── maintenance ─────────────────────────────────────────────────────

    def needs_backfill(self) -> bool:
        """True if some rows (legacy v1 rows, or a model switch) lack a current embedding."""
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM memories WHERE embedding IS NULL OR embedding_model IS NOT ? LIMIT 1",
                (self.embedder.name,),
            ).fetchone()
        return row is not None

    def backfill_embeddings(self, batch: int = 64) -> int:
        """Embed rows that have no embedding for the current model (legacy v1 rows,
        or after switching embedding model). Returns how many were embedded."""
        index = self._get_index()
        done = 0
        while not self._closed:
            with self._lock:
                rows = self.conn.execute(
                    "SELECT id, tier, content, superseded_by FROM memories"
                    " WHERE embedding IS NULL OR embedding_model IS NOT ? LIMIT ?",
                    (self.embedder.name, batch),
                ).fetchall()
            if not rows:
                return done
            vecs = self.embedder.encode([r["content"] for r in rows])
            with self._lock:
                for row, vec in zip(rows, vecs):
                    self.conn.execute(
                        "UPDATE memories SET embedding = ?, embedding_model = ? WHERE id = ?",
                        (vec.astype(np.float32).tobytes(), self.embedder.name, row["id"]),
                    )
                    index.add(row["id"], vec, row["tier"], superseded=row["superseded_by"] is not None)
                self.conn.commit()
            done += len(rows)
        return done

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self.conn.close()
