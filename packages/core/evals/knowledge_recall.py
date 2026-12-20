"""Does document search find the passage that answers the question — and stay quiet when nothing does?

Corpus: this repository's own markdown (README, BUILD_LOG, PLAN, ARCHITECTURE, …): real, messy text
nobody wrote for the purpose. Questions: ``knowledge_questions.json`` (hand-written before tuning).

A *hit* means a retrieved passage from an accepted file **matches the expected answer text** — so it
measures "was the answer itself in what the model would be shown", not merely "right file".

    python evals/knowledge_recall.py                       # all channels, default settings
    python evals/knowledge_recall.py --embedder hash       # the dependency-free fallback embedder
    python evals/knowledge_recall.py --sweep               # floor / lexical-weight sweep (tune on the dev half only)
    python evals/knowledge_recall.py --json out.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
REPO = HERE.parents[2]

from dumbo import knowledge as K  # noqa: E402
from dumbo.memory import get_embedder  # noqa: E402

DOCS = ["README.md", "BUILD_LOG.md", "ARCHITECTURE.md", "MARKET_POSITION.md", "RESEARCH_SYNTHESIS.md",
        "CONTRIBUTING.md", "docs/PLAN.md", "apps/desktop/README.md", "apps/mobile/README.md",
        "packages/voice/README.md", "packages/plugin-sdk/README.md", "packages/device-control/README.md",
        "packages/home-automation/README.md", "packages/autonomous-agent/README.md"]


def build_corpus(dest: Path) -> str:
    h = hashlib.sha256()
    for rel in DOCS:
        src = REPO / rel
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        h.update(src.read_bytes())
    return h.hexdigest()[:12]


def evaluate(ks: K.KnowledgeStore, questions: list[dict], *, mode: str, k: int, floor: float | None = None) -> dict:
    rows, lat = [], []
    for q in questions:
        t = time.perf_counter()
        hits = ks.search(q["q"], k=k, mode=mode, min_relevance=floor)
        lat.append((time.perf_counter() - t) * 1000)
        if q["kind"] in ("none", "chitchat"):
            rows.append({"id": q["id"], "kind": q["kind"], "quiet": not hits, "n": len(hits),
                         "top": f"{hits[0].rel} › {hits[0].heading[:50]} ({hits[0].score:.2f})" if hits else ""})
            continue
        rank = None
        for i, h in enumerate(hits, 1):
            if h.rel in q["files"] and re.search(q["expect"], h.text, re.I):
                rank = i
                break
        rows.append({"id": q["id"], "kind": q["kind"], "rank": rank, "n": len(hits)})
    ans = [r for r in rows if "rank" in r]
    neg = [r for r in rows if "quiet" in r]

    def rec(rs, n):
        return round(sum(1 for r in rs if r["rank"] and r["rank"] <= n) / len(rs), 3) if rs else None

    return {
        "mode": mode, "k": k, "floor": floor,
        "recall@1": rec(ans, 1), "recall@3": rec(ans, 3), "recall@5": rec(ans, 5),
        "recall@3_by_kind": {kd: rec([r for r in ans if r["kind"] == kd], 3) for kd in ("exact", "paraphrase")},
        "quiet_rate": round(sum(r["quiet"] for r in neg) / len(neg), 3) if neg else None,
        "quiet_by_kind": {kd: round(sum(r["quiet"] for r in neg if r["kind"] == kd) / max(1, sum(1 for r in neg if r["kind"] == kd)), 3)
                          for kd in ("none", "chitchat")},
        "p50_ms": round(statistics.median(lat), 1), "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", default="all-MiniLM-L6-v2")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    questions = json.loads((HERE / "knowledge_questions.json").read_text())["questions"]
    tmp = Path(tempfile.mkdtemp(prefix="dumbo-kn-eval-"))
    try:
        corpus = tmp / "docs"
        digest = build_corpus(corpus)
        emb = get_embedder(args.embedder)
        ks = K.KnowledgeStore(tmp / "k.db", emb, data_dir=tmp / "data")
        ks.validate_source = lambda p: Path(p).resolve()  # the corpus lives in a temp dir, not under ~
        ks.add_source(str(corpus))
        t = time.perf_counter()
        rep = ks.scan()
        dt = time.perf_counter() - t
        st = ks.stats()
        print(f"corpus {digest}: {rep['added']} files → {st['chunks']} chunks in {dt:.1f}s "
              f"({st['chunks'] / dt:.0f} chunks/s)  embedder={emb.name}  floor={ks.min_relevance}")
        out: dict = {"corpus": digest, "files": rep["added"], "chunks": st["chunks"], "index_seconds": round(dt, 2),
                     "embedder": emb.name, "floor": ks.min_relevance, "questions": len(questions), "runs": []}

        print(f"\n{'mode':8} {'R@1':>5} {'R@3':>5} {'R@5':>5} | {'exact':>5} {'parap':>5} | {'quiet':>5} ({'none':>4} {'chat':>4}) | p50 ms")
        for mode in ("dense", "bm25", "hybrid"):
            r = evaluate(ks, questions, mode=mode, k=args.k)
            out["runs"].append(r)
            print(f"{mode:8} {r['recall@1']:5.2f} {r['recall@3']:5.2f} {r['recall@5']:5.2f} | "
                  f"{r['recall@3_by_kind']['exact']:5.2f} {r['recall@3_by_kind']['paraphrase']:5.2f} | "
                  f"{r['quiet_rate']:5.2f} ({r['quiet_by_kind']['none']:4.2f} {r['quiet_by_kind']['chitchat']:4.2f}) | {r['p50_ms']}")
        if args.verbose:
            for r in out["runs"][-1]["rows"]:
                if r.get("rank") is None and "rank" in r:
                    print("  MISS", r["id"], r["kind"])
                elif "quiet" in r and not r["quiet"]:
                    print("  NOISY", r["id"], r["top"])
        if args.sweep:
            # Tune ONLY on the even-indexed questions; report the odd-indexed ones (held out).
            dev = [q for i, q in enumerate(questions) if i % 2 == 0]
            held = [q for i, q in enumerate(questions) if i % 2 == 1]
            print("\nsweep (tuned on dev, scored on held-out):")
            print(f"{'floor':>6} {'lexW':>5} | {'dev R@3':>8} {'dev quiet':>9} | {'held R@3':>9} {'held quiet':>10}")
            orig = K.LEXICAL_WEIGHT
            sweep = []
            for lexw in (0.0, 0.15, 0.25, 0.4):
                K.LEXICAL_WEIGHT = lexw
                for fl in (0.20, 0.25, 0.30, 0.35, 0.40, 0.45):
                    d = evaluate(ks, dev, mode="hybrid", k=args.k, floor=fl)
                    h = evaluate(ks, held, mode="hybrid", k=args.k, floor=fl)
                    sweep.append({"floor": fl, "lexw": lexw, "dev_r3": d["recall@3"], "dev_quiet": d["quiet_rate"],
                                  "held_r3": h["recall@3"], "held_quiet": h["quiet_rate"]})
                    print(f"{fl:6.2f} {lexw:5.2f} | {d['recall@3']:8.2f} {d['quiet_rate']:9.2f} | {h['recall@3']:9.2f} {h['quiet_rate']:10.2f}")
            K.LEXICAL_WEIGHT = orig
            out["sweep"] = sweep
        ks.close()
        if args.json:
            Path(args.json).write_text(json.dumps(out, indent=1))
            print("wrote", args.json)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
