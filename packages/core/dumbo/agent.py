"""DumboAgent — the main orchestrator.

Wires together LLM, memory, emotion, STT, and TTS into one
conversational agent that learns over time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from dumbo.config import DumboConfig
from dumbo.emotion import EmotionModel, EmotionState
from dumbo.llm import BaseLLM, create_llm
from dumbo.memory import MemoryStore
from dumbo.stt import BaseSTT, create_stt
from dumbo.tts import BaseTTS, create_tts

try:
    from dumbo_autonomous.agent import AutonomousAgent as _AutonomousAgent
    from dumbo_autonomous.planner import TaskPlanner
    from dumbo_autonomous.safety import AutonomousSafetyGuard
    from dumbo_device.controller import DeviceController
    from dumbo_device.safety import SafetyGuard
    _HAS_AUTONOMOUS = True
except ImportError:
    _HAS_AUTONOMOUS = False


@dataclass
class TurnResult:
    response: str
    emotion: EmotionState
    memories_used: list[str]
    fallback: bool = False
    audio_path: str | None = None  # path to synthesized TTS audio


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
        self.stt: BaseSTT = create_stt(
            provider=self.config.voice.stt_provider,
        )
        self.tts: BaseTTS = create_tts(
            provider=self.config.voice.tts_provider,
            model_path=self.config.voice.tts_model_path,
            speaker_wav=self.config.voice.reference_voice_wav,
        )

        # Autonomous agent (lazy-initialized when first used)
        self._autonomous_agent: Any | None = None

        self.system_prompt = (
            "You are Dumbo, a personal AI assistant and second brain. "
            "You run locally on the user's devices. You are helpful, "
            "curious, and remember what the user tells you. "
            "When you are unsure about what the user wants, ask a "
            "clarifying question instead of guessing. "
            "You can take actions through plugins once they are connected."
        )

    def chat(self, user_message: str) -> TurnResult:
        """Process one user text turn and return Dumbo's response."""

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
        full_system = (
            f"{self.system_prompt}\n\n"
            f"Current emotional state: {emotion_prompt}\n\n"
            f"Relevant memories:\n{memory_context}"
        )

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

        # 7. Extract and store semantic facts
        lower = user_message.lower()
        if any(
            phrase in lower
            for phrase in ["i am", "my name", "i like", "i prefer", "i work"]
        ):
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

    def voice_chat(self, audio_path: str, output_audio_path: str | None = None) -> TurnResult:
        """Full voice pipeline: STT → LLM → TTS.

        1. Transcribe the user's audio
        2. Process through the normal chat flow
        3. Synthesize the response with your custom voice
        """

        # 1. STT: audio → text
        stt_result = self.stt.transcribe(audio_path)
        user_message = stt_result.text

        if not user_message:
            user_message = "[I couldn't hear anything clearly.]"

        # 2. LLM + memory + emotion
        result = self.chat(user_message)

        # 3. TTS: text → audio (your custom voice)
        if output_audio_path:
            tts_result = self.tts.synthesize(result.response, output_audio_path)
            result.audio_path = tts_result.audio_path
            result.fallback = result.fallback or tts_result.fallback

        return result

    def autonomous(
        self,
        goal: str,
        confirmed: bool = False,
        explicit_approval: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Execute a goal autonomously on the user's behalf.

        Dumbo plans the task, checks safety, and executes steps across
        devices and smart home ecosystem.

        Returns a dict with: success, steps_completed, steps_failed, summary
        """
        if not _HAS_AUTONOMOUS:
            return {
                "success": False,
                "error": "Autonomous agent not installed. Run: pip install dumbo-autonomous-agent dumbo-device-control",
                "steps_completed": [],
                "steps_failed": [],
                "summary": "Autonomous mode unavailable",
            }

        if self._autonomous_agent is None:
            # Lazy init: create device controller + safety guard + planner
            device_controller = DeviceController(
                safety_guard=SafetyGuard(
                    risk_tolerance="medium",
                    audit_log_path=str(self.config.data_dir / "audit.log"),
                )
            )
            safety_guard = AutonomousSafetyGuard(risk_tolerance="medium")
            task_planner = TaskPlanner()
            self._autonomous_agent = _AutonomousAgent(
                device_controller=device_controller,
                safety_guard=safety_guard,
                task_planner=task_planner,
            )

        report = self._autonomous_agent.autonomous(
            goal=goal,
            confirmed=confirmed,
            explicit_approval=explicit_approval,
            dry_run=dry_run,
        )

        # Store the goal and result in memory
        self.memory.add(
            tier="episodic",
            content=f"autonomous_goal: {goal}",
            metadata={"success": report.success, "steps": len(report.steps_completed)},
        )

        return {
            "success": report.success,
            "steps_completed": report.steps_completed,
            "steps_failed": report.steps_failed,
            "summary": report.summary,
            "timestamp": report.timestamp,
        }

    def close(self) -> None:
        self.memory.close()
