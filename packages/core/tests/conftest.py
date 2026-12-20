"""Shared test fixtures.

Every test runs against a throwaway data directory. Before this existed the
suite wrote into the developer's real ``~/.dumbo/memory.db`` (see BUILD_LOG
Entry 19, finding F7). ``DumboConfig`` reads its environment at construction
time, so setting these variables per test is enough.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Model caches live under ``~``. The per-test fixture below sandboxes HOME, which would
# also hide the Hugging Face cache and make every test process re-download ~250 MB of
# models (it did — BUILD_LOG Entry 21). Pin the cache to the real, read-only location
# *now* (HOME is still real at import time) and forbid network access from tests.
os.environ["HF_HOME"] = os.environ.get("HF_HOME") or str(Path.home() / ".cache" / "huggingface")
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

# Env vars that would leak the developer's machine into a test run.
_LEAKY = (
    "DUMBO_MODEL_PATH",
    "DUMBO_MEMORY_DB",
    "DUMBO_REFERENCE_VOICE_WAV",
    "DUMBO_N_GPU_LAYERS",
    "DUMBO_RAM_GB",
    "DUMBO_API_TOKEN",
)


TEST_TOKEN = "test-token-0123456789abcdef"


@pytest.fixture
def sidecar_app():
    """The sidecar app wired to a mock-LLM agent, with security configured.

    The lifespan is *not* run (no ``with TestClient``), so no real model loads.
    """
    from dumbo.agent import DumboAgent
    from dumbo.config import DumboConfig
    import dumbo.sidecar as sidecar_module
    from dumbo.security import SecuritySettings

    config = DumboConfig()
    config.ensure_dirs()
    config.llm.provider = "mock"
    config.voice.tts_provider = "mock"
    agent = DumboAgent(config)
    sidecar_module._agent = agent
    sidecar_module._config = config
    sidecar_module.app.state.security = SecuritySettings(token=TEST_TOKEN)
    sidecar_module.app.state.llm_status = {"mode": "mock", "error": None}
    yield sidecar_module.app
    if sidecar_module._phone_access is not None:  # never leave a listener or a stale data dir behind
        sidecar_module._phone_access.close()
        sidecar_module._phone_access = None
    sidecar_module._agent = None
    sidecar_module._config = None
    agent.close()


@pytest.fixture
def client(sidecar_app):
    """Authenticated client — behaves like Dumbo's own desktop shell."""
    from fastapi.testclient import TestClient

    return TestClient(
        sidecar_app,
        base_url="http://127.0.0.1:8765",
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
        raise_server_exceptions=False,
    )


@pytest.fixture
def anon_client(sidecar_app):
    """Client with no credentials (what a hostile local process / web page looks like)."""
    from fastapi.testclient import TestClient

    return TestClient(sidecar_app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def isolated_dumbo_home(tmp_path, monkeypatch):
    """Point Dumbo (and ``~``) at a per-test temp directory."""
    data_dir = tmp_path / "dumbo-data"
    data_dir.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    for name in _LEAKY:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DUMBO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("HOME", str(home))  # so "~/AI-Models" etc. resolve inside the sandbox
    yield data_dir
