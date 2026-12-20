"""The daily brief: what is due, what is coming, what is waiting for the user.

Every line is assembled by code from the user's own data. Nothing in it is written by the model:
a 1B model asked to "summarise my day" invents appointments (BUILD_LOG Entries 23 and 26), and
a brief is exactly the place where an invented line does harm.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from dumbo.timeparse import describe


def greeting(now: datetime) -> str:
    h = now.astimezone().hour
    return "Good morning" if 5 <= h < 12 else "Good afternoon" if 12 <= h < 18 else "Good evening" if 18 <= h < 23 else "Hello"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _when(r: dict[str, Any], now: datetime) -> str:
    due = datetime.strptime(r["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
    return describe(due, r.get("repeat"), now.astimezone())


def build_brief(agent: Any, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"greeting": greeting(now), "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}

    # reminders
    due, today, later = [], [], []
    if agent.config.reminders.enabled:
        rs = agent.reminders
        due = rs.due(now)
        today = rs.today(now)
        day = now.astimezone().date()
        horizon = now + timedelta(days=7)
        later = [r for r in rs.list("upcoming", 200, now)
                 if datetime.strptime(r["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone().date() != day
                 and datetime.strptime(r["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) <= horizon][:5]
    for group in (due, today, later):
        for r in group:
            r["when"] = _when(r, now)
    out["due"], out["today"], out["later"] = due, today, later

    # things waiting for a yes (only if the action layer is already running: asking must not start it)
    waiting = 0
    stack = getattr(agent, "_actions", None)
    if stack is not None:
        waiting = len(stack.broker.list("pending"))
    out["waiting_approvals"] = waiting

    # what Dumbo did for the user in the last day (code-written memory lines only)
    recent: list[str] = []
    cutoff = now - timedelta(hours=24)
    for m in agent.memory.list_items("episodic", limit=30):
        try:
            t = datetime.fromisoformat(m.created_at.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if t >= cutoff and m.content.startswith("Dumbo did this for the user:"):
            recent.append(m.content.split(":", 1)[1].strip())
        if len(recent) >= 5:
            break
    out["recent_actions"] = recent

    # one plain sentence on top
    bits = []
    if due:
        bits.append(f"{_plural(len(due), 'reminder')} {'is' if len(due) == 1 else 'are'} due now")
    if today:
        bits.append(f"{_plural(len(today), 'more')} later today")
    if waiting:
        bits.append(f"{_plural(waiting, 'task')} waiting for your OK")
    text = ", ".join(bits) + "."
    out["summary"] = text[0].upper() + text[1:] if bits else "Nothing is due and nothing is waiting for you."
    return out
