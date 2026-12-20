"""Voice path: the TTS fallback chain."""

from dumbo.tts import BaseTTS, FallbackTTS, TTSResult


class _Broken(BaseTTS):
    def synthesize(self, text, output_path, **kwargs):
        return TTSResult(audio_path=None, provider="broken", fallback=True)


class _Works(BaseTTS):
    def synthesize(self, text, output_path, **kwargs):
        return TTSResult(audio_path=output_path, provider="works")


def test_fallback_tts_uses_secondary_when_primary_fails(tmp_path):
    out = str(tmp_path / "o.wav")
    res = FallbackTTS(_Broken(), _Works()).synthesize("hi", out)
    assert res.provider == "works" and res.audio_path == out


def test_fallback_tts_keeps_primary_when_it_works(tmp_path):
    out = str(tmp_path / "o.wav")
    assert FallbackTTS(_Works(), _Broken()).synthesize("hi", out).provider == "works"
