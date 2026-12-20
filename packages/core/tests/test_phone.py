"""Phone access: pairing, per-device tokens, the route allow-list, and a real TLS round trip.

Nothing here listens on a real network address: every listener binds 127.0.0.1 on an ephemeral port.
"""

from __future__ import annotations

import asyncio
import hashlib
import http.client
import json
import os
import re
import sqlite3
import ssl
import stat
import warnings

import pytest
from starlette.responses import JSONResponse

from dumbo import phone as ph
from dumbo.phone import (
    CODE_MAX_FAILURES, CODE_TTL_SECONDS, MAX_BODY, MAX_DEVICES, Device, DeviceStore, PairingCodes,
    PhoneAccess, PhoneError, PhoneGateway, ensure_cert, format_pairing_code, normalise_code, pin_of,
)

LAUNCH = "launch-token-0123456789abcdef"


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


# ── device store ─────────────────────────────────────────────────────────


def test_a_token_is_random_prefixed_and_never_stored_in_the_clear(tmp_path):
    db = tmp_path / "phone" / "devices.db"
    store = DeviceStore(db)
    d1, t1 = store.add("Sam's iPhone")
    d2, t2 = store.add("Sam's iPhone")
    assert t1 != t2 and t1.startswith("dmb_") and len(t1) >= 40 and d1.id != d2.id
    store.conn.commit()
    raw = db.read_bytes()
    assert t1.encode() not in raw and t2.encode() not in raw  # only hashes are at rest
    rows = sqlite3.connect(db).execute("SELECT token_hash FROM devices").fetchall()
    assert {r[0] for r in rows} == {hashlib.sha256(t1.encode()).hexdigest(), hashlib.sha256(t2.encode()).hexdigest()}
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600


def test_authenticate_accepts_only_a_real_token(tmp_path):
    store = DeviceStore(tmp_path / "d.db")
    dev, token = store.add("Phone")
    assert store.authenticate(token).id == dev.id
    for bad in (None, "", "dmb_nope", token + "x", token[:-1], token.upper(), "x" * 500, "Bearer " + token):
        assert store.authenticate(bad) is None, bad


def test_revoking_takes_effect_at_once_and_only_for_that_device(tmp_path):
    store = DeviceStore(tmp_path / "d.db")
    a, ta = store.add("A")
    b, tb = store.add("B")
    assert store.revoke(a.id) is True and store.revoke(a.id) is False
    assert store.authenticate(ta) is None and store.authenticate(tb).id == b.id
    assert [d.id for d in store.list()] == [b.id]


def test_eight_phones_at_most(tmp_path):
    store = DeviceStore(tmp_path / "d.db")
    for i in range(MAX_DEVICES):
        store.add(f"P{i}")
    with pytest.raises(PhoneError, match="Remove one first"):
        store.add("one too many")


def test_names_are_one_short_plain_line(tmp_path):
    store = DeviceStore(tmp_path / "d.db")
    assert store.add("  Sam\n\tiPhone\x07  ")[0].name == "Sam iPhone"
    assert store.add(None)[0].name == "Phone" and store.add("   ")[0].name == "Phone"
    assert len(store.add("x" * 500)[0].name) == ph.NAME_MAX


def test_last_seen_is_recorded_but_not_written_on_every_request(tmp_path):
    clock = Clock()
    store = DeviceStore(tmp_path / "d.db", clock=clock)
    dev, token = store.add("P")
    assert dev.last_seen is None
    assert store.authenticate(token).last_seen == clock.t
    first = clock.t
    clock.t += 5
    assert store.authenticate(token).last_seen == first  # inside the 60 s window: not rewritten
    clock.t += ph.LAST_SEEN_EVERY
    assert store.authenticate(token).last_seen == clock.t


def test_device_dict_is_plain_json(tmp_path):
    d = Device("dev_1", "P", 1_800_000_000.0, None).as_dict()
    assert d == {"id": "dev_1", "name": "P", "created_at": "2027-01-15T08:00:00Z", "last_seen": None}


# ── pairing codes ────────────────────────────────────────────────────────


def test_a_code_works_once_and_only_once():
    codes = PairingCodes(Clock())
    c = codes.new()
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{8}", c)
    assert codes.redeem(c) is True
    assert codes.redeem(c) is False  # single use


def test_what_is_typed_is_forgiven_but_not_guessed():
    codes = PairingCodes(Clock())
    c = codes.new()
    assert codes.redeem(" " + c[:4].lower() + "-" + c[4:].lower() + " ") is True
    c = codes.new()
    assert codes.redeem(c + "-9F3K-Q7XA") is True  # the full 16-character code from the screen works too
    assert normalise_code("oOiIlL") == "001111"
    assert normalise_code(" ab-cd 12\n") == "ABCD12" and normalise_code(None) == ""


