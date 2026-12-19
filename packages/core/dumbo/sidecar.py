"""Dumbo Core Sidecar — persistent HTTP server for Tauri desktop app.

Replaces the old subprocess-per-call pattern (which had 10-14s model load tax).
The sidecar loads the model once at startup and serves all requests via HTTP.

Run: python -m dumbo.sidecar --port 8765
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from dumbo.config import DumboConfig, RECOMMENDED_MODELS, TTS_BACKENDS
from dumbo.agent import DumboAgent

app = FastAPI(title="Dumbo Core Sidecar", version="0.1.0")

# Global agent instance — loaded once at startup.
_agent: DumboAgent | None = None
_config: DumboConfig | None = None


# ── Request/Response Models ──────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    response: str
    emotion: dict
    memories_used: list[str]
    fallback: bool


class SpeakRequest(BaseModel):
    text: str
    provider: str | None = None
    voice: str | None = None


class SpeakResponse(BaseModel):
    audio_path: str | None = None
    provider: str
    duration_seconds: float | None = None
    fallback: bool


class VoiceRequest(BaseModel):
    audio: str
    output: str | None = None


class VoiceResponse(BaseModel):
    transcription: str
    response: str
    emotion: dict
    memories_used: list[str]
    fallback: bool
    audio_path: str | None = None


class AutonomousRequest(BaseModel):
    goal: str
    confirmed: bool = False
    explicit_approval: bool = False
    dry_run: bool = False


class AutonomousResponse(BaseModel):
    success: bool
    steps_completed: list[str]
    steps_failed: list[str]
    summary: str
    timestamp: str
    error: str | None = None


class ModelInfo(BaseModel):
    name: str
    size_mb: int
    ram_min_gb: int
    license: str
    note: str


# ── Lifecycle ────────────────────────────────────────────────────────────

@app.on_event("startup")
async def startup() -> None:
    global _agent, _config
    _config = DumboConfig()
    _config.ensure_dirs()
    try:
        _agent = DumboAgent(_config)
        print(f"Dumbo sidecar ready (LLM: {_config.llm.provider})", flush=True)
    except ImportError as exc:
        # Fall back to mock mode if LLM deps aren't installed
        print(f"Warning: LLM provider unavailable ({exc}), falling back to mock", flush=True)
        _config.llm.provider = "mock"
        _agent = DumboAgent(_config)
        print("Dumbo sidecar ready (mock mode)", flush=True)


@app.on_event("shutdown")
async def shutdown() -> None:
    global _agent
    if _agent:
        _agent.close()
        _agent = None


# ── Endpoints ────────────────────────────────────────────────────────────

@app.get("/api/config")
async def get_config() -> JSONResponse:
    if not _config:
        raise HTTPException(status_code=503, detail="Sidecar not initialized")
    return JSONResponse({
        "provider": _config.llm.provider,
        "model_path": _config.llm.model_path,
        "memory_db": _config.memory.db_path,
        "emotions": _config.emotion.enabled,
        "stt_provider": _config.voice.stt_provider,
        "tts_provider": _config.voice.tts_provider,
        "reference_voice": _config.voice.reference_voice_wav,
        "kokoro_voice": _config.voice.kokoro_voice,
    })


@app.post("/api/chat", response_model=ChatResponse)
async def chat_endpoint(req: ChatRequest) -> ChatResponse:
    if not _agent:
        raise HTTPException(status_code=503, detail="Agent not initialized")
    result = _agent.chat(req.message)
    return ChatResponse(
        response=result.response,
        emotion={
            "valence": result.emotion.valence,
            "arousal": result.emotion.arousal,
            "dominance": result.emotion.dominance,
        },
        memories_used=result.memories_used,
        fallback=result.fallback,
    )


@app.post("/api/speak", response_model=SpeakResponse)
async def speak_endpoint(req: SpeakRequest) -> SpeakResponse:
    if not _agent:
        raise HTTPException(status_code=503, detail="Agent not initialized")
    import tempfile
    output = req.output or tempfile.mktemp(suffix=".wav")
    result = _agent.tts.synthesize(req.text, output)
    return SpeakResponse(
        audio_path=result.audio_path,
        provider=result.provider,
        duration_seconds=result.duration_seconds,
        fallback=result.fallback,
    )


@app.post("/api/voice", response_model=VoiceResponse)
async def voice_endpoint(req: VoiceRequest) -> VoiceResponse:
    if not _agent:
        raise HTTPException(status_code=503, detail="Agent not initialized")
    output = req.output or "/tmp/dumbo_response.wav"
    result = _agent.voice_chat(req.audio, output)
    return VoiceResponse(
        transcription=result.response,
        response=result.response,
        emotion={
            "valence": result.emotion.valence,
            "arousal": result.emotion.arousal,
            "dominance": result.emotion.dominance,
        },
        memories_used=result.memories_used,
        fallback=result.fallback,
        audio_path=result.audio_path,
    )


@app.post("/api/autonomous", response_model=AutonomousResponse)
async def autonomous_endpoint(req: AutonomousRequest) -> AutonomousResponse:
    if not _agent:
        raise HTTPException(status_code=503, detail="Agent not initialized")
    report = _agent.autonomous(
        goal=req.goal,
        confirmed=req.confirmed,
        explicit_approval=req.explicit_approval,
        dry_run=req.dry_run,
    )
    return AutonomousResponse(
        success=report.success,
        steps_completed=report.steps_completed,
        steps_failed=report.steps_failed,
        summary=report.summary,
        timestamp=report.timestamp,
        error=None,
    )


@app.get("/api/models", response_model=list[ModelInfo])
async def models_endpoint() -> list[ModelInfo]:
    models = []
    for name, info in RECOMMENDED_MODELS.items():
        models.append(ModelInfo(
            name=name,
            size_mb=info["size_mb"],
            ram_min_gb=info["ram_min_gb"],
            license="Llama Community" if "llama" in name else "Apache 2.0",
            note=info["note"],
        ))
    return models


@app.get("/api/tts-backends")
async def tts_backends_endpoint() -> list[dict]:
    backends = []
    for name, info in TTS_BACKENDS.items():
        backends.append({
            "name": name,
            "size_mb": info["size_mb"],
            "license": info["license"],
            "voice_cloning": info["voice_cloning"],
            "note": info["note"],
        })
    return backends


@app.get("/api/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok", "agent_loaded": _agent is not None})


@app.post("/api/shutdown")
async def shutdown_endpoint() -> JSONResponse:
    global _agent
    if _agent:
        _agent.close()
        _agent = None
    return JSONResponse({"status": "shutting down"})


# ── CLI ──────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Dumbo Core Sidecar")
    parser.add_argument("--port", type=int, default=8765, help="HTTP port")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind")
    args = parser.parse_args()

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
