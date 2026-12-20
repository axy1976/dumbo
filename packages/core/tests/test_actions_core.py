"""P2.1 — safe expressions, policy engine, audit chain, approval broker, tool service.

These tests exist to *attack* the safety layer, not to show it working: every one of the
old engine's findings (F5 self-approval, F6 eval/escape, first-match-wins, fail-open on
error) has a regression here.
"""

from __future__ import annotations

import json

import pytest

from dumbo.actions import (ActionService, ApprovalBroker, AuditLog, PolicyEngine, PolicyError,
                           Tool, ToolInputError, ToolRegistry, ToolResult)
from dumbo.actions.expr import ExpressionError, compile_expression
from dumbo.actions.policy import Effect

NAMES = frozenset({"tool", "domain", "risk", "source", "tainted", "server", "params"})


def ev(src: str, **env):
    base = {"tool": "t", "domain": "d", "risk": "low", "source": "model", "tainted": False,
            "server": "", "params": {}}
    base.update(env)
    return compile_expression(src, NAMES).evaluate(base)


# ── expression language ───────────────────────────────────────────────

def test_expression_basics():
    assert ev("tool == 'a.b' and risk in ['low', 'medium']", tool="a.b")
    assert not ev("tool == 'a.b' and risk == 'high'", tool="a.b")
    assert ev("not tainted")
    assert ev("startswith(params['path'], '/home')", params={"path": "/home/x"})
    assert ev("params['missing'] == None")  # missing key -> None, not an error
    assert ev("contains_any(lower(params['p']), ['.ssh', '.aws'])", params={"p": "/U/.SSH/k"})
    assert ev("0 < 1 < 2") and not ev("1 < 0 < 2")


@pytest.mark.parametrize("src", [
    "().__class__.__base__.__subclasses__()",      # the classic eval() sandbox escape
    "__import__('os').system('id')",
    "open('/etc/passwd').read()",
    "(lambda: 1)()",
    "[x for x in range(3)]",
    "f'{tool}'",
    "tool.upper() == 'X'",                          # attribute access
    "params.get('x')",
    "1 + 1 == 2",                                   # arithmetic isn't needed, so it isn't allowed
    "-1 < 0",
    "tool if tainted else risk",
    "(y := 3) == 3",
    "unknown_name == 1",                            # typo in a deny rule must not silently never match
    "tool[0] == 'a'",                               # only params['key'] may be subscripted
    "tool['a'] == 1",                               # constant key, but not on `params`
    "server['x'] == 1",
    "params[tool] == 1",
    "startswith(tool, prefix='a')",
    "b'x' == tool",
    "",
    "tool ==",
    "x" * 700,
])
def test_expression_rejects_everything_unsafe(src):
    with pytest.raises(ExpressionError):
        compile_expression(src, NAMES)


def test_expression_complexity_is_capped():
    huge = " or ".join(f"tool == 'n{i}'" for i in range(40))
    with pytest.raises(ExpressionError):
        compile_expression(huge, NAMES)


# ── policy engine ─────────────────────────────────────────────────────

def policy(rules, **kw):
    return PolicyEngine.from_dict({"rules": rules}, **kw)


def decide(engine, risk="medium", tool="x.y", **kw):
    return engine.decide(tool=tool, risk=risk, domain=kw.pop("domain", "d"), **kw)


def test_baseline_by_risk_is_fail_closed():
    e = PolicyEngine.builtin()
    assert decide(e, "low").effect is Effect.ALLOW
    assert decide(e, "medium").effect is Effect.ASK
    assert decide(e, "high").effect is Effect.ASK
    assert decide(e, "critical").effect is Effect.DENY
    assert decide(e, "bogus").effect is Effect.DENY  # unknown risk is never allowed


def test_deny_beats_allow_regardless_of_rule_order():
    """The old engine was first-match-wins: a broad allow above a narrow deny won."""
    allow = {"name": "a", "effect": "allow", "condition": "domain == 'd'"}
    deny = {"name": "z", "effect": "deny", "condition": "tool == 'x.y'"}
    assert decide(policy([allow, deny])).effect is Effect.DENY
    assert decide(policy([deny, allow])).effect is Effect.DENY


def test_allow_relaxes_ask_but_never_critical():
    allow = {"name": "a", "effect": "allow", "condition": "domain == 'd'"}
    e = policy([allow])
    assert decide(e, "medium").effect is Effect.ALLOW
    assert decide(e, "critical").effect is Effect.DENY  # nothing auto-approves a critical action


