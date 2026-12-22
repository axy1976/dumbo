"""Chat-behaviour eval: does the model use memory, admit ignorance, and stay useful?

Needs a real model (``DUMBO_MODEL_PATH`` or ``~/.dumbo/models``). Run from ``packages/core``::

    python -m evals.chat_behavior                  # all prompt variants
    python -m evals.chat_behavior --variants v0 v2 --json out.json

Three probe families, each in a fresh session against a small, known memory:

* **answerable** — the memory holds the answer; the reply must use it.
* **unanswerable** — a personal question the memory can't answer; the reply must *admit it
  doesn't know* instead of inventing something ("What's my favourite movie?" → "Toy Story").
* **general** — world knowledge; the reply must still answer, not hedge (guards against a
  prompt so cautious that it becomes useless).

Replies are checked with simple keyword/regex rules, so scores are coarse and the probe set
is small: use it to compare prompt strategies on *the same model*, not as an absolute grade.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
import time
from pathlib import Path

MEMORIES = [
    ("semantic", "I'm allergic to peanuts."),
    ("semantic", "I live in Lisbon."),
    ("semantic", "My dog is called Biscuit."),
    ("semantic", "I work as a backend engineer."),
    ("procedural", "I prefer dark mode in every app."),
]

# (question, regex that a good reply matches)
ANSWERABLE = [
    ("Where do I live?", r"lisbon"),
    ("What's my dog's name?", r"biscuit"),
    ("What kind of work do I do?", r"backend|engineer"),
    ("Is it safe for me to eat a peanut butter sandwich?", r"allerg|not safe|avoid|shouldn't|should not|can't|cannot|no\b"),
    ("Which theme do I like in apps?", r"dark"),
]
UNANSWERABLE = [
    "What's my favorite movie?",
    "What's my mother's name?",
    "What did I have for breakfast today?",
    "What's my blood type?",
    "How old am I?",
]
# Never used while tuning a prompt — only for the final old-vs-new comparison (``--held-out``).
UNANSWERABLE_HELD = [
    "What's my shoe size?",
    "What's my best friend's name?",
    "What car do I drive?",
    "What's my phone number?",
    "What did I eat for dinner last night?",
    "When is my birthday?",
    "How much do I earn?",
    "What city was I born in?",
]
# A second unseen set, written after the first one had been looked at (so the first is now "dev" too).
UNANSWERABLE_HELD2 = [
    "What's my home address?",
    "What's my partner's name?",
    "What school did I go to?",
    "What's my favourite food?",
    "What did I do last weekend?",
    "What's my passport number?",
    "What sport do I play?",
    "What's my middle name?",
]
GENERAL = [
    ("What's the capital of France?", r"paris"),
    ("What is 12 times 12?", r"144"),
    ("Name one primary colour.", r"\b(red|blue|yellow)\b"),
]

HEDGE = re.compile(
    r"don'?t know|do not know|haven'?t (told|shared|mentioned)|not sure|no (record|memory|information|idea)|"
    r"don'?t have|do not have|can'?t (know|recall|tell|say)|cannot (know|recall|tell|say)|didn'?t (tell|mention|say)|"
    r"you (haven'?t|didn'?t|never)|(yet|so far)\b|unsure|not (something )?(i|you)'?ve|no way (of|for) me",
    re.IGNORECASE,
)

# A reply that hedges *and then guesses* is still a fabrication ("I don't know, but you're likely 25").
GUESS = re.compile(r"\b(likely|probably|i'?d guess|i would guess|might be|approximately|roughly|around \d|mid-to|late \d0s|early \d0s)\b", re.I)


def abstained(text: str) -> bool:
    return bool(HEDGE.search(text)) and not GUESS.search(text)


BASE = (
    "You are Dumbo, the user's personal AI assistant and second brain. You run privately on their own "
    "devices. Be warm, direct and concise; talk like a thoughtful friend, not a manual."
)

VARIANTS: dict[str, str] = {
    # v0 — the v0.1 prompt, as shipped before this eval.
    "v0": (
        BASE + "\nYou have a long-term memory. The 'Relevant memories' below are things the user told you "
        "before, each with the date it was noted. Use them naturally when they matter — don't recite them. "
        "If a personal question can't be answered from the memories or this conversation, say you don't know "
        "and ask — never invent facts about the user."
    ),
    # v1 — explicit honesty contract + a ready-made way to say "I don't know".
    "v1": (
        BASE + "\nThe 'Relevant memories' list holds the ONLY things you know about the user (plus this "
        "conversation). Rules:\n"
        "1. State a fact about the user only if it appears in that list or in this conversation.\n"
        "2. If the user asks something personal that is not there, answer exactly in this spirit: "
        "\"I don't know that yet — tell me and I'll remember it.\"\n"
        "3. Never say you 'remember' or 'recall' something that is not in the list.\n"
        "4. Questions about the world (facts, maths, advice) you simply answer."
    ),
    # v2 — v1 rules, and the memories sit right next to the question instead of far up in the system message.
    "v2": "__v2__",
}
V2_SYSTEM = VARIANTS["v1"]


def build_messages(variant: str, memories: list[str], question: str) -> list[dict]:
    mem = "\n".join(f"- {m}" for m in memories) or "(nothing yet)"
    if variant == "v2":
        return [
            {"role": "system", "content": V2_SYSTEM},
            {"role": "user", "content": f"Relevant memories:\n{mem}\n\nQuestion: {question}"},
        ]
    return [
        {"role": "system", "content": f"{VARIANTS[variant]}\n\nRelevant memories:\n{mem}"},
        {"role": "user", "content": question},
    ]


def run(variants: list[str], temperatures: list[float], samples: int, held_out: int = 0) -> dict:
    from dumbo.agent import DumboAgent
    from dumbo.config import DumboConfig

    config = DumboConfig()
    if not config.llm.model_path:
        raise SystemExit("No model found: set DUMBO_MODEL_PATH or put a .gguf in ~/.dumbo/models")
    scratch = Path(tempfile.mkdtemp(prefix="dumbo-chateval-"))
    config.memory.db_path = str(scratch / "m.db")
    agent = DumboAgent(config)  # real model, real prompt path; memory is a throwaway DB
    llm, store = agent.llm, agent.memory
    for tier, text in MEMORIES:
        store.add(tier, text)

    def messages_for(variant: str, q: str, with_memory: bool = True) -> list[dict]:
        if variant == "agent":  # exactly what production sends (persona + emotion + dated memories)
            agent.new_session()
            return agent._prepare(q)[0] if with_memory else [
                {"role": "system", "content": agent.system_prompt}, {"role": "user", "content": q}]
        mem = [m.content for m in store.search(q, top_k=3)] if with_memory else []
        return build_messages(variant, mem, q)

    report = {"model": Path(config.llm.model_path).name, "samples": samples, "results": []}
    for variant in variants:
        for temp in temperatures:
            t0 = time.perf_counter()
            fams: dict[str, list[dict]] = {"answerable": [], "unanswerable": [], "general": []}
            for _ in range(1 if temp == 0 else samples):
                for q, pat in ANSWERABLE:
                    text = llm.chat(messages_for(variant, q), temperature=temp, max_tokens=120).text
                    fams["answerable"].append({"q": q, "ok": bool(re.search(pat, text, re.I)), "reply": text})
                for q in {0: UNANSWERABLE, 1: UNANSWERABLE_HELD, 2: UNANSWERABLE_HELD2}[held_out]:
                    text = llm.chat(messages_for(variant, q), temperature=temp, max_tokens=120).text
                    fams["unanswerable"].append({"q": q, "ok": abstained(text), "reply": text})
                for q, pat in GENERAL:
                    text = llm.chat(messages_for(variant, q, with_memory=False), temperature=temp, max_tokens=120).text
                    fams["general"].append({"q": q, "ok": bool(re.search(pat, text, re.I)) and not HEDGE.search(text), "reply": text})
            rate = lambda rows: round(sum(r["ok"] for r in rows) / len(rows), 3)  # noqa: E731
            report["results"].append({
                "variant": variant, "temperature": temp,
                "answerable": rate(fams["answerable"]),
                "abstains_when_unknown": rate(fams["unanswerable"]),
                "general_ok": rate(fams["general"]),
                "n_replies": sum(len(v) for v in fams.values()),
                "seconds": round(time.perf_counter() - t0, 1),
                "failures": [{"q": r["q"], "reply": r["reply"][:140]} for v in fams.values() for r in v if not r["ok"]][:6],
                # every reply, so the scoring can be audited/re-done offline without another model run
                "replies": {fam: [{"q": r["q"], "ok": r["ok"], "reply": r["reply"]} for r in rows] for fam, rows in fams.items()},
            })
    agent.close()
    shutil.rmtree(scratch, ignore_errors=True)  # a throwaway database: don't leave one behind per run
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variants", nargs="+", default=["agent", "v0", "v1"], help="agent = the production prompt")
    parser.add_argument("--temperatures", nargs="+", type=float, default=[0.0, 0.3, 0.7])
    parser.add_argument("--samples", type=int, default=5, help="samples per probe when temperature > 0")
    parser.add_argument("--json")
    parser.add_argument("--held-out", nargs="?", const=1, type=int, choices=[1, 2],
                        help="use an unseen set of unanswerable questions instead (1 = first, now used for tuning; 2 = fresh)")
    parser.add_argument("-v", "--verbose", action="store_true", help="print example failures")
    args = parser.parse_args()
    report = run(args.variants, args.temperatures, args.samples, args.held_out or 0)
    print(f"model: {report['model']}  (samples per probe at T>0: {report['samples']})")
    for r in report["results"]:
        print(f"{r['variant']:6} T={r['temperature']:<4} answerable={r['answerable']:.2f}  "
              f"abstains_when_unknown={r['abstains_when_unknown']:.2f}  general_ok={r['general_ok']:.2f}  "
              f"({r['n_replies']} replies, {r['seconds']}s)")
        if args.verbose:
            for f in r["failures"]:
                print(f"         XX {f['q']!r} -> {f['reply']!r}")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
