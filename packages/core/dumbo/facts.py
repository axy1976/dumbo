"""Turning what the user says into durable memories.

Principles
----------
* **Only the user's own words count.** The assistant's replies are never mined for
  facts — a hallucinated reply must not become a "memory" (that is how an agent
  starts believing its own inventions).
* **What the person said is kept, in their words, by code — not by the model.** A small model is a
  poor gatekeeper: measured on a 1B model, it dropped "I'm allergic to penicillin" (its rewrite was
  right, our word-stem check disagreed), invented "I live in Denver" for "I parked on level 3", and
  never saw statements that weren't phrased with I/my. So a deterministic pass stores every
  declarative statement worth keeping *immediately* (before the reply returns, so the very next
  message can use it), and an explicit "remember that …" is always kept.
* **The model only adds.** A schema-constrained LLM call may propose cleaner or additional facts; a
  *grounding check* discards anything not recognisably in the user's message, and anything the
  deterministic pass already holds is not stored twice (the model's importance score may refine it).
* **Quality still matters.** Questions, requests to the assistant, small talk and passing states
  ("tired", "hungry", "on my way") are not memories.
* **Works without a model.** With no LLM (mock mode) or if the call fails, the deterministic pass is
  the whole thing.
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
    "things in their life, their plans, schedules, places, codes and rules, or their preferences.\n"
    "Rules:\n"
    "- Rewrite each as one short, self-contained statement that keeps the user's own details "
    "(for example \"I live in <place>.\" or \"The office wifi password is <password>.\").\n"
    "- Use only what the user said. Never add or guess details.\n"
    "- Skip questions, requests, small talk, opinions about the assistant, and temporary feelings or "
    "states (tired, hungry, busy).\n"
    "- importance: 1 trivial … 5 critical (allergies, health, deadlines, safety, strong preferences).\n"
    "- Return at most 3 facts. If nothing qualifies, return {\"facts\": []}."
)

_FIRST_PERSON = re.compile(r"\b(i|i'm|i’m|i've|i’ve|i'd|i’d|i'll|i’ll|my|mine|myself|we|we're|our|me|call me)\b", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# "My name is Alex and I like Python" → two statements (a fact and a preference).
_CLAUSE_SPLIT = re.compile(r"\s+(?:and|but|also)\s+(?=(?:i|i'm|i’m|i've|my|we|our)\b)", re.I)
_WORD = re.compile(r"[a-z0-9']+")
_STOP = frozenset(
    "a an and are as at be but by for from had has have i i'm i've if in is it its me my of on or our so that "
    "the their there they this to was we were what when where which who will with you your am been being do does".split()
)

# An explicit instruction to keep something: "Remember that …", "Don't forget …", "Note that …".
# ("Remember to call Mum" is a task, not a fact — the reminders feature's business, not this one's.)
_CUE = re.compile(
    r"^(?:please\s+)?(?:remember|note|keep in mind|don'?t forget|do not forget|make a note|fyi|for your information)"
    r"\s*(?:that\b|:|,|-|—)?\s*(?!to\b)(?P<body>\S.*)$",
    re.I | re.S,
)
# "Actually, her name is Mochi now." — the opener says nothing about the fact.
_LEAD = re.compile(
    r"^\s*(?:(?:oh|ok|okay|so|well|and|but|also|actually|anyway|btw|by the way|oh and|ah|hey|hi|hello|um|uh|yes|yeah|yep|no|nope),?\s+)+",
    re.I,
)
# Not a statement about the user's world: a question or a request to the assistant.
_REQUEST = re.compile(
    r"^(?:please\b|(?:can|could|would|will|shall|should)\s+(?:you|we|i)\b|do you\b|are you\b|is there\b|"
    # a question typed without its "?" — "Does the museum open at 9", "Is 17 prime". (Not modals: Will and May are names.)
    r"(?:is|are|was|were|am|does|do|did|has|have|had)\s|"
    r"what\b|who\b|where\b|when\b|why\b|how\b|which\b|tell me\b|show me\b|give me\b|let me know\b|help me\b|"
    r"remind me\b|remember to\b|don'?t forget to\b|do not forget to\b|explain\b|write\b|make\b|create\b|find\b|search\b|open\b|send\b|set\b|add\b|remove\b|delete\b|"
    r"list\b|summari[sz]e\b|translate\b|check\b|look\b|play\b|call\b|text\b|email\b|schedule\b|book\b|order\b|"
    r"turn\b|stop\b|start\b|run\b|read\b|draw\b|generate\b|calculate\b|convert\b|recommend\b|suggest\b|"
    r"describe\b|compare\b|thanks\b|thank you\b|thx\b|cool\b|nice\b|great\b|awesome\b|wow\b|lol\b|haha\b|bye\b|goodbye\b)",
    re.I,
)
_NAME_CALL = re.compile(r"^call me\s+\S+", re.I)  # "Call me Alex" is a name, not a request to phone someone
_ABOUT_ASSISTANT = re.compile(r"\b(you|you're|you’re|you'll|you've|your|yours)\b", re.I)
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

# A statement that isn't phrased with I/my is kept only if it has something concrete in it: a number
# (a time, a date, a code), a proper noun, a place/state ("… is out of toner", "… is under the pot"), or a
# thing people write down (a password, a meeting, a name). "That is really great" has none of these.
_ANCHOR_WORDS = re.compile(
    r"\b(?:password|passcode|code|pin|number|address|key|location|meeting|appointment|deadline|birthday|schedule|"
    r"standup|flight|booking|reservation|codename|called|named|located|moved|due|lunch|dinner|rule)\b"
    r"|\b(?:is|are|was|were)\s+(?:out of|in|on|at|under|behind|inside|next to|near|over|closed|open|broken|due|"
    r"scheduled|moved|located|called|named)\b",
    re.I,
)
_PROPER_NOUN = re.compile(r"(?<=[a-z,]\s)[A-Z][a-z]{2,}")  # case-sensitive on purpose: not at the sentence start

MAX_CAPTURE = 4      # per message — a pasted essay is not a list of facts about the person
MAX_FACT_CHARS = 240


@dataclass
class ExtractedFact:
    text: str
    tier: str            # "semantic" (facts) | "procedural" (preferences)
    importance: float    # 0..1
    explicit: bool = False  # the person said "remember that …"


def _content_stems(text: str) -> set[str]:
    return {w.rstrip("s") for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1}


def _same_word(a: str, b: str) -> bool:
    """Equal, or the same word in another form (allergic/allergy, parked/parking)."""
    if a == b:
        return True
    n = min(len(a), len(b))
    if n < 5:
        return False
    p = 0
    while p < n and a[p] == b[p]:
        p += 1
    return p >= max(4, n - 2)


def _overlap(stems: set[str], other: set[str]) -> float:
    """The share of ``stems`` that appear (in some form) in ``other``."""
    if not stems:
        return 0.0
    return sum(1 for s in stems if any(_same_word(s, o) for o in other)) / len(stems)


def is_grounded(fact: str, source: str, threshold: float = 0.5) -> bool:
    """Most of the fact's content words must appear in what the user actually said."""
    return _overlap(_content_stems(fact), _content_stems(source)) >= threshold