def test_explicit_ask_can_unblock_critical_but_still_needs_a_human():
    e = policy([{"name": "a", "effect": "ask", "condition": "tool == 'x.y'"}])
    assert decide(e, "critical").effect is Effect.ASK


def test_ask_tightens_a_low_risk_allow():
    e = policy([{"name": "a", "effect": "ask", "condition": "tool == 'x.y'"}])
    assert decide(e, "low").effect is Effect.ASK


def test_legacy_require_approval_alias():
    e = policy([{"name": "a", "action": "require_approval", "condition": "tool == 'x.y'"}])
    assert decide(e, "low").effect is Effect.ASK


def test_taint_downgrades_allow_above_low_risk():
    allow = {"name": "a", "effect": "allow", "condition": "domain == 'd'"}
    e = policy([allow])
    clean = decide(e, "medium", tainted=False)
    dirty = decide(e, "medium", tainted=True)
    assert clean.effect is Effect.ALLOW
    assert dirty.effect is Effect.ASK and dirty.tainted
    assert decide(e, "low", tainted=True).effect is Effect.ALLOW  # harmless reads stay frictionless


def test_a_rule_that_errors_fails_toward_strict():
    # `<` between a str and an int raises TypeError at evaluation time.
    bad_deny = {"name": "d", "effect": "deny", "condition": "params['n'] < 3"}
    bad_allow = {"name": "a", "effect": "allow", "condition": "params['n'] < 3"}
    assert decide(policy([bad_deny]), "low", params={"n": "text"}).effect is Effect.DENY
    # an erroring *allow* is ignored, so the baseline (ask) stands
    assert decide(policy([bad_allow]), "medium", params={"n": "text"}).effect is Effect.ASK


def test_invalid_policy_is_rejected_as_a_whole():
    good = {"name": "g", "effect": "deny", "condition": "tool == 'a'"}
    for bad in (
        {"name": "b", "effect": "deny", "condition": "__import__('os')"},
        {"name": "b", "effect": "maybe", "condition": "tool == 'a'"},
        {"name": "g", "effect": "allow", "condition": "tool == 'a'"},  # duplicate name
        {"name": "b", "effect": "deny"},                                 # no condition
    ):
        with pytest.raises(PolicyError):
            policy([good, bad])


def test_load_falls_back_to_builtin_and_reports_why(tmp_path):
    f = tmp_path / "policy.yaml"
    f.write_text("rules:\n  - name: x\n    effect: allow\n    condition: \"().__class__\"\n")
    engine, error = PolicyEngine.load(f)
    assert error and "not allowed" in error
    assert engine.name == "builtin"
    # missing file is not an error
    assert PolicyEngine.load(tmp_path / "nope.yaml")[1] is None
    # a valid file is used
    f.write_text("name: mine\nrules:\n  - name: ok\n    effect: allow\n    condition: \"tool == 'x.y'\"\n")
    engine, error = PolicyEngine.load(f)
    assert error is None and engine.name == "mine"
    assert decide(engine, "medium").effect is Effect.ALLOW


def test_builtin_denies_secret_locations_even_for_low_risk_reads():
    e = PolicyEngine.builtin()
    for path in ("/Users/a/.ssh/id_rsa", "/Users/a/.aws/credentials", "/Users/a/.dumbo/memory.db",
                 "/Users/a/Library/Keychains/login.keychain-db", "/Users/a/Documents/cert.PEM"):
        d = decide(e, "low", tool="fs.read_text", params={"path": path})
        assert d.effect is Effect.DENY, path
    assert decide(e, "low", tool="fs.read_text", params={"path": "/Users/a/Documents/n.txt"}).effect is Effect.ALLOW


# ── audit log ─────────────────────────────────────────────────────────

