"""Asking for a reminder in the chat: code answers, offers a one-tap confirm, and saves nothing by itself."""

from __future__ import annotations

import json

import pytest

from dumbo.llm import ScriptedLLM


@pytest.fixture
def chat(sidecar_app, client):
    import dumbo.sidecar as sc
    llm = ScriptedLLM(["I am the model."] * 5)
    sc._agent.llm = llm
    return client, llm, sc._agent


def test_a_reminder_request_gets_a_code_written_offer_not_a_promise(chat):
    client, llm, agent = chat
    r = client.post("/api/chat", json={"message": "Remind me to call Mum tomorrow at 9am"}).json()
    assert llm.calls == []                                        # the model was never asked
    assert r["response"].startswith("I can set that reminder: “call Mum” — Tomorrow, 9:00 AM.")
    assert "Nothing is saved until you confirm" in r["response"]
    s = r["suggestion"]
    assert s["kind"] == "reminder" and s["text"] == "call Mum" and s["display"].startswith("Tomorrow, 9:00 AM")
    assert s["sentence"] == "Remind me to call Mum tomorrow at 9am"
    assert agent.reminders.list("all") == []                      # offered, not done
    assert r["fallback"] is False and r["sources"] == [] and r["memories_used"] == []


def test_tapping_it_saves_exactly_what_was_shown(chat):
    client, llm, agent = chat
    s = client.post("/api/chat", json={"message": "remind me in 2 hours to check the oven"}).json()["suggestion"]
    made = client.post("/api/reminders", json={"text": s["sentence"]})
    assert made.status_code == 201 and made.json()["text"] == s["text"] == "check the oven"


def test_a_request_that_cannot_be_done_says_why_and_offers_nothing(chat):
    client, llm, agent = chat
    for text, why in (("remind me to call Mum", "I need a time"), ("remind me to call Mum at 9", "morning or evening")):
        r = client.post("/api/chat", json={"message": text}).json()
        assert why in r["response"] and r["suggestion"] is None and llm.calls == []


def test_other_messages_still_go_to_the_model(chat):
    client, llm, agent = chat
    for text in ("Remind me what I told you about my sister", "What's a good reminder app?", "hello"):
        r = client.post("/api/chat", json={"message": text}).json()
        assert r["response"] == "I am the model." and r["suggestion"] is None
    assert len(llm.calls) == 3


def test_the_exchange_is_in_the_history_but_no_memory_is_made_from_it(chat):
    client, llm, agent = chat
    seen = []
    agent._remember = lambda m: seen.append(m)                    # what the background fact-extractor would be handed
    client.post("/api/chat", json={"message": "Remind me to call Mum tomorrow at 9am"})
    agent.wait_idle(timeout=5)
    assert seen == []
    client.post("/api/chat", json={"message": "I love green tea"})
    agent.wait_idle(timeout=5)
    assert seen == ["I love green tea"]                           # (the spy does work: ordinary turns are handed over)
    agent.conversation.new_session()
    hist = client.get("/api/history").json()["messages"]
    assert "call Mum" in hist[0]["content"] and "call Mum" in hist[1]["content"]
    assert client.get("/api/memories?limit=50").json() == []     # "remind me" is not a fact about the user


def test_the_stream_gives_the_same_reply_and_the_suggestion(chat):
    client, llm, agent = chat
    body = client.post("/api/chat/stream", json={"message": "Remind me to call Mum tomorrow at 9am"}).text
    events = [(e.split("\n")[0][7:], json.loads(e.split("\n")[1][6:])) for e in body.strip().split("\n\n")]
    kinds = [k for k, _ in events]
    assert kinds == ["token", "done"] and llm.calls == []
    done = events[-1][1]
    assert events[0][1]["t"] == done["response"] and done["suggestion"]["text"] == "call Mum"


def test_it_can_be_switched_off(chat):
    client, llm, agent = chat
    agent.config.reminders.enabled = False
    r = client.post("/api/chat", json={"message": "Remind me to call Mum tomorrow at 9am"}).json()
    assert r["response"] == "I am the model." and r["suggestion"] is None
