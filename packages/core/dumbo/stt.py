"""Speech-to-text for Dumbo.

Supports:
- faster-whisper: local, CPU-friendly speech-to-text
- mock: development stub
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class STTResult:
    text: str
    language: str = "en"
    duration_seconds: float | None = None
    provider: str = "mock"
    fallback: bool = False
    error: str | None = None


class BaseSTT(ABC):
    @abstractmethod
    def transcribe(self, audio_path: str, **kwargs: Any) -> STTResult:
        ...


class MockSTT(BaseSTT):
    """Development stub. Returns a placeholder transcription."""

    def transcribe(self, audio_path: str, **kwargs: Any) -> STTResult:
        return STTResult(
            text="[MOCK STT] I heard your audio.",
            provider="mock",
            fallback=True,
        )


class FasterWhisperSTT(BaseSTT):
    """Local speech-to-text via faster-whisper."""

    def __init__(self, model_size: str = "base.en") -> None:
        self.model_size = model_size
        self._model = None

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ImportError(
                "faster-whisper not installed. Run: pip install faster-whisper"
            ) from exc

        try:
            self._model = WhisperModel(
                self.model_size, device="cpu", compute_type="int8", local_files_only=True
            )
        except Exception:
            # Not cached yet (first run only): download once, then it's local.
            self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
        return self._model

    def transcribe(self, audio_path: str, **kwargs: Any) -> STTResult:
        try:
            model = self._load()
            segments, info = model.transcribe(audio_path, beam_size=5, vad_filter=True)
            text = " ".join(seg.text for seg in segments).strip()
        except Exception as exc:  # missing package, model not downloaded/offline, bad audio…
            return STTResult(
                text="",
                provider="faster-whisper",
                fallback=True,
                error=f"{type(exc).__name__}: {exc}",
            )

        return STTResult(
            text=text,
            language=info.language,
            duration_seconds=info.duration,
            provider="faster-whisper",
        )


def create_stt(provider: str = "mock", model_size: str = "base.en") -> BaseSTT:
    provider = provider.lower()
    if provider == "mock":
        return MockSTT()
    if provider == "whisper-local":
        return FasterWhisperSTT(model_size=model_size)
    raise ValueError(f"Unknown STT provider: {provider}")
