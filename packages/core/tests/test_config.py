"""Config is computed at construction time and is sandboxable."""

from __future__ import annotations

from pathlib import Path

from dumbo.config import DumboConfig, get_data_dir, resolve_model_path
from dumbo.hardware import detect_hardware


def test_data_dir_follows_env_at_construction(isolated_dumbo_home, tmp_path, monkeypatch):
    assert DumboConfig().data_dir == isolated_dumbo_home
    # Changing the env *after import* is honoured — the original bug was import-time reads.
    other = tmp_path / "elsewhere"
    monkeypatch.setenv("DUMBO_DATA_DIR", str(other))
    cfg = DumboConfig()
    assert cfg.data_dir == other
    assert Path(cfg.memory.db_path) == other / "memory.db"
    assert Path(cfg.voice.reference_voice_wav) == other / "voice" / "reference.wav"


def test_explicit_db_path_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("DUMBO_MEMORY_DB", str(tmp_path / "custom.db"))
    assert DumboConfig().memory.db_path == str(tmp_path / "custom.db")


def test_no_developer_specific_default_path():
    # Nothing on disk in the sandbox, so there must be no hard-coded fallback.
    assert resolve_model_path() is None
    assert DumboConfig().llm.model_path is None


def test_model_env_override_is_used_verbatim(monkeypatch, tmp_path):
    monkeypatch.setenv("DUMBO_MODEL_PATH", str(tmp_path / "x.gguf"))
    assert resolve_model_path() == str(tmp_path / "x.gguf")


def test_model_discovery_prefers_active_then_newest(isolated_dumbo_home):
    models = isolated_dumbo_home / "models"
    models.mkdir()
    old, new = models / "old.gguf", models / "new.gguf"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    import os, time
    os.utime(old, (time.time() - 100, time.time() - 100))
    assert resolve_model_path() == str(new)  # newest wins
    (models / "ACTIVE").write_text("old.gguf\n")
    assert resolve_model_path() == str(old)  # ACTIVE wins over mtime
    (models / "ACTIVE").write_text("missing.gguf\n")
    assert resolve_model_path() == str(new)  # stale ACTIVE falls back safely


def test_legacy_ai_models_dir_still_found():
    legacy = Path("~/AI-Models").expanduser()  # HOME is sandboxed by conftest
    legacy.mkdir()
    (legacy / "m.gguf").write_bytes(b"x")
    assert resolve_model_path() == str(legacy / "m.gguf")


def test_ram_override_and_gpu_default(monkeypatch):
    monkeypatch.setenv("DUMBO_RAM_GB", "8")
    assert detect_hardware().ram_gb == 8.0
    monkeypatch.setenv("DUMBO_N_GPU_LAYERS", "7")
    assert DumboConfig().llm.n_gpu_layers == 7
    monkeypatch.delenv("DUMBO_N_GPU_LAYERS")
    hw = detect_hardware()
    assert DumboConfig().llm.n_gpu_layers == (-1 if hw.gpu_offload else 0)


def test_get_data_dir_matches_config():
    assert get_data_dir() == DumboConfig().data_dir
