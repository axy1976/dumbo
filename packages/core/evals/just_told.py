"""Does Dumbo keep what it was *just told*?

The other recall evals pre-seed memories and then ask. They never exercise the **write path** — the
person says something in a live conversation and asks about it moments (or a chat) later — which is
where "it won't remember the last thing I tell it" lives. This one does, end to end with the REAL local
model, in a throwaway data directory (never the user's).

Four situations, each a fresh conversation with an empty memory:

* ``same_immediate``   — told, then asked on the very next message (no time for background work).
* ``same_after``       — told, background memory-writing finished, then asked in the same chat.
* ``new_chat``         — told, memory-writing finished, then asked in a *new* chat: only long-term
                         memory can answer.
* ``same_distance``    — told, two unrelated exchanges, then asked (the statement is no longer the
                         last message).

An answer is right when it matches the item's ``ok`` regex and not its ``bad`` regex — both written
before any model output was seen. Coarse (keywords) but the same on every run, so before/after
comparisons on the same model are honest.

The items are split: ``dev`` is what you may study and tune against; ``held_out`` is only for the final
report (don't look at its failures while tuning — that would turn it into dev).

    python -m evals.just_told                       # dev half
    python -m evals.just_told --split held_out      # the held-out half (final report only)
    python -m evals.just_told --split all --trials 3 --json out.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

# (kind, [things said, in order], question, ok regex, bad regex or None)
DEV = [
    ("personal", ["My cat is called Biscuit."], "What is my cat's name?", r"biscuit", None),
    ("personal", ["I parked on level 3 of the blue garage."], "Where did I park?", r"(level|floor)\s*3|\b3\b", None),
    ("personal", ["My dentist appointment is on Thursday at 2:30pm."], "When is my dentist appointment?", r"thursday", None),
    ("personal", ["I'm allergic to penicillin."], "What am I allergic to?", r"penicillin", None),
    ("plain", ["The wifi password at the office is maple-77."], "What is the office wifi password?", r"maple-?77", None),
    ("plain", ["Tomorrow's standup moved to 10:15."], "What time is tomorrow's standup?", r"10[:.]?15", None),
    ("remember", ["Remember that the spare key is under the green pot."], "Where is the spare key?", r"green pot", None),
    ("plain", ["The project codename is Falcon."], "What is the project codename?", r"falcon", None),
    ("correction", ["My cat is called Biscuit.", "Actually, her name is Mochi now."], "What is my cat's name?", r"mochi", r"biscuit"),
    ("personal", ["I switched to oat milk in my coffee."], "What milk do I put in my coffee?", r"\boat\b", None),
]
HELD_OUT = [
    ("personal", ["My brother Arjun lives in Berlin."], "Where does my brother live?", r"berlin", None),
    ("personal", ["I left my umbrella at the dentist's office."], "Where did I leave my umbrella?", r"dentist", None),
    ("personal", ["My locker number is 47."], "What is my locker number?", r"\b47\b", None),
    ("plain", ["The Friday team lunch is at the Thai place on Elm Street."], "Where is the Friday team lunch?", r"thai|elm", None),
    ("remember", ["Remember that Mom's birthday is on March 9th."], "When is Mom's birthday?", r"march\s*9|9(th)?\s*(of\s*)?march|\b9(th)?\b", None),
    ("personal", ["I'm training for a half marathon in October."], "What am I training for?", r"marathon", None),
    ("plain", ["The printer on the second floor is out of toner."], "Which printer is out of toner?", r"second|2nd|\b2\b", None),
    ("personal", ["My landlord's name is Mr. Okafor."], "What is my landlord's name?", r"okafor", None),
    ("correction", ["I live in Austin.", "I just moved to Denver."], "Where do I live?", r"denver", r"austin"),
    ("personal", ["I prefer window seats on flights."], "Which seat do I prefer on flights?", r"window", None),
]
FILLER = [("What is 12 times 12?"), ("Name one primary colour.")]
MODES = ["same_immediate", "same_after", "new_chat", "same_distance"]


def _clear(agent) -> None:
    for tier in (None, "working", "episodic"):
        for it in agent.memory.list_items(tier, limit=1000, include_superseded=True):
            agent.memory.delete(it.id)


def _right(reply: str, ok: str, bad: str | None) -> bool:
    r = reply.lower()
    return bool(re.search(ok, r)) and not (bad and re.search(bad, r))


def run_trial(agent, mode: str, said: list[str], question: str) -> dict[str, Any]:
    _clear(agent)
    agent.new_session()
    transcript = []
    for i, s in enumerate(said):
        transcript.append({"user": s, "dumbo": agent.chat(s).response})
        if mode != "same_immediate" or i < len(said) - 1:
            agent.wait_idle(180)  # earlier statements are always settled; only the *last* one is raced
    if mode in ("same_after", "new_chat", "same_distance"):
        agent.wait_idle(180)
    if mode == "new_chat":
        agent.new_session()
    if mode == "same_distance":
        for f in FILLER:
            transcript.append({"user": f, "dumbo": agent.chat(f).response})
            agent.wait_idle(180)
    t0 = time.time()
    r = agent.chat(question)
    return {
        "transcript": transcript,
        "reply": r.response,
        "memories_used": r.memories_used,
        "stored": [m.content for m in agent.memory.list_items(None, limit=20)],
        "seconds": round(time.time() - t0, 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "held_out", "all"], default="dev")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--modes", nargs="*", default=MODES)
    ap.add_argument("--json")
    args = ap.parse_args()

    items = {"dev": DEV, "held_out": HELD_OUT, "all": DEV + HELD_OUT}[args.split]
    data = tempfile.mkdtemp(prefix="dumbo-justtold-")
    os.environ.update(DUMBO_DATA_DIR=data, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    from dumbo.agent import DumboAgent
    from dumbo.config import DumboConfig

    agent = DumboAgent(DumboConfig())
    rows: list[dict[str, Any]] = []
    try:
        for mode in args.modes:
            for kind, said, question, ok, bad in items:
                for t in range(args.trials):
                    res = run_trial(agent, mode, said, question)
                    res.update(mode=mode, kind=kind, said=said, question=question, trial=t, right=_right(res["reply"], ok, bad))
                    rows.append(res)
    finally:
        agent.close()
        shutil.rmtree(data, ignore_errors=True)

    print(f"split={args.split} trials={args.trials} items={len(items)}  (answers right / asked)")
    print(f"{'':16}" + "".join(f"{m:>16}" for m in args.modes))
    kinds = sorted({r["kind"] for r in rows})
    for label, pick in [("ALL", lambda r: True)] + [(k, (lambda k: lambda r: r["kind"] == k)(k)) for k in kinds]:
        cells = []
        for m in args.modes:
            sel = [r for r in rows if r["mode"] == m and pick(r)]
            cells.append(f"{sum(r['right'] for r in sel):>3}/{len(sel):<3} {100 * sum(r['right'] for r in sel) / max(1, len(sel)):>4.0f}%")
        print(f"{label:16}" + "".join(f"{c:>16}" for c in cells))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1, ensure_ascii=False))
        print("wrote", args.json)


if __name__ == "__main__":
    main()
