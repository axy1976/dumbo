"""Safety guard for autonomous agent actions.

Extends the device-control SafetyGuard with autonomous-specific rules.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from dumbo_device.safety import RiskLevel


@dataclass
class ExecutionContext:
    user_confirmed: bool = False
    explicit_approval: bool = False
    dry_run: bool = False
    session_id: str | None = None
    risk_tolerance: str = "medium"


class AutonomousSafetyGuard:
    """Evaluates risk for autonomous agent steps."""

    def __init__(
        self,
        risk_tolerance: str = "medium",
        confirmation_history: dict[str, bool] | None = None,
    ) -> None:
        self.risk_tolerance = risk_tolerance
        self.confirmation_history = confirmation_history or {}

    def assess_step(self, step) -> dict[str, Any]:
        """Return a decision dict for a task step."""

        risk = RiskLevel(step.risk_level)

        if risk == RiskLevel.CRITICAL:
            return {
                "allowed": self.explicit_approval or False,
                "requires_confirmation": True,
                "reason": "Critical action requires explicit user approval",
                "risk_level": "critical",
            }

        if risk == RiskLevel.HIGH:
            if not self.user_confirmed:
                return {
                    "allowed": False,
                    "requires_confirmation": True,
                    "reason": "High-risk action requires confirmation",
                    "risk_level": "high",
                }

        if risk == RiskLevel.MEDIUM:
            if not self.confirmation_history.get(step.id, False):
                return {
                    "allowed": False,
                    "requires_confirmation": True,
                    "reason": "Medium-risk action needs confirmation",
                    "risk_level": "medium",
                }

        return {
            "allowed": True,
            "requires_confirmation": False,
            "reason": "Auto-approved",
            "risk_level": risk.value,
        }

    def record_confirmation(self, step_id: str, confirmed: bool) -> None:
        self.confirmation_history[step_id] = confirmed
