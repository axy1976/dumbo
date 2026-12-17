"""Safety guard for autonomous actions.

Evaluates risk levels and enforces user confirmation policies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class RiskLevel(str, Enum):
    LOW = "low"          # Read-only, auto-execute
    MEDIUM = "medium"    # Write actions, confirm once per session
    HIGH = "high"        # Destructive/system changes, confirm every time
    CRITICAL = "critical"  # Security/money/passwords, require explicit approval


@dataclass
class ActionDecision:
    action: str
    risk_level: RiskLevel
    allowed: bool
    requires_confirmation: bool
    reason: str
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class SafetyGuard:
    def __init__(
        self,
        risk_tolerance: str = "medium",
        confirmation_history: dict[str, bool] | None = None,
        audit_log_path: str | None = None,
    ) -> None:
        self.risk_tolerance = risk_tolerance
        self.confirmation_history = confirmation_history or {}
        self.audit_log_path = Path(audit_log_path) if audit_log_path else None
        if self.audit_log_path:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)

    def assess(
        self,
        action: str,
        risk_level: RiskLevel,
        context: dict[str, Any] | None = None,
    ) -> ActionDecision:
        """Decide whether an action can proceed."""

        context = context or {}
        requires_confirmation = False
        allowed = True
        reason = ""

        # Critical always requires explicit approval
        if risk_level == RiskLevel.CRITICAL:
            requires_confirmation = True
            allowed = context.get("explicit_approval", False)
            reason = "Critical action requires explicit user approval"
            if not allowed:
                return ActionDecision(
                    action=action,
                    risk_level=risk_level,
                    allowed=False,
                    requires_confirmation=True,
                    reason=reason,
                )

        # High risk always requires confirmation
        if risk_level == RiskLevel.HIGH:
            requires_confirmation = True
            if not context.get("confirmed", False):
                return ActionDecision(
                    action=action,
                    risk_level=risk_level,
                    allowed=False,
                    requires_confirmation=True,
                    reason="High-risk action requires confirmation",
                )

        # Medium risk: confirm once per session per action type
        if risk_level == RiskLevel.MEDIUM:
            if self.risk_tolerance in {"low", "medium"}:
                requires_confirmation = True
                if not self.confirmation_history.get(action, False):
                    return ActionDecision(
                        action=action,
                        risk_level=risk_level,
                        allowed=False,
                        requires_confirmation=True,
                        reason=f"Medium-risk action '{action}' needs one-time confirmation",
                    )

        # Low risk: auto-execute
        if risk_level == RiskLevel.LOW:
            allowed = True
            reason = "Low-risk action auto-approved"

        self._audit(action, risk_level, allowed, reason)
        return ActionDecision(
            action=action,
            risk_level=risk_level,
            allowed=allowed,
            requires_confirmation=requires_confirmation,
            reason=reason,
        )

    def record_confirmation(self, action: str, confirmed: bool) -> None:
        """Record user confirmation for an action type (session memory)."""
        self.confirmation_history[action] = confirmed

    def _audit(
        self,
        action: str,
        risk_level: RiskLevel,
        allowed: bool,
        reason: str,
    ) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "risk_level": risk_level.value,
            "allowed": allowed,
            "reason": reason,
        }
        if self.audit_log_path:
            import json
            with open(self.audit_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        else:
            print(f"[AUDIT] {entry}")