def test_five_wrong_guesses_burn_the_code():
    codes = PairingCodes(Clock())
    c = codes.new()
    wrong = "0" * 8 if c != "0" * 8 else "1" * 8
    for _ in range(CODE_MAX_FAILURES):
        assert codes.redeem(wrong) is False
    assert codes.redeem(c) is False  # the right one no longer works
    assert codes.expires_in() == 0


def test_four_wrong_guesses_do_not_burn_it():
    codes = PairingCodes(Clock())
    c = codes.new()
    wrong = "0" * 8 if c != "0" * 8 else "1" * 8
    for _ in range(CODE_MAX_FAILURES - 1):
        codes.redeem(wrong)
    assert codes.redeem(c) is True


def test_a_code_expires():
    clock = Clock()
    codes = PairingCodes(clock)
    c = codes.new()
    assert codes.expires_in() == CODE_TTL_SECONDS
    clock.t += CODE_TTL_SECONDS - 1
    assert codes.expires_in() == 1
    clock.t += 1
    assert codes.redeem(c) is False and codes.expires_in() == 0


def test_a_new_code_replaces_the_old_one_and_resets_the_failures():
    codes = PairingCodes(Clock())
    old = codes.new()
    for _ in range(CODE_MAX_FAILURES - 1):
        codes.redeem("0" * 8 if old != "0" * 8 else "1" * 8)
    new = codes.new()
    assert new != old and codes.redeem(old) is False  # the old one is dead (and counts as a miss on the new one)
    wrong = "0" * 8 if new != "0" * 8 else "1" * 8
    for _ in range(CODE_MAX_FAILURES - 2):  # the 4 earlier misses did not carry over
        codes.redeem(wrong)
    assert codes.redeem(new) is True


def test_no_code_no_pairing():
    codes = PairingCodes(Clock())
    assert codes.redeem("ABCD2345") is False and codes.redeem(None) is False and codes.redeem("") is False
    c = codes.new()
    codes.clear()
    assert codes.redeem(c) is False


def test_the_screen_code_carries_the_certificate_pin():
    fp = "ab" * 32
    assert pin_of("00" * 32) == "0" * 8 and pin_of("ff" * 32) == "Z" * 8
    shown = format_pairing_code("ABCD2345", fp)
    assert re.fullmatch(r"[0-9A-Z]{4}(-[0-9A-Z]{4}){3}", shown)
    assert shown.replace("-", "")[:8] == "ABCD2345" and shown.replace("-", "")[8:] == pin_of(fp)
    assert pin_of("ab" * 32) != pin_of("ac" * 32)


def test_pin_uses_the_first_forty_bits_exactly():
    # 0x0842108421 = 00001 00001 00001 00001 00001 00001 00001 00001 → "11111111"
    assert pin_of("0842108421" + "00" * 27) == "1" * 8
    # only the first five bytes matter
    assert pin_of("0842108421" + "ff" * 27) == "1" * 8


# ── the certificate ──────────────────────────────────────────────────────


def test_the_certificate_is_made_once_private_and_reused(tmp_path):
    d = tmp_path / "phone"
    cert, key, fp = ensure_cert(d)
    assert re.fullmatch(r"[0-9a-f]{64}", fp)
    for p in (cert, key):
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    assert hashlib.sha256(der).hexdigest() == fp
    assert ensure_cert(d)[2] == fp  # a phone's pin survives a restart


def test_a_damaged_certificate_is_replaced(tmp_path):
    d = tmp_path / "phone"
    _, _, fp = ensure_cert(d)
    (d / "cert.pem").write_text("not a certificate")
    _, _, fp2 = ensure_cert(d)
    assert fp2 != fp


# ── the gateway (stub app: what does it let through, and in what shape?) ─────────────


class Inner:
    def __init__(self) -> None:
        self.scopes: list[dict] = []

    async def __call__(self, scope, receive, send):
        self.scopes.append(scope)
        n = 0
        while True:
            m = await receive()
            if m["type"] != "http.request":
                break
            n += len(m.get("body", b""))
            if not m.get("more_body"):
                break
        await JSONResponse({"reached": True, "bytes": n})(scope, receive, send)


