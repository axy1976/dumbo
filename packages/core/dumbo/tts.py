"""Text-to-speech for Dumbo.

Supports:
- mock: development stub that prints text instead of synthesizing
- kokoro: Kokoro-82M (Apache 2.0, 327 MB, natural voice, best free quality)
- piper: lightweight CPU-friendly TTS (GPL-3.0, 63-137 MB/voice)
- qwen3-tts: voice cloning from 3-20s reference (Apache 2.0, ~2 GB)
- chatterbox: zero-shot voice cloning (MIT, ~110M params)
- xtts_v2: zero-shot voice cloning (non-commercial, ~1 GB) — NOT recommended for commercial use

Your prepared reference voice lives in:
  packages/voice/dataset/prepared/wavs/0001_reference_000.wav
  ~/.dumbo/voice/reference.wav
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


class KokoroTTS(BaseTTS):
    """Kokoro-82M TTS — best free quality + Apache 2.0 license.

    82 million parameters, ~327 MB, runs on CPU. Natural-sounding preset voices.
    Does NOT do voice cloning — you choose from built-in voices.
    See: https://github.com/hexgrad/kokoro
    """

    def __init__(
        self,
        model_path: str | None = None,
        voice: str = "af_bella",
        language: str = "en",
    ) -> None:
        self.model_path = Path(model_path).expanduser() if model_path else None
        self.voice = voice
        self.language = language
        self._kokoro = None

    def _load(self) -> Any:
        if self._kokoro is not None:
            return self._kokoro
        try:
            from kokoro import KModel
        except ImportError as exc:
            raise ImportError(
                "kokoro not installed. Run: pip install kokoro"
            ) from exc

        model_file = self.model_path or Path("~/.dumbo/tts/kokoro-v1.0.pth").expanduser()
        if not model_file.exists():
            raise FileNotFoundError(
                f"Kokoro model not found at {model_file}. "
                "Download from: https://huggingface.co/hexgrad/Kokoro-82M"
            )

        self._kokoro = KModel(model=str(model_file), voice=self.voice, language=self.language)
        return self._kokoro

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        try:
            kokoro = self._load()
            import soundfile as sf

            audio, sample_rate = kokoro.synthesize(text)
            sf.write(output_path, audio, sample_rate)
        except Exception:  # not installed / weights missing / API mismatch → caller falls back
            return TTSResult(provider="kokoro", fallback=True, audio_path=None)

        duration = len(audio) / sample_rate
        return TTSResult(
            audio_path=output_path,
            sample_rate=sample_rate,
            duration_seconds=duration,
            provider="kokoro",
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


class Qwen3TTS(BaseTTS):
    """Qwen3-TTS — voice cloning from 3-20 second reference clip.

    Apache 2.0 licensed. ~2 GB for 0.6B model. Supports 10 languages.
    See: https://huggingface.co/Qwen/Qwen3-TTS
    """

    def __init__(
        self,
        model_path: str | None = None,
        speaker_wav: str | None = None,
        language: str = "en",
    ) -> None:
        self.model_path = Path(model_path).expanduser() if model_path else None
        self.speaker_wav = Path(speaker_wav).expanduser() if speaker_wav else None
        self.language = language
        self._tts = None

    def _load(self) -> Any:
        if self._tts is not None:
            return self._tts
        try:
            from qwen3_tts import Qwen3TTS as Qwen3TTSEngine
        except ImportError as exc:
            raise ImportError(
                "qwen3-tts not installed. Run: pip install qwen3-tts"
            ) from exc

        model_dir = self.model_path or Path("~/.dumbo/tts/qwen3-tts-0.6b").expanduser()
        if not model_dir.exists():
            raise FileNotFoundError(
                f"Qwen3-TTS model not found at {model_dir}. "
                "Download from: https://huggingface.co/Qwen/Qwen3-TTS-0.6B"
            )

        self._tts = Qwen3TTSEngine(model_dir=str(model_dir))
        return self._tts

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        try:
            tts = self._load()
        except (ImportError, FileNotFoundError) as exc:
            return TTSResult(provider="qwen3-tts", fallback=True, audio_path=None)

        import soundfile as sf

        audio, sample_rate = tts.synthesize(
            text=text,
            speaker_wav=str(self.speaker_wav) if self.speaker_wav else None,
            language=self.language,
        )
        sf.write(output_path, audio, sample_rate)

        duration = len(audio) / sample_rate
        return TTSResult(
            audio_path=output_path,
            sample_rate=sample_rate,
            duration_seconds=duration,
            provider="qwen3-tts",
        )


class ChatterboxTTS(BaseTTS):
    """Chatterbox TTS — zero-shot voice cloning (MIT licensed).

    ~110M params (Nano), runs on CPU. Clones voice from short reference.
    See: https://github.com/resemble-ai/chatterbox
    """

    def __init__(
        self,
        model_path: str | None = None,
        speaker_wav: str | None = None,
        language: str = "en",
    ) -> None:
        self.model_path = Path(model_path).expanduser() if model_path else None
        self.speaker_wav = Path(speaker_wav).expanduser() if speaker_wav else None
        self.language = language
        self._model = None

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from chatterbox.tts import ChatterboxTTS as ChatterboxEngine
        except ImportError as exc:
            raise ImportError(
                "chatterbox-tts not installed. Run: pip install chatterbox-tts"
            ) from exc

        self._model = ChatterboxEngine.from_pretrained(
            str(self.model_path) if self.model_path else None,
            device="cpu",
        )
        return self._model

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        try:
            model = self._load()
        except (ImportError, FileNotFoundError) as exc:
            return TTSResult(provider="chatterbox", fallback=True, audio_path=None)

        import soundfile as sf
        import torch

        wav = model.generate(
            text,
            audio_prompt_path=str(self.speaker_wav) if self.speaker_wav else None,
        )
        sf.write(output_path, wav, model.sr)

        duration = len(wav) / model.sr
        return TTSResult(
            audio_path=output_path,
            sample_rate=model.sr,
            duration_seconds=duration,
            provider="chatterbox",
        )


class XTTSv2(BaseTTS):
    """Coqui XTTS v2 — zero-shot voice cloning.

    Uses your reference WAV (6–30 seconds) to clone the voice without training.
    ⚠️ NON-COMMERCIAL ONLY (Coqui Public Model License). Not recommended for commercial projects.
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


