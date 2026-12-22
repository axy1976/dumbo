"""DumboAgent: history, streaming, memory writing, sessions."""

from __future__ import annotations

import pytest

from dumbo.agent import DumboAgent
from dumbo.config import DumboConfig
from dumbo.facts import FactExtractor
from dumbo.llm import ScriptedLLM


@pytest.fixture
def agent():
    config = DumboConfig()
    config.llm.provider = "mock"
    config.memory.embedding_model = "hash"  # fast + deterministic; semantics are tested in test_memory
    a = DumboAgent(config)
    yield a
    a.close()


def scripted_agent(replies, **kw):
    config = DumboConfig()
    config.llm.provider = "mock"
    config.memory.embedding_model = "hash"
    llm = ScriptedLLM(replies, **kw)
    agent = DumboAgent(config, llm=llm)
    return agent, llm


def test_mock_chat_returns_response(agent):
    result = agent.chat("Hello, Dumbo!")
    assert result.response and result.emotion is not None and result.session_id


def test_memory_stores_semantic_fact_in_the_background(agent):
    agent.chat("My name is Alex and I like Python.")
    assert agent.wait_idle()
    assert any("Alex" in m.content for m in agent.memory.search("Alex", tier="semantic"))
    assert any("Python" in m.content for m in agent.memory.search("Python", tier="procedural"))


def test_questions_and_small_talk_are_not_memorised(agent):
    for msg in ("What's my name?", "I am tired", "thanks!", "Can you tell me a joke?", "I'm so hungry right now"):
        agent.chat(msg)
    assert agent.wait_idle()
    assert agent.memory.stats()["by_tier"].get("semantic", 0) == 0
    assert agent.memory.stats()["by_tier"].get("procedural", 0) == 0


def test_raw_turns_are_history_not_memories(agent):
    agent.chat("My dog is called Biscuit.")
    agent.wait_idle()
    assert "working" not in agent.memory.stats()["by_tier"]  # v1 filled this tier with chat noise
    assert [m["role"] for m in agent.history()] == ["user", "assistant"]


# ── history reaches the model ────────────────────────────────────────────

def test_previous_turns_are_sent_to_the_model_in_order():
    agent, llm = scripted_agent(["Nice to meet you, Sam.", "Your name is Sam.", "[]"] * 2)
    try:
        agent.chat("Hi, I'm Sam")
        agent.chat("What's my name?")
        second = llm.calls[-1]["messages"] if llm.calls[-1]["schema"] is None else llm.calls[-2]["messages"]
        roles = [m["role"] for m in second]
        assert roles == ["system", "user", "assistant", "user"]
        assert second[1]["content"] == "Hi, I'm Sam" and second[2]["content"] == "Nice to meet you, Sam."
        assert second[-1]["content"] == "What's my name?"
    finally:
        agent.close()


def test_history_survives_a_restart(tmp_path):
    config = DumboConfig()
    config.llm.provider = "mock"
    config.memory.embedding_model = "hash"
    a = DumboAgent(config)
    a.chat("Remember the number 42")
    sid = a.session_id
    a.close()
    b = DumboAgent(config)
    try:
        assert b.session_id == sid  # same session (activity within the gap)
        assert b.history()[0]["content"] == "Remember the number 42"
    finally:
        b.close()


def test_new_session_starts_clean_but_keeps_long_term_memory(agent):
    agent.chat("I live in Lisbon.")
    agent.wait_idle()
    old = agent.session_id
    assert agent.new_session() != old and agent.history() == []
    assert any("Lisbon" in m.content for m in agent.memory.search("Lisbon"))


def test_history_is_trimmed_oldest_first_to_fit_the_context_window():
    agent, llm = scripted_agent(lambda m, s: "ok" if s is None else {"facts": []}, n_ctx=1100)
    try:
        for i in range(30):
            agent.chat(f"what about message number {i}? " + "filler " * 20)   # a question: nothing here is memorised
        sent = [c for c in llm.calls if c["schema"] is None][-1]["messages"]
        text = " ".join(m["content"] for m in sent)
        assert len(sent) < 62                                  # 30 exchanges would be 62 messages
        assert llm.count_messages(sent) <= llm.n_ctx - llm.default_max_tokens
        assert "message number 0? " not in text                # the oldest went first…
        assert "message number 28? " in text and sent[-1]["content"].startswith("what about message number 29?")  # …the newest stayed
        assert sent[0]["role"] == "system"
    finally:
        agent.close()


def test_retrieved_memories_are_dated_notes_next_to_the_question():
    agent, llm = scripted_agent(lambda m, s: "ok" if s is None else {"facts": []})
    try:
        agent.memory.add("semantic", "I'm allergic to peanuts.")
        agent.chat("Which foods are bad for my allergy to peanuts?")
        sent = llm.calls[0]["messages"]
        last = sent[-1]["content"]
        assert last.startswith("Notes the user has told you")
        assert "allergic to peanuts" in last and last.endswith("Which foods are bad for my allergy to peanuts?")
        assert "(noted 20" in last                            # a date stamp like (noted 2026-12-19)
        assert "allergic to peanuts" not in sent[0]["content"]  # not buried in the system prompt (a 1B model ignores it there)
        assert agent.history()[-2]["content"] == "Which foods are bad for my allergy to peanuts?"  # the notes aren't saved as the user's words
    finally:
        agent.close()


