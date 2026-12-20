"""Reminders through the action layer: code reads the request, the human approves, nothing waits on the model."""

from __future__ import annotations

import pytest

from dumbo.llm import ScriptedLLM

# The sidecar fixtures (sidecar_app, client) live in conftest.py


@pytest.fixture
def rlive(sidecar_app, client):
    import dumbo.sidecar as sc
    agent = sc._agent
    stack = agent.actions
    llm = ScriptedLLM([])
    stack.loop.llm = llm
    stack.loop.verify = True  # the critic is ON: a routed step must not need it, and no model call may happen
    return client, llm, agent


def stored(agent):
    return [r["text"] for r in agent.reminders.list("all")]


def test_a_reminder_request_waits_for_approval_and_never_asks_the_model(rlive):
    client, llm, agent = rlive
    run = client.post("/api/runs", json={"goal": "Remind me to call Mum tomorrow at 9am"}).json()
    assert run["status"] == "awaiting_approval" and llm.calls == []
    a = run["approval"]
    assert a["tool"] == "reminders.add" and a["risk"] == "medium"
    assert a["summary"].startswith("Remind you: “call Mum” — Tomorrow, 9:00 AM"), a["summary"]  # built by code from the parsed time
    assert stored(agent) == []                              # asked, approved by nobody: nothing exists yet

    assert client.post(f"/api/approvals/{a['id']}/approve").json()["status"] == "approved"
    assert stored(agent) == []                              # approving alone doesn't run it
    done = client.post(f"/api/runs/{run['id']}/resume").json()
    assert done["status"] == "done" and done["answer"].startswith("Reminder set: “call Mum”") and llm.calls == []
    [r] = agent.reminders.list("upcoming")
    assert r["text"] == "call Mum" and r["source"] == "action" and r["repeat"] is None


def test_declining_creates_nothing(rlive):
    client, llm, agent = rlive
    run = client.post("/api/runs", json={"goal": "remind me in 2 hours to check the oven"}).json()
    client.post(f"/api/approvals/{run['approval']['id']}/deny")
    done = client.post(f"/api/runs/{run['id']}/resume").json()
    assert done["status"] == "done" and stored(agent) == [] and llm.calls == []


def test_a_preview_creates_nothing(rlive):
    client, llm, agent = rlive
    run = client.post("/api/runs", json={"goal": "remind me in 2 hours to check the oven", "dry_run": True}).json()
    assert run["status"] == "done" and run["answer"].startswith("Dry run — I would: Remind you: “check the oven”")
    assert stored(agent) == [] and llm.calls == []


def test_a_repeating_request_is_a_repeating_reminder(rlive):
    client, llm, agent = rlive
    run = client.post("/api/runs", json={"goal": "every Monday at 8am remind me to submit the timesheet"}).json()
    assert "every Monday" in run["approval"]["summary"]
    client.post(f"/api/approvals/{run['approval']['id']}/approve")
    client.post(f"/api/runs/{run['id']}/resume")
    [r] = agent.reminders.list("upcoming")
    assert r["repeat"] == "weekly" and r["text"] == "submit the timesheet"


@pytest.mark.parametrize("goal,say", [
    ("remind me to call Mum", "I need a time"),
    ("remind me to call Mum at 9", "morning or evening"),
    ("remind me to renew it on 2020-01-01", "already passed"),
    ("remind me tomorrow", "What should I remind you about"),
])
def test_a_request_that_cannot_be_done_is_answered_by_code_with_no_step(rlive, goal, say):
    client, llm, agent = rlive
    run = client.post("/api/runs", json={"goal": goal}).json()
    assert run["status"] == "done" and say in run["answer"] and run["steps"] == [] and run["approval"] is None
    assert llm.calls == [] and stored(agent) == []


def test_everything_else_still_goes_to_the_planner_which_never_sees_the_reminder_tool(rlive):
    client, llm, agent = rlive
    llm._replies = [{"tool": "finish", "say": "Hello!"}]
    run = client.post("/api/runs", json={"goal": "Remind me what I told you about my sister"}).json()
    assert run["status"] == "done" and len(llm.calls) == 1   # not a request: the planner was asked
    prompt = " ".join(m["content"] for m in llm.calls[0]["messages"])
    assert "reminders.add" not in prompt and "call Mum" not in prompt and "check the oven" not in prompt
    names = {t["name"]: t for t in client.get("/api/tools").json()["tools"]}
    assert names["reminders.add"]["risk"] == "medium"        # …but the user can see it in the tool list


def test_without_reminders_there_is_no_tool_and_no_router(tmp_path):
    from dumbo.actions.stack import build_action_stack
    from dumbo.config import DumboConfig
    cfg = DumboConfig()
    stack = build_action_stack(cfg, ScriptedLLM([]), None, reminders=None)
    assert stack.registry.get("reminders.add") is None and stack.loop.router is None


def test_the_tool_refuses_what_it_cannot_schedule(rlive):
    client, llm, agent = rlive
    tool = agent.actions.registry.get("reminders.add")
    from dumbo.actions.registry import ToolInputError
    for args, msg in [({"text": "x", "when": "soonish"}, "couldn't tell when"),
                      ({"text": "x", "when": "yesterday at 9am"}, "in the past"),
                      ({"text": "x", "when": "on 2020-01-01"}, "already passed"),
                      ({"text": "x", "when": "at 9"}, "morning or evening"),
                      ({"text": "   ", "when": "tomorrow at 9am"}, "what to remind")]:
        with pytest.raises(ToolInputError, match=msg):
            tool.prepare(args)
    ok = tool.prepare({"text": "  call   Mum ", "when": "tomorrow at 9am"})
    assert ok["text"] == "call Mum" and ok["due"] and ok["repeat"] is None


def test_what_is_approved_is_worked_out_by_code_whatever_is_supplied(rlive):
    client, llm, agent = rlive
    tool = agent.actions.registry.get("reminders.add")
    p = tool.prepare({"text": "call Mum", "when": "tomorrow at 9am", "due": "2030-01-01T00:00+00:00", "repeat": "daily"})
    assert p["due"] != "2030-01-01T00:00+00:00" and p["repeat"] is None   # a supplied time or repeat is ignored
    assert tool.summarize(p).startswith("Remind you: “call Mum” — Tomorrow, 9:00 AM")
