"""Tamper-evident audit log.

One JSON object per line. Each entry carries the hash of the previous entry, so editing
or deleting an entry in the middle breaks the chain and :meth:`AuditLog.verify` reports
where. This is *tamper-evident*, not tamper-proof: someone with write access can still
truncate the tail or rebuild the whole chain. The point is to make silent edits visible
and to give the owner a trustworthy record of what Dumbo did and what it was allowed to do.

What is logged: the *decision* (tool, risk, allow/ask/deny, which rule), a short
rendering of the parameters (each value clipped), and the *size/status* of a result —
never the content of files or messages it read.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
VALUE_CLIP = 200


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def clip_params(params: Any, limit: int = VALUE_CLIP) -> Any:
    """Shallow-clip long string values so the log stays small and doesn't hold file contents."""
    if isinstance(params, dict):
        return {k: clip_params(v, limit) for k, v in params.items()}
    if isinstance(params, (list, tuple)):
        return [clip_params(v, limit) for v in params[:20]]
    if isinstance(params, str) and len(params) > limit:
        return params[:limit] + f"…(+{len(params) - limit} chars)"
    return params


class AuditLog:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq, self._last = self._tail()

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS
        last_line = ""
        with open(self.path, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            chunk = b""
            while pos > 0:  # read backwards until we hold the last full line
                step = min(4096, pos)
                pos -= step
                f.seek(pos)
                chunk = f.read(step) + chunk
                lines = chunk.rstrip(b"\n").split(b"\n")
                if len(lines) > 1 or pos == 0:
                    last_line = lines[-1].decode("utf-8", "replace")
                    break
        try:
            entry = json.loads(last_line)
            return int(entry["seq"]), str(entry["hash"])
        except (ValueError, KeyError, TypeError):
            # A damaged tail must not let new entries silently extend a broken chain.
            return 0, GENESIS

    def append(self, event: str, **data: Any) -> dict[str, Any]:
        with self._lock:
            entry = {
                "seq": self._seq + 1,
                "ts": round(time.time(), 3),
                "event": event,
                "data": data,
                "prev": self._last,
            }
            entry["hash"] = hashlib.sha256((self._last + _canonical(entry)).encode()).hexdigest()
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (_canonical(entry) + "\n").encode("utf-8"))
            finally:
                os.close(fd)
            self._seq, self._last = entry["seq"], entry["hash"]
            return entry

    def verify(self) -> dict[str, Any]:
        """Re-walk the whole chain. Returns ``{ok, entries, first_bad_seq, reason}``."""
        if not self.path.exists():
            return {"ok": True, "entries": 0, "first_bad_seq": None, "reason": None}
        prev, seq, n = GENESIS, 0, 0
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                n += 1
                try:
                    entry = json.loads(line)
                    claimed = entry.pop("hash")
                except (ValueError, KeyError, AttributeError):
                    return {"ok": False, "entries": n, "first_bad_seq": seq + 1, "reason": "unreadable entry"}
                if entry.get("seq") != seq + 1:
                    return {"ok": False, "entries": n, "first_bad_seq": entry.get("seq"),
                            "reason": "sequence gap (an entry was removed or reordered)"}
                if entry.get("prev") != prev:
                    return {"ok": False, "entries": n, "first_bad_seq": entry["seq"],
                            "reason": "chain link broken"}
                expect = hashlib.sha256((prev + _canonical(entry)).encode()).hexdigest()
                if expect != claimed:
                    return {"ok": False, "entries": n, "first_bad_seq": entry["seq"],
                            "reason": "entry content was modified"}
                prev, seq = claimed, entry["seq"]
        return {"ok": True, "entries": n, "first_bad_seq": None, "reason": None}

    def tail(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self._lock, open(self.path, encoding="utf-8") as f:
            lines = f.readlines()[-max(1, min(limit, 1000)):]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out
