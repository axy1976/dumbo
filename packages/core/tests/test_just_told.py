"""Dumbo must remember what it was just told.

The bug this guards against: a statement like "The wifi password is maple-77" or "Remember that the spare
key is under the green pot" was never stored (the old extractor wanted I/my and trusted a 1B model), and the
background extraction ran *after* the reply, so even a stored fact missed the very next message.

What these tests pin down:
  * the person's own words are kept by code — no model needed, no race with the next turn;
  * "Remember that …" is acknowledged only once it really is stored (and says exactly what was stored);
  * the model can add to what was kept and re-score it, but never drop, replace or demote it;
  * questions, requests, passing moods and tasks ("remember to call Mum") are not memorised as facts.
"""

from __future__ import annotations

import pytest

from dumbo.agent import DumboAgent
from dumbo.config import DumboConfig
from dumbo.facts import (
    MAX_CAPTURE,
    ExtractedFact,
    FactExtractor,
    _same_word,
    candidate_statements,
    explicit_only,
    heuristic_facts,
    is_grounded,
)
from dumbo.llm import ScriptedLLM


def make_agent(replies):
    config = DumboConfig()
    config.llm.provider = "mock"
    config.memory.embedding_model = "hash"
    llm = ScriptedLLM(replies)
    return DumboAgent(config, llm=llm), llm


def quiet_model(messages, schema):
    """A model that answers chat with filler and finds nothing extra to extract."""
    return "Okay." if schema is None else {"facts": []}


def texts(agent):
    return [m.content for m in agent.memory.list_items()]


def kept(message):
    return [t for t, _ in candidate_statements(message)]


# ── what counts as "something the person told me" ────────────────────────

@pytest.mark.parametrize("message, expected", [
    ("The wifi password at the office is maple-77.", "The wifi password at the office is maple-77."),
    ("Tomorrow's standup moved to 10:15.", "Tomorrow's standup moved to 10:15."),
    ("The spare key is under the green pot.", "The spare key is under the green pot."),
    ("My cat's name is Biscuit.", "My cat's name is Biscuit."),
    ("I'm allergic to penicillin.", "I'm allergic to penicillin."),
    ("I parked on level 3 of the blue garage.", "I parked on level 3 of the blue garage."),
    ("Actually, her name is Mochi now.", "Her name is Mochi now."),                # opener stripped, words kept
    ("By the way, my dentist appointment is on Thursday.", "My dentist appointment is on Thursday."),
    ("Call me Alex.", "Call me Alex."),                                           # a name, not "phone Alex"
])
def test_statements_the_person_makes_are_kept_in_their_own_words(message, expected):
    assert kept(message) == [expected]


@pytest.mark.parametrize("message", [
    "What's my cat's name?",
    "Where did I park the car?",
    "Can you tell me a joke?",
    "Please write an email to my landlord.",
    "I'm so hungry right now.",
    "I am tired",
    "thanks!",
    "That is really great.",                  # information-free
    "You are very helpful today.",            # about the assistant, not the person
    "Remember to call Mum.",                  # a task: the reminders feature's job, not a fact
    "Is 17 prime",                            # a question typed without its "?"
    "Does the museum open at 9",
    "Did the game start at 7",
    "Am I free at 4",
    "Has the 10:15 standup started",
    "Don't forget to call Mum tomorrow.",
    "ok sure",
    "",
])
def test_questions_requests_moods_and_tasks_are_not_memorised(message):
    assert kept(message) == []


@pytest.mark.parametrize("message", ["Will is my brother and he lives in Berlin.", "May is my favourite month."])
def test_a_statement_starting_with_a_name_that_is_also_a_modal_is_kept(message):
    assert kept(message)


def test_a_question_inside_a_message_does_not_hide_the_statement_next_to_it():
    assert kept("My dentist is on Thursday. When should I leave?") == ["My dentist is on Thursday."]


def test_a_pasted_wall_of_text_is_capped_not_hoarded():
    message = " ".join(f"My friend number {n} lives in town {n}." for n in range(1, 12))
    assert len(kept(message)) == MAX_CAPTURE


def test_the_same_statement_twice_in_one_message_is_kept_once():
    assert kept("I like tea. I like tea.") == ["I like tea."]


def test_a_compound_statement_becomes_separate_facts():
    assert kept("My name is Alex and I like Python.") == ["My name is Alex.", "I like Python."]


def test_an_over_long_sentence_is_not_stored_as_one_giant_memory():
    assert kept("I think " + "really " * 80 + "that my favourite colour is blue.") == []


# ── "Remember that …" ────────────────────────────────────────────────────

