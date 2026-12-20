"""Turn "remind me to call Mum tomorrow at 9am" into a time — deterministically.

A reminder that fires at the wrong time is worse than none, and a 1B model is a poor clock, so
the time is never the model's job. This reads a small, well-defined set of phrases and
**refuses what is ambiguous** (``at 9`` — morning or evening?) or **already past**, with a
message a person can act on. The UI shows the parsed time before anything is saved, so a
misreading is visible to the user instead of silently becoming a missed appointment.

Understood (case-insensitive):

* relative: ``in 20 minutes``, ``in an hour``, ``in half an hour``, ``in 2 days``, ``in 3 weeks``
* days: ``today``, ``tomorrow``, ``tonight``, ``day after tomorrow``, ``monday``, ``next friday``
* dates: ``14 march``, ``march 14th``, ``2027-03-14``
* times: ``9am``, ``9:30 pm``, ``17:30``, ``09:30``, ``noon``, ``midnight`` and the parts of a
  day ``morning`` (9:00), ``afternoon`` (15:00), ``evening`` (18:00), ``tonight`` (20:00)
* repeats: ``every day`` / ``daily`` (+ a time), ``every monday`` / ``weekly`` (+ a time)

A day with no time means 09:00 (``tomorrow``, ``on friday``); a time with no day means the next
time the clock reads that.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

MAX_DAYS_AHEAD = 366 * 2


class WhenError(ValueError):
    """The text names a time, but not one we can use. The message is meant for the person."""


@dataclass(frozen=True)
class When:
    due: datetime            # timezone-aware
    repeat: str | None       # None, "daily" or "weekly"
    phrase: str              # what was understood, as written ("tomorrow at 9am")
    rest: str                # the text with the time words (and "remind me to") taken out


_WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sunday": 6,
}  # "sat" and "sun" are left out on purpose: they are also ordinary words
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
_MONTHS.update({"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12})
_PARTS = {"morning": (9, 0), "afternoon": (15, 0), "evening": (18, 0), "tonight": (20, 0)}
_UNITS = {"minute": "minutes", "minutes": "minutes", "min": "minutes", "mins": "minutes",
          "hour": "hours", "hours": "hours", "hr": "hours", "hrs": "hours",
          "day": "days", "days": "days", "week": "weeks", "weeks": "weeks"}

_WD = "|".join(sorted(_WEEKDAYS, key=len, reverse=True))
_MO = "|".join(sorted(_MONTHS, key=len, reverse=True))
_B = r"(?<![\w:.-])"  # a boundary that isn't fooled by "9:30" or "x-9"
_E = r"(?![\w:])"

_RE_REPEAT_DAY = re.compile(r"\b(?:every\s+(day|morning|evening|night)|daily|each\s+day)\b", re.I)
_RE_REPEAT_WEEK = re.compile(rf"\b(?:every\s+({_WD})|each\s+({_WD})|weekly)\b", re.I)
_RE_IN = re.compile(
    r"\bin\s+(?:(an?|half\s+an?)\s+(minute|hour|day|week)|(\d{1,3})\s*(minutes?|mins?|hours?|hrs?|days?|weeks?))\b", re.I)
_RE_ISO = re.compile(rf"{_B}(\d{{4}})-(\d{{2}})-(\d{{2}}){_E}")
_RE_DMY = re.compile(rf"\b(?:on\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MO})\b(?:,?\s+(\d{{4}}))?", re.I)
_RE_MDY = re.compile(rf"\b(?:on\s+)?({_MO})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", re.I)
_RE_DAYAFTER = re.compile(r"\bday\s+after\s+tomorrow\b", re.I)
_RE_DAYWORD = re.compile(r"\b(today|tomorrow|tonight)\b", re.I)
_RE_WEEKDAY = re.compile(rf"\b(?:(next|this|on)\s+)?({_WD})\b", re.I)
_RE_PART = re.compile(r"\b(?:(?:in|during)\s+the\s+|this\s+)?(morning|afternoon|evening)\b", re.I)
_RE_CLOCK = re.compile(rf"(?:\bat\s+)?{_B}(\d{{1,2}}):(\d{{2}})\s*([ap])\.?m\.?{_E}|(?:\bat\s+)?{_B}(\d{{1,2}})\s*([ap])\.?m\.?{_E}"
                       rf"|(?:\bat\s+)?{_B}(\d{{1,2}}):(\d{{2}}){_E}", re.I)
_RE_NOON = re.compile(r"\b(?:at\s+)?(noon|midnight)\b", re.I)
_RE_BARE_AT = re.compile(rf"\bat\s+(\d{{1,2}}){_E}(?!\s*[ap]\.?m)", re.I)
_RE_PAST = re.compile(rf"\b(?:yesterday|last\s+(?:night|week|month|year|{_WD})|\d+\s*(?:minutes?|hours?|days?|weeks?)\s+ago)\b", re.I)
_RE_LEAD = re.compile(r"^\s*(?:please\s+)?(?:remind\s+me|reminder|remember)\b\s*(?:(?:to|that|about|of)\b)?\s*", re.I)
_RE_DANGLING = re.compile(r"(?:\s+\b(?:at|on|in|by|for|from|this|next|every|each|the)\b)+\s*[.!?]*\s*$", re.I)


def _clock(m: re.Match[str]) -> tuple[int, int]:
    g = m.groups()
    if g[0] is not None:  # 9:30 pm
        h, mi, ap = int(g[0]), int(g[1]), g[2].lower()
    elif g[3] is not None:  # 9 pm
        h, mi, ap = int(g[3]), 0, g[4].lower()
    else:  # 17:30 / 09:30 — only unambiguous 24-hour forms reach here
        h, mi = int(g[5]), int(g[6])
        s = m.group(0)
        if not (h >= 13 or h == 0 or re.search(r"\b0\d:", s)):
            raise WhenError(f"“{s.strip()}” could be morning or evening — say “{h}:{mi:02d}am” or “{h}:{mi:02d}pm” (or use 24-hour time).")
        if h > 23 or mi > 59:
            raise WhenError(f"“{s.strip()}” isn’t a time of day.")
        return h, mi
    if not 1 <= h <= 12 or mi > 59:
        raise WhenError(f"“{m.group(0).strip()}” isn’t a time of day.")
    return (h % 12) + (12 if ap == "p" else 0), mi


def _cut(text: str, spans: list[tuple[int, int]]) -> str:
    for a, b in sorted(spans, reverse=True):
        text = text[:a] + " " + text[b:]
    return text


def _tidy(text: str) -> str:
    text = _RE_LEAD.sub("", text.strip())
    text = re.sub(r"\s{2,}", " ", text).strip(" ,.;:-")
    text = _RE_DANGLING.sub("", text).strip(" ,.;:-")
    return text


def find_when(text: str, now: datetime | None = None, tz: tzinfo | None = None) -> When | None:
    """The time named in ``text``, or ``None`` if it names none. Raises ``WhenError`` when it names one
    that is ambiguous, impossible or already past."""
    system = tz is None and now is None  # real local time, with the zone's own DST rules
    if now is None:
        now = datetime.now(tz) if tz else datetime.now().astimezone()
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    zone = tz or now.tzinfo

    def at(d: datetime) -> datetime:  # a wall-clock time in the user's zone
        return d.astimezone() if system else d.replace(tzinfo=zone)

    past = _RE_PAST.search(text)
    if past:  # without this, "yesterday at 9am" would quietly become tomorrow at 9am
        raise WhenError(f"“{past.group(0)}” is in the past. Pick a later time.")
    spans: list[tuple[int, int]] = []
    pieces: list[str] = []

    def take(m: re.Match[str] | None) -> re.Match[str] | None:
        if m:
            spans.append(m.span())
            pieces.append(m.group(0).strip())
        return m

    repeat: str | None = None
    wd_rep: int | None = None
    part_time: tuple[int, int] | None = None
    this_part = False
    m = take(_RE_REPEAT_WEEK.search(text))
    if m:
        repeat, name = "weekly", (m.group(1) or m.group(2))
        wd_rep = _WEEKDAYS[name.lower()] if name else None
    else:
        m = take(_RE_REPEAT_DAY.search(text))
        if m:
            repeat = "daily"
            if m.group(1) and m.group(1).lower() in ("morning", "evening", "night"):
                part_time = {"morning": _PARTS["morning"], "evening": _PARTS["evening"], "night": _PARTS["tonight"]}[m.group(1).lower()]

    def free(rx: re.Pattern[str]) -> re.Match[str] | None:
        for mm in rx.finditer(text):  # skip matches inside text we already took
            if not any(a < mm.end() and mm.start() < b for a, b in spans):
                return mm
        return None

    rel = take(free(_RE_IN))
    base: datetime | None = None  # a calendar date at 00:00 (naive), or None
    day_given = False
    explicit_time: tuple[int, int] | None = None
    delta: timedelta | None = None

    if rel:
        g = rel.groups()
        if g[0]:
            n = 0.5 if g[0].lower().startswith("half") else 1
            unit = _UNITS[g[1].lower()]
        else:
            n, unit = int(g[2]), _UNITS[g[3].lower()]
        delta = timedelta(**{unit: n})
        if unit in ("days", "weeks"):
            base = (now + delta).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
            day_given = True
            delta = None
    else:
        m_iso = take(free(_RE_ISO))
        if m_iso:
            try:
                base = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            except ValueError:
                raise WhenError(f"“{m_iso.group(0)}” isn’t a real date.") from None
            day_given = True
        else:
            m_dm = take(free(_RE_DMY)) or take(free(_RE_MDY))
            if m_dm:
                g = m_dm.groups()
                day, mon, year = (int(g[0]), _MONTHS[g[1].lower()], g[2]) if g[0].isdigit() else (int(g[1]), _MONTHS[g[0].lower()], g[2])
                try:
                    y = int(year) if year else now.year
                    base = datetime(y, mon, day)
                    if not year and base.date() < now.date():
                        base = datetime(y + 1, mon, day)
                except ValueError:
                    raise WhenError(f"“{m_dm.group(0).strip()}” isn’t a real date.") from None
                day_given = True
            elif take(free(_RE_DAYAFTER)):
                base = (now + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
                day_given = True
            else:
                dw = take(free(_RE_DAYWORD))
                if dw:
                    word = dw.group(1).lower()
                    off = 1 if word == "tomorrow" else 0
                    base = (now + timedelta(days=off)).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
                    day_given = True
                    if word == "tonight":
                        part_time = _PARTS["tonight"]
                else:
                    wm = free(_RE_WEEKDAY)
                    if wm:
                        take(wm)
                        target = _WEEKDAYS[wm.group(2).lower()]
                        ahead = (target - now.weekday()) % 7
                        if ahead == 0 and (wm.group(1) or "").lower() == "next":
                            ahead = 7
                        base = (now + timedelta(days=ahead)).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
                        day_given = True
        pm = free(_RE_PART) if part_time is None else None
        # "good morning" in a sentence isn't a time; "tomorrow morning", "this morning", "in the morning" are
        if pm and (day_given or repeat or pm.group(0).lower() != pm.group(1).lower()):
            take(pm)
            part_time = _PARTS[pm.group(1).lower()]
            this_part = pm.group(0).lower().startswith("this")

    if wd_rep is not None and base is None and not rel:
        base = (now + timedelta(days=(wd_rep - now.weekday()) % 7)).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
        day_given = True

    if not rel or delta is None:  # a clock time can go with a day ("in 2 days at 9am"), not with "in 20 minutes"
        cm = free(_RE_NOON)
        if cm:
            take(cm)
            explicit_time = (12, 0) if cm.group(1).lower() == "noon" else (0, 0)
        else:
            cm = free(_RE_CLOCK)
            if cm:
                explicit_time = _clock(cm)
                take(cm)
            else:
                bare = free(_RE_BARE_AT)
                # "look at 3 options" is not a time; "at 9" / "at 9 tomorrow" / "at 9." is
                if bare and re.match(r"\s*(?:$|[.,;!?]|(?:today|tomorrow|tonight|every|on|next|and|remind|ping|notify|alert)\b)", text[bare.end():], re.I):
                    h = int(bare.group(1))
                    raise WhenError(f"“at {h}” could be morning or evening — say “{h}am” or “{h}pm”.")

    if delta is None and not day_given and explicit_time is None and part_time is None and repeat is None:
        return None  # no time in this text at all
    phrase = " ".join(pieces).strip(" ,.;")

    if delta is not None:
        due = now + delta
    else:
        hm = explicit_time or part_time
        today = now.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
        if base is None:  # a time (or a repeat) with no day: the next time the clock reads that
            if hm is None:
                raise WhenError("Say what time it should be, e.g. “every day at 9am”.")
            base = today
            due = at(base.replace(hour=hm[0], minute=hm[1]))
            if due <= now and not this_part:  # "this morning" said at noon is in the past, not tomorrow
                due = at((base + timedelta(days=1)).replace(hour=hm[0], minute=hm[1]))
        else:
            if hm is None:
                if base == today and repeat is None:
                    raise WhenError("What time today? Say e.g. “today at 5pm” or “in 2 hours”.")
                hm = (9, 0)
            due = at(base.replace(hour=hm[0], minute=hm[1]))
            if repeat and due <= now:  # "every day at 9am" said at 10am starts tomorrow
                due = at((base + timedelta(days=1 if repeat == "daily" else 7)).replace(hour=hm[0], minute=hm[1]))
            elif repeat == "weekly" and wd_rep is None and due <= now:
                due += timedelta(days=7)

    if due <= now:
        raise WhenError(f"That time has already passed ({due.strftime('%a %d %b, %H:%M')}). Pick a later one.")
    if due - now > timedelta(days=MAX_DAYS_AHEAD):
        raise WhenError("That is more than two years away — pick something nearer.")
    return When(due=due, repeat=repeat, phrase=phrase, rest=_tidy(_cut(text, spans)))


def describe(due: datetime, repeat: str | None = None, now: datetime | None = None) -> str:
    """"Tomorrow, 9:00 AM" / "Fri 25 Dec, 6:30 PM" — one friendly line, for approvals and the UI."""
    now = now or datetime.now(due.tzinfo)
    due = due.astimezone(now.tzinfo) if now.tzinfo else due
    days = (due.date() - now.date()).days
    clock = due.strftime("%I:%M %p").lstrip("0")
    day = "Today" if days == 0 else "Tomorrow" if days == 1 else due.strftime("%a %d %b") + (f" {due.year}" if due.year != now.year else "")
    out = f"{day}, {clock}"
    if repeat == "daily":
        out += " — every day"
    elif repeat == "weekly":
        out += f" — every {due.strftime('%A')}"
    return out
