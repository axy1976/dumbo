"""Tests for Dumbo Sidecar (FastAPI HTTP server)."""

from fastapi.testclient import TestClient
import dumbo.sidecar as sidecar_module
from dumbo.config import DumboConfig
from dumbo.agent import DumboAgent


def setup_function():
    """Initialize the agent before each test (simulates startup event)."""
    config = DumboConfig()
    config.ensure_dirs()
    config.llm.provider = "mock"
    agent = DumboAgent(config)
    sidecar_module._agent = agent
    sidecar_module._config = config


def test_health_endpoint():
    client = TestClient(sidecar_module.app)
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["agent_loaded"] is True


def test_config_endpoint():
    client = TestClient(sidecar_module.app)
    response = client.get("/api/config")
    assert response.status_code == 200
    data = response.json()
    assert "provider" in data
    assert "emotions" in data
    assert "tts_provider" in data
    assert "kokoro_voice" in data


def test_models_endpoint():
    client = TestClient(sidecar_module.app)
    response = client.get("/api/models")
    assert response.status_code == 200
    data = response.json()
    assert len(data) >= 4
    names = [m["name"] for m in data]
    assert "llama-3.2-1b" in names
    assert "qwen3.5-4b" in names
    assert "gemma-4-e2b" in names
    assert "phi-4-mini" in names


def test_tts_backends_endpoint():
    client = TestClient(sidecar_module.app)
    response = client.get("/api/tts-backends")
    assert response.status_code == 200
    data = response.json()
    names = [b["name"] for b in data]
    assert "kokoro" in names
    assert "piper" in names
    assert "qwen3-tts" in names
    assert "chatterbox" in names


def test_chat_endpoint():
    client = TestClient(sidecar_module.app)
    response = client.post("/api/chat", json={"message": "Hello Dumbo"})
    assert response.status_code == 200
    data = response.json()
    assert "response" in data
    assert "emotion" in data
    assert "memories_used" in data
    assert "fallback" in data
    assert data["response"]


def test_shutdown_endpoint():
    client = TestClient(sidecar_module.app)
    response = client.post("/api/shutdown")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "shutting down"