def _importance(text: str, llm_score: int | None = None) -> float:
    if llm_score is not None:
        return max(0.1, min(1.0, llm_score / 5.0))
    return 1.0 if _CRITICAL.search(text) else 0.6


def _anchored(sentence: str) -> bool:
    return bool(re.search(r"\d", sentence) or _ANCHOR_WORDS.search(sentence) or _PROPER_NOUN.search(sentence))


def _tidy(text: str) -> str:
    text = text.strip().rstrip(".!").strip()
    return text[0].upper() + text[1:] + "." if text else ""


def _sentences(message: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(message.strip()) if s.strip()]


def _split_cue(sentence: str) -> tuple[str, bool]:
    """``(what is being said, was it an explicit "remember that …")`` with openers like "Also," removed.

    The opener goes first so "Also remember that the code is 1234" is read as an instruction, and the
    words "remember that" never end up inside the stored memory.
    """
    sentence = _LEAD.sub("", sentence).strip()
    cue = _CUE.match(sentence)
    if cue:
        return _LEAD.sub("", cue.group("body").strip()).strip(), True
    return sentence, False


def candidate_statements(message: str) -> list[tuple[str, bool]]:
    """What the user said that is worth keeping, as ``(statement, explicit)`` in their own words.

    Declarative, not a question, not a request to the assistant, not a passing state. Phrased with
    I/my/we it is kept; phrased as plain information it is kept if it has something concrete in it
    (see ``_anchored``). "Remember that …" is explicit and kept whatever it looks like.
    """
    out: list[tuple[str, bool]] = []
    for sent in _sentences(message):
        if "?" in sent:
            continue
        sent, explicit = _split_cue(sent)
        if len(sent.split()) < 3:
            continue
        if not explicit and not _NAME_CALL.match(sent):
            if _REQUEST.match(sent):
                continue  # (a passing mood is dropped per clause below, so "My name is Alex and I'm so tired" keeps the name)
            if not _FIRST_PERSON.search(sent):
                if _ABOUT_ASSISTANT.search(sent) or len(_content_stems(sent)) < 2 or not _anchored(sent):
                    continue
        for clause in _CLAUSE_SPLIT.split(sent):
            clause = clause.strip().rstrip(".!")
            if len(clause.split()) < 3 or len(clause) > MAX_FACT_CHARS:
                continue
            if not explicit and _TRANSIENT.search(clause):
                continue
            out.append((_tidy(clause), explicit))
    seen: set[str] = set()
    unique = [(t, e) for t, e in out if not (t.lower() in seen or seen.add(t.lower()))]
    return unique[:MAX_CAPTURE]


