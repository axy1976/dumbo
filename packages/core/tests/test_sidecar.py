"""Tests for the Dumbo sidecar (FastAPI HTTP server)."""

from __future__ import annotations

import wave
from pathlib import Path


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["agent_loaded"] is True


def test_config_endpoint(client):
    response = client.get("/api/config")
    assert response.status_code == 200
    data = response.json()
    assert "provider" in data
    assert "emotions" in data
    assert "tts_provider" in data
    assert "kokoro_voice" in data
    assert data["llm_status"]["mode"] == "mock"
    assert data["hardware"]["ram_gb"] >= 0


def test_models_endpoint(client):
    response = client.get("/api/models")
    assert response.status_code == 200
    names = [m["name"] for m in response.json()]
    assert len(names) >= 4
    for expected in ("llama-3.2-1b", "qwen3.5-4b", "gemma-4-e2b", "phi-4-mini"):
        assert expected in names


def test_tts_backends_endpoint(client):
    response = client.get("/api/tts-backends")
    assert response.status_code == 200
    names = [b["name"] for b in response.json()]
    for expected in ("kokoro", "piper", "qwen3-tts", "chatterbox"):
        assert expected in names


def test_chat_endpoint(client):
    response = client.post("/api/chat", json={"message": "Hello Dumbo"})
    assert response.status_code == 200
    data = response.json()
    for key in ("response", "emotion", "memories_used", "fallback"):
        assert key in data
    assert data["response"]


def test_chat_rejects_empty_and_oversized_messages(client):
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/chat", json={"message": "x" * 8001}).status_code == 422


def test_speak_endpoint_regression(client, tmp_path):
    """Was HTTP 500: the handler read ``req.output`` which the model didn't declare (F3)."""
    r = client.post("/api/speak", json={"text": "hello", "output": str(tmp_path / "o.wav")})
    assert r.status_code == 200
    assert r.json()["provider"] == "mock"
    # And without an explicit output path:
    assert client.post("/api/speak", json={"text": "hello"}).status_code == 200


def test_autonomous_endpoint_regression(client):
    """Was HTTP 500: the handler read ``report.success`` on a dict (F3)."""
    r = client.post("/api/autonomous", json={"goal": "turn off the lights", "dry_run": True})
    assert r.status_code == 200
    body = r.json()
    assert set(body) >= {"success", "steps_completed", "steps_failed", "summary", "timestamp"}


def test_voice_endpoint_with_silence_reports_nothing_heard(client, tmp_path):
    wav = tmp_path / "silence.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000)
    r = client.post("/api/voice", json={"audio": str(wav), "output": str(tmp_path / "reply.wav")})
    assert r.status_code == 200
    assert r.json()["transcription"] == ""  # core must not invent a question from silence


def test_voice_rejects_paths_outside_allowed_roots(client):
    """A caller must not be able to make the sidecar read arbitrary files."""
    r = client.post("/api/voice", json={"audio": "/etc/hosts"})
    assert r.status_code == 400
    # A write target outside the temp/data dirs must be refused (here: system dir, never created).
    r = client.post("/api/speak", json={"text": "hi", "output": "/usr/local/evil.wav"})
    assert r.status_code == 400
    assert not Path("/usr/local/evil.wav").exists()


def test_voice_rejects_path_traversal(client, tmp_path):
    sneaky = str(tmp_path / ".." / ".." / ".." / ".." / "etc" / "hosts")
    assert client.post("/api/voice", json={"audio": sneaky}).status_code == 400


def test_unhandled_errors_do_not_leak_internals(client, sidecar_app, monkeypatch):
    import dumbo.sidecar as sidecar_module

    def boom(*_a, **_k):
        raise RuntimeError("secret internal detail /Users/someone/private")

    monkeypatch.setattr(sidecar_module._agent, "chat", boom)
    r = client.post("/api/chat", json={"message": "hi"})
    assert r.status_code == 500
    assert "secret" not in r.text and "/Users" not in r.text
    assert r.json()["error"]["code"] == "internal"


