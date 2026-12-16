"""Dumbo Core — local-first AI brain.

Dumbo is your second brain: it remembers what you ask, learns your preferences,
speaks with your custom voice, and develops an emotional personality.
"""

__version__ = "0.1.0"

from dumbo.agent import DumboAgent
from dumbo.memory import MemoryStore
from dumbo.emotion import EmotionModel
from dumbo.llm import BaseLLM, create_llm

__all__ = ["DumboAgent", "MemoryStore", "EmotionModel", "BaseLLM", "create_llm"]
