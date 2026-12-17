"""Text-to-speech for Dumbo.

Supports:
- piper: lightweight CPU-friendly TTS with optional speaker reference
- xtts_v2: zero-shot voice cloning with a 6–30 second reference clip (heavier)
- mock: development stub that prints text instead of synthesizing

Your prepared reference voice lives in:
  packages/voice/dataset/prepared/wavs/0001_reference_000.wav
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class TTSResult:
    audio_path: str | None = None  # path to synthesized WAV
    sample_rate: int = 22050
    duration_seconds: float | None = None
    provider: str = "mock"
    fallback: bool = False


class BaseTTS(ABC):
    @abstractmethod
    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        ...


class MockTTS(BaseTTS):
    """Development stub. Prints text instead of synthesizing audio."""

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        print(f"[MOCK TTS] {text}")
        return TTSResult(
            audio_path=None,
            provider="mock",
            fallback=True,
        )


class PiperTTS(BaseTTS):
    """Piper TTS — lightweight, CPU-friendly, works with your custom voice.

    Uses a fine-tuned Piper model (.onnx) + optional speaker reference WAV.
    See packages/voice/tts/example_piper_config.json for the config format.
    """

    def __init__(self, model_path: str | None = None, speaker_wav: str | None = None) -> None:
        self.model_path = Path(model_path).expanduser() if model_path else None
        self.speaker_wav = Path(speaker_wav).expanduser() if speaker_wav else None
        self._piper = None

    def _load(self) -> Any:
        if self._piper is not None:
            return self._piper
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise ImportError(
                "piper-tts not installed. Run: pip install piper-tts"
            ) from exc

        if not self.model_path or not self.model_path.exists():
            raise FileNotFoundError(
                f"Piper model not found at {self.model_path}. "
                "Train and export your voice first (packages/voice/scripts/)."
            )

        self._piper = PiperVoice.load(str(self.model_path))
        return self._piper

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        try:
            voice = self._load()
        except (ImportError, FileNotFoundError) as exc:
            return TTSResult(provider="piper", fallback=True, audio_path=None)

        import soundfile as sf
        import numpy as np

        wav = voice.synthesize(text)
        sf.write(output_path, wav, voice.config.sample_rate)

        duration = len(wav) / voice.config.sample_rate
        return TTSResult(
            audio_path=output_path,
            sample_rate=voice.config.sample_rate,
            duration_seconds=duration,
            provider="piper",
        )


class XTTSv2(BaseTTS):
    """Coqui XTTS v2 — zero-shot voice cloning.

    Uses your reference WAV (6–30 seconds) to clone the voice without training.
    Better quality than Piper, but larger (~1 GB model) and slower on CPU.
    """

    def __init__(self, speaker_wav: str | None = None, language: str = "en") -> None:
        self.speaker_wav = Path(speaker_wav).expanduser() if speaker_wav else None
        self.language = language
        self._tts = None

    def _load(self) -> Any:
        if self._tts is not None:
            return self._tts
        try:
            from TTS.api import TTS
        except ImportError as exc:
            raise ImportError(
                "TTS (Coqui) not installed. Run: pip install TTS"
            ) from exc

        self._tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2")
        return self._tts

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        try:
            tts = self._load()
        except ImportError as exc:
            return TTSResult(provider="xtts_v2", fallback=True, audio_path=None)

        if not self.speaker_wav or not self.speaker_wav.exists():
            return TTSResult(
                provider="xtts_v2",
                fallback=True,
                audio_path=None,
            )

        tts.tts_to_file(
            text=text,
            speaker_wav=str(self.speaker_wav),
            language=self.language,
            file_path=output_path,
        )

        import soundfile as sf
        info = sf.info(output_path)
        return TTSResult(
            audio_path=output_path,
            sample_rate=info.samplerate,
            duration_seconds=info.duration,
            provider="xtts_v2",
        )


def create_tts(
    provider: str = "mock",
    model_path: str | None = None,
    speaker_wav: str | None = None,
) -> BaseTTS:
    provider = provider.lower()
    if provider == "mock":
        return MockTTS()
    if provider == "piper":
        return PiperTTS(model_path=model_path, speaker_wav=speaker_wav)
    if provider == "xtts_v2":
        return XTTSv2(speaker_wav=speaker_wav)
    raise ValueError(f"Unknown TTS provider: {provider}")