def test_audit_chain_verifies_and_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(5):
        log.append("evt", i=i)
    assert log.verify() == {"ok": True, "entries": 5, "first_bad_seq": None, "reason": None}

    lines = (tmp_path / "a.jsonl").read_text().splitlines()

    # 1. edit an entry's content
    edited = json.loads(lines[2])
    edited["data"]["i"] = 999
    (tmp_path / "b.jsonl").write_text("\n".join(lines[:2] + [json.dumps(edited)] + lines[3:]) + "\n")
    r = AuditLog(tmp_path / "b.jsonl").verify()
    assert not r["ok"] and r["first_bad_seq"] == 3 and "modified" in r["reason"]

    # 2. delete an entry from the middle
    (tmp_path / "c.jsonl").write_text("\n".join(lines[:2] + lines[3:]) + "\n")
    r = AuditLog(tmp_path / "c.jsonl").verify()
    assert not r["ok"] and "gap" in r["reason"]

    # 3. reorder two entries
    (tmp_path / "d.jsonl").write_text("\n".join([lines[1], lines[0]] + lines[2:]) + "\n")
    assert not AuditLog(tmp_path / "d.jsonl").verify()["ok"]


def test_audit_continues_the_chain_after_restart_and_is_private(tmp_path):
    p = tmp_path / "a.jsonl"
    AuditLog(p).append("one")
    again = AuditLog(p)
    again.append("two")
    assert again.verify()["entries"] == 2 and again.verify()["ok"]
    assert oct(p.stat().st_mode & 0o777) == "0o600"


def test_audit_damaged_tail_does_not_extend_a_broken_chain(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    log.append("one")
    with open(p, "a") as f:
        f.write("not json at all\n")
    again = AuditLog(p)
    again.append("two")
    assert not again.verify()["ok"]  # visible, instead of silently "repaired"


# ── approval broker ───────────────────────────────────────────────────

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def broker(tmp_path):
    clock = Clock()
    b = ApprovalBroker(AuditLog(tmp_path / "audit.jsonl"), clock=clock)
    b.clock = clock
    return b


def ask(b, tool="device.open_app", params=None, run_id="r1"):
    return b.request(tool, params or {"app_name": "Calculator"}, summary="s", risk="medium", run_id=run_id)


def test_nothing_is_approved_until_the_human_decides(broker):
    a = ask(broker)
    assert a.status == "pending"
    assert not broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})


def test_approval_is_single_use(broker):
    a = ask(broker)
    broker.decide(a.id, True)
    assert broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})
    assert not broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})  # spent


def test_approval_is_bound_to_exact_tool_and_params(broker):
    a = ask(broker)
    broker.decide(a.id, True)
    assert not broker.consume(a.id, "device.open_app", {"app_name": "Terminal"})   # other params
    assert not broker.consume(a.id, "device.sleep", {"app_name": "Calculator"})    # other tool
    assert broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})     # the real one


def test_denied_and_unknown_ids_never_consume(broker):
    a = ask(broker)
    broker.decide(a.id, False)
    assert not broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})
    assert not broker.consume("apr_forged", "device.open_app", {"app_name": "Calculator"})
    assert not broker.consume(None, "device.open_app", {"app_name": "Calculator"})


def test_pending_and_granted_approvals_expire(broker):
    a = ask(broker)
    broker.clock.t += 601  # pending TTL is 600 s
    assert broker.get(a.id).status == "expired"
    with pytest.raises(ValueError):
        broker.decide(a.id, True)

    b = ask(broker, params={"app_name": "Safari"})
    broker.decide(b.id, True)
    broker.clock.t += 301  # grant TTL is 300 s
    assert not broker.consume(b.id, "device.open_app", {"app_name": "Safari"})


def test_cannot_decide_twice_and_requests_are_idempotent(broker):
    a = ask(broker)
    assert ask(broker).id == a.id  # same thing, same run -> same approval, not a pile of them
    assert ask(broker, run_id="other").id != a.id
    broker.decide(a.id, True)
    with pytest.raises(ValueError):
        broker.decide(a.id, False)  # can't flip a decision after the fact
    with pytest.raises(KeyError):
        broker.decide("apr_nope", True)


def test_pending_approvals_are_capped(tmp_path):
    b = ApprovalBroker(AuditLog(tmp_path / "a.jsonl"), max_pending=3)
    for i in range(3):
        ask(b, params={"app_name": f"A{i}"})
    with pytest.raises(RuntimeError):
        ask(b, params={"app_name": "A9"})


def test_cancel_run_withdraws_open_approvals(broker):
    a = ask(broker)
    g = ask(broker, params={"app_name": "Safari"})
    broker.decide(g.id, True)
    assert broker.cancel_run("r1") == 2
    assert not broker.consume(g.id, "device.open_app", {"app_name": "Safari"})
    assert broker.get(a.id).status == "expired"


