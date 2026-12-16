"""Lightweight emotion model.

Dumbo's emotional state is a point in (valence, arousal, dominance) space.
It decays toward neutral over time and is nudged by user sentiment and
internal events. The state steers the system prompt and (later) TTS prosody.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class EmotionState:
    valence: float = 0.0   # -1 (negative) to +1 (positive)
    arousal: float = 0.0   # -1 (calm) to +1 (excited)
    dominance: float = 0.0 # -1 (submissive) to +1 (dominant/confident)

    def to_prompt_injection(self) -> str:
        """Convert emotional state into a system-prompt addition."""
        lines = []
        if self.valence > 0.3:
            lines.append("You are feeling upbeat and positive. Keep the tone warm and encouraging.")
        elif self.valence < -0.3:
            lines.append("You are feeling somber or concerned. Be gentle, patient, and supportive.")
        else:
            lines.append("You are feeling neutral and balanced.")

        if self.arousal > 0.3:
            lines.append("You are energetic and alert. Respond with some enthusiasm.")
        elif self.arousal < -0.3:
            lines.append("You are calm and relaxed. Keep responses measured and unhurried.")

        if self.dominance > 0.3:
            lines.append("You are confident and decisive. Offer clear recommendations.")
        elif self.dominance < -0.3:
            lines.append("You are hesitant. Ask before acting and offer options.")

        return " ".join(lines)


class EmotionModel:
    def __init__(self, decay_rate: float = 0.95, enabled: bool = True) -> None:
        self.enabled = enabled
        self.decay_rate = decay_rate
        self.state = EmotionState()

    def nudge(self, delta_valence: float = 0.0, delta_arousal: float = 0.0, delta_dominance: float = 0.0) -> None:
        if not self.enabled:
            return
        self.state.valence = max(-1.0, min(1.0, self.state.valence + delta_valence))
        self.state.arousal = max(-1.0, min(1.0, self.state.arousal + delta_arousal))
        self.state.dominance = max(-1.0, min(1.0, self.state.dominance + delta_dominance))

    def decay(self) -> None:
        """Call each turn to let emotions fade toward neutral."""
        if not self.enabled:
            return
        self.state.valence *= self.decay_rate
        self.state.arousal *= self.decay_rate
        self.state.dominance *= self.decay_rate

    def analyze_sentiment(self, text: str) -> tuple[float, float]:
        """Crude keyword sentiment. Replace with a real model later."""
        text = text.lower()
        positive = sum(word in text for word in ["great", "good", "happy", "love", "excited", "amazing", "thank"])
        negative = sum(word in text for word in ["bad", "sad", "angry", "hate", "terrible", "awful", "frustrated"])
        excited = sum(word in text for word in ["!", "wow", "amazing", "incredible", "urgent"])
        valence = (positive - negative) / 10.0
        arousal = excited / 10.0
        return max(-1.0, min(1.0, valence)), max(-1.0, min(1.0, arousal))
