"""Embedding-model bake-off for Dumbo's memory.

Cosine scales differ wildly between models (e5 sits near 0.8 for everything,
MiniLM near 0.2), so each model is judged at *its own best relevance floor*,
found by sweeping. Reports recall@5, abstention and the floor used.

    python -m evals.embedding_bakeoff --hf-home /tmp/hf-bakeoff \
        all-MiniLM-L6-v2 multi-qa-MiniLM-L6-cos-v1 BAAI/bge-small-en-v1.5

Models are downloaded into ``--hf-home`` (not your normal cache) so a bake-off
doesn't leave losers behind.
"""

from __future__ import annotations

import argparse
import json
import os
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+")
    parser.add_argument("--hf-home", default=None, help="download cache for candidate models")
    parser.add_argument("--json", default=None)
    args = parser.parse_args()
    if args.hf_home:
        os.environ["HF_HOME"] = args.hf_home  # must be set before sentence-transformers imports

    import numpy as np
    from evals.memory_recall import build_store, measure

    floors = [round(f, 3) for f in np.arange(0.0, 0.95, 0.025)]
    report = []
    for name in args.models:
        t0 = time.perf_counter()
        try:
            store, build_s = build_store(name)
            store.embedder  # force load now so failures surface here
        except Exception as exc:  # unavailable model → say so, keep going
            print(f"{name}: UNAVAILABLE ({type(exc).__name__}: {exc})")
            continue
        load_s = time.perf_counter() - t0
        rows = []
        for f in floors:
            store.min_relevance = f
            m = measure(store, 5, build_s)
            obj = 0.5 * m["recall@5"] + 0.5 * m["abstain_accuracy"]
            rows.append((obj, f, m))
        best = max(r[0] for r in rows)
        plateau = [r for r in rows if abs(r[0] - best) < 1e-9]
        _, floor, m = plateau[len(plateau) // 2]   # middle of the best plateau = most robust
        lo, hi = plateau[0][1], plateau[-1][1]
        entry = {
            "model": name, "floor": floor, "plateau": [lo, hi], "objective": round(best, 3),
            "recall@1": m["recall@1"], "recall@5": m["recall@5"], "mrr": m["mrr"],
            "paraphrase@5": m["by_kind_recall@5"].get("paraphrase"),
            "abstain": m["abstain_accuracy"],
            "update_retrieved@5": m["update_retrieved@5"], "update_newest_first": m["update_newest_first"],
            "search_ms_p50": m["search_ms_p50"], "load_s": round(load_s, 1), "dim": int(store.embedder.encode(["x"]).shape[1]),
        }
        report.append(entry)
        print(json.dumps(entry))
        store.close()
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(report, fh, indent=2)


if __name__ == "__main__":
    main()