def test_public_view_hides_the_fingerprint_and_clips_params(broker):
    a = ask(broker, params={"app_name": "x" * 500})
    pub = a.public()
    assert "fingerprint" not in pub and len(pub["params"]["app_name"]) < 300


def test_every_approval_event_is_audited(broker):
    a = ask(broker)
    broker.decide(a.id, True)
    broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})
    broker.consume(a.id, "device.open_app", {"app_name": "Calculator"})
    events = [e["event"] for e in broker.audit.tail(10)]
    assert events == ["approval.requested", "approval.approved", "approval.consumed", "approval.rejected"]
    assert broker.audit.verify()["ok"]


# ── registry + service ────────────────────────────────────────────────

SCHEMA = {"type": "object", "properties": {"name": {"type": "string", "maxLength": 10}},
          "required": ["name"], "additionalProperties": False}


def make_service(tmp_path, *, risk="medium", handler=None, policy_rules=None, untrusted=False, normalize=None):
    calls: list[dict] = []

    def default_handler(p):
        calls.append(p)
        return ToolResult.success(f"did {p['name']}")

    reg = ToolRegistry()
    reg.register(Tool("t.act", "acts", SCHEMA, risk=risk, handler=handler or default_handler,
                      domain="dom", normalize=normalize, untrusted_output=untrusted,
                      describe=lambda p: f"Act on {p['name']}"))
    audit = AuditLog(tmp_path / "audit.jsonl")
    svc = ActionService(reg, PolicyEngine.from_dict({"rules": policy_rules or []}), ApprovalBroker(audit), audit)
    svc.calls = calls  # type: ignore[attr-defined]
    return svc


def test_registry_rejects_bad_definitions():
    for kw in ({"name": "Bad Name"}, {"name": "ok.name", "risk": "extreme"}):
        args = {"name": "ok.name", "description": "d", "schema": SCHEMA, "risk": "low",
                "handler": lambda p: "x", **kw}
        with pytest.raises(ValueError):
            Tool(**args)
    reg = ToolRegistry()
    reg.register(Tool("a.b", "d", SCHEMA, "low", lambda p: "x"))
    with pytest.raises(ValueError):
        reg.register(Tool("a.b", "d", SCHEMA, "low", lambda p: "x"))


@pytest.mark.parametrize("bad", [{}, {"name": 5}, {"name": "x" * 11}, {"name": "ok", "extra": 1}, "str", None, []])
def test_arguments_are_validated_before_anything_else(tmp_path, bad):
    svc = make_service(tmp_path, risk="low")
    out = svc.execute("t.act", bad)
    assert out.status == "invalid" and svc.calls == []


def test_unknown_tool_is_refused(tmp_path):
    svc = make_service(tmp_path)
    assert svc.execute("shell.run", {"cmd": "rm -rf /"}).status == "unknown_tool"
    assert svc.execute(None, {}).status == "unknown_tool"  # type: ignore[arg-type]


def test_low_risk_runs_immediately_and_is_audited(tmp_path):
    svc = make_service(tmp_path, risk="low")
    out = svc.execute("t.act", {"name": "a"})
    assert out.ok and out.result.output == "did a" and svc.calls == [{"name": "a"}]
    ev_ = svc.audit.tail(5)[-1]
    assert ev_["event"] == "tool.executed" and ev_["data"]["ok"] is True
    assert "did a" not in json.dumps(ev_)  # content of results is never logged, only its size


def test_medium_risk_needs_approval_and_does_not_run(tmp_path):
    svc = make_service(tmp_path, risk="medium")
    out = svc.execute("t.act", {"name": "a"}, run_id="r")
    assert out.status == "needs_approval" and out.approval and svc.calls == []
    assert out.approval.summary == "Act on a"  # built by code from validated params


def test_the_full_approval_path_runs_exactly_once(tmp_path):
    svc = make_service(tmp_path, risk="medium")
    first = svc.execute("t.act", {"name": "a"}, run_id="r")
    svc.broker.decide(first.approval.id, True)
    ran = svc.execute("t.act", {"name": "a"}, run_id="r", approval_id=first.approval.id)
    assert ran.ok and len(svc.calls) == 1
    again = svc.execute("t.act", {"name": "a"}, run_id="r", approval_id=first.approval.id)
    assert again.status == "needs_approval" and len(svc.calls) == 1  # approval was spent


