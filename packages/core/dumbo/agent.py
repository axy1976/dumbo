"""DumboAgent — the main orchestrator.

Wires together LLM, memory, emotion, and (soon) voice/actions into one
conversational agent that learns over time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from dumbo.config import DumboConfig
from dumbo.emotion import EmotionModel, EmotionState
from dumbo.llm import BaseLLM, create_llm
from dumbo.memory import MemoryStore


@dataclass
class TurnResult:
    response: str
    emotion: EmotionState
    memories_used: list[str]
    fallback: bool = False


class DumboAgent:
    def __init__(self, config: DumboConfig | None = None) -> None:
        self.config = config or DumboConfig()
        self.config.ensure_dirs()

        self.llm: BaseLLM = create_llm(self.config)
        self.memory: MemoryStore = MemoryStore(
            db_path=self.config.memory.db_path,
            embedding_model=self.config.memory.embedding_model,
        )
        self.emotion: EmotionModel = EmotionModel(
            decay_rate=self.config.emotion.decay_rate,
            enabled=self.config.emotion.enabled,
        )

        self.system_prompt = (
            "You are Dumbo, a personal AI assistant and second brain. "
            "You run locally on the user's devices. You are helpful, "
            "curious, and remember what the user tells you. "
            "When you are unsure about what the user wants, ask a "
            "clarifying question instead of guessing. "
            "You can take actions through plugins once they are connected."
        )

    def chat(self, user_message: str) -> TurnResult:
        """Process one user turn and return Dumbo's response."""

        # 1. Decay emotion from previous turn
        self.emotion.decay()

        # 2. Analyze user sentiment and nudge emotion
        delta_v, delta_a = self.emotion.analyze_sentiment(user_message)
        self.emotion.nudge(delta_valence=delta_v, delta_arousal=delta_a)

        # 3. Retrieve relevant memories
        memories = self.memory.search(user_message, top_k=self.config.memory.top_k)
        memory_context = "\n".join(f"- {m.content}" for m in memories) or "(none yet)"

        # 4. Build emotion-aware system prompt
        emotion_prompt = self.emotion.state.to_prompt_injection()
        full_system = f"{self.system_prompt}\n\nCurrent emotional state: {emotion_prompt}\n\nRelevant memories:\n{memory_context}"

        # 5. Generate response
        response = self.llm.generate(
            system_prompt=full_system,
            user_prompt=user_message,
        )

        # 6. Store this turn in memory (working tier)
        self.memory.add(
            tier="working",
            content=f"user: {user_message}",
            metadata={"role": "user"},
        )
        self.memory.add(
            tier="working",
            content=f"assistant: {response.text}",
            metadata={"role": "assistant", "model": response.model},
        )

        # 7. Extract and store semantic facts (naive: store any message with "I am" or "my")
        lower = user_message.lower()
        if any(phrase in lower for phrase in ["i am", "my name", "i like", "i prefer", "i work"]):
            self.memory.add(
                tier="semantic",
                content=user_message,
                metadata={"source": "user_statement"},
            )

        return TurnResult(
            response=response.text,
            emotion=self.emotion.state,
            memories_used=[m.content for m in memories],
            fallback=response.fallback,
        )

    def close(self) -> None:
        self.memory.close()
