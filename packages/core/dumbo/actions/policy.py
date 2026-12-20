"""Policy engine — decides allow / ask / deny for a proposed tool call.

Principles (from OWASP agentic-AI guidance and the "lethal trifecta" research):

* **The model proposes, deterministic code disposes, the human approves.**
  Risk is a property of the *tool* (fixed in code), never something the model or the
  request body can declare.
* **Fail closed.** Unknown risk → deny. A rule that errors counts as matched if it would
  have denied/asked, and as unmatched only if it would have allowed. A policy file that
  doesn't validate is rejected *as a whole* and the built-in policy is used.
* **Strictest rule wins**, regardless of order (the old engine was first-match-wins, so a
  broad ``allow`` listed above a narrow ``deny`` silently beat it).
* **Taint.** Once a run has read untrusted content (a web page, a file, an MCP result), an
  ``allow`` can no longer auto-approve anything above low risk — a prompt-injected
  instruction can't ride an earlier "allow" into a side effect.

Baseline when no rule matches:  low → allow · medium → ask · high → ask · critical → deny.
A rule may relax ``ask → allow`` (owner's explicit choice) and ``deny → ask``, but never
``deny → allow``: nothing auto-approves a critical action.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from dumbo.actions.expr import Expression, ExpressionError, compile_expression

log = logging.getLogger("dumbo.policy")

VARIABLES = frozenset({"tool", "domain", "risk", "source", "tainted", "server", "params"})
RISKS = ("low", "medium", "high", "critical")


class PolicyError(ValueError):
    """The policy document is invalid; it is rejected as a whole."""


class Effect(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


_STRICTNESS = {Effect.ALLOW: 0, Effect.ASK: 1, Effect.DENY: 2}
_BASELINE = {"low": Effect.ALLOW, "medium": Effect.ASK, "high": Effect.ASK, "critical": Effect.DENY}
_ALIASES = {"require_approval": Effect.ASK, "require-approval": Effect.ASK, "confirm": Effect.ASK,
            "allow": Effect.ALLOW, "ask": Effect.ASK, "deny": Effect.DENY, "block": Effect.DENY}


@dataclass(frozen=True)
class Rule:
    name: str
    effect: Effect
    reason: str
    condition: Expression


@dataclass(frozen=True)
class Decision:
    effect: Effect
    reason: str
    risk: str
    rule: str | None = None
    tainted: bool = False  # an allow was downgraded because the run had read untrusted content

    @property
    def allowed(self) -> bool:
        return self.effect is Effect.ALLOW

    def to_dict(self) -> dict[str, Any]:
        return {"effect": self.effect.value, "reason": self.reason, "risk": self.risk,
                "rule": self.rule, "tainted": self.tainted}


BUILTIN_RULES: list[dict[str, str]] = [
    {
        "name": "deny-secret-locations",
        "effect": "deny",
        "reason": "Keys, credentials and Dumbo's own data directory are never exposed to the model",
        "condition": (
            "contains_any(lower(params['path']), ['/.ssh', '/.aws', '/.gnupg', '/.dumbo', '/library/keychains']) "
            "or endswith_any(lower(params['path']), ['.pem', '.key'])"
        ),
    },
]


class PolicyEngine:
    def __init__(self, rules: list[Rule] | None = None, name: str = "builtin") -> None:
        self.rules = list(rules or [])
        self.name = name

    # ── construction ────────────────────────────────────────────────
    @classmethod
    def from_dict(cls, data: dict[str, Any], name: str = "custom", include_builtin: bool = True) -> "PolicyEngine":
        if not isinstance(data, dict):
            raise PolicyError("policy must be a mapping")
        raw_rules = list(BUILTIN_RULES) if include_builtin else []
        raw_rules += data.get("rules") or []
        rules: list[Rule] = []
        seen: set[str] = set()
        for i, raw in enumerate(raw_rules):
            if not isinstance(raw, dict):
                raise PolicyError(f"rule #{i + 1} must be a mapping")
            rname = str(raw.get("name") or f"rule-{i + 1}")
            if rname in seen:
                raise PolicyError(f"duplicate rule name '{rname}'")
            seen.add(rname)
            effect_raw = str(raw.get("effect", raw.get("action", ""))).strip().lower()
            if effect_raw not in _ALIASES:
                raise PolicyError(f"rule '{rname}': effect must be allow, ask or deny (got '{effect_raw}')")
            cond_src = raw.get("condition", raw.get("when"))
            try:
                cond = compile_expression(cond_src, VARIABLES)
            except ExpressionError as exc:
                raise PolicyError(f"rule '{rname}': {exc}") from None
            rules.append(Rule(rname, _ALIASES[effect_raw],
                              str(raw.get("reason", raw.get("description", rname))), cond))
        return cls(rules, name=str(data.get("name", name)))

    @classmethod
    def from_yaml(cls, path: str | Path) -> "PolicyEngine":
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover
            raise PolicyError("PyYAML is required to load a policy file") from exc
        try:
            data = yaml.safe_load(Path(path).expanduser().read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise PolicyError(f"cannot read policy file: {exc}") from None
        return cls.from_dict(data, name=Path(path).name)

    @classmethod
    def builtin(cls) -> "PolicyEngine":
        return cls.from_dict({}, name="builtin")

    @classmethod
    def load(cls, path: str | Path | None) -> tuple["PolicyEngine", str | None]:
        """Load the owner's policy if present; on any problem fall back to the built-in one.

        Returns ``(engine, error)`` — ``error`` is set when a policy file was rejected, so the
        UI can say so rather than the owner believing a broken policy is in force.
        """
        if path and Path(path).expanduser().exists():
            try:
                return cls.from_yaml(path), None
            except PolicyError as exc:
                log.error("policy file rejected, using the built-in policy: %s", exc)
                return cls.builtin(), str(exc)
        return cls.builtin(), None

    # ── decision ────────────────────────────────────────────────────
    def decide(
        self,
        *,
        tool: str,
        risk: str,
        domain: str = "",
        params: dict[str, Any] | None = None,
        source: str = "model",
        tainted: bool = False,
        server: str = "",
    ) -> Decision:
        if risk not in _BASELINE:
            return Decision(Effect.DENY, f"unknown risk level '{risk}'", str(risk))
        baseline = _BASELINE[risk]
        env = {"tool": tool, "domain": domain, "risk": risk, "source": source,
               "tainted": tainted, "server": server, "params": dict(params or {})}

        matched: list[tuple[Rule, bool]] = []  # (rule, errored)
        for rule in self.rules:
            try:
                if rule.condition.evaluate(env):
                    matched.append((rule, False))
            except Exception as exc:  # noqa: BLE001 — any failure must fail toward strict
                if rule.effect is not Effect.ALLOW:
                    log.warning("policy rule '%s' errored (%s); applying it conservatively", rule.name, exc)
                    matched.append((rule, True))

        effect, reason, rule_name = baseline, _baseline_reason(risk), None
        if matched:
            top = max(matched, key=lambda m: _STRICTNESS[m[0].effect])
            rule, errored = top
            if rule.effect is Effect.DENY:
                effect, reason, rule_name = Effect.DENY, rule.reason, rule.name
            elif rule.effect is Effect.ASK:
                # an explicit ask may relax a baseline deny, and may tighten an allow
                effect, reason, rule_name = Effect.ASK, rule.reason, rule.name
            else:  # ALLOW — may relax ask, never deny
                if baseline is not Effect.DENY:
                    effect, reason, rule_name = Effect.ALLOW, rule.reason, rule.name
            if errored:
                reason = f"{reason} (rule could not be evaluated; applied conservatively)"

        downgraded = False
        if effect is Effect.ALLOW and tainted and risk != "low":
            effect, downgraded = Effect.ASK, True
            reason = "This run has read outside content, so this action needs your approval"
        return Decision(effect, reason, risk, rule_name, tainted=downgraded)


def _baseline_reason(risk: str) -> str:
    return {
        "low": "Read-only / harmless action",
        "medium": "This action changes something, so it needs your approval",
        "high": "This action is hard to undo or reaches other people, so it needs your approval",
        "critical": "Critical actions are blocked unless you explicitly allow them in your policy",
    }[risk]
