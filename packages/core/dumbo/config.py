"""Configuration for Dumbo Core.

All settings have sensible defaults. Override via environment variables
prefixed with DUMBO_.

Important: every default is computed when a config object is *constructed*,
not when this module is imported. That is what lets tests (and the sidecar)
point Dumbo at a different data directory with ``DUMBO_DATA_DIR`` after the
fact, without touching the user's real ``~/.dumbo``.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dumbo.hardware import detect_hardware


# ── helpers ──────────────────────────────────────────────────────────────

def _env(name: str, default: str | None = None) -> str | None:
    """Environment lookup that treats an empty string as unset."""
    value = os.getenv(name)
    return value if value not in (None, "") else default


def bundled_resource(*parts: str) -> Path | None:
    """A file or folder shipped *inside* the packaged app, or ``None`` when running from source.

    A frozen (PyInstaller) app unpacks next to its executable; ``sys._MEIPASS`` is where.
    ``DUMBO_RESOURCE_DIR`` stands in for it (tests, and trying a bundle's layout without freezing).
    """
    root = _env("DUMBO_RESOURCE_DIR") or getattr(sys, "_MEIPASS", None)
    if not root:
        return None
    path = Path(root, *parts)
    return path if path.exists() else None


def get_data_dir() -> Path:
    """Where Dumbo keeps its state (memory DB, audit log, voice, models)."""
    return Path(_env("DUMBO_DATA_DIR", "~/.dumbo")).expanduser()


def resolve_model_path() -> str | None:
    """Find the GGUF model to load, without any developer-specific paths.

    Order:
      1. ``DUMBO_MODEL_PATH`` (used as given, even if it doesn't exist yet —
         the loader reports a clear error).
      2. ``<data_dir>/models/ACTIVE`` — a text file naming the chosen model.
      3. The most recently modified ``*.gguf`` in ``<data_dir>/models``.
      4. The most recently modified ``*.gguf`` in the legacy ``~/AI-Models``.
    """
    explicit = _env("DUMBO_MODEL_PATH")
    if explicit:
        return str(Path(explicit).expanduser())

    models_dir = get_data_dir() / "models"
    active = models_dir / "ACTIVE"
    if active.is_file():
        name = active.read_text(encoding="utf-8").strip()
        candidate = (models_dir / name) if name else None
        if candidate and candidate.is_file():
            return str(candidate)

    for directory in (models_dir, Path("~/AI-Models").expanduser()):
        if directory.is_dir():
            ggufs = [p for p in directory.glob("*.gguf") if p.is_file()]
            if ggufs:
                return str(max(ggufs, key=lambda p: p.stat().st_mtime))
    return None


def _default_n_gpu_layers() -> int:
    """-1 = offload every layer (Metal on Apple Silicon); 0 = CPU only."""
    raw = _env("DUMBO_N_GPU_LAYERS")
    if raw is not None:
        return int(raw)
    return -1 if detect_hardware().gpu_offload else 0


# ── config sections ──────────────────────────────────────────────────────

@dataclass
class LLMConfig:
    provider: str = field(default_factory=lambda: _env("DUMBO_LLM_PROVIDER", "llama-cpp") or "llama-cpp")
    model_path: str | None = field(default_factory=resolve_model_path)
    n_ctx: int = field(default_factory=lambda: int(_env("DUMBO_N_CTX", "4096") or 4096))
    n_gpu_layers: int = field(default_factory=_default_n_gpu_layers)
    temperature: float = field(default_factory=lambda: float(_env("DUMBO_TEMPERATURE", "0.3") or 0.3))
    max_tokens: int = field(default_factory=lambda: int(_env("DUMBO_MAX_TOKENS", "512") or 512))


RECOMMENDED_MODELS = {
    "llama-3.2-1b": {
        "size_mb": 800,
        "quant": "Q4_K_M",
        "ram_min_gb": 4,
        "note": "Fastest, simplest tasks. Runs well on CPU.",
    },
    "qwen3.5-4b": {
        "size_mb": 3300,
        "quant": "Q4_K_M",
        "ram_min_gb": 8,
        "note": "Best all-round CPU chat. Apache 2.0.",
    },
    "gemma-4-e2b": {
        "size_mb": 4600,
        "quant": "Q4_K_M",
        "ram_min_gb": 8,
        "note": "Best balance of speed and quality. Apache 2.0.",
    },
    "phi-4-mini": {
        "size_mb": 2500,
        "quant": "Q4_K_M",
        "ram_min_gb": 8,
        "note": "Maths, code, reasoning. MIT licensed.",
    },
}

# TTS backends (all free, CPU-compatible)
TTS_BACKENDS = {
    "kokoro": {
        "size_mb": 327,
        "license": "Apache 2.0",
        "voice_cloning": False,
        "note": "Best quality + permissive license. 82M parameters.",
    },
    "piper": {
        "size_mb": 100,
        "license": "GPL-3.0",
        "voice_cloning": False,
        "note": "Fastest, smallest. Train your own voice.",
    },
    "qwen3-tts": {
        "size_mb": 2000,
        "license": "Apache 2.0",
        "voice_cloning": True,
        "note": "3-20s reference clone. Multilingual.",
    },
    "chatterbox": {
        "size_mb": 100,
        "license": "MIT",
        "voice_cloning": True,
        "note": "Zero-shot cloning. MIT licensed.",
    },
}


@dataclass
class MemoryConfig:
    db_path: str = field(
        default_factory=lambda: _env("DUMBO_MEMORY_DB") or str(get_data_dir() / "memory.db")
    )
    embedding_model: str = field(
        default_factory=lambda: _env("DUMBO_EMBEDDING_MODEL", "all-MiniLM-L6-v2") or "all-MiniLM-L6-v2"
    )
    top_k: int = field(default_factory=lambda: int(_env("DUMBO_TOP_K", "5") or 5))
    # How many recent user+assistant exchanges are replayed to the model each turn.
    history_turns: int = field(default_factory=lambda: int(_env("DUMBO_HISTORY_TURNS", "8") or 8))


@dataclass
class EmotionConfig:
    enabled: bool = field(default_factory=lambda: (_env("DUMBO_EMOTIONS", "1") == "1"))
    decay_rate: float = field(default_factory=lambda: float(_env("DUMBO_EMOTION_DECAY", "0.95") or 0.95))


@dataclass
class VoiceConfig:
    stt_provider: str = field(default_factory=lambda: _env("DUMBO_STT_PROVIDER", "whisper-local") or "whisper-local")
    # faster-whisper model name (downloaded once) or a local model directory (fully offline).
    stt_model: str = field(default_factory=lambda: _env("DUMBO_STT_MODEL", "base.en") or "base.en")
    tts_provider: str = field(default_factory=lambda: _env("DUMBO_TTS_PROVIDER", "kokoro") or "kokoro")
    tts_model_path: str | None = field(default_factory=lambda: _env("DUMBO_TTS_MODEL_PATH"))
    voice_id: str = field(default_factory=lambda: _env("DUMBO_VOICE_ID", "af_bella") or "af_bella")
    # Path to your prepared reference voice WAV (used by Qwen3-TTS/Chatterbox/XTTS voice cloning)
    reference_voice_wav: str | None = field(
        default_factory=lambda: _env("DUMBO_REFERENCE_VOICE_WAV")
        or str(get_data_dir() / "voice" / "reference.wav")
    )
    # Kokoro voice preset (af_bella, af_sarah, am_adam, etc.)
    kokoro_voice: str = field(default_factory=lambda: _env("DUMBO_KOKORO_VOICE", "af_bella") or "af_bella")


def _default_allowed_dirs() -> list[str]:
    """Folders the action tools may read/list. Override with DUMBO_ALLOWED_DIRS (os.pathsep-separated).

    Deliberately *not* the whole home directory: that is where ~/.ssh, browser profiles and
    Dumbo's own data live. The default is the three places people keep their own files.
    """
    raw = _env("DUMBO_ALLOWED_DIRS")
    if raw:
        return [d for d in raw.split(os.pathsep) if d.strip()]
    home = Path.home()
    return [str(home / d) for d in ("Documents", "Desktop", "Downloads")]


@dataclass
class ActionsConfig:
    """What Dumbo may *do* (tools), under which policy, and how far one request may go."""

    enabled: bool = field(default_factory=lambda: (_env("DUMBO_ACTIONS", "1") == "1"))
    allowed_dirs: list[str] = field(default_factory=_default_allowed_dirs)
    # Optional owner policy (YAML). Rejected as a whole if invalid -> the built-in policy applies.
    policy_path: str = field(
        default_factory=lambda: _env("DUMBO_POLICY") or str(get_data_dir() / "policy.yaml")
    )
    max_steps: int = field(default_factory=lambda: int(_env("DUMBO_MAX_STEPS", "6") or 6))
    # MCP servers to connect (same JSON shape as Claude Desktop's). Servers start lazily, the first
    # time actions are used — never for chat-only use.
    mcp_config: str = field(
        default_factory=lambda: _env("DUMBO_MCP_CONFIG") or str(get_data_dir() / "mcp.json")
    )
    # A yes/no critic before any tool call (it can only veto). Off by default: on the 1B model it
    # traded recall for precision (held-out: don't-act 53%->73%, actions 85%->69%) at ~2.3x latency.
    verify: bool = field(default_factory=lambda: (_env("DUMBO_VERIFY_ACTIONS", "0") == "1"))


@dataclass
class KnowledgeConfig:
    """The user's own documents: which index, and how many passages a chat turn may quote."""

    enabled: bool = field(default_factory=lambda: (_env("DUMBO_KNOWLEDGE", "1") == "1"))
    db_path: str = field(
        default_factory=lambda: _env("DUMBO_KNOWLEDGE_DB") or str(get_data_dir() / "knowledge.db")
    )
    top_k: int = field(default_factory=lambda: int(_env("DUMBO_KNOWLEDGE_TOP_K", "3") or 3))


@dataclass
class RemindersConfig:
    """Reminders the user asked for. Off with ``DUMBO_REMINDERS=0``."""

    enabled: bool = field(default_factory=lambda: (_env("DUMBO_REMINDERS", "1") == "1"))
    db_path: str = field(
        default_factory=lambda: _env("DUMBO_REMINDERS_DB") or str(get_data_dir() / "reminders.db")
    )


@dataclass
class PhoneConfig:
    """Phone access is OFF unless asked for: ``DUMBO_PHONE=1`` (or the switch in the desktop app)."""

    enabled: bool = field(default_factory=lambda: (_env("DUMBO_PHONE", "0") == "1"))
    host: str = field(default_factory=lambda: _env("DUMBO_PHONE_HOST") or "0.0.0.0")  # noqa: S104
    port: int = field(default_factory=lambda: int(_env("DUMBO_PHONE_PORT") or 8766))


@dataclass
class DumboConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    emotion: EmotionConfig = field(default_factory=EmotionConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    actions: ActionsConfig = field(default_factory=ActionsConfig)
    knowledge: KnowledgeConfig = field(default_factory=KnowledgeConfig)
    reminders: RemindersConfig = field(default_factory=RemindersConfig)
    phone: PhoneConfig = field(default_factory=PhoneConfig)
    data_dir: Path = field(default_factory=get_data_dir)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