def call(gw, method, path, headers=(), body=b"", client="10.0.0.9", chunks=None, query=b"", scope_type="http"):
    enc = lambda x: x.encode() if isinstance(x, str) else x  # noqa: E731
    scope = {
        "type": scope_type, "method": method, "path": path, "raw_path": path.encode(), "query_string": query,
        "headers": [(enc(k).lower(), enc(v)) for k, v in headers], "client": (client, 5000),
        "server": ("192.168.1.5", 8766), "scheme": "https", "http_version": "1.1",
    }
    queue = list(chunks) if chunks is not None else [body]

    async def receive():
        if queue:
            b = queue.pop(0)
            return {"type": "http.request", "body": b, "more_body": bool(queue)}
        return {"type": "http.disconnect"}

    sent: list[dict] = []

    async def send(m):
        sent.append(m)

    asyncio.run(gw(scope, receive, send))
    start = next((m for m in sent if m["type"] == "http.response.start"), None)
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return (start["status"] if start else None), (json.loads(data) if data else None), sent


@pytest.fixture
def rig(tmp_path):
    clock = Clock()
    inner = Inner()
    devices = DeviceStore(tmp_path / "d.db", clock=clock)
    codes = PairingCodes(clock)
    gw = PhoneGateway(inner, devices, codes, lambda: LAUNCH, clock=clock)
    dev, token = devices.add("Test phone")
    rig = type("Rig", (), {})()
    rig.clock, rig.inner, rig.devices, rig.codes, rig.gw, rig.token, rig.dev = clock, inner, devices, codes, gw, token, dev
    rig.auth = [("authorization", f"Bearer {token}")]
    return rig


def pair(rig, code=None, name="Sam's phone", **kw):
    code = code or rig.codes.new()
    return call(rig.gw, "POST", "/api/pair", [("content-type", "application/json")], json.dumps({"code": code, "name": name}).encode(), **kw)


def test_pairing_hands_out_a_token_that_then_works(rig):
    status, body, _ = pair(rig)
    assert status == 201 and body["token"].startswith("dmb_") and body["device"]["name"] == "Sam's phone"
    s, _, _ = call(rig.gw, "GET", "/api/history", [("authorization", f"Bearer {body['token']}")])
    assert s == 200 and len(rig.devices.list()) == 2


def test_pairing_is_single_use_and_a_wrong_code_gets_nothing(rig):
    code = rig.codes.new()
    assert pair(rig, code)[0] == 201
    status, body, _ = pair(rig, code)
    assert status == 403 and body["error"]["code"] == "bad_code" and "token" not in json.dumps(body)
    assert len(rig.devices.list()) == 2


def test_five_wrong_codes_burn_it_even_for_the_real_one(rig):
    code = rig.codes.new()
    wrong = "0" * 8 if code != "0" * 8 else "1" * 8
    for _ in range(CODE_MAX_FAILURES):
        assert pair(rig, wrong)[0] == 403
    assert pair(rig, code)[0] == 403
    assert len(rig.devices.list()) == 1


def test_pairing_with_no_active_code_is_refused(rig):
    assert pair(rig, "ABCD2345")[0] == 403


def test_pairing_needs_a_json_object_with_a_code(rig):
    rig.codes.new()
    for body in (b"", b"null", b"[]", b"{}", b'{"code": 5}', b"not json", b'{"code": ["a"]}'):
        s, _, _ = call(rig.gw, "POST", "/api/pair", [("content-type", "application/json")], body)
        assert s == 400, body
    assert len(rig.devices.list()) == 1


def test_pairing_a_ninth_phone_is_refused_politely(rig):
    for i in range(MAX_DEVICES - 1):
        assert pair(rig)[0] == 201
    status, body, _ = pair(rig)
    assert status == 409 and "Remove one first" in body["error"]["message"]


def test_a_huge_pairing_body_is_refused(rig):
    rig.codes.new()
    s, _, _ = call(rig.gw, "POST", "/api/pair", [("content-length", "999999")], b"x")
    assert s == 413
    s, _, _ = call(rig.gw, "POST", "/api/pair", [], chunks=[b"x" * 3000, b"x" * 3000])
    assert s == 413


def test_pair_only_answers_post(rig):
    assert call(rig.gw, "GET", "/api/pair")[0] == 404
    assert call(rig.gw, "PUT", "/api/pair")[0] == 404


def test_too_many_bad_attempts_lock_that_address_out_for_a_minute(rig):
    for _ in range(10):
        assert call(rig.gw, "GET", "/api/history", [("authorization", "Bearer dmb_wrong")], client="10.0.0.66")[0] == 401
    status, body, _ = call(rig.gw, "GET", "/api/history", rig.auth, client="10.0.0.66")
    assert status == 429  # even the right token, from that address
    assert call(rig.gw, "GET", "/api/history", rig.auth, client="10.0.0.7")[0] == 200  # others are unaffected
    rig.clock.t += 61
    assert call(rig.gw, "GET", "/api/history", rig.auth, client="10.0.0.66")[0] == 200


