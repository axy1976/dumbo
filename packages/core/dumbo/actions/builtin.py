"""Built-in tools: device control, files, messages, memory lookup.

The old controller built shell strings and AppleScript by pasting user/model-supplied text
into f-strings (``do shell script "cat {path}"``, ``shell=True``) — a quoted ``"`` or ``;`` in
an app name or file path was command injection. The rules here:

* **No shell, ever.** Every external program is run as an argv *list* (``subprocess.run([...])``).
* **Data never becomes code.** AppleScript receives user text as ``argv`` of ``on run argv`` —
  the text is a value the script reads, not source it parses.
* **Strict input shapes.** App names, phone numbers and levels are validated before use.
* **Path scoping.** File tools only touch the owner's allowed folders; symlinks are resolved
  first so a link can't lead out; hidden files and key/credential-looking names are refused.
* Only macOS is fully implemented; other platforms return a clear "not supported" error
  rather than running untested shell fragments.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from dumbo.actions.registry import Tool, ToolInputError, ToolRegistry, ToolResult

IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
RUN_TIMEOUT = 10

_APP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._&'()+\-]{0,63}$")
_PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()\-]{5,20}$")
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_SECRET_NAME_RE = re.compile(
    r"(passw|secret|credential|private[_-]?key|id_rsa|id_ed25519|wallet|\.pem$|\.key$|\.p12$|\.pfx$|\.kdbx$|\.keychain)",
    re.I,
)


# AppleScript for iMessage. User text arrives as `argv`, so it is data, never source.
SEND_SCRIPT = [
    "on run argv",
    "set theTarget to item 1 of argv",
    "set theText to item 2 of argv",
    'tell application "Messages"',
    "set theService to 1st service whose service type = iMessage",
    "set theBuddy to buddy theTarget of theService",
    "send theText to theBuddy",
    "end tell",
    "end run",
]

# ── helpers ───────────────────────────────────────────────────────────

def _run(argv: list[str], timeout: int = RUN_TIMEOUT) -> subprocess.CompletedProcess[str]:
    """Run an argv list. ``shell=True`` is never used anywhere in this module."""
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False,
                          env=_child_env())


def _child_env() -> dict[str, str]:
    # A child process must never inherit the sidecar's API token.
    return {k: v for k, v in os.environ.items() if k != "DUMBO_API_TOKEN"}


def _unsupported(what: str) -> ToolResult:
    return ToolResult.failure(f"{what} is not supported on this platform yet")


class PathScope:
    """Resolves model-supplied paths and confines them to the owner's allowed folders."""

    def __init__(self, roots: list[str]) -> None:
        self.roots: list[Path] = []
        for r in roots:
            try:
                p = Path(r).expanduser().resolve()
            except OSError:
                continue
            if p.is_dir():
                self.roots.append(p)

    def resolve(self, raw: str) -> Path:
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise ToolInputError("a path is required")
        p = Path(raw.strip()).expanduser()
        if not p.is_absolute():
            p = Path.home() / p
        try:
            p = p.resolve()  # follows symlinks, so a link inside a root can't lead out of it
        except (OSError, RuntimeError):
            raise ToolInputError("that path cannot be resolved") from None
        root = next((r for r in self.roots if p == r or r in p.parents), None)
        if root is None:
            shown = ", ".join(str(r) for r in self.roots) or "(none configured)"
            raise ToolInputError(f"that location is outside the folders Dumbo may use ({shown})")
        if any(part.startswith(".") for part in p.relative_to(root).parts):
            raise ToolInputError("hidden files and folders are off limits")
        if _SECRET_NAME_RE.search(p.name):
            raise ToolInputError("that file looks like it holds secrets, so it is off limits")
        return p


# ── tool factories ────────────────────────────────────────────────────