def test_an_approval_cannot_be_spent_on_different_arguments(tmp_path):
    svc = make_service(tmp_path, risk="medium")
    first = svc.execute("t.act", {"name": "calc"}, run_id="r")
    svc.broker.decide(first.approval.id, True)
    other = svc.execute("t.act", {"name": "term"}, run_id="r", approval_id=first.approval.id)
    assert other.status == "needs_approval" and svc.calls == []


def test_normalised_params_are_what_gets_approved_and_run(tmp_path):
    svc = make_service(tmp_path, risk="medium", normalize=lambda p: {"name": p["name"].strip().title()})
    out = svc.execute("t.act", {"name": "  bob "}, run_id="r")
    assert out.approval.params == {"name": "Bob"}
    svc.broker.decide(out.approval.id, True)
    assert svc.execute("t.act", {"name": "bob"}, run_id="r", approval_id=out.approval.id).ok
    assert svc.calls == [{"name": "Bob"}]


def test_a_normaliser_that_refuses_blocks_the_call(tmp_path):
    def refuse(p):
        raise ToolInputError("outside the allowed folders")
    svc = make_service(tmp_path, risk="low", normalize=refuse)
    out = svc.execute("t.act", {"name": "a"})
    assert out.status == "invalid" and "outside" in out.message and svc.calls == []


def test_critical_is_denied_and_cannot_be_approved_into_existence(tmp_path):
    svc = make_service(tmp_path, risk="critical")
    out = svc.execute("t.act", {"name": "a"}, run_id="r", approval_id="apr_whatever")
    assert out.status == "denied" and svc.calls == [] and svc.broker.list() == []


def test_deny_rule_blocks_even_a_low_risk_tool(tmp_path):
    svc = make_service(tmp_path, risk="low", policy_rules=[
        {"name": "no-bob", "effect": "deny", "condition": "params['name'] == 'bob'"}])
    assert svc.execute("t.act", {"name": "bob"}).status == "denied"
    assert svc.execute("t.act", {"name": "amy"}).ok


def test_a_crashing_tool_is_contained(tmp_path):
    def boom(p):
        raise RuntimeError("kaboom")
    svc = make_service(tmp_path, risk="low", handler=boom)
    out = svc.execute("t.act", {"name": "a"})
    assert out.status == "error" and "kaboom" in out.message


def test_dry_run_never_executes_or_creates_approvals(tmp_path):
    low = make_service(tmp_path, risk="low")
    assert low.execute("t.act", {"name": "a"}, dry_run=True).message.startswith("dry run")
    assert low.calls == []
    (tmp_path / "m").mkdir()
    med = make_service(tmp_path / "m", risk="medium")
    out = med.execute("t.act", {"name": "a"}, dry_run=True)
    assert out.status == "needs_approval" and med.broker.list() == [] and med.calls == []


def test_taint_forces_approval_even_under_an_allow_rule(tmp_path):
    svc = make_service(tmp_path, risk="medium", policy_rules=[
        {"name": "ok", "effect": "allow", "condition": "tool == 't.act'"}])
    assert svc.execute("t.act", {"name": "a"}, tainted=False).ok
    dirty = svc.execute("t.act", {"name": "b"}, tainted=True, run_id="r")
    assert dirty.status == "needs_approval" and dirty.approval.tainted


def test_output_is_capped(tmp_path):
    svc = make_service(tmp_path, risk="low", handler=lambda p: "x" * 50_000)
    out = svc.execute("t.act", {"name": "a"})
    assert len(out.result.output) <= 6000 and out.result.truncated


def test_the_shipped_example_policy_is_valid_and_behaves_as_documented():
    from pathlib import Path
    example = Path(__file__).resolve().parents[3] / "docs" / "policy.example.yaml"
    e = PolicyEngine.from_yaml(example)
    vol = dict(tool="device.volume", risk="medium", domain="device_control", params={"action": "up"})
    assert e.decide(**vol).effect is Effect.ALLOW
    assert e.decide(**vol, tainted=True).effect is Effect.ASK  # allow never survives taint
    assert e.decide(tool="device.open_app", risk="medium", params={"app_name": "Terminal"}).effect is Effect.ASK
    assert e.decide(tool="comms.send_message", risk="high", params={"to": "+1 900 555", "text": "x"}).effect is Effect.DENY
