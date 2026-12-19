"""Configuration for Dumbo Core.

All settings have sensible defaults. Override via environment variables
prefixed with DUMBO_ or a config file at ~/.dumbo/config.yaml.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class LLMConfig:
    provider: str = os.getenv("DUMBO_LLM_PROVIDER", "llama-cpp")
    model_path: str | None = os.getenv("DUMBO_MODEL_PATH", "/Users/axyzpro/AI-Models/llama-3.2-1b-instruct-q4_k_m.gguf")
    # Your downloaded model: /Users/axyzpro/AI-Models/llama-3.2-1b-instruct-q4_k_m.gguf
    # Override with DUMBO_MODEL_PATH env var if needed.
    n_ctx: int = int(os.getenv("DUMBO_N_CTX", "4096"))
    n_gpu_layers: int = int(os.getenv("DUMBO_N_GPU_LAYERS", "0"))  # 0 = CPU-only
    temperature: float = float(os.getenv("DUMBO_TEMPERATURE", "0.7"))
    max_tokens: int = int(os.getenv("DUMBO_MAX_TOKENS", "512"))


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
    db_path: str = os.getenv("DUMBO_MEMORY_DB", "~/.dumbo/memory.db")
    embedding_model: str = os.getenv("DUMBO_EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    top_k: int = int(os.getenv("DUMBO_TOP_K", "5"))


@dataclass
class EmotionConfig:
    enabled: bool = os.getenv("DUMBO_EMOTIONS", "1") == "1"
    decay_rate: float = float(os.getenv("DUMBO_EMOTION_DECAY", "0.95"))


@dataclass
class VoiceConfig:
    stt_provider: str = os.getenv("DUMBO_STT_PROVIDER", "whisper-local")
    tts_provider: str = os.getenv("DUMBO_TTS_PROVIDER", "kokoro")
    tts_model_path: str | None = os.getenv("DUMBO_TTS_MODEL_PATH")
    voice_id: str = os.getenv("DUMBO_VOICE_ID", "af_bella")
    # Path to your prepared reference voice WAV (used by Qwen3-TTS/Chatterbox/XTTS voice cloning)
    reference_voice_wav: str | None = os.getenv(
        "DUMBO_REFERENCE_VOICE_WAV",
        str(Path("~/.dumbo/voice/reference.wav").expanduser()),
    )
    # Kokoro voice preset (af_bella, af_sarah, am_adam, etc.)
    kokoro_voice: str = os.getenv("DUMBO_KOKORO_VOICE", "af_bella")


@dataclass
class DumboConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    emotion: EmotionConfig = field(default_factory=EmotionConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    data_dir: Path = Path(os.getenv("DUMBO_DATA_DIR", "~/.dumbo")).expanduser()

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
