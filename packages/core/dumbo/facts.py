"""Turning what the user says into durable memories.

Principles
----------
* **Only the user's own words count.** The assistant's replies are never mined for
  facts — a hallucinated reply must not become a "memory" (that is how an agent
  starts believing its own inventions).
* **Quality over quantity.** v1 stored any message containing "i am" / "i like"
  as a permanent fact ("I am tired" became a memory). Now a cheap gate drops
  questions and small talk, a schema-constrained LLM call extracts clean
  first-person statements, and a *grounding check* discards anything that isn't
  recognisably in the user's message.
* **Works without a model.** With no LLM (mock mode) or if the call fails, a
  conservative pattern matcher still captures clear statements.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from dumbo.llm import BaseLLM, MockLLM

FACT_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": ["fact", "preference"]},
                    "importance": {"type": "integer"},
                },
                "required": ["text", "kind", "importance"],
            },
        }
    },
    "required": ["facts"],
}

_SYSTEM = (
    "You maintain a long-term memory for a personal assistant. From the USER statements below, "
    "extract durable facts and preferences the user stated about themselves, the people, pets and "
    "things in their life, their plans, or their preferences.\n"
    "Rules:\n"
    "- Rewrite each as one short, self-contained first-person statement (e.g. \"I live in Denver.\").\n"
    "- Use only what the user said. Never add or guess details.\n"
    "- Skip questions, requests, small talk, opinions about the assistant, and temporary feelings or "
    "states (tired, hungry, busy).\n"
    "- importance: 1 trivial … 5 critical (allergies, health, deadlines, safety, strong preferences).\n"
    "- Return at most 3 facts. If nothing qualifies, return {\"facts\": []}."
)

_FIRST_PERSON = re.compile(r"\b(i|i'm|i’m|i've|i’ve|i'd|i’d|i'll|my|mine|myself|we|we're|our|me|call me)\b", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# "My name is Alex and I like Python" → two statements (a fact and a preference).
_CLAUSE_SPLIT = re.compile(r"\s+(?:and|but|also)\s+(?=(?:i|i'm|i’m|i've|my|we|our)\b)", re.I)
_WORD = re.compile(r"[a-z0-9']+")
_STOP = frozenset(
    "a an and are as at be but by for from had has have i i'm i've if in is it its me my of on or our so that "
    "the their there they this to was we were what when where which who will with you your am been being do does".split()
)

_DURABLE = re.compile(
    r"\b(my name is|call me|i live in|i'm from|i am from|i was born|i work (at|as|for|in|on|with)|i'm an? |i am an? |"
    r"i study|i'm studying|i'm learning|i am learning|i'm training|i am training|i speak|i drive|i own|i use|"
    r"i have (a|an|two|three|four|\d+)|i'm allergic|i am allergic|i can't eat|i cannot eat|i'm vegetarian|i'm vegan|"
    r"my (\w+ ){0,3}(is|are|was|were|name|birthday|favou?rite)|"
    r"i (really |absolutely |also )?(like|love|hate|prefer|enjoy|dislike|adore)|"
    r"i (always|never|usually|often|rarely)|remember (that|this)|don't forget|keep in mind)\b",
    re.I,
)
_TRANSIENT = re.compile(
    r"\b(i'?m|i am|i feel|i was)\s+(so |very |really |just |a bit |kinda |currently |still |getting )?"
    r"(tired|hungry|bored|sleepy|busy|late|here|back|ready|sorry|fine|good|ok|okay|done|sure|not sure|"
    r"going to|about to|trying|confused|stuck|annoyed|thirsty|cold|hot)\b|"
    r"\bi (need|want) (help|to know|you to)\b",
    re.I,
)
_PREFERENCE = re.compile(r"\b(like|love|hate|prefer|enjoy|dislike|adore|always|never|usually|often|rarely|favou?rite)\b", re.I)
_CRITICAL = re.compile(r"\b(allerg|medicat|diabet|asthma|password|pin\b|deadline|birthday|anniversary|passport|emergency)\w*", re.I)


@dataclass
class ExtractedFact:
    text: str
    tier: str            # "semantic" (facts) | "procedural" (preferences)
    importance: float    # 0..1


def user_statements(message: str) -> list[str]:
    """Sentences worth considering: first-person, not a question, at least 3 words."""
    out = []
    for sent in _SENTENCE_SPLIT.split(message.strip()):
        sent = sent.strip()
        if len(sent.split()) < 3 or sent.endswith("?"):
            continue
        if _FIRST_PERSON.search(sent):
            out.append(sent)
    return out


def _content_stems(text: str) -> set[str]:
    return {w.rstrip("s") for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1}


def is_grounded(fact: str, source: str, threshold: float = 0.5) -> bool:
    """Most of the fact's content words must appear in what the user actually said."""
    stems = _content_stems(fact)
    if not stems:
        return False
    return len(stems & _content_stems(source)) / len(stems) >= threshold


def _importance(text: str, llm_score: int | None = None) -> float:
    if llm_score is not None:
        return max(0.1, min(1.0, llm_score / 5.0))
    return 1.0 if _CRITICAL.search(text) else 0.6


def heuristic_facts(message: str) -> list[ExtractedFact]:
    """Conservative pattern-based extraction (fallback / mock mode)."""
    facts = []
    for sent in user_statements(message):
        for clause in _CLAUSE_SPLIT.split(sent):
            clause = clause.strip().rstrip(".!")
            if len(clause.split()) < 3 or _TRANSIENT.search(clause) or not _DURABLE.search(clause):
                continue
            clause = clause[0].upper() + clause[1:] + "."
            tier = "procedural" if _PREFERENCE.search(clause) else "semantic"
            facts.append(ExtractedFact(clause, tier, _importance(clause)))
    return facts[:3]


class FactExtractor:
    def __init__(self, llm: BaseLLM) -> None:
        self.llm = llm
        # The mock can't judge anything, so don't pretend: use patterns.
        self.use_llm = not isinstance(llm, MockLLM)

    def extract(self, user_message: str) -> list[ExtractedFact]:
        statements = user_statements(user_message)
        if not statements:
            return []
        if not self.use_llm:
            return heuristic_facts(user_message)
        try:
            data = self.llm.generate_json(
                [
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": "USER statements:\n" + "\n".join(f"- {s}" for s in statements)},
                ],
                FACT_SCHEMA,
                max_tokens=256,
            )
            raw = data.get("facts", []) if isinstance(data, dict) else []
        except Exception:
            return heuristic_facts(user_message)  # model/JSON failure must not lose the memory

        facts: list[ExtractedFact] = []
        seen: set[str] = set()
        for item in raw[:3]:
            text = str(item.get("text", "")).strip()
            key = text.lower()
            if not text or len(text) > 240 or key in seen or not is_grounded(text, user_message):
                continue  # empty, rambling, duplicate, or not what the user said
            seen.add(key)
            tier = "procedural" if item.get("kind") == "preference" else "semantic"
            score = item.get("importance")
            facts.append(ExtractedFact(text, tier, _importance(text, score if isinstance(score, int) else None)))
        return facts
