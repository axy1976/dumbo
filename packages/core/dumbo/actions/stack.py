"""Assemble the whole action layer from a :class:`DumboConfig`."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dumbo.actions.approvals import ApprovalBroker
from dumbo.actions.audit import AuditLog
from dumbo.actions.builtin import build_builtin_tools
from dumbo.actions.loop import ActionLoop
from dumbo.actions.mcp_bridge import MCPBridge, load_specs
from dumbo.actions.policy import PolicyEngine
from dumbo.actions.registry import ToolRegistry
from dumbo.actions.service import ActionService
from dumbo.llm import BaseLLM


def reminder_router(goal: str) -> dict[str, Any] | None:
    """"Remind me to call Mum tomorrow at 9am" → the exact tool call, worked out by code.

    Returns ``None`` for anything that isn't a reminder request (the model plans as usual), a plain
    reply when it is one but can't be done as asked (no time, a time in the past…), or the call.
    """
    from dumbo.reminders import read_request

    req = read_request(goal)
    if req is None:
        return None
    if not req.ok:
        return {"tool": "finish", "say": req.say}
    return {"tool": "reminders.add", "args": {"text": req.text, "when": req.when.phrase}}


@dataclass
class ActionStack:
    registry: ToolRegistry
    policy: PolicyEngine
    broker: ApprovalBroker
    audit: AuditLog
    service: ActionService
    loop: ActionLoop
    policy_error: str | None = None
    mcp: MCPBridge | None = None
    mcp_error: str | None = None

    def close(self) -> None:
        if self.mcp is not None:
            self.mcp.stop()


def build_action_stack(config: Any, llm: BaseLLM, memory: Any | None = None, reminders: Any | None = None) -> ActionStack:
    """Wire registry, policy, approvals, audit, service and loop together.

    A policy file that fails validation is rejected as a whole; the built-in policy applies
    and ``policy_error`` says why, so the owner is never silently running a different policy
    from the one they wrote.
    """
    audit = AuditLog(config.data_dir / "audit.jsonl")
    policy, policy_error = PolicyEngine.load(config.actions.policy_path)
    if policy_error:
        audit.append("policy.rejected", error=policy_error[:300])
    broker = ApprovalBroker(audit)
    registry = ToolRegistry()
    # `memory` is deliberately NOT passed: chat already retrieves memories on every turn, and a
    # low-risk "search memory" tool became a magnet for any question the 1B planner saw
    # (BUILD_LOG Entry 23). Pass memory=memory to build_builtin_tools to opt in.
    build_builtin_tools(registry, allowed_dirs=config.actions.allowed_dirs, reminders=reminders)
    service = ActionService(registry, policy, broker, audit)
    roots = [str(Path(d).expanduser()) for d in config.actions.allowed_dirs if Path(d).expanduser().is_dir()]
    system = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux")
    context = f"This computer runs {system}." + (f" Folders the file tools may use: {', '.join(roots)}." if roots else "")
    router = reminder_router if reminders is not None else None
    loop = ActionLoop(llm, service, max_steps=config.actions.max_steps, context=context,
                      verify=config.actions.verify, router=router)
    specs, mcp_error = load_specs(config.actions.mcp_config)
    bridge = MCPBridge(registry, specs, audit) if specs else None
    if bridge is not None:
        bridge.start()  # connects in the background; tools appear in the registry as servers come up
    return ActionStack(registry, policy, broker, audit, service, loop, policy_error, bridge, mcp_error)