@pytest.mark.parametrize("message, expected", [
    ("Remember that the spare key is under the green pot.", ["The spare key is under the green pot."]),
    ("Don't forget my dentist is on Thursday", ["My dentist is on Thursday."]),
    ("Note: the gate code is 4471", ["The gate code is 4471."]),
    ("Please remember that Priya is vegetarian.", ["Priya is vegetarian."]),
    ("Remember that the key is in the drawer. Also remember that the code is 1234.",
     ["The key is in the drawer.", "The code is 1234."]),
])
def test_an_explicit_remember_is_read_whole(message, expected):
    assert explicit_only(message) == expected


@pytest.mark.parametrize("message", [
    "Remember to call Mum",                                  # a task
    "Remember that my dentist is Thursday. When is it?",     # also asks something → the model answers
    "Remember that the key is in the drawer. And what's the weather?",
    "Remember that the key is in the drawer. I like tea.",   # not *only* an instruction
    "Remember that",
    "Remember that it's 5",                                  # nothing to keep
    "I like tea",
    "",
])
def test_a_message_that_is_not_only_an_instruction_goes_to_the_model(message):
    assert explicit_only(message) is None


# ── grounding: the model's rewrite must still be the person's words ──────

def test_a_faithful_rewrite_in_another_word_form_is_grounded():
    assert is_grounded("I have a severe allergy to penicillin.", "I'm allergic to penicillin.")


def test_an_invented_fact_is_not_grounded():
    assert not is_grounded("I am a billionaire who owns a yacht.", "I live in Denver these days.")


@pytest.mark.parametrize("a, b, same", [
    ("allergic", "allergy", True), ("parked", "parking", True), ("dentist", "dentists", True),
    ("window", "winter", False), ("cat", "car", False), ("piano", "pizza", False), ("key", "keys", False),
])
def test_same_word_matches_forms_of_a_word_and_nothing_looser(a, b, same):
    assert _same_word(a, b) is same


# ── importance and tier of what is captured ──────────────────────────────

def test_captured_facts_get_importance_and_tier_from_what_they_say():
    by_text = {f.text: f for f in heuristic_facts(
        "I'm allergic to penicillin. I prefer dark mode. The shed code is 4471. Remember that Sam likes jazz.")}
    assert by_text["I'm allergic to penicillin."].importance == 1.0
    assert by_text["I prefer dark mode."].tier == "procedural"
    assert by_text["I prefer dark mode."].importance == 0.6
    assert by_text["The shed code is 4471."].importance == 0.5      # plain information, no I/my
    sam = by_text["Sam likes jazz."]
    assert sam.explicit and sam.importance == 0.8


# ── the model's extra pass: adds and re-scores, never removes ────────────

def fact(text, importance=0.6, explicit=False):
    return ExtractedFact(text, "semantic", importance, explicit)


def test_the_model_can_rescore_but_a_critical_fact_stays_critical():
    llm = ScriptedLLM([{"facts": [{"text": "I have a severe allergy to penicillin.", "kind": "fact", "importance": 2}]}])
    extra, rescored = FactExtractor(llm).enrich("I'm allergic to penicillin.", [fact("I'm allergic to penicillin.", 1.0)])
    assert extra == [] and rescored == {0: 1.0}


def test_the_model_cannot_demote_an_explicit_instruction():
    captured = [fact("The spare key is under the green pot.", 0.8, explicit=True)]
    llm = ScriptedLLM([{"facts": [{"text": "The spare key is under the green pot.", "kind": "fact", "importance": 1}]}])
    _, rescored = FactExtractor(llm).enrich("Remember that the spare key is under the green pot.", captured)
    assert rescored == {0: 0.8}


def test_the_model_can_raise_an_explicit_instruction():
    captured = [fact("The spare key is under the green pot.", 0.8, explicit=True)]
    llm = ScriptedLLM([{"facts": [{"text": "The spare key is under the green pot.", "kind": "fact", "importance": 5}]}])
    _, rescored = FactExtractor(llm).enrich("Remember that the spare key is under the green pot.", captured)
    assert rescored == {0: 1.0}


def test_a_new_grounded_fact_from_the_model_is_added_and_an_invented_one_is_not():
    message = "I moved to Lisbon last year and I work as a nurse."
    llm = ScriptedLLM([{"facts": [
        {"text": "I work as a nurse in a hospital.", "kind": "fact", "importance": 3},
        {"text": "I own a yacht in Monaco.", "kind": "fact", "importance": 5},
    ]}])
    captured = [fact("I moved to Lisbon last year.")]
    extra, rescored = FactExtractor(llm).enrich(message, captured)
    assert [f.text for f in extra] == ["I work as a nurse in a hospital."] and rescored == {}


