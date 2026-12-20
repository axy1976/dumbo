"""The sidecar must only answer Dumbo's own shell (BUILD_LOG Entry 19, F4)."""

from __future__ import annotations

import os
import stat

import pytest

from dumbo.security import (
    LocalGuardMiddleware,
    SecuritySettings,
    host_only,
    load_or_create_token,
    settings_from_env,
)
from conftest import TEST_TOKEN


# ── token ────────────────────────────────────────────────────────────────

def test_no_token_is_unauthorized(anon_client):
    r = anon_client.post("/api/chat", json={"message": "hi"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorized"


def test_wrong_token_is_unauthorized(anon_client):
    r = anon_client.post("/api/chat", json={"message": "hi"}, headers={"Authorization": "Bearer nope-nope-nope-nope"})
    assert r.status_code == 401


def test_token_via_either_header(anon_client):
    ok1 = anon_client.get("/api/config", headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    ok2 = anon_client.get("/api/config", headers={"X-Dumbo-Token": TEST_TOKEN})
    assert ok1.status_code == ok2.status_code == 200


def test_every_route_but_health_requires_token(anon_client, sidecar_app):
    public = {("GET", "/api/health")}
    for route in sidecar_app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            if (method, path) in public:
                continue
            r = anon_client.request(method, path, json={})
            assert r.status_code == 401, f"{method} {path} reachable without a token"


def test_health_is_public_but_reveals_nothing_sensitive(anon_client):
    r = anon_client.get("/api/health")
    assert r.status_code == 200
    assert set(r.json()) == {"status", "agent_loaded"}


def test_unconfigured_security_fails_closed(sidecar_app, client):
    sidecar_app.state.security = None
    assert client.get("/api/config").status_code == 503


# ── host / origin (DNS rebinding, CSRF) ──────────────────────────────────

def test_dns_rebinding_host_is_rejected_even_with_valid_token(client):
    r = client.get("/api/config", headers={"Host": "evil.example:8765"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "bad_host"


def test_foreign_origin_is_rejected_even_with_valid_token(client):
    r = client.post("/api/chat", json={"message": "hi"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "bad_origin"


def test_null_origin_is_rejected(client):
    assert client.get("/api/config", headers={"Origin": "null"}).status_code == 403


def test_own_webview_origin_is_accepted(client):
    assert client.get("/api/config", headers={"Origin": "tauri://localhost"}).status_code == 200


def test_no_origin_header_is_accepted_for_native_clients(client):
    assert client.get("/api/config").status_code == 200


def test_no_cors_headers_are_ever_sent(client):
    r = client.get("/api/config", headers={"Origin": "tauri://localhost"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


@pytest.mark.parametrize("header,expected", [
    ("127.0.0.1:8765", "127.0.0.1"),
    ("localhost", "localhost"),
    ("LOCALHOST:1", "localhost"),
    ("[::1]:8765", "[::1]"),
    ("localhost.evil.com:80", "localhost.evil.com"),
])
def test_host_parsing(header, expected):
    assert host_only(header) == expected


def test_lookalike_hosts_are_not_loopback(client):
    for host in ("localhost.evil.com", "127.0.0.1.evil.com", "0.0.0.0"):
        assert client.get("/api/config", headers={"Host": host}).status_code == 403


# ── settings / token storage ─────────────────────────────────────────────

def test_short_tokens_are_refused():
    with pytest.raises(ValueError):
        SecuritySettings(token="short")


def test_env_token_is_used_and_nothing_is_written(monkeypatch, tmp_path):
    monkeypatch.setenv("DUMBO_API_TOKEN", "a" * 32)
    token, source = load_or_create_token(tmp_path)
    assert (token, source) == ("a" * 32, "env")
    assert not (tmp_path / "sidecar.token").exists()


def test_generated_token_file_is_owner_only(tmp_path):
    token, source = load_or_create_token(tmp_path)
    path = tmp_path / "sidecar.token"
    assert source == str(path) and len(token) >= 32
    assert path.read_text() == token
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_generated_tokens_are_unique(tmp_path):
    assert load_or_create_token(tmp_path)[0] != load_or_create_token(tmp_path)[0]


def test_extra_hosts_and_origins_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DUMBO_API_TOKEN", "b" * 32)
    monkeypatch.setenv("DUMBO_ALLOWED_HOSTS", "My-Mac.local, 192.168.1.5")
    monkeypatch.setenv("DUMBO_ALLOWED_ORIGINS", "https://app.example")
    settings, _ = settings_from_env(tmp_path)
    assert {"my-mac.local", "192.168.1.5"} <= settings.allowed_hosts
    assert "https://app.example" in settings.allowed_origins


def test_middleware_is_pure_asgi_so_streaming_is_not_buffered():
    # BaseHTTPMiddleware would buffer SSE; ours must not subclass it.
    from starlette.middleware.base import BaseHTTPMiddleware
    assert not issubclass(LocalGuardMiddleware, BaseHTTPMiddleware)