def test_wrong_pairing_codes_count_towards_the_lockout(rig):
    rig.codes.new()
    for _ in range(10):
        pair(rig, "0" * 8, client="10.0.0.66")
    assert pair(rig, client="10.0.0.66")[0] == 429


ALLOWED = [
    ("POST", "/api/chat"), ("POST", "/api/chat/stream"), ("GET", "/api/history"), ("GET", "/api/brief"),
    ("GET", "/api/reminders"), ("GET", "/api/reminders/due"), ("POST", "/api/reminders/parse"),
    ("POST", "/api/reminders"), ("POST", "/api/reminders/rem_ab12cd/done"),
    ("POST", "/api/reminders/rem_ab12cd/snooze"), ("DELETE", "/api/reminders/rem_ab12cd"),
]
FORBIDDEN = [
    ("GET", "/api/memories"), ("POST", "/api/memories"), ("DELETE", "/api/memories/mem_1"), ("GET", "/api/memories/stats"),
    ("GET", "/api/knowledge"), ("POST", "/api/knowledge/sources"), ("POST", "/api/knowledge/search"),
    ("POST", "/api/runs"), ("GET", "/api/runs/run_1"), ("POST", "/api/runs/run_1/resume"),
    ("GET", "/api/approvals"), ("POST", "/api/approvals/apr_1/approve"), ("POST", "/api/approvals/apr_1/deny"),
    ("GET", "/api/tools"), ("GET", "/api/mcp"), ("GET", "/api/audit"), ("GET", "/api/config"), ("GET", "/api/models"),
    ("POST", "/api/autonomous"), ("POST", "/api/speak"), ("POST", "/api/voice"), ("POST", "/api/shutdown"),
    ("POST", "/api/sessions/new"), ("GET", "/api/tts-backends"),
    ("GET", "/api/phone"), ("POST", "/api/phone/enable"), ("POST", "/api/phone/disable"), ("POST", "/api/phone/pairing"),
    ("DELETE", "/api/devices/dev_1"), ("GET", "/api/devices"),
    ("POST", "/api/reminders/rem_ab12cd/notified"), ("PATCH", "/api/reminders"), ("PUT", "/api/chat"),
    ("GET", "/api/chat"), ("GET", "/api/chat/stream"), ("DELETE", "/api/history"), ("HEAD", "/api/history"),
    ("OPTIONS", "/api/chat"), ("POST", "/api/reminders/rem_x/done/extra"), ("POST", "/api/reminders/REM_AB/done"),
    ("GET", "/api/chat/"), ("POST", "/api/chat/"), ("GET", "/api/../api/memories"), ("GET", "/"), ("GET", "/docs"),
    ("GET", "/openapi.json"), ("GET", "/api/reminders/rem_ab12cd"),
]


@pytest.mark.parametrize("method,path", ALLOWED)
def test_what_a_phone_may_do_reaches_the_app(rig, method, path):
    status, body, _ = call(rig.gw, method, path, rig.auth + [("content-type", "application/json")], b"{}")
    assert status == 200 and body["reached"] is True and len(rig.inner.scopes) == 1


@pytest.mark.parametrize("method,path", FORBIDDEN)
def test_everything_else_is_a_404_even_with_a_valid_token(rig, method, path):
    status, body, _ = call(rig.gw, method, path, rig.auth)
    assert status == 404 and rig.inner.scopes == [], (method, path)
    assert "token" not in json.dumps(body)


def test_forbidden_routes_do_not_even_reveal_whether_a_token_is_valid(rig):
    a = call(rig.gw, "GET", "/api/memories", rig.auth)[:2]
    b = call(rig.gw, "GET", "/api/memories", [("authorization", "Bearer dmb_wrong")])[:2]
    c = call(rig.gw, "GET", "/api/memories")[:2]
    assert a == b == c


def test_a_missing_or_wrong_token_is_a_401_and_never_reaches_the_app(rig):
    for headers in ([], [("authorization", "Bearer dmb_wrong")], [("authorization", "Basic " + rig.token)],
                    [("authorization", rig.token)], [("authorization", "Bearer ")], [("authorization", "Bearer")]):
        status, body, _ = call(rig.gw, "GET", "/api/history", headers)
        assert status == 401 and body["error"]["code"] == "unauthorized", headers
    assert rig.inner.scopes == []


def test_a_token_in_the_url_is_ignored(rig):
    for q in (f"token={rig.token}".encode(), f"access_token={rig.token}".encode(), f"authorization=Bearer {rig.token}".encode()):
        assert call(rig.gw, "GET", "/api/history", query=q)[0] == 401


def test_the_bearer_word_is_not_case_sensitive(rig):
    assert call(rig.gw, "GET", "/api/history", [("authorization", f"bearer {rig.token}")])[0] == 200
    assert call(rig.gw, "GET", "/api/history", [("authorization", f"BEARER {rig.token}")])[0] == 200


