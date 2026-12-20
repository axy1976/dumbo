"""Reminders: due is computed from the clock, repeats stay on the wall clock, nothing is dropped."""

from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta, timezone

import pytest

from dumbo.reminders import MAX_PENDING, MAX_TEXT, ReminderError, ReminderStore, clean_text, next_occurrence

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def rs(tmp_path):
    store = ReminderStore(tmp_path / "data" / "reminders.db")
    yield store
    store.close()


def mins(n):
    return NOW + timedelta(minutes=n)


def test_a_reminder_is_upcoming_then_due_by_the_clock_alone(rs):
    r = rs.add("call Mum", mins(30), now=NOW)
    assert r["state"] == "upcoming" and r["text"] == "call Mum" and r["id"].startswith("rem_")
    assert rs.due(NOW) == [] and [x["id"] for x in rs.list("upcoming", now=NOW)] == [r["id"]]
    later = rs.due(mins(31))                                   # no timer ran: time simply passed
    assert [x["id"] for x in later] == [r["id"]] and later[0]["state"] == "due" and later[0]["overdue_minutes"] == 1
    assert rs.due(mins(60 * 30))[0]["overdue_minutes"] == 60 * 30 - 30  # a reminder missed while the app was shut is still there


def test_it_is_due_exactly_when_its_time_arrives(rs):
    r = rs.add("x", mins(30), now=NOW)
    assert rs.due(mins(30) - timedelta(seconds=1)) == []
    at_the_moment = rs.due(mins(30))
    assert [x["id"] for x in at_the_moment] == [r["id"]] and at_the_moment[0]["state"] == "due"
    assert rs.counts(mins(30)) == {"due": 1, "upcoming": 0}
    assert rs.list("upcoming", now=mins(30)) == []


def test_the_past_cannot_be_scheduled(rs):
    with pytest.raises(ReminderError, match="already passed"):
        rs.add("x", NOW - timedelta(seconds=1), now=NOW)
    with pytest.raises(ReminderError, match="already passed"):
        rs.add("x", NOW, now=NOW)
    with pytest.raises(ValueError):
        rs.add("x", datetime(2030, 1, 1), now=NOW)  # a naive time is a bug, not a guess


@pytest.mark.parametrize("text", ["", "   ", "\n\t "])
def test_empty_text_is_refused(rs, text):
    with pytest.raises(ReminderError, match="what to remind"):
        rs.add(text, mins(5), now=NOW)


def test_text_is_cleaned_and_capped():
    assert clean_text("  call\x00 Mum\n\nat\tnoon ") == "call Mum at noon"
    assert clean_text("<b>hi</b> & 'bye'") == "<b>hi</b> & 'bye'"  # stored as the user wrote it; shown as text only
    with pytest.raises(ReminderError, match="too long"):
        clean_text("x" * (MAX_TEXT + 1))
    assert len(clean_text("x" * MAX_TEXT)) == MAX_TEXT


def test_done_finishes_a_one_off(rs):
    r = rs.add("call Mum", mins(5), now=NOW)
    out = rs.done(r["id"], mins(6))
    assert out["state"] == "done" and rs.due(mins(60)) == [] and rs.list("upcoming", now=mins(6)) == []
    assert [x["id"] for x in rs.list("done", now=mins(6))] == [r["id"]]
    assert rs.done(r["id"], mins(7))["state"] == "done"       # doing it twice is harmless


def test_snoozing_one_that_is_not_due_yet_pushes_it_later_not_earlier(rs):
    r = rs.add("call Mum", mins(120), now=NOW)
    assert rs.snooze(r["id"], 30, mins(5))["due_at"] == "2026-12-20T12:30:00Z"     # 10:00 + 120 min + 30 min


def test_snooze_moves_it_and_clears_the_notified_flag(rs):
    r = rs.add("call Mum", mins(5), now=NOW)
    rs.mark_notified(r["id"])
    assert rs.due(mins(6), unnotified=True) == [] and len(rs.due(mins(6))) == 1
    s = rs.snooze(r["id"], 10, mins(6))
    assert s["state"] == "upcoming" and s["due_at"] == "2026-12-20T10:16:00Z" and not s["notified"]
    assert rs.due(mins(15)) == [] and len(rs.due(mins(17), unnotified=True)) == 1


@pytest.mark.parametrize("minutes", [0, -5, 7 * 24 * 60 + 1, 1.5, "10", True])
def test_snooze_limits(rs, minutes):
    r = rs.add("x", mins(5), now=NOW)
    with pytest.raises(ReminderError, match="Snooze"):
        rs.snooze(r["id"], minutes, mins(6))


