"""Dumbo's action layer: what Dumbo may *do*, under whose permission.

    ToolRegistry  — the closed set of tools; risk is declared in code
    PolicyEngine  — allow / ask / deny, strictest-rule-wins, fail closed
    ApprovalBroker— server-held, tool+params-bound, expiring, single-use human approvals
    AuditLog      — hash-chained record of every proposal, decision and result
    ActionService — the one choke point that runs a tool
    ActionLoop    — constrained-JSON planner that proposes tool calls, one step at a time

See docs/PLAN.md (P2) and BUILD_LOG Entry 23 for the design and what it replaced.
"""

from dumbo.actions.approvals import Approval, ApprovalBroker
from dumbo.actions.audit import AuditLog
from dumbo.actions.builtin import build_builtin_tools
from dumbo.actions.loop import ActionLoop, Run, Step
from dumbo.actions.policy import Decision, Effect, PolicyEngine, PolicyError
from dumbo.actions.registry import Tool, ToolInputError, ToolRegistry, ToolResult
from dumbo.actions.service import ActionService, Outcome

__all__ = [
    "ActionLoop", "ActionService", "Approval", "ApprovalBroker", "AuditLog", "Decision", "Effect",
    "Outcome", "PolicyEngine", "PolicyError", "Run", "Step", "Tool", "ToolInputError",
    "ToolRegistry", "ToolResult", "build_builtin_tools",
]
