"""Reminders: things the user asked to be told about, at a time they chose.

Deliberately has **no background scheduler**. A reminder is *due* when its time has passed and
nobody has dealt with it yet — that is computed from the clock whenever something asks, so there
is no timer thread to leak, drift, or die silently. The desktop app asks every few seconds while
it runs; if it was closed when a reminder came due, the reminder is still there, marked overdue,
the next time it opens (a missed reminder is shown, never dropped).

States, as the user sees them:

* **upcoming** — waiting for its time
* **due** — its time has come; shown until the user says *done* or *snooze*
* **done** — dealt with (kept briefly for history)

A repeating reminder (daily / weekly) that is marked done moves to its next occurrence instead
of finishing; occurrences missed while the app was closed are skipped, not piled up.

Stored in its own SQLite file (mode 0600), in UTC. Text is the user's own words — it is shown
back as text only, never interpreted or executed.
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dataclasses import dataclass
from typing import Any

from dumbo.timeparse import When, WhenError, find_when

MAX_TEXT = 300
MAX_PENDING = 200
KEEP_DONE_DAYS = 30
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ReminderError(ValueError):
    """The request can't be done; the message is meant for the person."""


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def clean_text(text: str) -> str:
    t = _CTRL_RE.sub("", (text or "")).replace("\r", " ").replace("\n", " ")
    t = re.sub(r"\s+", " ", t).strip()  # one tab or two spaces: one space
    if not t:
        raise ReminderError("Say what to remind you about.")
    if len(t) > MAX_TEXT:
        raise ReminderError(f"That is too long for a reminder (up to {MAX_TEXT} characters).")
    return t


def next_occurrence(due: datetime, repeat: str, after: datetime) -> datetime:
    """The first repeat of ``due`` strictly after ``after``, keeping the *wall-clock* time in the
    machine's zone (so "9:00 every day" stays 9:00 across a daylight-saving change)."""
    step = {"daily": 1, "weekly": 7}[repeat]
    local = due.astimezone()
    naive = local.replace(tzinfo=None)
    for _ in range(4000):
        naive += timedelta(days=step)
        cand = naive.astimezone()  # interpreted in the local zone
        if cand > after:
            return cand
    raise ReminderError("Couldn't work out the next time for that reminder.")


# "remind me to…", "set a reminder…", "ping me at…" — an *intent*, recognised by code. The model plays no part:
# a 1B planner copied one example's time into every reminder it was asked for (BUILD_LOG Entry 27).
_TRIGGER = (
    r"(?:remind\s+me\s+(?:to|about|that|of)\b"
    r"|remind\s+me\s+(?=(?:in|on|at|every|tomorrow|today|tonight|next)\b)"
    r"|(?:set|add|create|make)\s+(?:me\s+)?(?:a\s+|another\s+|new\s+)*reminder\b"
    r"|(?:ping|notify|alert)\s+me\b)"
)
_FILLER = r"(?:(?:please|can\s+you|could\s+you|would\s+you|hey|hi|dumbo)[\s,]*)"
_TRIGGER_RE = re.compile(_TRIGGER, re.I)
_FILLER_ONLY_RE = re.compile(rf"{_FILLER}+", re.I)
_STRIP_RE = re.compile(rf"{_FILLER}*{_TRIGGER}(?:\s+(?:to|about|that|of|for)\b)?", re.I)
_LEFTOVER_RE = re.compile(r"^(?:to|for|that|about|of)\s+", re.I)


@dataclass(frozen=True)
class ReminderRequest:
    """What a sentence like "remind me to call Mum tomorrow at 9am" asks for.

    ``text``/``when`` are set when it is a complete, usable request; otherwise ``say`` is the
    (code-written) thing to tell the person — what is missing or wrong with the time."""

    text: str = ""
    when: When | None = None
    say: str = ""

    @property
    def ok(self) -> bool:
        return self.when is not None and bool(self.text)