def test_a_finished_reminder_cannot_be_snoozed(rs):
    r = rs.add("x", mins(5), now=NOW)
    rs.done(r["id"], mins(6))
    with pytest.raises(ReminderError, match="already done"):
        rs.snooze(r["id"], 5, mins(7))


def test_unknown_ids(rs):
    for call in (lambda: rs.done("rem_nope"), lambda: rs.snooze("rem_nope", 5), lambda: rs.mark_notified("rem_nope")):
        with pytest.raises(KeyError):
            call()
    assert rs.delete("rem_nope") is False


def test_delete_removes_it_everywhere(rs):
    r = rs.add("x", mins(5), now=NOW)
    assert rs.delete(r["id"]) is True and rs.list("all", now=NOW) == [] and rs.counts(NOW) == {"due": 0, "upcoming": 0}


def test_a_repeat_moves_to_its_next_time_when_done_and_skips_missed_days(rs):
    first = datetime(2026, 12, 21, 9, 0).astimezone()          # 9:00 on the wall clock, wherever this runs
    r = rs.add("stretch", first, "daily", now=NOW)
    three_days_later = first + timedelta(days=3, hours=2)       # the app was shut for days
    assert len(rs.due(three_days_later)) == 1
    out = rs.done(r["id"], three_days_later)
    nxt = datetime.strptime(out["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert out["state"] == "upcoming" and out["repeat"] == "daily" and nxt > three_days_later
    assert nxt - three_days_later < timedelta(days=1)           # the next 9:00, not a pile of missed ones
    assert (nxt.astimezone().hour, nxt.astimezone().minute) == (9, 0)
    assert len(rs.list("all", now=three_days_later)) == 1       # still one reminder, not four


def test_weekly_repeats_keep_the_weekday(rs):
    first = datetime(2026, 12, 21, 9, 0).astimezone()           # a Monday
    r = rs.add("standup", first, "weekly", now=NOW)
    out = rs.done(r["id"], first + timedelta(minutes=5))
    nxt = datetime.strptime(out["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
    assert nxt.weekday() == 0 and nxt.date() == (first + timedelta(days=7)).date() and nxt.hour == 9


def test_a_snoozed_repeat_does_not_drift(rs):
    first = datetime(2026, 12, 21, 9, 0).astimezone()
    r = rs.add("pills", first, "daily", now=NOW)
    rs.snooze(r["id"], 25, first + timedelta(minutes=1))        # snoozed to 9:26…
    out = rs.done(r["id"], first + timedelta(minutes=30))
    nxt = datetime.strptime(out["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
    assert (nxt.hour, nxt.minute) == (9, 0) and nxt.date() == (first + timedelta(days=1)).date()  # …tomorrow is still 9:00


def test_next_occurrence_is_strictly_after():
    due = datetime(2026, 12, 21, 9, 0).astimezone()
    assert next_occurrence(due, "daily", due) == datetime(2026, 12, 22, 9, 0).astimezone()
    assert next_occurrence(due, "daily", due + timedelta(days=1)) == datetime(2026, 12, 23, 9, 0).astimezone()


def test_only_daily_and_weekly(rs):
    with pytest.raises(ReminderError, match="daily or weekly"):
        rs.add("x", mins(5), "hourly", now=NOW)


def test_the_list_is_bounded(rs):
    for i in range(MAX_PENDING):
        rs.add(f"r{i}", mins(5 + i), now=NOW)
    with pytest.raises(ReminderError, match="waiting"):
        rs.add("one too many", mins(999), now=NOW)
    first = rs.list("upcoming", now=NOW)[0]
    rs.done(first["id"], mins(6))
    rs.add("fits now", mins(999), now=NOW)                      # finishing one makes room


def test_ordering_and_all(rs):
    a = rs.add("later", mins(120), now=NOW)
    mid = rs.add("middle", mins(60), now=NOW)
    b = rs.add("soon", mins(10), now=NOW)
    c = rs.add("overdue", mins(1), now=NOW)
    d = rs.add("finished", mins(2), now=NOW)
    rs.done(d["id"], mins(3))
    out = rs.list("all", now=mins(30))
    assert [x["id"] for x in out] == [c["id"], b["id"], mid["id"], a["id"], d["id"]]  # due, upcoming (soonest first), done
    assert [x["state"] for x in out] == ["due", "due", "upcoming", "upcoming", "done"]
    with pytest.raises(ReminderError):
        rs.list("bogus", now=NOW)


def test_today_means_the_local_calendar_day(rs):
    base = datetime(2026, 12, 20, 9, 0).astimezone()
    rs.add("this evening", base.replace(hour=18), now=base)
    rs.add("tomorrow", base + timedelta(days=1), now=base)
    assert [r["text"] for r in rs.today(base)] == ["this evening"]


def test_prune_forgets_old_finished_ones_only(rs):
    old = rs.add("old", mins(5), now=NOW)
    new = rs.add("new", mins(5), now=NOW)
    rs.done(old["id"], mins(6))
    rs.done(new["id"], mins(60 * 24 * 40))
    waiting = rs.add("waiting", mins(60 * 24 * 41), now=mins(60 * 24 * 40))
    assert rs.prune(mins(60 * 24 * 40 + 1)) == 1
    assert {r["id"] for r in rs.list("all", now=mins(60 * 24 * 40 + 1))} == {new["id"], waiting["id"]}


def test_the_file_is_private_and_survives_a_restart(tmp_path):
    path = tmp_path / "x" / "reminders.db"
    a = ReminderStore(path)
    r = a.add("keep me", datetime.now(timezone.utc) + timedelta(days=1))
    a.close()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    b = ReminderStore(path)
    assert [x["text"] for x in b.list("upcoming")] == ["keep me"] and b.list("upcoming")[0]["id"] == r["id"]
    b.close()


def test_hostile_text_is_stored_inertly(rs):
    evil = "'); DROP TABLE reminders;-- <script>alert(1)</script> $(rm -rf ~)"
    r = rs.add(evil, mins(5), now=NOW)
    assert rs.list("upcoming", now=NOW)[0]["text"] == r["text"] == evil
    assert rs.counts(NOW) == {"due": 0, "upcoming": 1}


# ── reading a request out of a sentence ──────────────────────────────────

from dumbo.reminders import read_request  # noqa: E402
from dumbo.timeparse import find_when  # noqa: E402

LOCAL_NOW = datetime(2026, 12, 20, 10, 0, tzinfo=timezone(timedelta(hours=1)))


@pytest.mark.parametrize("sentence,text,phrase", [
    ("Remind me to call Mum tomorrow at 9am", "call Mum", "tomorrow at 9am"),
    ("Set a reminder for 5pm to take the bins out", "take the bins out", "5pm"),
    ("remind me in 20 minutes to check the oven", "check the oven", "in 20 minutes"),
    ("Can you remind me to renew my passport on 3 March?", "renew my passport", "on 3 March"),
    ("ping me at 7:30pm about dinner", "dinner", "at 7:30pm"),
    ("every Monday at 8am remind me to submit the timesheet", "submit the timesheet", "every Monday at 8am"),
    ("please remind me about the dentist on friday at 3pm.", "the dentist", "on friday at 3pm"),
    ("add a reminder to buy milk tomorrow morning", "buy milk", "tomorrow morning"),
    ("Hey Dumbo, could you remind me that the bins go out tomorrow evening", "the bins go out", "tomorrow evening"),
    ("remind me tomorrow at 9am to stretch", "stretch", "tomorrow at 9am"),
])
def test_a_reminder_request_is_read_completely(sentence, text, phrase):
    r = read_request(sentence, LOCAL_NOW)
    assert r is not None and r.ok, r
    assert r.text == text and r.when.phrase == phrase
    again = find_when(r.when.phrase, LOCAL_NOW)  # the phrase alone says the same thing (it is what gets approved)
    assert (again.due, again.repeat) == (r.when.due, r.when.repeat)


@pytest.mark.parametrize("sentence", [
    "Remind me what I told you about my sister",       # recall, not a request: chat answers that
    "Do you remember when my dentist appointment is?",
    "Why do you always remind me to sleep at 10pm?",   # a question that merely contains the words
    "What's a good reminder app?",
    "I need to remind myself to stretch daily at 7am",
    "Open the Calculator app",
    "tomorrow at 9am",
    "",
])
def test_other_sentences_are_left_alone(sentence):
    assert read_request(sentence, LOCAL_NOW) is None


@pytest.mark.parametrize("sentence,say", [
    ("remind me to call Mum", "I need a time"),
    ("Set a reminder", "I need a time"),
    ("remind me tomorrow", "What should I remind you about"),
    ("remind me to call Mum at 9", "morning or evening"),
    ("remind me to call Mum today at 8am", "already passed"),
    ("remind me to renew it on 2020-01-01", "already passed"),
    ("at 9 remind me to stretch", "morning or evening"),
])
def test_an_unusable_request_says_what_is_wrong_and_creates_nothing(sentence, say):
    r = read_request(sentence, LOCAL_NOW)
    assert r is not None and not r.ok and say in r.say, r
