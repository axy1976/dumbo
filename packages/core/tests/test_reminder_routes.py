"""Reminders and the daily brief over HTTP: token-guarded, honest about what it understood, never model-written."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from dumbo.brief import build_brief


def agent_of():
    import dumbo.sidecar as sc
    return sc._agent


def test_every_reminder_route_needs_the_token(anon_client):
    for method, path in (("get", "/api/reminders"), ("get", "/api/reminders/due"), ("post", "/api/reminders/parse"),
                         ("post", "/api/reminders"), ("post", "/api/reminders/rem_x/done"),
                         ("post", "/api/reminders/rem_x/snooze"), ("post", "/api/reminders/rem_x/notified"),
                         ("delete", "/api/reminders/rem_x"), ("get", "/api/brief")):
        assert getattr(anon_client, method)(path).status_code == 401, path


def test_parse_shows_what_would_be_saved_and_saves_nothing(client):
    r = client.post("/api/reminders/parse", json={"text": "call Mum tomorrow at 9am"}).json()
    assert r["ok"] and r["text"] == "call Mum" and r["display"].startswith("Tomorrow, 9:00 AM") and r["repeat"] is None
    assert client.get("/api/reminders").json()["reminders"] == []
    bad = client.post("/api/reminders/parse", json={"text": "call Mum"}).json()
    assert bad["ok"] is False and "I need a time" in bad["say"]
    amb = client.post("/api/reminders/parse", json={"text": "call Mum at 9"}).json()
    assert amb["ok"] is False and "morning or evening" in amb["say"]
    rep = client.post("/api/reminders/parse", json={"text": "every monday at 8am submit the timesheet"}).json()
    assert rep["ok"] and rep["repeat"] == "weekly" and rep["text"] == "submit the timesheet"


def test_create_list_snooze_done_delete(client):
    made = client.post("/api/reminders", json={"text": "Remind me to call Mum in 2 hours"})
    assert made.status_code == 201
    r = made.json()
    assert r["text"] == "call Mum" and r["state"] == "upcoming" and r["source"] == "user"
    listing = client.get("/api/reminders?state=upcoming").json()
    assert [x["id"] for x in listing["reminders"]] == [r["id"]] and listing["counts"] == {"due": 0, "upcoming": 1}

    s = client.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 30}).json()
    assert s["state"] == "upcoming" and s["due_at"] > r["due_at"]
    assert client.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 0}).status_code == 422
    assert client.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 99999}).status_code == 422
    assert client.post(f"/api/reminders/{r['id']}/notified").json() == {"status": "ok"}

    assert client.post(f"/api/reminders/{r['id']}/done").json()["state"] == "done"
    assert client.get("/api/reminders?state=done").json()["reminders"][0]["id"] == r["id"]
    assert client.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 5}).status_code == 400  # already done
    assert client.delete(f"/api/reminders/{r['id']}").json() == {"status": "deleted"}
    assert client.get("/api/reminders").json()["reminders"] == []


def test_a_request_that_cannot_be_read_is_a_400_with_the_reason_and_saves_nothing(client):
    for text, why in (("call Mum", "I need a time"), ("call Mum at 9", "morning or evening"),
                      ("call Mum on 2020-01-01", "already passed"), ("tomorrow at 9am", "What should I remind you about")):
        r = client.post("/api/reminders", json={"text": text})
        assert r.status_code == 400 and why in r.json()["detail"], (text, r.text)
    assert client.get("/api/reminders").json()["reminders"] == []


def test_unknown_ids_and_bad_lists(client):
    for call in (lambda: client.post("/api/reminders/rem_nope/done"), lambda: client.post("/api/reminders/rem_nope/notified"),
                 lambda: client.post("/api/reminders/rem_nope/snooze", json={"minutes": 5}), lambda: client.delete("/api/reminders/rem_nope")):
        assert call().status_code == 404
    assert client.get("/api/reminders?state=bogus").status_code == 400
    assert client.post("/api/reminders", json={"text": ""}).status_code == 422
    assert client.post("/api/reminders", json={"text": "x" * 601}).status_code == 422


def test_hostile_text_comes_back_as_inert_text(client):
    evil = "<img src=x onerror=alert(1)> $(rm -rf ~) '); DROP TABLE reminders;-- tomorrow at 9am"
    r = client.post("/api/reminders", json={"text": evil})
    assert r.status_code == 201
    assert "<img" in r.json()["text"] and client.get("/api/reminders").json()["counts"]["upcoming"] == 1


def test_due_lists_what_has_come_due_and_the_unnotified_filter_works(client):
    agent = agent_of()
    now = datetime.now(timezone.utc)
    a = agent.reminders.add("a", now + timedelta(seconds=1), now=now - timedelta(hours=1))
    b = agent.reminders.add("b", now + timedelta(seconds=1), now=now - timedelta(hours=1))
    import time
    time.sleep(1.2)
    due = client.get("/api/reminders/due").json()
    assert {x["id"] for x in due["reminders"]} == {a["id"], b["id"]} and due["counts"]["due"] == 2
    assert all(x["state"] == "due" for x in due["reminders"])
    client.post(f"/api/reminders/{a['id']}/notified")
    fresh = client.get("/api/reminders/due?unnotified=true").json()["reminders"]
    assert [x["id"] for x in fresh] == [b["id"]]


def test_reminders_can_be_switched_off(client):
    agent_of().config.reminders.enabled = False
    for method, path in (("get", "/api/reminders"), ("post", "/api/reminders/parse")):
        r = getattr(client, method)(path, **({"json": {"text": "x tomorrow at 9am"}} if method == "post" else {}))
        assert r.status_code == 404 and "turned off" in r.json()["detail"], path


# ── the brief ────────────────────────────────────────────────────────────

def test_the_brief_of_an_empty_day(client):
    b = client.get("/api/brief").json()
    assert b["due"] == [] and b["today"] == [] and b["later"] == [] and b["recent_actions"] == []
    assert b["waiting_approvals"] == 0 and b["summary"] == "Nothing is due and nothing is waiting for you."
    assert b["greeting"] in ("Good morning", "Good afternoon", "Good evening", "Hello")


def test_asking_for_the_brief_does_not_start_the_action_layer(client):
    agent = agent_of()
    assert agent._actions is None
    client.get("/api/brief")
    assert agent._actions is None


def test_the_brief_sorts_reminders_into_due_today_and_later_and_says_so_in_one_line(client):
    agent = agent_of()
    base = datetime(2026, 12, 20, 9, 0).astimezone()      # 9:00 local on a fixed day
    rs = agent.reminders
    overdue = rs.add("overdue", base + timedelta(minutes=5), now=base)
    this_eve = rs.add("this evening", base.replace(hour=18), now=base)
    tomorrow = rs.add("tomorrow", base + timedelta(days=1), now=base)
    in_a_week = rs.add("in a week", base + timedelta(days=6), now=base)
    far = rs.add("far away", base + timedelta(days=20), now=base)
    b = build_brief(agent, base + timedelta(minutes=30))
    assert [r["text"] for r in b["due"]] == ["overdue"] and [r["text"] for r in b["today"]] == ["this evening"]
    assert [r["text"] for r in b["later"]] == ["tomorrow", "in a week"]       # the next 7 days, not "far away"
    assert b["summary"] == "1 reminder is due now, 1 more later today." and b["due"][0]["when"] == "Today, 9:05 AM"
    assert overdue and this_eve and tomorrow and in_a_week and far


def test_the_brief_lists_only_what_dumbo_really_did_in_the_last_day(client):
    agent = agent_of()
    mem = agent.memory
    mem.add("episodic", "Dumbo did this for the user: Open the app “Calculator”", {"source": "action"})
    mem.add("episodic", "The user asked Dumbo to: wipe everything", {"source": "action"})   # not something that happened
    old = mem.add("episodic", "Dumbo did this for the user: Put the Mac to sleep", {"source": "action"})
    mem.conn.execute("UPDATE memories SET created_at = ? WHERE id = ?", ("2020-01-01T00:00:00+00:00", old.id))
    mem.conn.commit()
    assert build_brief(agent)["recent_actions"] == ["Open the app “Calculator”"]


def test_waiting_approvals_are_counted_when_the_action_layer_is_running(client):
    agent = agent_of()
    run = client.post("/api/runs", json={"goal": "Remind me to call Mum tomorrow at 9am"}).json()
    assert run["status"] == "awaiting_approval"
    b = client.get("/api/brief").json()
    assert b["waiting_approvals"] == 1 and "1 task waiting for your OK" in b["summary"]
    assert agent._actions is not None


def test_the_brief_keeps_to_five_recent_actions_and_pluralises(client):
    agent = agent_of()
    for what in ("Open the app “Calculator”", "Set the volume to 30 percent", "Read the file todo.txt", "Put the Mac to sleep",
                 "Send “running late” to Sam", "List the Downloads folder", "Report the battery level"):
        agent.memory.add("episodic", f"Dumbo did this for the user: {what}", {"source": "action"})
    assert len(build_brief(agent)["recent_actions"]) == 5
    base = datetime(2026, 12, 20, 9, 0).astimezone()
    agent.reminders.add("one", base + timedelta(minutes=1), now=base)
    agent.reminders.add("two", base + timedelta(minutes=2), now=base)
    assert build_brief(agent, base + timedelta(minutes=10))["summary"] == "2 reminders are due now."
