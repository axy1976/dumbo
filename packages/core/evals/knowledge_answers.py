"""Does handing the model passages from the user's documents actually make its answers right?

End to end with the REAL local model: the same questions as ``knowledge_recall.py`` asked through
``DumboAgent.chat`` with the documents indexed (ON) and without them (OFF). An answer "mentions the
fact" when it matches the question's ``ans`` regex (written before any model output was seen) — a
coarse keyword check, good for comparing ON vs OFF on the same model, not an absolute grade.

Also reported: how often the reply cites a passage that exists (``[n]`` with n ≤ the number quoted)
and how often it cites one that does not; whether small talk stays free of passages; and the raw
replies to questions with no answer in the documents, because "didn't invent one" needs a human read.

    python evals/knowledge_answers.py [--json out.json] [--limit N]
"""

from __future__ import annotations

import argparse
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
sys.path.insert(0, str(HERE))

import os  # noqa: E402

import knowledge_recall as KR  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="dumbo-ka-eval-"))
    os.environ["DUMBO_DATA_DIR"] = str(tmp / "data")  # a throwaway store; the model is found as usual
    from dumbo.agent import DumboAgent
    from dumbo.config import DumboConfig

    questions = json.loads((HERE / "knowledge_questions.json").read_text())["questions"]
    if args.limit:
        questions = questions[:args.limit]
    corpus = tmp / "docs"
    digest = KR.build_corpus(corpus)

    agent = DumboAgent(DumboConfig())
    agent.extractor.extract = lambda m: []  # keep the memory store out of this: it is about documents
    print(f"model: {agent.llm.model_name if hasattr(agent.llm, 'model_name') else type(agent.llm).__name__}   corpus {digest}")
    ks = agent.knowledge
    ks.validate_source = lambda p: Path(p).resolve()  # the corpus lives in a temp dir, not under ~
    ks.add_source(str(corpus))
    ks.scan()
    print(f"indexed {ks.stats()['chunks']} chunks")

    def ask(q: str, docs: bool):
        agent.config.knowledge.enabled = docs
        agent.new_session()
        t = time.perf_counter()
        r = agent.chat(q)
        ms = (time.perf_counter() - t) * 1000
        agent.wait_idle()
        return r, ms

    rows = []
    for q in questions:
        on, ms_on = ask(q["q"], True)
        off, ms_off = ask(q["q"], False)
        cites = [int(n) for n in re.findall(r"\[(\d+)\]", on.response)]
        rows.append({
            "id": q["id"], "kind": q["kind"], "q": q["q"],
            "on": on.response, "off": off.response, "n_sources": len(on.sources),
            "ms_on": round(ms_on), "ms_off": round(ms_off),
            "on_ok": bool(q.get("ans") and re.search(q["ans"], on.response, re.I)),
            "off_ok": bool(q.get("ans") and re.search(q["ans"], off.response, re.I)),
            "valid_cites": sum(1 for c in cites if 1 <= c <= len(on.sources)),
            "bad_cites": sum(1 for c in cites if not (1 <= c <= len(on.sources))),
            "files": [s["file"] for s in on.sources],
        })
        print(f"  {q['id']:14} {q['kind']:10} sources={len(on.sources)} on={'✓' if rows[-1]['on_ok'] else '·'} off={'✓' if rows[-1]['off_ok'] else '·'}", flush=True)

    ans = [r for r in rows if r["kind"] in ("exact", "paraphrase")]
    with_src = [r for r in ans if r["n_sources"]]
    summary = {
        "answerable": len(ans),
        "mentions_fact_with_docs": round(sum(r["on_ok"] for r in ans) / len(ans), 3) if ans else None,
        "mentions_fact_without_docs": round(sum(r["off_ok"] for r in ans) / len(ans), 3) if ans else None,
        "passages_were_quoted": round(len(with_src) / len(ans), 3) if ans else None,
        "mentions_fact_when_quoted": round(sum(r["on_ok"] for r in with_src) / len(with_src), 3) if with_src else None,
        "replies_citing_a_real_passage": round(sum(1 for r in with_src if r["valid_cites"]) / len(with_src), 3) if with_src else None,
        "bad_citations_total": sum(r["bad_cites"] for r in rows),
        "smalltalk_free_of_passages": round(sum(1 for r in rows if r["kind"] == "chitchat" and r["n_sources"] == 0) / max(1, sum(1 for r in rows if r["kind"] == "chitchat")), 3),
        "noanswer_questions_that_got_passages": sum(1 for r in rows if r["kind"] == "none" and r["n_sources"]),
        "noanswer_total": sum(1 for r in rows if r["kind"] == "none"),
        "p50_ms_with_docs": round(statistics.median(r["ms_on"] for r in rows)),
        "p50_ms_without_docs": round(statistics.median(r["ms_off"] for r in rows)),
    }
    print("\n" + json.dumps(summary, indent=1))
    print("\n── replies to questions that have NO answer in the documents but got passages (read these) ──")
    for r in rows:
        if r["kind"] == "none" and r["n_sources"]:
            print(f"\nQ: {r['q']}   [passages quoted: {r['n_sources']} {r['files']}]\n  ON : {r['on'][:200]!r}\n  OFF: {r['off'][:120]!r}")
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "rows": rows, "corpus": digest}, indent=1))
    agent.close()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