def test_a_revoked_phone_is_refused_on_its_very_next_request(rig):
    assert call(rig.gw, "GET", "/api/history", rig.auth)[0] == 200
    rig.devices.revoke(rig.dev.id)
    assert call(rig.gw, "GET", "/api/history", rig.auth)[0] == 401


def test_a_request_from_a_web_page_is_refused(rig):
    assert call(rig.gw, "GET", "/api/history", rig.auth + [("origin", "https://evil.example")])[0] == 403
    assert call(rig.gw, "GET", "/api/health", [("origin", "https://evil.example")])[0] == 403
    assert call(rig.gw, "POST", "/api/pair", [("origin", "null")], b"{}")[0] == 403
    assert rig.inner.scopes == []


def test_the_app_sees_its_own_identity_never_the_phones(rig):
    call(rig.gw, "POST", "/api/chat",
         rig.auth + [("host", "192.168.1.5:8766"), ("cookie", "session=abc"), ("x-forwarded-for", "1.2.3.4"),
                     ("x-real-ip", "1.2.3.4"), ("forwarded", "for=1.2.3.4"), ("content-type", "application/json"),
                     ("accept", "text/event-stream")], b'{"message":"hi"}')
    h = dict(rig.inner.scopes[0]["headers"])
    assert h[b"authorization"] == b"Bearer " + LAUNCH.encode()
    assert h[b"host"] == b"127.0.0.1"
    assert h[b"content-type"] == b"application/json" and h[b"accept"] == b"text/event-stream"  # the rest passes
    for gone in (b"cookie", b"x-forwarded-for", b"x-real-ip", b"forwarded", b"origin"):
        assert gone not in h
    assert rig.token.encode() not in b" ".join(k + b"=" + v for k, v in rig.inner.scopes[0]["headers"])
    assert [k for k, _ in rig.inner.scopes[0]["headers"]].count(b"authorization") == 1
    assert [k for k, _ in rig.inner.scopes[0]["headers"]].count(b"host") == 1


def test_health_is_open_but_carries_no_credentials_either_way(rig):
    status, body, _ = call(rig.gw, "GET", "/api/health", [("authorization", "Bearer something"), ("host", "evil")])
    assert status == 200
    h = dict(rig.inner.scopes[0]["headers"])
    assert b"authorization" not in h and h[b"host"] == b"127.0.0.1"
    assert call(rig.gw, "POST", "/api/health")[0] == 404


def test_the_launch_token_is_read_when_needed_not_frozen(rig):
    box = ["first-token-0123456789"]
    gw = PhoneGateway(rig.inner, rig.devices, rig.codes, lambda: box[0], clock=rig.clock)
    call(gw, "GET", "/api/history", rig.auth)
    box[0] = "second-token-0123456789"
    call(gw, "GET", "/api/history", rig.auth)
    seen = [dict(s["headers"])[b"authorization"] for s in rig.inner.scopes]
    assert seen == [b"Bearer first-token-0123456789", b"Bearer second-token-0123456789"]


def test_the_original_scope_is_not_modified(rig):
    scope_headers = [(b"authorization", b"Bearer " + rig.token.encode()), (b"host", b"phone")]
    scope = {"type": "http", "method": "GET", "path": "/api/history", "headers": scope_headers, "client": ("1.1.1.1", 1), "query_string": b""}

    async def run():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(m):
            pass

        await rig.gw(scope, receive, send)

    asyncio.run(run())
    assert scope["headers"] is scope_headers and (b"host", b"phone") in scope_headers