class SystemTTS(BaseTTS):
    """OS speech synthesis — fully local, no model downloads.

    macOS: ``say``. Linux: ``espeak-ng`` / ``espeak``. Used as the automatic
    fallback when the configured engine (Kokoro etc.) isn't available.
    """

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        import shutil
        import subprocess
        import sys
        import wave

        text = (text or "").strip()
        if not text:
            return TTSResult(provider="system", fallback=True)
        try:
            if sys.platform == "darwin" and shutil.which("say"):
                cmd = ["say", "-o", output_path, "--data-format=LEI16@22050", "-f", "-"]
                subprocess.run(cmd, input=text.encode(), check=True, timeout=120)
            else:
                exe = shutil.which("espeak-ng") or shutil.which("espeak")
                if not exe:
                    return TTSResult(provider="system", fallback=True)
                subprocess.run([exe, "-w", output_path, text], check=True, timeout=120)
            with wave.open(output_path, "rb") as w:
                rate = w.getframerate()
                dur = w.getnframes() / float(rate)
        except Exception:
            return TTSResult(provider="system", fallback=True)
        return TTSResult(audio_path=output_path, sample_rate=rate, duration_seconds=dur, provider="system")


class FallbackTTS(BaseTTS):
    """Try ``primary``; if it can't produce audio, use ``secondary``."""

    def __init__(self, primary: BaseTTS, secondary: BaseTTS) -> None:
        self.primary = primary
        self.secondary = secondary

    def synthesize(self, text: str, output_path: str, **kwargs: Any) -> TTSResult:
        res = self.primary.synthesize(text, output_path, **kwargs)
        if res.audio_path:
            return res
        alt = self.secondary.synthesize(text, output_path, **kwargs)
        return alt if alt.audio_path else res


def create_tts(
    provider: str = "mock",
    model_path: str | None = None,
    speaker_wav: str | None = None,
    voice: str = "af_bella",
    language: str = "en",
) -> BaseTTS:
    provider = provider.lower()
    if provider == "mock":
        return MockTTS()
    if provider == "kokoro":
        return KokoroTTS(model_path=model_path, voice=voice, language=language)
    if provider == "piper":
        return PiperTTS(model_path=model_path, speaker_wav=speaker_wav)
    if provider == "qwen3-tts":
        return Qwen3TTS(model_path=model_path, speaker_wav=speaker_wav, language=language)
    if provider == "chatterbox":
        return ChatterboxTTS(model_path=model_path, speaker_wav=speaker_wav, language=language)
    if provider == "xtts_v2":
        return XTTSv2(speaker_wav=speaker_wav)
    raise ValueError(f"Unknown TTS provider: {provider}")