def read_request(sentence: str, now: datetime | None = None) -> ReminderRequest | None:
    """``None`` if the sentence isn't asking for a reminder at all (so nothing else is affected).

    The request may open with a time ("every monday at 8am remind me to…") but not with other words
    ("Why do you always remind me to sleep at 10pm?" is a question, not a request)."""
    sentence = sentence or ""
    m = _TRIGGER_RE.search(sentence)
    if not m:
        return None
    prefix = sentence[: m.start()].strip(" ,")
    if prefix and not _FILLER_ONLY_RE.fullmatch(prefix + " "):
        try:
            lead = find_when(prefix, now)
        except WhenError:
            lead = True  # a time we can't use: it is still a request, and the full read below says what is wrong
        if lead is None or (lead is not True and lead.rest):
            return None
    try:
        w = find_when(sentence, now)
    except WhenError as exc:
        return ReminderRequest(say=str(exc))
    if w is None:
        return ReminderRequest(say="I can set that reminder, but I need a time — like “tomorrow at 9am”, “in 2 hours” or “every monday at 8am”.")
    text = _STRIP_RE.sub(" ", w.rest, count=1)
    text = _LEFTOVER_RE.sub("", re.sub(r"\s+", " ", text).strip(" ,.;:-?!"))
    try:
        text = clean_text(text)
    except ReminderError:
        return ReminderRequest(say="What should I remind you about?")
    return ReminderRequest(text=text, when=w)


def read_sentence(sentence: str, now: datetime | None = None) -> ReminderRequest:
    """For a box where the person *is* writing a reminder, so "remind me to" is optional:
    "call Mum tomorrow at 9am" is enough."""
    r = read_request(sentence, now)
    if r is not None:
        return r
    try:
        w = find_when(sentence, now)
    except WhenError as exc:
        return ReminderRequest(say=str(exc))
    if w is None:
        return ReminderRequest(say="I need a time — like “tomorrow at 9am”, “in 2 hours” or “every monday at 8am”.")
    try:
        return ReminderRequest(text=clean_text(w.rest), when=w)
    except ReminderError:
        return ReminderRequest(say="What should I remind you about?")


class ReminderStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.db_path.exists()
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        if new:
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS reminders ("
            " id TEXT PRIMARY KEY, text TEXT NOT NULL, due_at TEXT NOT NULL, anchor_at TEXT, repeat TEXT,"
            " status TEXT NOT NULL DEFAULT 'pending', source TEXT NOT NULL DEFAULT 'user',"
            " created_at TEXT NOT NULL, notified_at TEXT, done_at TEXT)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS reminders_due ON reminders(status, due_at)")
        self.conn.commit()

    # ── helpers ─────────────────────────────────────────────────────────

    @staticmethod
    def _now(now: datetime | None) -> datetime:
        return now or datetime.now(timezone.utc)

    def _row(self, r: sqlite3.Row, now: datetime) -> dict[str, Any]:
        due = _parse(r["due_at"])
        state = "done" if r["status"] == "done" else ("due" if due <= now else "upcoming")
        return {
            "id": r["id"], "text": r["text"], "due_at": r["due_at"], "repeat": r["repeat"], "state": state,
            "source": r["source"], "created_at": r["created_at"], "notified": r["notified_at"] is not None,
            "overdue_minutes": max(0, int((now - due).total_seconds() // 60)) if state == "due" else 0,
        }

    def _get(self, rid: str) -> sqlite3.Row:
        r = self.conn.execute("SELECT * FROM reminders WHERE id = ?", (rid,)).fetchone()
        if r is None:
            raise KeyError(rid)
        return r

    # ── writing ─────────────────────────────────────────────────────────

    def add(self, text: str, due: datetime, repeat: str | None = None, *, source: str = "user",
            now: datetime | None = None) -> dict[str, Any]:
        now = self._now(now)
        text = clean_text(text)
        if due.tzinfo is None:
            raise ValueError("due must be timezone-aware")
        if repeat not in (None, "daily", "weekly"):
            raise ReminderError("A reminder can repeat daily or weekly.")
        if due <= now:
            raise ReminderError("That time has already passed.")
        with self._lock:
            n = self.conn.execute("SELECT COUNT(*) FROM reminders WHERE status = 'pending'").fetchone()[0]
            if n >= MAX_PENDING:
                raise ReminderError(f"You have {MAX_PENDING} reminders waiting. Finish or delete some first.")
            rid = "rem_" + secrets.token_hex(6)
            self.conn.execute(
                "INSERT INTO reminders(id, text, due_at, anchor_at, repeat, source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (rid, text, _iso(due), _iso(due), repeat, source if source in ("user", "action") else "user", _iso(now)))
            self.conn.commit()
            return self._row(self._get(rid), now)

    def done(self, rid: str, now: datetime | None = None) -> dict[str, Any]:
        """The user dealt with it. A repeating reminder moves on to its next time."""
        now = self._now(now)
        with self._lock:
            r = self._get(rid)
            if r["status"] == "done":
                return self._row(r, now)
            if r["repeat"]:
                # from the scheduled time, not the snoozed one, so "9:00 daily" doesn't drift to 9:10
                nxt = next_occurrence(_parse(r["anchor_at"] or r["due_at"]), r["repeat"], now)
                self.conn.execute("UPDATE reminders SET due_at = ?, anchor_at = ?, notified_at = NULL WHERE id = ?",
                                  (_iso(nxt), _iso(nxt), rid))
            else:
                self.conn.execute("UPDATE reminders SET status = 'done', done_at = ? WHERE id = ?", (_iso(now), rid))
            self.conn.commit()
            return self._row(self._get(rid), now)

    def snooze(self, rid: str, minutes: int, now: datetime | None = None) -> dict[str, Any]:
        now = self._now(now)
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 7 * 24 * 60:
            raise ReminderError("Snooze for between 1 minute and 7 days.")
        with self._lock:
            r = self._get(rid)
            if r["status"] == "done":
                raise ReminderError("That reminder is already done.")
            # a due reminder comes back in N minutes; one that isn't due yet is pushed N minutes later
            base = max(now, _parse(r["due_at"]))
            self.conn.execute("UPDATE reminders SET due_at = ?, notified_at = NULL WHERE id = ?",
                              (_iso(base + timedelta(minutes=minutes)), rid))
            self.conn.commit()
            return self._row(self._get(rid), now)

    def mark_notified(self, rid: str) -> None:
        with self._lock:
            self._get(rid)
            self.conn.execute("UPDATE reminders SET notified_at = ? WHERE id = ?", (_iso(datetime.now(timezone.utc)), rid))
            self.conn.commit()

    def delete(self, rid: str) -> bool:
        with self._lock:
            cur = self.conn.execute("DELETE FROM reminders WHERE id = ?", (rid,))
            self.conn.commit()
            return cur.rowcount > 0

    def prune(self, now: datetime | None = None) -> int:
        """Forget finished reminders older than ``KEEP_DONE_DAYS``."""
        now = self._now(now)
        with self._lock:
            cur = self.conn.execute("DELETE FROM reminders WHERE status = 'done' AND done_at < ?",
                                    (_iso(now - timedelta(days=KEEP_DONE_DAYS)),))
            self.conn.commit()
            return cur.rowcount

    # ── reading ─────────────────────────────────────────────────────────

    def list(self, state: str = "all", limit: int = 100, now: datetime | None = None) -> list[dict[str, Any]]:
        """``due`` (oldest first), ``upcoming`` (soonest first), ``done`` (latest first) or ``all``
        (due, then upcoming, then done)."""
        now = self._now(now)
        limit = max(1, min(int(limit), 500))
        n = _iso(now)
        with self._lock:
            q = {
                "due": ("status = 'pending' AND due_at <= ?", (n,), "due_at ASC"),
                "upcoming": ("status = 'pending' AND due_at > ?", (n,), "due_at ASC"),
                "done": ("status = 'done'", (), "done_at DESC"),
            }
            if state == "all":
                return (self.list("due", limit, now) + self.list("upcoming", limit, now) + self.list("done", limit, now))[:limit]
            if state not in q:
                raise ReminderError("Unknown list.")
            where, args, order = q[state]
            rows = self.conn.execute(f"SELECT * FROM reminders WHERE {where} ORDER BY {order} LIMIT ?", (*args, limit)).fetchall()
            return [self._row(r, now) for r in rows]

    def due(self, now: datetime | None = None, *, unnotified: bool = False) -> list[dict[str, Any]]:
        rows = self.list("due", 200, now)
        return [r for r in rows if not r["notified"]] if unnotified else rows

    def today(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Upcoming reminders that fall on the same local calendar day as ``now``."""
        now = self._now(now)
        day = now.astimezone().date()
        return [r for r in self.list("upcoming", 200, now) if _parse(r["due_at"]).astimezone().date() == day]

    def counts(self, now: datetime | None = None) -> dict[str, int]:
        now = self._now(now)
        with self._lock:
            n = _iso(now)
            due = self.conn.execute("SELECT COUNT(*) FROM reminders WHERE status='pending' AND due_at <= ?", (n,)).fetchone()[0]
            up = self.conn.execute("SELECT COUNT(*) FROM reminders WHERE status='pending' AND due_at > ?", (n,)).fetchone()[0]
        return {"due": due, "upcoming": up}

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