def test_a_model_failure_leaves_what_was_captured_untouched():
    class Broken(ScriptedLLM):
        def generate_json(self, *a, **k):
            raise RuntimeError("model fell over")
    assert FactExtractor(Broken([])).enrich("I like tea.", [fact("I like tea.")]) == ([], {})


def test_the_model_is_not_consulted_when_there_is_nothing_to_extract():
    llm = ScriptedLLM([])
    assert FactExtractor(llm).enrich("What's the weather?", []) == ([], {})
    assert llm.calls == []


# ── the agent: kept before the reply, no race with the next message ──────

def test_what_was_just_said_is_stored_before_chat_returns():
    agent, _ = make_agent(quiet_model)
    try:
        agent.chat("I parked on level 3 of the blue garage.")
        assert texts(agent) == ["I parked on level 3 of the blue garage."]      # no wait_idle: it's already there
    finally:
        agent.close()


def test_the_model_finding_nothing_does_not_lose_what_was_said():
    agent, _ = make_agent(quiet_model)
    try:
        agent.chat("The wifi password at the office is maple-77.")
        agent.wait_idle()
        assert texts(agent) == ["The wifi password at the office is maple-77."]
    finally:
        agent.close()


def test_the_very_next_message_sees_what_was_just_said():
    agent, llm = make_agent(quiet_model)
    try:
        agent.chat("The wifi password at the office is maple-77.")
        agent.chat("What is the wifi password at the office?")                   # straight away, extraction not awaited
        asked = [c for c in llm.calls if c["schema"] is None][-1]["messages"][-1]["content"]
        assert "maple-77" in asked
    finally:
        agent.close()


def test_what_was_said_in_an_earlier_chat_is_there_in_a_new_one():
    agent, llm = make_agent(quiet_model)
    try:
        agent.chat("The wifi password at the office is maple-77.")
        agent.wait_idle()
        agent.new_session()
        agent.chat("What is the wifi password at the office?")
        asked = [c for c in llm.calls if c["schema"] is None][-1]["messages"][-1]["content"]
        assert "maple-77" in asked
    finally:
        agent.close()


def test_questions_requests_and_tasks_store_nothing():
    agent, _ = make_agent(quiet_model)
    try:
        for msg in ("What's my cat's name?", "Can you tell me a joke?", "I'm so hungry right now.",
                    "Remember to call Mum.", "Don't forget to call Mum tomorrow."):
            agent.chat(msg)
        agent.wait_idle()
        assert texts(agent) == []
    finally:
        agent.close()


def test_repeating_a_fact_does_not_store_it_twice():
    agent, _ = make_agent(quiet_model)
    try:
        agent.chat("My cat's name is Biscuit.")
        agent.chat("My cat's name is Biscuit.")
        agent.wait_idle()
        assert texts(agent) == ["My cat's name is Biscuit."]
    finally:
        agent.close()


def test_the_model_does_not_overwrite_a_memory_the_user_already_pinned():
    agent, _ = make_agent(lambda m, s: "Okay." if s is None else
                          {"facts": [{"text": "I have an allergy to penicillin.", "kind": "fact", "importance": 1}]})
    try:
        mine = agent.memory.add("semantic", "I'm allergic to penicillin.", importance=0.95, pinned=True)
        agent.chat("I'm allergic to penicillin.")                               # a repeat → the existing memory
        agent.wait_idle()
        assert agent.memory.get(mine.id).importance == pytest.approx(0.95)
        assert len(texts(agent)) == 1
    finally:
        agent.close()


def test_the_model_scores_what_is_newly_stored():
    agent, _ = make_agent(lambda m, s: "Okay." if s is None else
                          {"facts": [{"text": "I prefer dark mode.", "kind": "preference", "importance": 2}]})
    try:
        agent.chat("I prefer dark mode.")
        agent.wait_idle()
        (item,) = agent.memory.list_items(tier="procedural")
        assert item.importance == pytest.approx(0.4)
    finally:
        agent.close()


# ── "Remember that …" end to end ─────────────────────────────────────────

def test_remember_that_is_stored_and_acknowledged_with_exactly_what_was_stored():
    agent, llm = make_agent(quiet_model)
    try:
        result = agent.chat("Remember that the spare key is under the green pot.")
        assert result.response == "Got it — I'll remember: “The spare key is under the green pot.”"
        assert texts(agent) == ["The spare key is under the green pot."]
        assert llm.calls == []                                                   # code answered; no model, no promise
        agent.wait_idle()
        assert llm.calls == []                                                   # and no extra extraction pass either
        assert [m["role"] for m in agent.history()][-2:] == ["user", "assistant"]
    finally:
        agent.close()


