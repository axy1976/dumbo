"""Approval broker — the only way a human "yes" becomes permission to act.

The old flow let the *caller* send ``confirmed: true`` / ``explicit_approval: true`` in the
request that also asked for the action — i.e. whoever could ask could approve. Here:

* an approval is a **server-held record** created by the policy layer when a call needs one;
* only the dedicated decision path (``decide``, reached from the UI's approve/deny endpoint)
  can mark it approved — nothing in a chat message, goal, tool result or request body can;
* it is **bound** to the exact tool and the exact (normalised) parameters — a hash of both —
  so approving "open Calculator" cannot be spent on "open Terminal";
* it is **single-use** (``consume`` flips it to ``consumed`` atomically) and **expires**;
* the text shown to the human is produced by code from the validated parameters, never
  from model-written prose.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from dumbo.actions.audit import AuditLog, clip_params

PENDING, APPROVED, DENIED, CONSUMED, EXPIRED = "pending", "approved", "denied", "consumed", "expired"


def params_fingerprint(tool: str, params: dict[str, Any]) -> str:
    blob = json.dumps({"tool": tool, "params": params}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class Approval:
    id: str
    tool: str
    params: dict[str, Any]
    fingerprint: str
    summary: str
    risk: str
    reason: str
    run_id: str | None
    created: float
    expires: float
    status: str = PENDING
    decided: float | None = None
    tainted: bool = False
    _grant_expires: float | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("_grant_expires", None)
        d.pop("fingerprint", None)
        d["params"] = clip_params(self.params)
        return d


class ApprovalBroker:
    def __init__(
        self,
        audit: AuditLog | None = None,
        *,
        pending_ttl: float = 600.0,
        grant_ttl: float = 300.0,
        max_pending: int = 50,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.audit = audit
        self.pending_ttl = pending_ttl
        self.grant_ttl = grant_ttl
        self.max_pending = max_pending
        self._clock = clock
        self._items: dict[str, Approval] = {}
        self._lock = threading.RLock()

    # ── creation ────────────────────────────────────────────────────
    def request(
        self,
        tool: str,
        params: dict[str, Any],
        *,
        summary: str,
        risk: str,
        reason: str = "",
        run_id: str | None = None,
        tainted: bool = False,
    ) -> Approval:
        fp = params_fingerprint(tool, params)
        with self._lock:
            self._sweep()
            for a in self._items.values():  # idempotent: re-asking for the same thing in the same run
                if a.status == PENDING and a.fingerprint == fp and a.run_id == run_id:
                    return a
            if sum(1 for a in self._items.values() if a.status == PENDING) >= self.max_pending:
                raise RuntimeError("too many pending approvals; decide or clear some first")
            now = self._clock()
            a = Approval(id="apr_" + secrets.token_urlsafe(9), tool=tool, params=dict(params),
                         fingerprint=fp, summary=summary, risk=risk, reason=reason, run_id=run_id,
                         created=now, expires=now + self.pending_ttl, tainted=tainted)
            self._items[a.id] = a
        self._log("approval.requested", a)
        return a

    # ── the human's decision ───────────────────────────────────────
    def decide(self, approval_id: str, approve: bool, decided_by: str = "ui") -> Approval:
        with self._lock:
            self._sweep()
            a = self._items.get(approval_id)
            if a is None:
                raise KeyError(approval_id)
            if a.status != PENDING:
                raise ValueError(f"approval is already {a.status}")
            now = self._clock()
            a.decided = now
            if approve:
                a.status = APPROVED
                a._grant_expires = now + self.grant_ttl
            else:
                a.status = DENIED
        self._log("approval.approved" if approve else "approval.denied", a, decided_by=decided_by)
        return a

    # ── spending an approval ───────────────────────────────────────
    def consume(self, approval_id: str | None, tool: str, params: dict[str, Any]) -> bool:
        """True only if ``approval_id`` is an unexpired, approved, unspent approval for exactly
        this tool and these parameters. Spending is atomic: a second call returns False."""
        if not approval_id:
            return False
        fp = params_fingerprint(tool, params)
        with self._lock:
            self._sweep()
            a = self._items.get(approval_id)
            if a is None or a.status != APPROVED or a.fingerprint != fp:
                ok = False
            else:
                a.status = CONSUMED
                ok = True
        if ok:
            self._log("approval.consumed", a)  # type: ignore[arg-type]
        else:
            self._log_raw("approval.rejected", approval_id=approval_id, tool=tool)
        return ok

    # ── queries ────────────────────────────────────────────────────
    def get(self, approval_id: str) -> Approval | None:
        with self._lock:
            self._sweep()
            return self._items.get(approval_id)

    def list(self, status: str | None = None) -> list[Approval]:
        with self._lock:
            self._sweep()
            items = sorted(self._items.values(), key=lambda a: a.created, reverse=True)
            return [a for a in items if status is None or a.status == status]

    def cancel_run(self, run_id: str) -> int:
        """Withdraw everything still pending for a finished/abandoned run."""
        n = 0
        with self._lock:
            for a in self._items.values():
                if a.run_id == run_id and a.status in (PENDING, APPROVED):
                    a.status, n = EXPIRED, n + 1
        return n

    # ── internals ──────────────────────────────────────────────────
    def _sweep(self) -> None:
        now = self._clock()
        for a in list(self._items.values()):
            if a.status == PENDING and now >= a.expires:
                a.status = EXPIRED
            elif a.status == APPROVED and a._grant_expires is not None and now >= a._grant_expires:
                a.status = EXPIRED
        if len(self._items) > 500:  # keep memory bounded; settled items are only history
            for k in [k for k, a in sorted(self._items.items(), key=lambda kv: kv[1].created)
                      if a.status in (CONSUMED, DENIED, EXPIRED)][: len(self._items) - 400]:
                del self._items[k]

    def _log(self, event: str, a: Approval, **extra: Any) -> None:
        self._log_raw(event, approval_id=a.id, tool=a.tool, risk=a.risk, params=clip_params(a.params),
                      run_id=a.run_id, **extra)

    def _log_raw(self, event: str, **data: Any) -> None:
        if self.audit is not None:
            self.audit.append(event, **data)