def test_with_no_relevant_memory_the_question_is_sent_as_it_was_typed():
    agent, llm = scripted_agent(lambda m, s: "ok" if s is None else {"facts": []})
    try:
        agent.chat("What's the capital of France?")
        assert llm.calls[0]["messages"][-1]["content"] == "What's the capital of France?"
    finally:
        agent.close()


# ── streaming ────────────────────────────────────────────────────────────

def test_chat_stream_yields_tokens_then_done_and_records_the_turn(agent):
    events = list(agent.chat_stream("Hello there"))
    kinds = [k for k, _ in events]
    assert kinds[-1] == "done" and kinds.count("done") == 1 and "token" in kinds
    text = "".join(v for k, v in events if k == "token").strip()
    done = events[-1][1]
    assert done.response == text
    assert [m["role"] for m in agent.history()] == ["user", "assistant"]


def test_closing_a_stream_early_records_only_what_was_said():
    agent, llm = scripted_agent(["one two three four five six seven eight"])
    try:
        gen = agent.chat_stream("count for me")
        first = next(gen)
        assert first[0] == "token"
        gen.close()  # the client went away
        said = agent.history()[-1]["content"]
        assert said and said != "one two three four five six seven eight"
    finally:
        agent.close()


def test_an_interrupted_reply_is_flagged_to_the_model_but_not_in_the_ui_history():
    agent, llm = scripted_agent(["one two three four five six seven eight", "Sure, OK.", "[]"])
    try:
        gen = agent.chat_stream("tell me a story")
        next(gen)
        gen.close()
        assert "interrupted" not in agent.history()[-1]["content"]           # what the user saw
        agent.chat("Say OK.")
        sent = [c for c in llm.calls if c["schema"] is None][-1]["messages"]
        assert "interrupted" in sent[2]["content"] and sent[-1]["content"] == "Say OK."  # what the model is told
    finally:
        agent.close()


def test_default_temperature_is_low_for_a_factual_assistant():
    assert DumboConfig().llm.temperature == pytest.approx(0.3)


# ── LLM-based extraction ─────────────────────────────────────────────────

def _extractor_agent(facts_reply):
    agent, llm = scripted_agent(lambda m, s: "Noted!" if s is None else facts_reply)
    return agent, llm


def test_llm_extracted_facts_are_stored_with_importance_and_tier():
    agent, _ = _extractor_agent({"facts": [
        {"text": "I'm allergic to peanuts.", "kind": "fact", "importance": 5},
        {"text": "I prefer dark mode.", "kind": "preference", "importance": 2},
    ]})
    try:
        agent.chat("By the way I'm allergic to peanuts and I prefer dark mode.")
        assert agent.wait_idle()
        sem = agent.memory.search("peanuts allergy", tier="semantic")
        pro = agent.memory.search("dark mode", tier="procedural")
        assert sem and sem[0].importance == 1.0 and pro and pro[0].importance == pytest.approx(0.4)
    finally:
        agent.close()


def test_hallucinated_facts_not_grounded_in_the_users_words_are_dropped():
    agent, _ = _extractor_agent({"facts": [
        {"text": "I am a billionaire who owns a yacht.", "kind": "fact", "importance": 5},
        {"text": "I live in Denver.", "kind": "fact", "importance": 3},
    ]})
    try:
        agent.chat("I live in Denver these days.")
        agent.wait_idle()
        contents = [m.content for m in agent.memory.list_items()]
        # the user's own words are kept; the invented "billionaire" fact is not
        assert contents == ["I live in Denver these days."]
    finally:
        agent.close()


def test_extraction_failure_falls_back_to_patterns_and_never_loses_the_reply():
    def boom(messages, schema):
        if schema is not None:
            raise RuntimeError("model fell over")
        return "Got it."
    agent, _ = scripted_agent(boom)
    try:
        result = agent.chat("I work as a nurse in Leeds.")
        assert result.response == "Got it."
        agent.wait_idle()
        assert any("nurse" in m.content for m in agent.memory.list_items())
    finally:
        agent.close()


def test_the_assistants_words_are_never_mined_for_facts():
    seen = []
    def reply(messages, schema):
        if schema is not None:
            seen.append(messages[-1]["content"])
            return {"facts": []}
        return "You are a famous astronaut and you live on Mars."
    agent, _ = scripted_agent(reply)
    try:
        agent.chat("I like tea and I live in Oslo.")
        agent.wait_idle()
        assert seen and "astronaut" not in seen[0] and "Mars" not in seen[0]
    finally:
        agent.close()


def test_empty_model_reply_gets_a_graceful_fallback():
    agent, _ = scripted_agent(lambda m, s: "" if s is None else {"facts": []})
    try:
        r = agent.chat("Tell me something")
        assert r.response and r.fallback
    finally:
        agent.close()


def test_extractor_uses_patterns_only_when_the_model_is_the_mock():
    from dumbo.llm import MockLLM
    assert FactExtractor(MockLLM()).use_llm is False
    assert FactExtractor(ScriptedLLM([])).use_llm is True