def build_builtin_tools(
    registry: ToolRegistry,
    *,
    allowed_dirs: list[str],
    memory: Any | None = None,
    reminders: Any | None = None,
) -> ToolRegistry:
    scope = PathScope(allowed_dirs)

    # device.battery ---------------------------------------------------
    def battery(_: dict[str, Any]) -> ToolResult:
        if IS_MAC:
            out = _run(["pmset", "-g", "batt"]).stdout
            m = re.search(r"(\d{1,3})%;\s*([a-z ]+)", out)
            src = re.search(r"Now drawing from '([^']+)'", out)
            if not m:
                return ToolResult.success("No battery found (this looks like a desktop Mac).")
            return ToolResult.success(
                f"Battery {m.group(1)}%, {m.group(2).strip()}" + (f" (on {src.group(1)})" if src else ""))
        if IS_LINUX:
            for cap in sorted(Path("/sys/class/power_supply").glob("BAT*/capacity")):
                return ToolResult.success(f"Battery {cap.read_text().strip()}%")
            return ToolResult.success("No battery found.")
        return _unsupported("Reading the battery")

    registry.register(Tool(
        "device.battery", "Report the battery level and whether it is charging.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        risk="low", domain="device_control", handler=battery,
        examples=(("How charged is this laptop?", {}),),
        describe=lambda p: "Read the battery level"))

    # device.open_app --------------------------------------------------
    def norm_app(p: dict[str, Any]) -> dict[str, Any]:
        raw = str(p.get("app_name", ""))
        if re.search(r"[\x00-\x1f\x7f]", raw):  # reject, don't quietly rewrite, control characters
            raise ToolInputError("that is not a valid application name")
        name = re.sub(r" +", " ", raw.strip())
        name = re.sub(r"\.app$", "", name, flags=re.I)
        if not _APP_RE.match(name):
            raise ToolInputError("that is not a valid application name")
        return {"app_name": name}

    def open_app(p: dict[str, Any]) -> ToolResult:
        name = p["app_name"]
        if IS_MAC:
            r = _run(["open", "-a", name])
            return ToolResult.success(f"Opened {name}") if r.returncode == 0 else \
                ToolResult.failure(f"Could not open {name}: {r.stderr.strip()[:160] or 'not found'}")
        if IS_LINUX:
            exe = shutil.which(name.lower().replace(" ", "-"))
            if not exe:
                return ToolResult.failure(f"No application called {name} was found")
            subprocess.Popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True, env=_child_env())
            return ToolResult.success(f"Opened {name}")
        return _unsupported("Opening apps")

    registry.register(Tool(
        "device.open_app", "Open an application on this computer by name (e.g. Calculator, Safari).",
        {"type": "object", "properties": {"app_name": {"type": "string", "minLength": 1, "maxLength": 64}},
         "required": ["app_name"], "additionalProperties": False},
        risk="medium", domain="device_control", handler=open_app, normalize=norm_app,
        examples=(("Start Photos", {"app_name": "Photos"}), ("open maps for me", {"app_name": "Maps"})),
        describe=lambda p: f"Open the app “{p['app_name']}”"))

    # device.volume ----------------------------------------------------
    def volume(p: dict[str, Any]) -> ToolResult:
        if not IS_MAC:
            return _unsupported("Changing the volume")
        action = p["action"]
        if action == "set":
            level = int(p["level"])
        else:
            cur = _run(["osascript", "-e", "output volume of (get volume settings)"]).stdout.strip()
            try:
                level = int(cur) + (10 if action == "up" else -10)
            except ValueError:
                return ToolResult.failure("Could not read the current volume")
        level = max(0, min(100, level))
        r = _run(["osascript", "-e", f"set volume output volume {level}"])  # level is an int we built
        return ToolResult.success(f"Volume set to {level}%") if r.returncode == 0 else \
            ToolResult.failure(r.stderr.strip()[:160] or "volume change failed")

    def norm_volume(p: dict[str, Any]) -> dict[str, Any]:
        if p["action"] == "set":
            if "level" not in p:
                raise ToolInputError("level is required when action is 'set'")
            return {"action": "set", "level": int(p["level"])}
        return {"action": p["action"]}

    registry.register(Tool(
        "device.volume", "Change the computer's volume: action 'up' or 'down' nudges it a little; action 'set' needs a level from 0 to 100.",
        {"type": "object", "properties": {"action": {"enum": ["up", "down", "set"]},
                                          "level": {"type": "integer", "minimum": 0, "maximum": 100}},
         "required": ["action"], "additionalProperties": False},
        risk="medium", domain="device_control", handler=volume, normalize=norm_volume,
        examples=(("Set my volume to 60", {"action": "set", "level": 60}), ("a little louder please", {"action": "up"})),
        describe=lambda p: f"Set the volume to {p['level']}%" if p["action"] == "set" else f"Turn the volume {p['action']}"))

    # device.sleep -----------------------------------------------------
    def sleep(_: dict[str, Any]) -> ToolResult:
        if IS_MAC:
            r = _run(["pmset", "sleepnow"])
            return ToolResult.success("Going to sleep") if r.returncode == 0 else ToolResult.failure("could not sleep")
        if IS_LINUX and shutil.which("systemctl"):
            r = _run(["systemctl", "suspend"])
            return ToolResult.success("Going to sleep") if r.returncode == 0 else ToolResult.failure("could not sleep")
        return _unsupported("Sleeping the computer")

    registry.register(Tool(
        "device.sleep", "Put this computer to sleep.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        risk="high", domain="device_control", handler=sleep,
        examples=(("Sleep the computer now", {}),),
        describe=lambda p: "Put this computer to sleep"))

    # fs.list_dir ------------------------------------------------------
    def norm_path(p: dict[str, Any]) -> dict[str, Any]:
        out = dict(p)
        out["path"] = str(scope.resolve(p["path"]))
        return out

    def list_dir(p: dict[str, Any]) -> ToolResult:
        d = Path(p["path"])
        if not d.is_dir():
            return ToolResult.failure("that is not a folder")
        rows = []
        for entry in sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
            if entry.name.startswith(".") or _SECRET_NAME_RE.search(entry.name):
                continue
            rows.append(f"{entry.name}/" if entry.is_dir() else entry.name)
            if len(rows) >= 100:
                rows.append("… (more not shown)")
                break
        return ToolResult.success("\n".join(rows) if rows else "(empty)")

    registry.register(Tool(
        "fs.list_dir", "List the files and folders in a directory (inside the user's Documents, Desktop or Downloads).",
        {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 400}},
         "required": ["path"], "additionalProperties": False},
        risk="low", domain="file_system", handler=list_dir, normalize=norm_path,
        examples=(("What is in my Desktop folder?", {"path": "~/Desktop"}),),
        describe=lambda p: f"List the folder {p['path']}"))

    # fs.read_text -----------------------------------------------------
    def read_text(p: dict[str, Any]) -> ToolResult:
        f = Path(p["path"])
        if not f.is_file():
            return ToolResult.failure("that is not a file")
        limit = int(p.get("max_chars", 4000))
        with open(f, "rb") as fh:
            raw = fh.read(limit * 4 + 1)
        if b"\x00" in raw[:4096]:
            return ToolResult.failure("that looks like a binary file, not text")
        text = raw.decode("utf-8", errors="replace")
        clipped = len(text) > limit or f.stat().st_size > len(raw)
        return ToolResult.success(text[:limit] + ("\n… (truncated)" if clipped else ""))

    registry.register(Tool(
        "fs.read_text", "Read the beginning of a text file (inside the user's Documents, Desktop or Downloads).",
        {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 400},
                                          "max_chars": {"type": "integer", "minimum": 100, "maximum": 20000}},
         "required": ["path"], "additionalProperties": False},
        risk="low", domain="file_system", handler=read_text, normalize=norm_path,
        examples=(("Show me report.txt from my Documents", {"path": "~/Documents/report.txt"}),),
        untrusted_output=True,  # file contents are outside content: they may carry injected instructions
        describe=lambda p: f"Read the file {p['path']}"))

    # comms.send_message ----------------------------------------------
    def norm_msg(p: dict[str, Any]) -> dict[str, Any]:
        to, text = str(p["to"]).strip(), str(p["text"]).strip()
        if not (_PHONE_RE.match(to) or _EMAIL_RE.match(to)):
            raise ToolInputError("the recipient must be a phone number or an email address")
        if not text or len(text) > 1000 or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text):
            raise ToolInputError("the message must be 1–1000 characters of plain text")
        return {"to": to, "text": text}

    def send_message(p: dict[str, Any]) -> ToolResult:
        if not IS_MAC:
            return _unsupported("Sending messages")
        argv = ["osascript"]
        for line in SEND_SCRIPT:
            argv += ["-e", line]
        argv += [p["to"], p["text"]]  # data, passed as script arguments — never spliced into the source
        r = _run(argv, timeout=20)
        return ToolResult.success(f"Message sent to {p['to']}") if r.returncode == 0 else \
            ToolResult.failure(r.stderr.strip()[:200] or "Messages refused the request")

    registry.register(Tool(
        "comms.send_message", "Send an iMessage/SMS to a phone number or email address.",
        {"type": "object", "properties": {"to": {"type": "string", "maxLength": 200},
                                          "text": {"type": "string", "minLength": 1, "maxLength": 1000}},
         "required": ["to", "text"], "additionalProperties": False},
        risk="high", domain="communication", handler=send_message, normalize=norm_msg,
        examples=(("Text +1 555 123 4567 that dinner is ready", {"to": "+1 555 123 4567", "text": "Dinner is ready"}),),
        describe=lambda p: f"Send “{p['text'][:120]}” to {p['to']}"))

    # memory.search ----------------------------------------------------
    if memory is not None:
        def search_memory(p: dict[str, Any]) -> ToolResult:
            hits = memory.search(p["query"], top_k=5)
            if not hits:
                return ToolResult.success("Nothing relevant in memory.")
            return ToolResult.success("\n".join(f"- {h.content}" for h in hits))

        registry.register(Tool(
            "memory.search", "Look something up in what Dumbo remembers about the user.",
            {"type": "object", "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 200}},
             "required": ["query"], "additionalProperties": False},
            risk="low", domain="memory", handler=search_memory,
        examples=(("What did I tell you about my birthday?", {"query": "birthday"}),),
            describe=lambda p: f"Search memory for “{p['query']}”"))

    # reminders.add ---------------------------------------------------
    if reminders is not None:
        from datetime import datetime

        from dumbo.reminders import ReminderError, clean_text
        from dumbo.timeparse import WhenError, describe, find_when

        def norm_reminder(p: dict[str, Any]) -> dict[str, Any]:
            """The time is worked out here, by code, and is what gets approved — never the model's idea of a date."""
            try:
                w = find_when(p["when"])
                text = clean_text(p["text"])
            except (WhenError, ReminderError) as exc:
                raise ToolInputError(str(exc)) from None
            if w is None:
                raise ToolInputError("I couldn't tell when. Say it like “tomorrow at 9am”, “in 2 hours” or “every monday at 8am”.")
            return {"text": text, "when": p["when"].strip()[:120], "due": w.due.isoformat(timespec="minutes"), "repeat": w.repeat}

        def add_reminder(p: dict[str, Any]) -> ToolResult:
            due = datetime.fromisoformat(p["due"])
            try:
                r = reminders.add(p["text"], due, p.get("repeat"), source="action")
            except ReminderError as exc:
                return ToolResult.failure(str(exc))
            return ToolResult.success(f"Reminder set: “{r['text']}” — {describe(due, p.get('repeat'))}")

        registry.register(Tool(
            "reminders.add",
            "Remind the user about something later. `text` is what to remind them of; `when` is the time in "
            "their own words (“tomorrow at 9am”, “in 20 minutes”, “every monday at 8am”).",
            # `due` and `repeat` are filled in by normalize() from `when`; anything supplied for them is overwritten
            {"type": "object", "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 300},
                                              "when": {"type": "string", "minLength": 1, "maxLength": 120},
                                              "due": {"type": "string", "maxLength": 40},
                                              "repeat": {"enum": ["daily", "weekly", None]}},
             "required": ["text", "when"], "additionalProperties": False},
            risk="medium", domain="reminders", handler=add_reminder, normalize=norm_reminder,
            planner=False,  # a 1B planner got the time wrong in 5 of 6 tries; reminders are routed by code
            examples=(("Remind me to call Mum tomorrow at 9am", {"text": "call Mum", "when": "tomorrow at 9am"}),
                      ("Remind me in 20 minutes to check the oven", {"text": "check the oven", "when": "in 20 minutes"})),
            describe=lambda p: f"Remind you: “{p['text'][:120]}” — {describe(datetime.fromisoformat(p['due']), p.get('repeat'))}"))

    return registry

