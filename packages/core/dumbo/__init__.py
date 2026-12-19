"""Dumbo Core — local-first AI brain.

Dumbo is your second brain: it remembers what you ask, learns your preferences,
speaks with your custom voice, and develops an emotional personality.
"""

__version__ = "0.1.0"

from dumbo.agent import DumboAgent, TurnResult
from dumbo.config import DumboConfig, RECOMMENDED_MODELS, TTS_BACKENDS
from dumbo.emotion import EmotionModel
from dumbo.llm import BaseLLM, create_llm
from dumbo.memory import MemoryStore
from dumbo.mcp import MCPClient, MCPServer, MCPTool
from dumbo.stt import BaseSTT, create_stt, STTResult
from dumbo.tts import BaseTTS, create_tts, TTSResult

__all__ = [
    "DumboAgent",
    "TurnResult",
    "MemoryStore",
    "EmotionModel",
    "BaseLLM",
    "create_llm",
    "BaseSTT",
    "create_stt",
    "STTResult",
    "BaseTTS",
    "create_tts",
    "TTSResult",
    "MCPClient",
    "MCPServer",
    "MCPTool",
    "RECOMMENDED_MODELS",
    "TTS_BACKENDS",
]
