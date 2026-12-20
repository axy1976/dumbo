"""Reading times out of everyday sentences: right when it is clear, refusing when it is not."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from dumbo.timeparse import WhenError, describe, find_when

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 20, 10, 0, tzinfo=TZ)  # a Sunday, 10:00


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


def w(text, now=NOW):
    return find_when(text, now, TZ)


@pytest.mark.parametrize("text,due", [
    ("in 20 minutes", at(2026, 12, 20, 10, 20)),
    ("in an hour", at(2026, 12, 20, 11, 0)),
    ("in half an hour", at(2026, 12, 20, 10, 30)),
    ("in 2 hours", at(2026, 12, 20, 12, 0)),
    ("in 3 days", at(2026, 12, 23, 9, 0)),          # a day with no time means 09:00
    ("in 2 days at 5pm", at(2026, 12, 22, 17, 0)),
    ("in 1 week", at(2026, 12, 27, 9, 0)),
    ("tomorrow", at(2026, 12, 21, 9, 0)),
    ("tomorrow at 9am", at(2026, 12, 21, 9, 0)),
    ("tomorrow morning", at(2026, 12, 21, 9, 0)),
    ("tomorrow afternoon", at(2026, 12, 21, 15, 0)),
    ("tomorrow evening", at(2026, 12, 21, 18, 0)),
    ("tonight", at(2026, 12, 20, 20, 0)),
    ("tonight at 9pm", at(2026, 12, 20, 21, 0)),
    ("day after tomorrow", at(2026, 12, 22, 9, 0)),
    ("today at 5pm", at(2026, 12, 20, 17, 0)),
    ("this evening", at(2026, 12, 20, 18, 0)),
    ("friday", at(2026, 12, 25, 9, 0)),
    ("on friday at 3:30 pm", at(2026, 12, 25, 15, 30)),
    ("monday", at(2026, 12, 21, 9, 0)),
    ("next sunday", at(2026, 12, 27, 9, 0)),        # today is Sunday: "next" is a week away
    ("sunday at 5pm", at(2026, 12, 20, 17, 0)),     # …but a bare "sunday" later today is today
    ("14 march", at(2027, 3, 14, 9, 0)),            # no year: the next one
    ("march 14th at noon", at(2027, 3, 14, 12, 0)),
    ("on 3 January 2028 at 8am", at(2028, 1, 3, 8, 0)),
    ("2027-03-14 at 14:30", at(2027, 3, 14, 14, 30)),
    ("at 3pm", at(2026, 12, 20, 15, 0)),            # a time with no day: the next time the clock reads that
    ("at 8am", at(2026, 12, 21, 8, 0)),             # …which is tomorrow when it has passed today
    ("at 17:30", at(2026, 12, 20, 17, 30)),
    ("at 09:30", at(2026, 12, 21, 9, 30)),
    ("noon", at(2026, 12, 20, 12, 0)),
    ("tomorrow at midnight", at(2026, 12, 21, 0, 0)),
    ("tomorrow at 12am", at(2026, 12, 21, 0, 0)),
    ("tomorrow at 12pm", at(2026, 12, 21, 12, 0)),
    ("tomorrow at 12:15 am", at(2026, 12, 21, 0, 15)),
    ("tomorrow at 9 a.m.", at(2026, 12, 21, 9, 0)),
])
def test_understood(text, due):
    got = w(f"call Sam {text}")
    assert got is not None and got.due == due, (text, got and got.due)
    assert got.repeat is None


def test_the_time_words_come_out_of_the_text_and_the_lead_in_goes():
    assert w("Remind me to call Mum tomorrow at 9am").rest == "call Mum"
    assert w("please remind me that the bins go out on friday").rest == "the bins go out"
    assert w("call Mum at 9am tomorrow").rest == "call Mum"
    assert w("tomorrow at 9am pick up the parcel").rest == "pick up the parcel"
    assert w("in 20 minutes take the bread out").rest == "take the bread out"
    assert w("buy milk on friday.").rest == "buy milk"
    assert w("tomorrow at 9am").rest == ""
    assert w("finish the report by friday").rest == "finish the report"   # a preposition left hanging goes too
    assert w("send the invoice for tomorrow morning").rest == "send the invoice"
    assert w("the meeting on friday is cancelled").rest == "the meeting is cancelled"  # …but not one with words after it


@pytest.mark.parametrize("text,due,repeat", [
    ("every day at 9am", at(2026, 12, 21, 9, 0), "daily"),
    ("daily at 7:15pm", at(2026, 12, 20, 19, 15), "daily"),
    ("every morning", at(2026, 12, 21, 9, 0), "daily"),
    ("every evening", at(2026, 12, 20, 18, 0), "daily"),
    ("every monday at 8am", at(2026, 12, 21, 8, 0), "weekly"),
    ("every sunday at 8am", at(2026, 12, 27, 8, 0), "weekly"),   # 8am today has passed: next week
    ("every friday at 5pm", at(2026, 12, 25, 17, 0), "weekly"),
    ("friday at 5pm weekly", at(2026, 12, 25, 17, 0), "weekly"),
])
def test_repeats(text, due, repeat):
    got = w(f"stretch {text}")
    assert got is not None and (got.due, got.repeat) == (due, repeat) and got.rest == "stretch"


def test_a_repeat_needs_a_time():
    with pytest.raises(WhenError, match="what time"):
        w("water the plants weekly")


@pytest.mark.parametrize("text", [
    "buy milk at 9", "buy milk at 9 tomorrow", "ring at 9:30", "ring tomorrow at 7:45", "at 12:00",
])
def test_ambiguous_times_are_refused_not_guessed(text):
    with pytest.raises(WhenError, match="morning or evening"):
        w(text)


@pytest.mark.parametrize("text,msg", [
    ("today at 8am", "already passed"),
    ("today at 10am", "already passed"),         # right now is not "later"
    ("this morning", "already passed"),
    ("2026-12-19 at 9am", "already passed"),
    ("today", "What time today"),
    ("yesterday at 9am", "in the past"),           # not read as "the next 9am"
    ("last friday", "in the past"),
    ("last night at 11pm", "in the past"),
    ("3 days ago", "in the past"),
    ("tomorrow at 25:00", "isn’t a time"),
    ("tomorrow at 13pm", "isn’t a time"),
    ("31 february", "isn’t a real date"),
    ("2026-13-40", "isn’t a real date"),
    ("in 900 days", "two years"),
    ("2031-01-01", "two years"),
])
def test_impossible_or_past_times_say_why(text, msg):
    with pytest.raises(WhenError, match=msg):
        w(f"call Sam {text}")


@pytest.mark.parametrize("text", [
    "say good morning to Sam", "I like mornings", "look at 3 options", "meet at 5th street", "the may day parade",
    "my sat nav is broken", "nothing to see here", "", "buy 9 apples", "read chapter 12",
])
def test_ordinary_sentences_are_not_times(text):
    assert w(text) is None


def test_a_time_next_to_an_ordinary_at_is_still_found():
    got = w("look at 3 options tomorrow")
    assert got is not None and got.due == at(2026, 12, 21, 9, 0) and got.rest == "look at 3 options"


def test_case_and_spacing_do_not_matter():
    assert w("CALL SAM TOMORROW AT 9AM").due == at(2026, 12, 21, 9, 0)
    assert w("call   sam   tomorrow    at   9 am").due == at(2026, 12, 21, 9, 0)


def test_the_zone_follows_the_clock_across_a_daylight_saving_change():
    london = ZoneInfo("Europe/London")
    now = datetime(2027, 3, 27, 10, 0, tzinfo=london)          # the day before the clocks go forward
    got = find_when("call Sam tomorrow at 9am", now, london)
    assert got.due == datetime(2027, 3, 28, 9, 0, tzinfo=london)
    assert got.due.utcoffset() == timedelta(hours=1) and now.utcoffset() == timedelta(0)
    assert got.due.astimezone(timezone.utc).hour == 8


def test_without_a_given_clock_it_uses_the_real_local_time():
    got = find_when("in 5 minutes")
    assert got is not None and got.due.tzinfo is not None
    assert timedelta(minutes=4, seconds=50) < got.due - datetime.now(timezone.utc) < timedelta(minutes=5, seconds=10)


def test_a_wall_clock_time_is_read_in_the_real_local_zone():
    got = find_when("tomorrow at 9am")
    local = got.due.astimezone()  # no argument: the machine's own zone
    assert (local.hour, local.minute) == (9, 0) and local.date() == (datetime.now().astimezone() + timedelta(days=1)).date()


def test_naive_clocks_are_a_programming_error():
    with pytest.raises(ValueError):
        find_when("tomorrow", datetime(2026, 12, 20, 10, 0))


def test_describe_is_one_friendly_line():
    assert describe(at(2026, 12, 20, 15, 5), None, NOW) == "Today, 3:05 PM"
    assert describe(at(2026, 12, 21, 9, 0), None, NOW) == "Tomorrow, 9:00 AM"
    assert describe(at(2026, 12, 25, 17, 30), None, NOW) == "Fri 25 Dec, 5:30 PM"
    assert describe(at(2027, 3, 14, 9, 0), None, NOW) == "Sun 14 Mar 2027, 9:00 AM"
    assert describe(at(2026, 12, 21, 9, 0), "daily", NOW) == "Tomorrow, 9:00 AM — every day"
    assert describe(at(2026, 12, 21, 9, 0), "weekly", NOW) == "Tomorrow, 9:00 AM — every Monday"
