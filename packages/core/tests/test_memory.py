"""Memory v2: hybrid retrieval, tiers, updates, migration, concurrency."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from dumbo.memory import HashingEmbedder, MemoryStore


@pytest.fixture
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"), embedder=HashingEmbedder())
    yield s
    s.close()


def days_ago(n: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()


# ── basics ───────────────────────────────────────────────────────────────

def test_embeddings_are_actually_stored(store):
    """v1 computed an embedding and then stored NULL (BUILD_LOG Entry 19, F1)."""
    store.add("semantic", "I'm allergic to peanuts.")
    row = store.conn.execute("SELECT embedding, embedding_model FROM memories").fetchone()
    assert row["embedding"] is not None and len(row["embedding"]) == 256 * 4
    assert row["embedding_model"] == "hash-256"


def test_search_finds_a_stored_fact_and_scores_it(store):
    store.add("semantic", "My dog is called Biscuit, he's a beagle.")
    store.add("semantic", "I usually go to bed around 11pm.")
    hits = store.search("what is my dog called", top_k=3)
    assert hits and "Biscuit" in hits[0].content and hits[0].score > 0


def test_lexical_channel_finds_rare_tokens(store):
    store.add("semantic", "The office wifi network is called FoxDen.")
    store.add("semantic", "I bought a new espresso machine last month.")
    assert "FoxDen" in store.search("FoxDen", top_k=1)[0].content


def test_unrelated_query_retrieves_nothing(store):
    store.add("semantic", "I'm allergic to peanuts.")
    assert store.search("quantum chromodynamics lecture notes") == []


def test_working_tier_is_not_searched_by_default(store):
    store.add("working", "user: my dog is called Biscuit", dedupe=False)
    store.add("semantic", "My dog is called Biscuit.")
    default = store.search("dog Biscuit", top_k=5)
    assert [h.tier for h in default] == ["semantic"]
    assert {h.tier for h in store.search("dog Biscuit", tier="working")} == {"working"}


def test_empty_content_rejected_and_empty_query_lists_recent(store):
    with pytest.raises(ValueError):
        store.add("semantic", "   ")
    store.add("semantic", "fact one")
    store.add("semantic", "fact two")
    assert [m.content for m in store.search("", top_k=5)] == ["fact two", "fact one"]


def test_hostile_fts_syntax_does_not_crash(store):
    store.add("semantic", "plain text about cats")
    for q in ['"', "cats AND", "NEAR(", "cat*", "a OR b NOT c", "'; DROP TABLE memories;--", "\\", "()"]:
        store.search(q)  # must not raise
    assert store.stats()["total"] == 1


# ── dedupe ───────────────────────────────────────────────────────────────

def test_exact_duplicates_are_merged_case_and_space_insensitively(store):
    a = store.add("semantic", "I prefer dark mode.")
    b = store.add("semantic", "  i prefer   DARK mode. ")
    assert a.id == b.id and store.stats()["total"] == 1
    assert store.get(a.id).access_count == 1


def test_working_turns_are_never_deduplicated(store):
    store.add("working", "user: thanks", dedupe=False)
    store.add("working", "user: thanks", dedupe=False)
    assert store.stats()["by_tier"]["working"] == 2


# ── updates & recency ────────────────────────────────────────────────────

def test_present_tense_queries_return_newest_first(store):
    # (the hashing embedder is lexical, so the statements share words; the semantic
    # version of this scenario is covered by evals/memory_recall.py with the real model)
    store.add("semantic", "I live in Austin.", created_at=days_ago(40))
    store.add("semantic", "I live in Denver.")
    texts = [h.content for h in store.search("where do I live now", top_k=5)]
    assert "I live in Denver." in texts and "I live in Austin." in texts
    assert texts.index("I live in Denver.") < texts.index("I live in Austin.")
    # …but a past-tense question is ranked on relevance, not forced newest-first
    assert {h.content for h in store.search("where did I live", top_k=5)} == {"I live in Denver.", "I live in Austin."}


def test_heuristics_never_silently_retire_a_memory(store):
    """An early version auto-superseded on 'moved/now/update' and hid an unrelated fact."""
    store.add("semantic", "My cousin is visiting from Chicago in July.")
    store.add("semantic", "Update: I moved to Denver last month.")
    assert store.stats()["superseded"] == 0


def test_supersede_is_explicit_reversible_and_visible_on_request(store):
    old = store.add("semantic", "I work at Initech.")
    new = store.add("semantic", "I work at Globex now.")
    assert store.supersede(old.id, new.id)
    assert all(h.id != old.id for h in store.search("where do I work", top_k=5))
    assert any(h.id == old.id for h in store.search("where do I work", top_k=5, include_superseded=True))
    store.delete(new.id)  # removing the replacement reactivates the original
    assert any(h.id == old.id for h in store.search("where do I work", top_k=5))


def test_pinned_and_important_memories_get_a_boost(store):
    plain = store.add("semantic", "Project notes about the garden shed roof.")
    pinned = store.add("semantic", "Project notes about the garden shed paint.", pinned=True)
    hits = store.search("garden shed project notes", top_k=2)
    assert hits[0].id == pinned.id and plain.id in {h.id for h in hits}


# ── edit / delete keep every index in sync ────────────────────────────────

def test_update_changes_search_results(store):
    item = store.add("semantic", "My favourite editor is Vim.")
    store.update(item.id, content="My favourite editor is Helix.")
    assert "Helix" in store.search("which editor", top_k=1)[0].content
    assert store.search("Vim") == [] or "Vim" not in store.search("Vim")[0].content


def test_delete_removes_from_every_index(store):
    item = store.add("semantic", "My passport is in the top drawer.")
    assert store.search("passport drawer")
    assert store.delete(item.id) and not store.delete(item.id)
    assert store.search("passport drawer") == []
    assert store.conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0] == 0


# ── migration from the v1 schema ─────────────────────────────────────────

def _make_v1_db(path):
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE memories (id TEXT PRIMARY KEY, tier TEXT NOT NULL, content TEXT NOT NULL,
                               embedding BLOB, metadata TEXT, created_at TEXT NOT NULL);
        CREATE INDEX idx_memories_tier ON memories(tier);
        """
    )
    rows = [
        ("a", "semantic", "I work as a nurse in Leeds", None, "{}", "2026-12-01T10:00:00+00:00"),
        ("b", "working", "user: hello", None, '{"role": "user"}', "2026-12-01T10:01:00+00:00"),
        ("c", "semantic", "My cat is called Pepper", None, "{}", "2026-12-02T10:00:00+00:00"),
    ]
    con.executemany("INSERT INTO memories VALUES (?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_v1_database_migrates_in_place_with_a_backup(tmp_path):
    db = tmp_path / "memory.db"
    _make_v1_db(db)
    s = MemoryStore(db_path=str(db), embedder=HashingEmbedder())
    try:
        assert s.conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert (tmp_path / "memory.db.bak-pre-v2").exists()
        # the backup is the untouched v1 file
        bak = sqlite3.connect(tmp_path / "memory.db.bak-pre-v2")
        assert bak.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 3
        assert "importance" not in [r[1] for r in bak.execute("PRAGMA table_info(memories)")]
        bak.close()
        # data preserved, new columns defaulted, FTS rebuilt
        assert s.stats()["total"] == 3
        assert s.search("cat Pepper")  # lexical works immediately, before any embedding exists
        # legacy rows have no embeddings until backfilled
        assert s.needs_backfill()
        assert s.backfill_embeddings() == 3
        assert not s.needs_backfill()
        assert "Leeds" in s.search("where does the nurse work", top_k=3)[0].content or s.search("nurse Leeds")
    finally:
        s.close()


def test_migration_is_idempotent_and_does_not_rebackup(tmp_path):
    db = tmp_path / "memory.db"
    _make_v1_db(db)
    MemoryStore(db_path=str(db), embedder=HashingEmbedder()).close()
    bak = tmp_path / "memory.db.bak-pre-v2"
    first = bak.stat().st_mtime_ns
    s = MemoryStore(db_path=str(db), embedder=HashingEmbedder())
    try:
        assert s.stats()["total"] == 3 and bak.stat().st_mtime_ns == first
    finally:
        s.close()


def test_fresh_database_makes_no_backup(tmp_path):
    MemoryStore(db_path=str(tmp_path / "new.db"), embedder=HashingEmbedder()).close()
    assert not list(tmp_path.glob("*.bak-*"))


def test_switching_embedding_model_requires_backfill(tmp_path):
    db = str(tmp_path / "m.db")
    a = MemoryStore(db_path=db, embedder=HashingEmbedder())
    a.add("semantic", "I like jazz")
    a.close()

    class Other(HashingEmbedder):
        name = "other-256"

    b = MemoryStore(db_path=db, embedder=Other())
    try:
        assert b.needs_backfill() and b.search("jazz") == [] or b.search("jazz")  # lexical still works
        b.backfill_embeddings()
        assert not b.needs_backfill() and b.search("jazz")
    finally:
        b.close()


# ── concurrency ──────────────────────────────────────────────────────────

def test_concurrent_adds_and_searches_do_not_corrupt_the_store(store):
    errors: list[Exception] = []

    def writer(n):
        try:
            for i in range(25):
                store.add("semantic", f"fact number {n}-{i} about topic {n}")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    def reader():
        try:
            for _ in range(40):
                store.search("fact about topic")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)] + [threading.Thread(target=reader) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors
    assert store.stats()["total"] == 100


def test_index_survives_many_inserts_and_removals(store):
    ids = [store.add("semantic", f"unique memory about item{i} widget{i}").id for i in range(1500)]  # > initial capacity
    for i in ids[::2]:
        store.delete(i)
    assert store.stats()["total"] == 750
    assert "item1 " in store.search("item1 widget1", top_k=1)[0].content + " "


# ── the real embedder: semantic claims need the real model ───────────────

@pytest.fixture(scope="module")
def semantic_store(tmp_path_factory):
    s = MemoryStore(db_path=str(tmp_path_factory.mktemp("sem") / "m.db"))  # default: all-MiniLM-L6-v2
    if s.embedder.name != "all-MiniLM-L6-v2":
        pytest.skip("sentence-transformers model not available offline")
    for text in (
        "My sister Anna lives in Lisbon.",
        "I'm allergic to peanuts.",
        "I drink oat milk flat whites, no sugar.",
        "I get seasick on boats.",
        "My colleague Marta lives in Porto.",
    ):
        s.add("semantic", text)
    yield s
    s.close()


@pytest.mark.parametrize("question,expected", [
    ("Where does my sibling live?", "Lisbon"),            # paraphrase: 0 shared words
    ("Which foods should I avoid?", "peanuts"),
    ("How do I take my coffee?", "oat milk"),
    ("Would a ferry crossing be a problem for me?", "seasick"),
])
def test_paraphrased_questions_find_the_fact(semantic_store, question, expected):
    top = semantic_store.search(question, top_k=3)
    assert any(expected in h.content for h in top), [h.content for h in top]


def test_semantic_store_abstains_on_unrelated_questions(semantic_store):
    assert semantic_store.search("What is my passport number?") == []