def test_several_things_to_remember_are_listed_back():
    agent, _ = make_agent(quiet_model)
    try:
        result = agent.chat("Remember that the key is in the drawer. Also remember that the code is 1234.")
        assert "The key is in the drawer." in result.response and "The code is 1234." in result.response
        assert sorted(texts(agent)) == ["The code is 1234.", "The key is in the drawer."]
    finally:
        agent.close()


def test_remember_that_works_when_streaming_too():
    agent, llm = make_agent(quiet_model)
    try:
        events = list(agent.chat_stream("Remember that the spare key is under the green pot."))
        assert [kind for kind, _ in events] == ["token", "done"]
        assert "The spare key is under the green pot." in events[0][1]
        assert texts(agent) == ["The spare key is under the green pot."] and llm.calls == []
    finally:
        agent.close()


def test_a_remember_that_also_asks_a_question_still_reaches_the_model_and_is_still_kept():
    agent, llm = make_agent(quiet_model)
    try:
        agent.chat("Remember that my dentist is on Thursday. What should I bring?")
        assert [c for c in llm.calls if c["schema"] is None]                     # the model answered the question
        assert "My dentist is on Thursday." in texts(agent)
    finally:
        agent.close()


def test_remember_that_with_nothing_storable_is_left_to_the_model_not_falsely_acknowledged():
    agent, llm = make_agent(quiet_model)
    try:
        result = agent.chat("Remember that")
        assert "I'll remember" not in result.response
        assert texts(agent) == []
    finally:
        agent.close()


def test_if_storing_fails_the_user_is_not_told_it_was_remembered(monkeypatch):
    agent, llm = make_agent(quiet_model)
    try:
        monkeypatch.setattr(agent.memory, "add", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
        result = agent.chat("Remember that the spare key is under the green pot.")
        assert "I'll remember" not in result.response
        assert [c for c in llm.calls if c["schema"] is None]                     # fell through to the model
    finally:
        agent.close()


def test_a_fact_the_model_finds_beyond_what_code_kept_is_added_and_labelled():
    message = ("I have a dog named Rex. I have a cat named Luna. I have a fish named Bubbles. "
               "I have a bird named Kiwi. I have a turtle named Shelly.")        # five statements; code keeps four
    agent, _ = make_agent(lambda m, s: "Okay." if s is None else
                          {"facts": [{"text": "I have a turtle named Shelly.", "kind": "fact", "importance": 3}]})
    try:
        agent.chat(message)
        agent.wait_idle()
        items = {m.content: m for m in agent.memory.list_items()}
        assert len(items) == 5 and "I have a turtle named Shelly." in items
        assert items["I have a turtle named Shelly."].metadata["source"] == "extracted"
        assert items["I have a dog named Rex."].metadata["source"] == "stated"
    finally:
        agent.close()


# ── gaps found by mutation testing ───────────────────────────────────────

def test_a_passing_mood_does_not_cost_the_fact_said_alongside_it():
    assert kept("My name is Alex and I'm so tired.") == ["My name is Alex."]
    assert kept("I'm so tired and my cat is called Mochi.") == ["My cat is called Mochi."]


def test_a_statement_addressed_to_the_assistant_is_not_a_fact_about_the_person():
    assert kept("Your answer on page 3 was great.") == []


def test_a_fragment_with_a_single_content_word_is_not_kept():
    assert kept("It is 42.") == []


def test_a_two_word_clause_is_not_a_fact():
    assert kept("My name is Alex and I run.") == ["My name is Alex."]


def test_a_tag_question_is_a_question_not_a_statement():
    assert kept("My dentist is on Thursday, right?") == []


def test_a_question_mark_inside_a_remember_instruction_sends_it_to_the_model():
    assert explicit_only("Remember that my dentist is on Thursday, ok?") is None


def test_same_word_needs_four_shared_letters_even_for_short_words():
    assert _same_word("crane", "crash") is False and _same_word("crane", "cranes") is True


def test_the_model_does_not_overwrite_a_memory_the_user_tuned_by_hand_even_if_not_pinned():
    agent, _ = make_agent(lambda m, s: "Okay." if s is None else
                          {"facts": [{"text": "I have an allergy to penicillin.", "kind": "fact", "importance": 1}]})
    try:
        mine = agent.memory.add("semantic", "I'm allergic to penicillin.", importance=0.7)   # not pinned
        agent.chat("I'm allergic to penicillin.")
        agent.wait_idle()
        assert agent.memory.get(mine.id).importance == pytest.approx(0.7)
    finally:
        agent.close()