def test_health_stays_responsive_while_a_turn_is_running(client, sidecar_app, monkeypatch):
    """Endpoints are sync ``def`` (thread pool), so a slow turn can't freeze the server."""
    import threading
    import time
    import dumbo.sidecar as sidecar_module

    started, release = threading.Event(), threading.Event()
    real_chat = sidecar_module._agent.chat

    def slow_chat(msg):
        started.set()
        release.wait(5)
        return real_chat(msg)

    monkeypatch.setattr(sidecar_module._agent, "chat", slow_chat)
    t = threading.Thread(target=lambda: client.post("/api/chat", json={"message": "hi"}))
    t.start()
    assert started.wait(5)
    t0 = time.time()
    assert client.get("/api/health").status_code == 200
    assert time.time() - t0 < 1.0
    release.set()
    t.join(10)


def test_shutdown_endpoint(client):
    response = client.post("/api/shutdown")
    assert response.status_code == 200
    assert response.json()["status"] == "shutting down"


# ── streaming ────────────────────────────────────────────────────────────

def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((lines["event"], __import__("json").loads(lines["data"])))
    return events


def test_chat_stream_sends_tokens_then_a_done_event(client):
    r = client.post("/api/chat/stream", json={"message": "Hello Dumbo"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(r.text)
    kinds = [k for k, _ in events]
    assert kinds[-1] == "done" and kinds.count("done") == 1 and kinds.count("token") >= 2
    assert "".join(d["t"] for k, d in events if k == "token").strip() == events[-1][1]["response"]
    assert events[-1][1]["session_id"]


def test_stream_requires_the_token_and_the_right_origin(anon_client, client):
    assert anon_client.post("/api/chat/stream", json={"message": "hi"}).status_code == 401
    assert client.post("/api/chat/stream", json={"message": "hi"}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_stream_validates_input(client):
    assert client.post("/api/chat/stream", json={"message": ""}).status_code == 422


def test_server_still_serves_after_a_stream_finishes(client):
    client.post("/api/chat/stream", json={"message": "one"})
    assert client.post("/api/chat", json={"message": "two"}).status_code == 200  # lock was released


# ── history / sessions ───────────────────────────────────────────────────

def test_history_and_new_session(client):
    client.post("/api/chat", json={"message": "Hello Dumbo"})
    h = client.get("/api/history").json()
    assert [m["role"] for m in h["messages"]] == ["user", "assistant"]
    sid = h["session_id"]
    new = client.post("/api/sessions/new").json()["session_id"]
    assert new != sid and client.get("/api/history").json()["messages"] == []


# ── memory management API ────────────────────────────────────────────────

def test_memory_crud_roundtrip(client):
    created = client.post("/api/memories", json={"content": "My locker code is 4821", "importance": 1.0, "pinned": True})
    assert created.status_code == 201
    mid = created.json()["id"]
    assert created.json()["pinned"] is True

    listed = client.get("/api/memories").json()
    assert [m["id"] for m in listed] == [mid]

    found = client.get("/api/memories", params={"q": "locker code"}).json()
    assert found and found[0]["id"] == mid and found[0]["score"] > 0

    patched = client.patch(f"/api/memories/{mid}", json={"content": "My locker code is 9999", "pinned": False}).json()
    assert patched["content"].endswith("9999") and patched["pinned"] is False

    assert client.get("/api/memories/stats").json()["by_tier"]["semantic"] == 1
    assert client.delete(f"/api/memories/{mid}").status_code == 200
    assert client.delete(f"/api/memories/{mid}").status_code == 404
    assert client.get("/api/memories").json() == []


def test_memory_api_validation(client):
    assert client.post("/api/memories", json={"content": ""}).status_code == 422
    assert client.post("/api/memories", json={"content": "x", "tier": "working"}).status_code == 422
    assert client.post("/api/memories", json={"content": "x", "importance": 2}).status_code == 422
    assert client.patch("/api/memories/nope", json={"pinned": True}).status_code == 404


def test_memory_api_requires_the_token(anon_client):
    assert anon_client.get("/api/memories").status_code == 401
    assert anon_client.delete("/api/memories/x").status_code == 401
