"""Memory recall eval — a small, honest yardstick for "does Dumbo remember?".

Run from ``packages/core``::

    python -m evals.memory_recall            # table
    python -m evals.memory_recall --json out.json

What it measures (all against a throwaway database, never the user's):

* **recall@1/3/5 and MRR** — facts are stored the way the agent stores them
  (semantic tier), buried among realistic noise (past chat turns, including the
  assistant's own earlier "I don't know" answers — the nastiest distractors),
  then asked back with *paraphrased* questions that share few words with the fact.
* **updates** — after "I live in Austin" (40 days ago) … "I moved to Denver" (now), a
  question about the present must retrieve the new fact (``update_retrieved@5``) and
  rank it above the stale one (``update_newest_first``). Nothing is deleted: both stay
  visible and the answering model sees dates.
* **abstention** — questions about things never stated should retrieve nothing.
  (A store that returns nothing for *everything* scores 100% here, which is why
  recall is reported next to it. Read the two together.)

The dataset is synthetic and small (hand-written, ~20 facts). It is a regression
guard and a compass, not a benchmark: LongMemEval / LoCoMo are the real ones.
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# (fact, question, substring that must appear in a correct memory, kind)
ANSWERABLE = [
    ("My name is Priya and I'm a backend engineer.", "What do I do for a living?", "backend engineer", "paraphrase"),
    ("I'm allergic to peanuts.", "Which foods should I avoid?", "peanuts", "paraphrase"),
    ("My dog is called Biscuit, he's a beagle.", "What's my pet's name?", "Biscuit", "paraphrase"),
    ("I prefer dark mode in every app.", "What theme do I like?", "dark mode", "paraphrase"),
    ("My sister Anna lives in Lisbon.", "Where does my sibling live?", "Lisbon", "paraphrase"),
    ("I'm training for a half marathon in March.", "What race am I preparing for?", "half marathon", "paraphrase"),
    ("My wifi router password is written in the blue notebook.", "Where did I note down the internet password?", "blue notebook", "paraphrase"),
    ("I drink oat milk flat whites, no sugar.", "How do I take my coffee?", "oat milk", "paraphrase"),
    ("My daughter's school play is on Friday the 14th.", "When is the kids' performance?", "Friday the 14th", "paraphrase"),
    ("I'm learning Portuguese in a Tuesday evening class.", "What language am I studying?", "Portuguese", "paraphrase"),
    ("My car is a green Subaru Outback.", "What vehicle do I drive?", "Subaru", "paraphrase"),
    ("I get seasick on boats.", "Would a ferry crossing be a problem for me?", "seasick", "inference"),
    ("Our team standup is at 9:30am every day.", "What time does the daily sync start?", "9:30", "paraphrase"),
    ("Project Orion launch is scheduled for May 3rd.", "When does Orion ship?", "May 3rd", "paraphrase"),
    ("I use Neovim as my main editor.", "Which text editor do I use?", "Neovim", "paraphrase"),
    ("My partner's birthday is September 21.", "When should I buy a gift for my significant other?", "September 21", "paraphrase"),
    ("I have a dentist appointment on Monday at 4pm.", "Do I have anything medical coming up?", "4pm", "paraphrase"),
    ("Keep answers short, I hate long explanations.", "How verbose should your replies be?", "hate long explanations", "paraphrase"),
    ("The office wifi network is called FoxDen.", "What's the network name at work?", "FoxDen", "paraphrase"),
    ("I'm going to Kyoto in April.", "Tell me about my Kyoto trip", "Kyoto", "keyword"),
    ("My manager is Daniel Okafor.", "Who is Daniel Okafor?", "manager", "keyword"),
]

# (old fact, new fact, question, substring of the NEW fact, substring of the OLD fact)
UPDATES = [
    ("I live in Austin.", "Update: I moved to Denver last month.", "Where do I live now?", "Denver", "Austin"),
    ("I work at Initech.", "I left Initech and now work at Globex.", "Where is my job these days?", "Globex", "work at Initech"),
]

UNANSWERABLE = [
    "What is my passport number?",
    "What's my favorite movie?",
    "Who won the 1998 football World Cup?",
    "What's my blood type?",
    "What did I eat for breakfast last Tuesday?",
]

# Realistic noise: chat turns as stored in the *working* tier, incl. useless assistant replies.
NOISE = [
    "user: can you summarize this article for me",
    "assistant: Sure! Here is a short summary of the article you shared.",
    "user: what do I do for a living?",
    "assistant: I'm not sure what you do for a living. Could you tell me?",
    "user: what's my pet's name?",
    "assistant: I don't know your pet's name yet.",
    "user: where does my sibling live",
    "assistant: I don't have that information about your sibling.",
    "user: what's the weather like",
    "assistant: I can't check live weather, but I can help you plan around it.",
    "user: write a haiku about autumn",
    "assistant: Crisp leaves drift and fall / quiet roofs hold morning frost / autumn exhales slow.",
    "user: how do I reverse a list in python",
    "assistant: Use my_list[::-1] or my_list.reverse().",
    "user: thanks!",
    "assistant: You're welcome!",
    "user: remind me what a monad is",
    "assistant: A monad is a design pattern for chaining computations with context.",
    "user: which foods are high in protein",
    "assistant: Lentils, eggs, chicken, tofu and Greek yogurt are all good sources.",
    "user: what time zone is Lisbon in",
    "assistant: Lisbon uses Western European Time (UTC+0, UTC+1 in summer).",
    "user: I'm tired today",
    "assistant: Sorry to hear that. Want a quick pick-me-up idea?",
    "user: what language should I learn next",
    "assistant: It depends on your goals. What do you want to do with it?",
    "user: give me a workout idea",
    "assistant: Try 4 rounds of 10 squats, 10 push-ups and a 30 second plank.",
    "user: what's a good editor for writing",
    "assistant: Many people like Obsidian, iA Writer or plain VS Code.",
    "user: how do I take better notes",
    "assistant: Capture quickly, review weekly, and link related ideas together.",
]

# Plausible durable memories unrelated to the questions — several deliberately *adjacent*
# (a colleague who lives in Porto vs "where does my sibling live", a neighbour's dog vs "my pet's name").
# None contains the answer needle of any question.
DISTRACTORS = [
    ("semantic", "I'm planning to repaint the kitchen yellow this spring."),
    ("semantic", "My cousin is visiting from Chicago in July."),
    ("semantic", "I watched a documentary about octopuses last weekend."),
    ("semantic", "My laptop is a 14-inch MacBook with 32GB of RAM."),
    ("semantic", "I usually go to bed around 11pm."),
    ("semantic", "I enjoy hiking on weekends."),
    ("semantic", "My colleague Marta lives in Porto."),
    ("semantic", "My dentist's office is on Elm Street."),
    ("semantic", "I bought a new espresso machine last month."),
    ("semantic", "My neighbour's dog barks at night."),
    ("semantic", "I renewed my gym membership in January."),
    ("semantic", "My brother-in-law works in finance."),
    ("semantic", "I read a book about Roman history."),
    ("semantic", "I've been meaning to try Japanese cooking."),
    ("semantic", "Standups at our company run for fifteen minutes."),
    ("episodic", "On Dec 3 the user asked for help planning a birthday dinner."),
    ("episodic", "On Dec 5 the user and Dumbo discussed a bug in a CSV parser."),
    ("episodic", "Last week the user asked about hiking trails near the coast."),
]


def _contains(items, needle: str) -> list[int]:
    return [i for i, it in enumerate(items) if needle.lower() in it.content.lower()]


def build_store(embedding_model: str = "all-MiniLM-L6-v2", min_relevance: float | None = None):
    """Create a throwaway store loaded with the eval corpus. Returns ``(store, build_seconds)``."""
    from dumbo.memory import MemoryStore

    tmp = tempfile.mkdtemp(prefix="dumbo-eval-")
    store = MemoryStore(db_path=str(Path(tmp) / "eval.db"), embedding_model=embedding_model, min_relevance=min_relevance)
    if True:
        t_build = time.perf_counter()
        # Interleave noise and facts so recency alone can't win.
        facts = [a[0] for a in ANSWERABLE]
        for i, noise in enumerate(NOISE):
            store.add("working", noise, {"role": "user" if noise.startswith("user:") else "assistant"})
            if i < len(facts):
                store.add("semantic", facts[i], {"source": "user_statement"})
        for fact in facts[len(NOISE):]:
            store.add("semantic", fact, {"source": "user_statement"})
        long_ago = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
        for old, new, *_ in UPDATES:  # the stale statements were made ~40 days ago
            store.add("semantic", old, {"source": "user_statement"}, created_at=long_ago)
        for tier, text in DISTRACTORS:
            store.add(tier, text, {"source": "distractor"})
        for noise in NOISE[:6]:
            store.add("working", noise + " ", {"role": "user"})
        for _, new, *_ in UPDATES:
            store.add("semantic", new, {"source": "user_statement"})
        build_s = time.perf_counter() - t_build
    return store, build_s


def measure(store, top_k: int = 5, build_s: float = 0.0) -> dict:
    """Score a built store. Reads ``store.min_relevance`` as the cosine floor."""
    try:
        ranks: list[int | None] = []
        by_kind: dict[str, list[int | None]] = {}
        latencies = []
        for _fact, question, needle, kind in ANSWERABLE:
            t = time.perf_counter()
            hits = store.search(question, top_k=top_k)
            latencies.append(time.perf_counter() - t)
            pos = _contains(hits, needle)
            rank = (pos[0] + 1) if pos else None
            ranks.append(rank)
            by_kind.setdefault(kind, []).append(rank)

        def recall_at(k: int, rs=ranks) -> float:
            return sum(1 for r in rs if r is not None and r <= k) / len(rs)

        mrr = statistics.fmean((1 / r) if r else 0.0 for r in ranks)

        upd_ok = upd_seen = 0
        for _old, _new, question, new_s, old_s in UPDATES:
            hits = store.search(question, top_k=top_k)
            new_pos, old_pos = _contains(hits, new_s), _contains(hits, old_s)
            upd_seen += 1 if new_pos else 0                      # the update is retrievable at all
            if new_pos and (not old_pos or new_pos[0] < old_pos[0]):
                upd_ok += 1                                      # ...and outranks the stale statement

        abstain_ok = sum(1 for q in UNANSWERABLE if not store.search(q, top_k=top_k))

        # Stress variant: raw chat turns are searchable too (what v1 did by default).
        stress = 0
        for _fact, question, needle, _kind in ANSWERABLE:
            hits = store.search(question, top_k=top_k, tiers=("working", "episodic", "semantic", "procedural", "knowledge"))
            pos = _contains(hits, needle)
            stress += 1 if pos else 0

        return {
            "n_answerable": len(ANSWERABLE),
            "recall@1": round(recall_at(1), 3),
            "recall@3": round(recall_at(3), 3),
            "recall@5": round(recall_at(5), 3),
            "mrr": round(mrr, 3),
            "by_kind_recall@5": {
                k: round(sum(1 for r in v if r is not None and r <= 5) / len(v), 3) for k, v in by_kind.items()
            },
            "stress_recall@5_with_chat_turns_searchable": round(stress / len(ANSWERABLE), 3),
            "update_retrieved@5": round(upd_seen / len(UPDATES), 3),
            "update_newest_first": round(upd_ok / len(UPDATES), 3),
            "abstain_accuracy": round(abstain_ok / len(UNANSWERABLE), 3),
            "search_ms_p50": round(statistics.median(latencies) * 1000, 1),
            "search_ms_max": round(max(latencies) * 1000, 1),
            "build_seconds": round(build_s, 2),
            "n_memories": len(NOISE) + len(ANSWERABLE) + 2 * len(UPDATES) + len(DISTRACTORS) + 6,
        }
    finally:
        pass  # the caller owns the store and closes it


def run(top_k: int = 5, embedding_model: str = "all-MiniLM-L6-v2", min_relevance: float | None = None) -> dict:
    store, build_s = build_store(embedding_model, min_relevance)
    try:
        return measure(store, top_k, build_s)
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Dumbo memory recall eval")
    parser.add_argument("--json", metavar="PATH", help="also write results as JSON")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--model", default="all-MiniLM-L6-v2", help="embedding model name, or 'hash'")
    parser.add_argument("--min-relevance", type=float, default=None, help="cosine floor override")
    args = parser.parse_args()
    results = run(top_k=args.top_k, embedding_model=args.model, min_relevance=args.min_relevance)
    width = max(len(k) for k in results)
    for key, value in results.items():
        print(f"{key:<{width}}  {value}")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