def user_statements(message: str) -> list[str]:
    """The statements the model is asked about (the same ones the deterministic pass keeps)."""
    return [text for text, _ in candidate_statements(message)]


def explicit_only(message: str) -> list[str] | None:
    """If the whole message is "remember that …" (no question, nothing else), what to remember.

    ``None`` otherwise — a message that *also* asks something goes to the model as usual; what it
    states is still kept by ``heuristic_facts``.
    """
    if "?" in message:
        return None
    out: list[str] = []
    for sent in _sentences(message):
        body, explicit = _split_cue(sent)
        if not explicit or len(body.split()) < 3 or len(body) > MAX_FACT_CHARS:
            return None
        out.append(_tidy(body))
    return out or None


def heuristic_facts(message: str) -> list[ExtractedFact]:
    """The deterministic pass: what the person said, in their words (no model involved)."""
    facts = []
    for text, explicit in candidate_statements(message):
        if _CRITICAL.search(text):
            importance = 1.0
        elif explicit:
            importance = 0.8
        else:
            importance = 0.6 if _FIRST_PERSON.search(text) else 0.5
        facts.append(ExtractedFact(text, "procedural" if _PREFERENCE.search(text) else "semantic", importance, explicit))
    return facts


class FactExtractor:
    def __init__(self, llm: BaseLLM) -> None:
        self.llm = llm
        # The mock can't judge anything, so don't pretend: use patterns.
        self.use_llm = not isinstance(llm, MockLLM)

    def capture(self, user_message: str) -> list[ExtractedFact]:
        """Fast, deterministic, never fails: what the person said that is worth keeping."""
        return heuristic_facts(user_message)

    def enrich(self, user_message: str, captured: list[ExtractedFact]) -> tuple[list[ExtractedFact], dict[int, float]]:
        """Ask the model for more. Returns ``(extra facts, {index into captured: better importance})``.

        The model never *removes* or *replaces* what ``capture`` kept. Its proposals are checked
        against the user's actual words; one that restates something already captured only refines
        that memory's importance (never below "critical" for allergies and the like); one that is
        new and grounded is added. A model/JSON failure returns nothing — the captured memories stand.
        """
        statements = user_statements(user_message)
        if not self.use_llm or not statements:
            return [], {}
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
            return [], {}

        extra: list[ExtractedFact] = []
        rescored: dict[int, float] = {}
        seen: set[str] = set()
        for item in raw[:3]:
            text = str(item.get("text", "")).strip()
            key = text.lower()
            if not text or len(text) > MAX_FACT_CHARS or key in seen or not is_grounded(text, user_message):
                continue  # empty, rambling, duplicate, or not what the user said
            seen.add(key)
            score = item.get("importance")
            importance = _importance(text, score if isinstance(score, int) else None)
            stems = _content_stems(text)
            covering = max(range(len(captured)), key=lambda i: _overlap(stems, _content_stems(captured[i].text)), default=None)
            if covering is not None and _overlap(stems, _content_stems(captured[covering].text)) >= 0.6:
                if _CRITICAL.search(captured[covering].text):
                    importance = 1.0
                if captured[covering].explicit:
                    # "Remember that …" is an instruction: the model's opinion can raise it, never demote it.
                    importance = max(importance, captured[covering].importance)
                rescored[covering] = importance
                continue
            tier = "procedural" if item.get("kind") == "preference" else "semantic"
            extra.append(ExtractedFact(text, tier, importance))
        return extra, rescored

    def extract(self, user_message: str) -> list[ExtractedFact]:
        """Everything worth keeping from one message: what ``capture`` holds, plus what the model adds."""
        captured = self.capture(user_message)
        extra, rescored = self.enrich(user_message, captured)
        for i, importance in rescored.items():
            captured[i].importance = importance
        return captured + extra
