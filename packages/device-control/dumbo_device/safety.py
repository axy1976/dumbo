"""Safety guard for autonomous actions.

Evaluates risk levels and enforces user confirmation policies.
Supports YAML-based policy rules (Agent Governance Toolkit patterns).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    yaml = None


class RiskLevel(str, Enum):
    LOW = "low"          # Read-only, auto-execute
    MEDIUM = "medium"    # Write actions, confirm once per session
    HIGH = "high"        # Destructive/system changes, confirm every time
    CRITICAL = "critical"  # Security/money/passwords, require explicit approval


class ActionDecision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


@dataclass
class PolicyRule:
    name: str
    condition: str  # Python expression evaluated against action context
    action: ActionDecision
    description: str


@dataclass
class SafetyPolicy:
    name: str
    default_action: ActionDecision
    rules: list[PolicyRule]
    session_auto_confirm: bool = True
    audit_enabled: bool = True
    audit_log_path: str | None = None

    @classmethod
    def from_yaml(cls, path: str | Path) -> "SafetyPolicy":
        """Load a safety policy from a YAML file."""
        if yaml is None:
            raise ImportError("PyYAML not installed. Run: pip install pyyaml")

        path = Path(path).expanduser()
        if not path.exists():
            return cls.default()

        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)

        rules = []
        for rule_data in data.get("rules", []):
            rules.append(PolicyRule(
                name=rule_data.get("name", ""),
                condition=rule_data.get("condition", ""),
                action=ActionDecision(rule_data.get("action", "require_approval")),
                description=rule_data.get("description", ""),
            ))

        session = data.get("session", {})
        audit = data.get("audit", {})

        return cls(
            name=data.get("name", "dumbo-policy"),
            default_action=ActionDecision(data.get("default_action", "require_approval")),
            rules=rules,
            session_auto_confirm=session.get("auto_confirm_session", True),
            audit_enabled=audit.get("enabled", True),
            audit_log_path=audit.get("log_path"),
        )

    @classmethod
    def default(cls) -> "SafetyPolicy":
        return cls(
            name="dumbo-default",
            default_action=ActionDecision.REQUIRE_APPROVAL,
            rules=[],
        )


@dataclass
class ActionDecisionResult:
    action: str
    risk_level: RiskLevel
    decision: ActionDecision
    allowed: bool
    requires_confirmation: bool
    reason: str
    rule_matched: str | None = None
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class SafetyGuard:
    def __init__(
        self,
        risk_tolerance: str = "medium",
        confirmation_history: dict[str, bool] | None = None,
        policy: SafetyPolicy | None = None,
        audit_log_path: str | None = None,
    ) -> None:
        self.risk_tolerance = risk_tolerance
        self.confirmation_history = confirmation_history or {}
        self.policy = policy or SafetyPolicy.default()
        self.audit_log_path = Path(audit_log_path) if audit_log_path else None
        if self.audit_log_path:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)

    def assess(
        self,
        action: str,
        risk_level: RiskLevel,
        context: dict[str, Any] | None = None,
    ) -> ActionDecisionResult:
        """Decide whether an action can proceed.

        Evaluation order:
        1. Match against YAML policy rules (if any match, use that decision)
        2. Fall back to risk-level-based decision
        3. Check session confirmation history for medium risk
        """

        context = context or {}

        # ── Step 1: Match against policy rules ──
        for rule in self.policy.rules:
            if self._evaluate_condition(rule.condition, action, risk_level, context):
                return self._apply_rule_decision(rule, action, risk_level, context)

        # ── Step 2: Fall back to risk-level-based decision ──
        return self._assess_by_risk(action, risk_level, context)

    def _evaluate_condition(
        self,
        condition: str,
        action: str,
        risk_level: RiskLevel,
        context: dict[str, Any],
    ) -> bool:
        """Evaluate a policy rule condition (simple Python expression)."""
        # Build a safe evaluation context
        safe_ctx = {
            "action": action,
            "risk_level": risk_level.value,
            "domain": context.get("domain", ""),
            "device_action": context.get("device_action", ""),
            **context,
        }
        try:
            return bool(eval(condition, {"__builtins__": {}}, safe_ctx))
        except Exception:
            return False

    def _apply_rule_decision(
        self,
        rule: PolicyRule,
        action: str,
        risk_level: RiskLevel,
        context: dict[str, Any],
    ) -> ActionDecisionResult:
        """Apply a matched policy rule's decision."""
        decision = rule.action
        allowed = decision == ActionDecision.ALLOW
        requires_confirmation = decision == ActionDecision.REQUIRE_APPROVAL

        self._audit(action, risk_level, allowed, rule.description, rule.name)
        return ActionDecisionResult(
            action=action,
            risk_level=risk_level,
            decision=decision,
            allowed=allowed,
            requires_confirmation=requires_confirmation,
            reason=rule.description,
            rule_matched=rule.name,
        )

    def _assess_by_risk(
        self,
        action: str,
        risk_level: RiskLevel,
        context: dict[str, Any],
    ) -> ActionDecisionResult:
        """Fallback decision based on risk level when no policy rule matches."""

        requires_confirmation = False
        allowed = True
        reason = ""
        rule_matched = None

        # Critical always requires explicit approval
        if risk_level == RiskLevel.CRITICAL:
            requires_confirmation = True
            allowed = context.get("explicit_approval", False)
            reason = "Critical action requires explicit user approval"
            if not allowed:
                return ActionDecisionResult(
                    action=action,
                    risk_level=risk_level,
                    decision=ActionDecision.DENY,
                    allowed=False,
                    requires_confirmation=True,
                    reason=reason,
                )

        # High risk always requires confirmation
        if risk_level == RiskLevel.HIGH:
            requires_confirmation = True
            if not context.get("confirmed", False):
                return ActionDecisionResult(
                    action=action,
                    risk_level=risk_level,
                    decision=ActionDecision.REQUIRE_APPROVAL,
                    allowed=False,
                    requires_confirmation=True,
                    reason="High-risk action requires confirmation",
                )

        # Medium risk: confirm once per session per action type
        if risk_level == RiskLevel.MEDIUM:
            if self.policy.session_auto_confirm:
                requires_confirmation = True
                if not self.confirmation_history.get(action, False):
                    return ActionDecisionResult(
                        action=action,
                        risk_level=risk_level,
                        decision=ActionDecision.REQUIRE_APPROVAL,
                        allowed=False,
                        requires_confirmation=True,
                        reason=f"Medium-risk action '{action}' needs one-time confirmation",
                    )

        # Low risk: auto-execute
        if risk_level == RiskLevel.LOW:
            allowed = True
            reason = "Low-risk action auto-approved"

        self._audit(action, risk_level, allowed, reason, rule_matched)
        return ActionDecisionResult(
            action=action,
            risk_level=risk_level,
            decision=ActionDecision.ALLOW if allowed else ActionDecision.DENY,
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
        rule_name: str | None = None,
    ) -> None:
        if not self.policy.audit_enabled:
            return
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "risk_level": risk_level.value,
            "allowed": allowed,
            "reason": reason,
            "rule": rule_name,
        }
        if self.audit_log_path:
            import json
            with open(self.audit_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        else:
            print(f"[AUDIT] {entry}")