def test_a_body_over_the_limit_is_refused_or_cut_off(rig):
    big = str(MAX_BODY + 1)
    assert call(rig.gw, "POST", "/api/chat", rig.auth + [("content-length", big)], b"x")[0] == 413
    assert call(rig.gw, "POST", "/api/chat", rig.auth + [("content-length", "²")], b"x")[0] == 413
    assert call(rig.gw, "POST", "/api/chat", rig.auth + [("content-length", "-5")], b"x")[0] == 413
    # no declared length (chunked): the app is cut off at the limit
    _, body, _ = call(rig.gw, "POST", "/api/chat", rig.auth, chunks=[b"x" * (MAX_BODY // 2)] * 4)
    assert body["bytes"] <= MAX_BODY
    _, body, _ = call(rig.gw, "POST", "/api/chat", rig.auth, chunks=[b"x" * 1000] * 3)
    assert body["bytes"] == 3000  # normal bodies are untouched


def test_a_body_of_exactly_the_limit_is_fine(rig):
    _, body, _ = call(rig.gw, "POST", "/api/chat", rig.auth, chunks=[b"x" * MAX_BODY])
    assert body["bytes"] == MAX_BODY
    assert call(rig.gw, "POST", "/api/chat", rig.auth + [("content-length", str(MAX_BODY))], b"x")[0] == 200


def test_websockets_are_not_served(rig):
    sent = []

    async def run():
        async def receive():
            return {"type": "websocket.connect"}

        async def send(m):
            sent.append(m)

        await rig.gw({"type": "websocket", "path": "/api/chat", "headers": [], "client": ("1.1.1.1", 1)}, receive, send)

    asyncio.run(run())
    assert sent == [{"type": "websocket.close", "code": 1008}] and rig.inner.scopes == []


# ── through the real app ─────────────────────────────────────────────────


@pytest.fixture
def real(sidecar_app, tmp_path):
    from fastapi.testclient import TestClient

    clock = Clock()
    devices = DeviceStore(tmp_path / "phone-d.db", clock=clock)
    codes = PairingCodes(clock)
    gw = PhoneGateway(sidecar_app, devices, codes, lambda: sidecar_app.state.security.token, clock=clock)
    _, token = devices.add("Phone")
    client = TestClient(gw, base_url="https://192.168.1.5:8766", raise_server_exceptions=False,
                        headers={"Authorization": f"Bearer {token}"})
    anon = TestClient(gw, base_url="https://192.168.1.5:8766", raise_server_exceptions=False)
    return type("Real", (), {"client": client, "anon": anon, "token": token, "devices": devices, "codes": codes})()


def test_chat_works_through_the_gateway_and_the_phone_token_alone_does_not_work_on_the_app(real, client):
    r = real.client.post("/api/chat", json={"message": "Say hello"})
    assert r.status_code == 200 and r.json()["response"]
    # the same token presented straight to the desktop API is just a wrong token
    from fastapi.testclient import TestClient
    import dumbo.sidecar as sc

    direct = TestClient(sc.app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False,
                        headers={"Authorization": f"Bearer {real.token}"})
    assert direct.post("/api/chat", json={"message": "hi"}).status_code == 401


def test_a_streamed_reply_arrives_through_the_gateway(real):
    r = real.client.post("/api/chat/stream", json={"message": "Tell me something short"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = re.findall(r"^event: (\w+)", r.text, re.M)
    assert "done" in events and events[-1] == "done"


def test_history_brief_and_reminders_work_for_a_phone(real):
    assert real.client.get("/api/history").status_code == 200
    assert "greeting" in real.client.get("/api/brief").json()
    made = real.client.post("/api/reminders", json={"text": "call Mum in 2 hours"})
    assert made.status_code == 201
    rid = made.json()["id"]
    assert real.client.post(f"/api/reminders/{rid}/snooze", json={"minutes": 10}).status_code == 200
    assert real.client.post(f"/api/reminders/{rid}/done").json()["state"] == "done"
    assert real.client.delete(f"/api/reminders/{rid}").status_code == 200


def test_a_phone_cannot_reach_what_it_should_not_even_though_the_app_has_it(real):
    for method, path in (("get", "/api/memories"), ("get", "/api/approvals"), ("get", "/api/config"),
                         ("get", "/api/phone"), ("post", "/api/runs"), ("get", "/api/audit"), ("get", "/api/knowledge")):
        assert getattr(real.client, method)(path).status_code == 404, path


def test_the_app_still_refuses_requests_that_skip_the_gateway(anon_client):
    assert anon_client.get("/api/history").status_code == 401


def test_pairing_through_the_real_app_end_to_end(real):
    code = real.codes.new()
    r = real.anon.post("/api/pair", json={"code": code, "name": "iPhone"})
    assert r.status_code == 201
    token = r.json()["token"]
    chat = real.anon.post("/api/chat", json={"message": "Say hello"}, headers={"Authorization": f"Bearer {token}"})
    assert chat.status_code == 200


# ── the desktop's routes ─────────────────────────────────────────────────


def local_phone(agent_config):
    agent_config.phone.host = "127.0.0.1"
    agent_config.phone.port = 0


def test_every_phone_admin_route_needs_the_desktop_token(anon_client):
    for method, path in (("get", "/api/phone"), ("post", "/api/phone/enable"), ("post", "/api/phone/disable"),
                         ("post", "/api/phone/pairing"), ("delete", "/api/devices/dev_x")):
        assert getattr(anon_client, method)(path).status_code == 401, path


def test_phone_access_is_off_until_asked_for(client):
    s = client.get("/api/phone").json()
    assert s["enabled"] is False and s["port"] is None and s["devices"] == [] and s["fingerprint"] is None
    assert client.post("/api/phone/pairing").status_code == 400  # nothing to pair with while it's off


def test_the_default_is_off_and_the_bind_address_is_only_used_on_request(monkeypatch):
    from dumbo.config import PhoneConfig

    monkeypatch.delenv("DUMBO_PHONE", raising=False)
    assert PhoneConfig().enabled is False
    monkeypatch.setenv("DUMBO_PHONE", "1")
    assert PhoneConfig().enabled is True
    monkeypatch.setenv("DUMBO_PHONE", "yes please")
    assert PhoneConfig().enabled is False  # only a plain "1" turns it on


def test_a_whole_pairing_over_real_tls(client):
    import dumbo.sidecar as sc

    local_phone(sc._agent.config)
    st = client.post("/api/phone/enable").json()
    try:
        assert st["enabled"] is True and st["port"] and re.fullmatch(r"[0-9a-f]{64}", st["fingerprint"])
        pairing = client.post("/api/phone/pairing").json()
        assert re.fullmatch(r"[0-9A-Z]{4}(-[0-9A-Z]{4}){3}", pairing["code"]) and pairing["expires_in"] == CODE_TTL_SECONDS
        assert pairing["code"].replace("-", "")[8:] == pin_of(st["fingerprint"])

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        def https(method, path, body=None, token=None):
            conn = http.client.HTTPSConnection("127.0.0.1", st["port"], context=ctx, timeout=30)
            hdrs = {"Content-Type": "application/json"}
            if token:
                hdrs["Authorization"] = f"Bearer {token}"
            conn.request(method, path, json.dumps(body) if body is not None else None, hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            der = conn.sock.getpeercert(binary_form=True)
            conn.close()
            return resp.status, raw, der

        status, raw, der = https("GET", "/api/health")
        assert status == 200 and hashlib.sha256(der).hexdigest() == st["fingerprint"]  # the pin the phone checks

        # transport policy: TLS 1.3 when offered...
        probe = http.client.HTTPSConnection("127.0.0.1", st["port"], context=ctx, timeout=10)
        probe.request("GET", "/api/health")
        probe.getresponse().read()
        assert probe.sock.version() == "TLSv1.3"
        probe.close()
        # ...a forward-secret AEAD suite for a TLS 1.2-only client...
        ctx12 = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx12.check_hostname = False
        ctx12.verify_mode = ssl.CERT_NONE
        ctx12.maximum_version = ssl.TLSVersion.TLSv1_2
        probe = http.client.HTTPSConnection("127.0.0.1", st["port"], context=ctx12, timeout=10)
        probe.request("GET", "/api/health")
        probe.getresponse().read()
        assert probe.sock.version() == "TLSv1.2"
        assert re.fullmatch(r"ECDHE-ECDSA-(AES(128|256)-GCM-SHA(256|384)|CHACHA20-POLY1305)", probe.sock.cipher()[0]), probe.sock.cipher()
        probe.close()
        # ...a client that would only talk CBC (no AEAD) is refused...
        cbc = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        cbc.check_hostname = False
        cbc.verify_mode = ssl.CERT_NONE
        cbc.maximum_version = ssl.TLSVersion.TLSv1_2
        cbc.set_ciphers("ECDHE-ECDSA-AES128-SHA:ECDHE-ECDSA-AES256-SHA@SECLEVEL=0")
        with pytest.raises((ssl.SSLError, OSError)):
            http.client.HTTPSConnection("127.0.0.1", st["port"], context=cbc, timeout=10).request("GET", "/api/health")
        # ...and nothing older than TLS 1.2
        old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        old.check_hostname = False
        old.verify_mode = ssl.CERT_NONE
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            old.set_ciphers("ALL:@SECLEVEL=0")
            old.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
            old.maximum_version = ssl.TLSVersion.TLSv1_1
        with pytest.raises((ssl.SSLError, OSError)):
            http.client.HTTPSConnection("127.0.0.1", st["port"], context=old, timeout=10).request("GET", "/api/health")

        code8 = pairing["code"].replace("-", "")[:8]
        status, raw, _ = https("POST", "/api/pair", {"code": code8, "name": "Test phone"})
        assert status == 201
        token = json.loads(raw)["token"]
        assert https("POST", "/api/pair", {"code": code8, "name": "again"})[0] == 403  # single use

        status, raw, _ = https("POST", "/api/chat", {"message": "Say hello"}, token)
        assert status == 200 and json.loads(raw)["response"]
        status, raw, _ = https("POST", "/api/chat/stream", {"message": "Say hello"}, token)
        assert status == 200 and b"event: done" in raw
        assert https("GET", "/api/memories", None, token)[0] == 404
        assert https("GET", "/api/history")[0] == 401

        devs = client.get("/api/phone").json()["devices"]
        assert [d["name"] for d in devs] == ["Test phone"] and devs[0]["last_seen"]
        assert client.delete(f"/api/devices/{devs[0]['id']}").json() == {"status": "removed"}
        assert https("GET", "/api/history", None, token)[0] == 401  # revoked: refused at once
        assert client.delete(f"/api/devices/{devs[0]['id']}").status_code == 404

        # plain HTTP to the TLS port is not served
        plain = http.client.HTTPConnection("127.0.0.1", st["port"], timeout=5)
        with pytest.raises((http.client.HTTPException, OSError)):
            plain.request("GET", "/api/health")
            plain.getresponse().read()
    finally:
        off = client.post("/api/phone/disable").json()
    assert off["enabled"] is False and off["port"] is None and off["fingerprint"] is None and off["addresses"] == []
    with pytest.raises(OSError):
        http.client.HTTPSConnection("127.0.0.1", st["port"], context=ctx, timeout=3).request("GET", "/api/health")


def test_turning_it_on_twice_is_harmless_and_turning_it_off_ends_pairing(client):
    import dumbo.sidecar as sc

    local_phone(sc._agent.config)
    a = client.post("/api/phone/enable").json()
    try:
        b = client.post("/api/phone/enable").json()
        assert a["port"] == b["port"] and a["fingerprint"] == b["fingerprint"]
        client.post("/api/phone/pairing")
        assert client.get("/api/phone").json()["pairing_expires_in"] > 0
    finally:
        client.post("/api/phone/disable")
    assert client.get("/api/phone").json()["pairing_expires_in"] == 0
    assert client.post("/api/phone/pairing").status_code == 400


def test_a_port_in_use_is_reported_not_crashed(client):
    import socket
    import dumbo.sidecar as sc

    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    try:
        sc._agent.config.phone.host = "127.0.0.1"
        r = client.post("/api/phone/enable", json={"port": blocker.getsockname()[1]})
        assert r.status_code == 400 and "port" in r.json()["detail"].lower()
        assert client.get("/api/phone").json()["enabled"] is False
    finally:
        blocker.close()


def test_the_address_shown_is_one_the_listener_really_answers_on(monkeypatch):
    monkeypatch.setattr(ph, "lan_addresses", lambda: ["192.168.1.20", "10.0.0.5"])
    for wildcard in ("0.0.0.0", "", "::"):  # every interface: this computer's network addresses
        assert ph.reachable_addresses(wildcard) == ["192.168.1.20", "10.0.0.5"]
    # one interface: that one — never a Wi-Fi address the listener doesn't answer on
    assert ph.reachable_addresses("127.0.0.1") == ["127.0.0.1"]
    assert ph.reachable_addresses(" 192.168.1.20 ") == ["192.168.1.20"]
    assert ph.reachable_addresses("::1") == ["::1"]


def test_a_loopback_listener_is_not_advertised_at_the_wifi_address(client, monkeypatch):
    import dumbo.sidecar as sc

    monkeypatch.setattr(ph, "lan_addresses", lambda: ["192.168.1.20"])
    local_phone(sc._agent.config)  # binds 127.0.0.1 — these tests never listen on the network
    try:
        on = client.post("/api/phone/enable").json()
        assert on["addresses"] == ["127.0.0.1"], "the Wi-Fi address would not reach a loopback-only listener"
        assert client.get("/api/phone").json()["addresses"] == ["127.0.0.1"]
        assert client.post("/api/phone/pairing").json()["addresses"] == ["127.0.0.1"]
    finally:
        off = client.post("/api/phone/disable").json()
    assert off["addresses"] == []


def test_the_phone_port_must_be_a_real_unprivileged_port(client):
    assert client.post("/api/phone/enable", json={"port": 80}).status_code == 422
    assert client.post("/api/phone/enable", json={"port": 70000}).status_code == 422


def test_lan_addresses_are_plain_ipv4_and_never_loopback(monkeypatch):
    for ip in ph.lan_addresses():
        assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip) and not ip.startswith(("127.", "169.254.", "0."))
    fake = [(2, 1, 6, "", (ip, 0)) for ip in ("127.0.0.1", "169.254.3.4", "0.0.0.0", "192.168.1.20", "192.168.1.20", "10.0.0.5")]
    monkeypatch.setattr(ph.socket, "getaddrinfo", lambda *a, **k: fake)

    def no_udp(*a, **k):
        raise OSError("no network in this test")

    monkeypatch.setattr(ph.socket, "socket", no_udp)
    # loopback, link-local and 0.* are dropped, the repeat is dropped, order of appearance is kept
    assert ph.lan_addresses() == ["192.168.1.20", "10.0.0.5"]
