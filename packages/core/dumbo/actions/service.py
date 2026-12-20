"""ActionService — the single choke point every tool call passes through.

    raw args ─► validate/normalise ─► policy ─► (approval?) ─► run ─► audit

Nothing else in Dumbo executes a tool. The decision to run comes only from policy
(``allow``) or from the broker consuming a human-granted approval bound to exactly this
tool and these arguments.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from dumbo.actions.approvals import Approval, ApprovalBroker
from dumbo.actions.audit import AuditLog, clip_params
from dumbo.actions.policy import Decision, Effect, PolicyEngine
from dumbo.actions.registry import Tool, ToolInputError, ToolRegistry, ToolResult

log = logging.getLogger("dumbo.actions")

OK, ERROR, NEEDS_APPROVAL, DENIED, INVALID, UNKNOWN = (
    "ok", "error", "needs_approval", "denied", "invalid", "unknown_tool")


@dataclass
class Outcome:
    status: str
    tool: str
    params: dict[str, Any]
    message: str = ""
    result: ToolResult | None = None
    approval: Approval | None = None
    decision: Decision | None = None
    untrusted: bool = False

    @property
    def ok(self) -> bool:
        return self.status == OK


class ActionService:
    def __init__(self, registry: ToolRegistry, policy: PolicyEngine, broker: ApprovalBroker, audit: AuditLog) -> None:
        self.registry = registry
        self.policy = policy
        self.broker = broker
        self.audit = audit

    def set_policy(self, policy: PolicyEngine) -> None:
        self.policy = policy

    def execute(
        self,
        name: str,
        params: Any,
        *,
        run_id: str | None = None,
        source: str = "model",
        tainted: bool = False,
        approval_id: str | None = None,
        dry_run: bool = False,
    ) -> Outcome:
        tool = self.registry.get(name) if isinstance(name, str) else None
        if tool is None:
            self.audit.append("tool.unknown", tool=str(name)[:80], run_id=run_id, source=source)
            return Outcome(UNKNOWN, str(name)[:80], {}, "There is no such tool.")

        try:
            prepared = tool.prepare(params)
        except ToolInputError as exc:
            self.audit.append("tool.invalid", tool=tool.name, run_id=run_id, error=str(exc)[:200])
            return Outcome(INVALID, tool.name, params if isinstance(params, dict) else {}, str(exc))

        decision = self.policy.decide(tool=tool.name, risk=tool.risk, domain=tool.domain, params=prepared,
                                      source=source, tainted=tainted, server=tool.server)
        base = dict(tool=tool.name, risk=tool.risk, params=clip_params(prepared), run_id=run_id,
                    decision=decision.effect.value, rule=decision.rule, tainted=tainted)

        if decision.effect is Effect.DENY:
            self.audit.append("tool.denied", **base, reason=decision.reason)
            return Outcome(DENIED, tool.name, prepared, decision.reason, decision=decision)

        if decision.effect is Effect.ASK:
            if not self.broker.consume(approval_id, tool.name, prepared):
                if dry_run:
                    return Outcome(NEEDS_APPROVAL, tool.name, prepared, decision.reason, decision=decision)
                approval = self.broker.request(
                    tool.name, prepared, summary=tool.summarize(prepared), risk=tool.risk,
                    reason=decision.reason, run_id=run_id, tainted=decision.tainted or tainted)
                self.audit.append("tool.needs_approval", **base, approval_id=approval.id)
                return Outcome(NEEDS_APPROVAL, tool.name, prepared, decision.reason,
                               approval=approval, decision=decision)
            base["approval_id"] = approval_id

        if dry_run:
            return Outcome(OK, tool.name, prepared, "dry run — not executed", decision=decision)

        try:
            res = tool.handler(prepared)
            result = res if isinstance(res, ToolResult) else ToolResult.success(str(res))
        except ToolInputError as exc:
            result = ToolResult.failure(str(exc))
        except Exception as exc:  # noqa: BLE001 — a tool must never take the sidecar down
            log.exception("tool %s crashed", tool.name)
            result = ToolResult.failure(f"{type(exc).__name__}: {exc}")
        self.audit.append("tool.executed", **base, ok=result.ok, output_chars=len(result.output),
                          error=(result.error or "")[:200] or None)
        return Outcome(OK if result.ok else ERROR, tool.name, prepared,
                       result.error or "", result=result, decision=decision,
                       untrusted=tool.untrusted_output)
