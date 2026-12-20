"""Dumbo Core Sidecar — persistent local HTTP server for the desktop/mobile apps.

The sidecar loads the model once at startup and serves every request, which
removes the 10-14 s model-load tax of the old subprocess-per-call design.

Run: python -m dumbo.sidecar --port 8765

Security: every route except ``GET /api/health`` needs the per-launch bearer
token, and the Host/Origin headers are checked (see ``dumbo.security``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from dumbo.agent import DumboAgent
from dumbo.config import DumboConfig, RECOMMENDED_MODELS, TTS_BACKENDS
from dumbo.hardware import detect_hardware
from dumbo.brief import build_brief
from dumbo.knowledge import KnowledgeError, pdf_available
from dumbo.phone import PhoneAccess, PhoneError
from dumbo.reminders import ReminderError, read_sentence
from dumbo.timeparse import describe
from dumbo.security import LocalGuardMiddleware, settings_from_env

log = logging.getLogger("dumbo.sidecar")

# Global agent instance — loaded once at startup.
_agent: DumboAgent | None = None
_config: DumboConfig | None = None

# The llama.cpp model, the emotion state and the agent as a whole are not
# thread-safe. Endpoints are plain ``def`` (run in FastAPI's thread pool so a
# long generation can't freeze /api/health), and this lock serialises turns.
_agent_lock = threading.RLock()
_phone_access: PhoneAccess | None = None

MAX_MESSAGE_CHARS = 8000
TMP_MAX_AGE_SECONDS = 3600


# ── Request/Response Models ──────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class ChatResponse(BaseModel):
    response: str
    emotion: dict
    memories_used: list[str]
    fallback: bool
    session_id: str = ""
    sources: list[dict] = []  # passages from the user's documents that were quoted to the model
    suggestion: dict | None = None  # a one-tap action offered by code (e.g. set a reminder); nothing happens until tapped


class MemoryOut(BaseModel):
    id: str
    tier: str
    content: str
    created_at: str
    importance: float
    pinned: bool
    superseded: bool
    score: float = 0.0


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    tier: str = Field(default="semantic", pattern="^(semantic|procedural)$")
    importance: float = Field(default=0.8, ge=0.0, le=1.0)
    pinned: bool = False


class MemoryPatch(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=2000)
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    pinned: bool | None = None


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    provider: str | None = None
    voice: str | None = None
    output: str | None = None  # must live under the temp or Dumbo data dir


class SpeakResponse(BaseModel):
    audio_path: str | None = None
    provider: str
    duration_seconds: float | None = None
    fallback: bool


class VoiceRequest(BaseModel):
    audio: str  # path of a WAV under the temp or Dumbo data dir
    output: str | None = None


class VoiceResponse(BaseModel):
    transcription: str
    response: str
    emotion: dict
    memories_used: list[str]
    fallback: bool
    audio_path: str | None = None
    error: str | None = None


class RunRequest(BaseModel):
    """Ask Dumbo to *do* something. There is deliberately no approval field: permission is
    granted only through ``POST /api/approvals/{id}/approve`` (P2.1, finding F5)."""

    goal: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    dry_run: bool = False


class AutonomousRequest(RunRequest):
    """Legacy shape. Old clients may still send ``confirmed`` / ``explicit_approval``; they are
    accepted by the parser (extra keys are ignored) and have **no effect**."""


class AutonomousResponse(BaseModel):
    success: bool
    steps_completed: list[str]
    steps_failed: list[str]
    summary: str
    timestamp: str
    error: str | None = None
    run_id: str | None = None
    status: str | None = None
    approval: dict | None = None


class ModelInfo(BaseModel):
    name: str
    size_mb: int
    ram_min_gb: int
    license: str
    note: str


# ── File-path safety ─────────────────────────────────────────────────────

def _allowed_roots() -> list[Path]:
    roots = [Path(tempfile.gettempdir()).resolve()]
    if _config is not None:
        roots.append(_config.data_dir.resolve())
    return roots


def _safe_path(raw: str, *, must_exist: bool) -> Path:
    """Resolve a client-supplied path and require it to sit under an allowed root."""
    try:
        path = Path(raw).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid path") from exc
    if not any(path.is_relative_to(root) for root in _allowed_roots()):
        raise HTTPException(status_code=400, detail="Path outside allowed directories")
    if must_exist and not path.is_file():
        raise HTTPException(status_code=400, detail="File not found")
    return path


def _new_output_path(requested: str | None, suffix: str = ".wav") -> str:
    if requested:
        return str(_safe_path(requested, must_exist=False))
    assert _config is not None
    tmp = _config.data_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return str(tmp / f"{uuid.uuid4().hex}{suffix}")


def _sweep_tmp(data_dir: Path) -> None:
    """Delete stale synthesized-audio files left by crashed sessions."""
    tmp = data_dir / "tmp"
    if not tmp.is_dir():
        return
    cutoff = time.time() - TMP_MAX_AGE_SECONDS
    for item in tmp.iterdir():
        try:
            if item.is_file() and item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


def _require_agent() -> DumboAgent:
    if not _agent:
        raise HTTPException(status_code=503, detail="Agent not initialized")
    return _agent


def _emotion_dict(emotion) -> dict:
    return {
        "valence": emotion.valence,
        "arousal": emotion.arousal,
        "dominance": emotion.dominance,
    }


# ── Lifecycle ────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    global _agent, _config, _phone_access
    _config = DumboConfig()
    _config.ensure_dirs()
    _sweep_tmp(_config.data_dir)

    if getattr(app.state, "security", None) is None:
        settings, source = settings_from_env(_config.data_dir)
        app.state.security = settings
        if source != "env":
            print(f"Dumbo API token written to {source}", flush=True)

    app.state.llm_status = {"mode": _config.llm.provider, "error": None}
    try:
        _agent = DumboAgent(_config)
        print(f"Dumbo sidecar ready (LLM: {_config.llm.provider})", flush=True)
    except Exception as exc:  # model missing/corrupt, llama.cpp not installed, ...
        # Degrade to mock mode instead of refusing to start, and say why.
        reason = f"{type(exc).__name__}: {exc}"
        log.warning("LLM provider unavailable (%s); falling back to mock", reason)
        print(f"Warning: LLM provider unavailable ({reason}), falling back to mock", flush=True)
        _config.llm.provider = "mock"
        app.state.llm_status = {"mode": "mock", "error": reason}
        _agent = DumboAgent(_config)
        print("Dumbo sidecar ready (mock mode)", flush=True)
    if _config.phone.enabled:  # DUMBO_PHONE=1: the owner asked for it at launch
        try:
            _phone().enable(_config.phone.host, _config.phone.port)
            print(f"Phone access is ON (port {_phone().port}). Pair a phone from the desktop app.", flush=True)
        except (PhoneError, HTTPException) as exc:
            print(f"Warning: phone access couldn't start: {getattr(exc, 'detail', exc)}", flush=True)
    try:
        yield
    finally:
        if _phone_access is not None:
            _phone_access.close()
            _phone_access = None
        if _agent:
            _agent.close()
            _agent = None


app = FastAPI(title="Dumbo Core Sidecar", version="0.2.0", lifespan=lifespan)
# No CORS middleware on purpose: the webview talks to this server through the
# Rust shell (not from page JavaScript), so browsers have no legitimate reason to.
app.add_middleware(LocalGuardMiddleware)


@app.exception_handler(Exception)
async def unhandled_error(_request: Request, exc: Exception) -> JSONResponse:
    log.exception("Unhandled error", exc_info=exc)
    return JSONResponse(
        {"error": {"code": "internal", "message": "Internal error"}},
        status_code=500,
    )


# ── Endpoints ────────────────────────────────────────────────────────────

@app.get("/api/config")
def get_config() -> JSONResponse:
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
        "llm_status": getattr(app.state, "llm_status", None),
        "hardware": detect_hardware().as_dict(),
    })


@app.post("/api/chat", response_model=ChatResponse)
def chat_endpoint(req: ChatRequest) -> ChatResponse:
    agent = _require_agent()
    with _agent_lock:
        result = agent.chat(req.message)
    return ChatResponse(
        response=result.response,
        emotion=_emotion_dict(result.emotion),
        memories_used=result.memories_used,
        fallback=result.fallback,
        session_id=result.session_id,
        sources=result.sources,
        suggestion=result.suggestion,
    )


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/api/chat/stream")
async def chat_stream_endpoint(req: ChatRequest) -> StreamingResponse:
    """Server-sent events: ``token`` {t}… then ``done`` {response, emotion, …} (or ``error``).

    Generation runs in one dedicated thread (the model lock is held across tokens, so it
    must be taken and released by the same thread). If the client disconnects, the stream
    is cancelled between tokens and the partial reply is still recorded in history.
    """
    agent = _require_agent()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    cancel = threading.Event()

    def produce() -> None:
        put = lambda item: loop.call_soon_threadsafe(queue.put_nowait, item)  # noqa: E731
        try:
            with _agent_lock:
                gen = agent.chat_stream(req.message)
                try:
                    for kind, value in gen:
                        if kind == "token":
                            if cancel.is_set():
                                break
                            put(("token", value))
                        else:
                            put(("done", value))
                finally:
                    gen.close()  # runs the generator's cleanup: stops the model, records the turn
        except Exception:
            log.exception("streaming chat failed")
            put(("error", None))

    threading.Thread(target=produce, name="chat-stream", daemon=True).start()

    async def events():
        try:
            while True:
                kind, value = await queue.get()
                if kind == "token":
                    yield _sse("token", {"t": value})
                elif kind == "done":
                    yield _sse("done", {
                        "response": value.response if value else "",
                        "emotion": _emotion_dict(value.emotion) if value else {},
                        "memories_used": value.memories_used if value else [],
                        "fallback": value.fallback if value else True,
                        "session_id": value.session_id if value else "",
                        "sources": value.sources if value else [],
                        "suggestion": value.suggestion if value else None,
                    })
                    return
                else:
                    yield _sse("error", {"code": "internal", "message": "Generation failed"})
                    return
        finally:
            cancel.set()  # client gone (or finished): stop the producer at the next token

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/history")
def history_endpoint(limit: int = 100) -> JSONResponse:
    agent = _require_agent()
    return JSONResponse({"session_id": agent.session_id, "messages": agent.history(limit=min(max(limit, 1), 500))})


@app.post("/api/sessions/new")
def new_session_endpoint() -> JSONResponse:
    agent = _require_agent()
    with _agent_lock:
        return JSONResponse({"session_id": agent.new_session()})


# ── memory management ("what Dumbo knows about you") ─────────────────────

def _memory_out(m) -> MemoryOut:
    return MemoryOut(
        id=m.id, tier=m.tier, content=m.content, created_at=m.created_at, importance=m.importance,
        pinned=m.pinned, superseded=m.superseded_by is not None, score=m.score,
    )


@app.get("/api/memories", response_model=list[MemoryOut])
def list_memories(q: str = "", tier: str | None = None, limit: int = 50, offset: int = 0) -> list[MemoryOut]:
    agent = _require_agent()
    limit = min(max(limit, 1), 200)
    if q.strip():
        items = agent.memory.search(q, tier=tier, top_k=limit)
    else:
        items = agent.memory.list_items(tier, limit=limit, offset=max(offset, 0))
    return [_memory_out(m) for m in items]


@app.get("/api/memories/stats")
def memory_stats() -> JSONResponse:
    return JSONResponse(_require_agent().memory.stats())


@app.post("/api/memories", response_model=MemoryOut, status_code=201)
def create_memory(req: MemoryCreate) -> MemoryOut:
    item = _require_agent().memory.add(
        req.tier, req.content, {"source": "manual"}, importance=req.importance, pinned=req.pinned
    )
    return _memory_out(item)


@app.patch("/api/memories/{memory_id}", response_model=MemoryOut)
def patch_memory(memory_id: str, req: MemoryPatch) -> MemoryOut:
    item = _require_agent().memory.update(
        memory_id, content=req.content, importance=req.importance, pinned=req.pinned
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return _memory_out(item)


@app.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: str) -> JSONResponse:
    if not _require_agent().memory.delete(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return JSONResponse({"status": "deleted"})


# ── documents (knowledge) ────────────────────────────────────────────────

class KnowledgeSourceRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


def _knowledge():
    agent = _require_agent()
    if not agent.config.knowledge.enabled:
        raise HTTPException(status_code=404, detail="Documents are turned off (DUMBO_KNOWLEDGE=0).")
    return agent, agent.knowledge


@app.get("/api/knowledge")
def knowledge_overview() -> dict:
    agent, ks = _knowledge()
    return {
        "sources": ks.sources(), "status": ks.status(), "stats": ks.stats(),
        "suggestions": [d for d in agent.config.actions.allowed_dirs if Path(d).is_dir()],
        "pdf": pdf_available(),
    }


@app.post("/api/knowledge/sources", status_code=201)
def knowledge_add(req: KnowledgeSourceRequest) -> dict:
    _, ks = _knowledge()
    try:
        source = ks.add_source(req.path)
    except KnowledgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    ks.scan_async(source["path"])
    return source


@app.post("/api/knowledge/sources/remove")
def knowledge_remove(req: KnowledgeSourceRequest) -> dict:
    _, ks = _knowledge()
    if not ks.remove_source(req.path):
        raise HTTPException(status_code=404, detail="That folder isn't in your list.")
    return {"status": "removed"}


@app.post("/api/knowledge/scan")
def knowledge_scan() -> dict:
    _, ks = _knowledge()
    started = ks.scan_async()
    return {"started": started, "status": ks.status()}


def _search_documents(q: str, k: int) -> dict:
    _, ks = _knowledge()
    hits = ks.search(q, k=min(max(k, 1), 20))
    return {"results": [h.public(n) for n, h in enumerate(hits, 1)]}


@app.get("/api/knowledge/search")
def knowledge_search(q: str = "", k: int = 5) -> dict:
    return _search_documents(q, k)


class KnowledgeSearchRequest(BaseModel):
    q: str = Field(default="", max_length=500)
    k: int = Field(default=5, ge=1, le=20)


@app.post("/api/knowledge/search")
def knowledge_search_post(req: KnowledgeSearchRequest) -> dict:
    """Same as the GET, with the question in the body: no URL length or encoding limits for the desktop proxy."""
    return _search_documents(req.q, req.k)


# ── reminders and the daily brief ────────────────────────────────────────

class ReminderText(BaseModel):
    text: str = Field(min_length=1, max_length=600)


class SnoozeRequest(BaseModel):
    minutes: int = Field(ge=1, le=7 * 24 * 60)


def _reminders():
    agent = _require_agent()
    if not agent.config.reminders.enabled:
        raise HTTPException(status_code=404, detail="Reminders are turned off (DUMBO_REMINDERS=0).")
    return agent.reminders


def _reminder_or_404(fn, *args):
    try:
        return fn(*args)
    except KeyError:
        raise HTTPException(status_code=404, detail="That reminder doesn't exist (any more).") from None
    except ReminderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.get("/api/reminders")
def reminders_list(state: str = "all", limit: int = 100) -> dict:
    rs = _reminders()
    try:
        items = rs.list(state, limit)
    except ReminderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"reminders": items, "counts": rs.counts()}


@app.get("/api/reminders/due")
def reminders_due(unnotified: bool = False) -> dict:
    rs = _reminders()
    return {"reminders": rs.due(unnotified=unnotified), "counts": rs.counts()}


@app.post("/api/reminders/parse")
def reminders_parse(req: ReminderText) -> dict:
    """What a sentence would become — nothing is saved. The UI shows this before the person confirms."""
    _reminders()
    r = read_sentence(req.text)
    if not r.ok:
        return {"ok": False, "say": r.say}
    return {"ok": True, "text": r.text, "due_at": r.when.due.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "repeat": r.when.repeat, "display": describe(r.when.due, r.when.repeat)}


@app.post("/api/reminders", status_code=201)
def reminders_create(req: ReminderText) -> dict:
    rs = _reminders()
    r = read_sentence(req.text)
    if not r.ok:
        raise HTTPException(status_code=400, detail=r.say)
    return _reminder_or_404(rs.add, r.text, r.when.due, r.when.repeat)


@app.post("/api/reminders/{reminder_id}/done")
def reminders_done(reminder_id: str) -> dict:
    return _reminder_or_404(_reminders().done, reminder_id)


@app.post("/api/reminders/{reminder_id}/snooze")
def reminders_snooze(reminder_id: str, req: SnoozeRequest) -> dict:
    return _reminder_or_404(_reminders().snooze, reminder_id, req.minutes)


@app.post("/api/reminders/{reminder_id}/notified")
def reminders_notified(reminder_id: str) -> dict:
    _reminder_or_404(_reminders().mark_notified, reminder_id)
    return {"status": "ok"}


@app.delete("/api/reminders/{reminder_id}")
def reminders_delete(reminder_id: str) -> dict:
    if not _reminders().delete(reminder_id):
        raise HTTPException(status_code=404, detail="That reminder doesn't exist (any more).")
    return {"status": "deleted"}


@app.get("/api/brief")
def brief() -> dict:
    return build_brief(_require_agent())


@app.post("/api/speak", response_model=SpeakResponse)
def speak_endpoint(req: SpeakRequest) -> SpeakResponse:
    agent = _require_agent()
    output = _new_output_path(req.output)
    with _agent_lock:
        result = agent.tts.synthesize(req.text, output)
    return SpeakResponse(
        audio_path=result.audio_path,
        provider=result.provider,
        duration_seconds=result.duration_seconds,
        fallback=result.fallback,
    )


@app.post("/api/voice", response_model=VoiceResponse)
def voice_endpoint(req: VoiceRequest) -> VoiceResponse:
    agent = _require_agent()
    audio = _safe_path(req.audio, must_exist=True)
    output = _new_output_path(req.output)
    with _agent_lock:
        result = agent.voice_chat(str(audio), output)
    return VoiceResponse(
        transcription=result.transcription,
        response=result.response,
        emotion=_emotion_dict(result.emotion),
        memories_used=result.memories_used,
        fallback=result.fallback,
        audio_path=result.audio_path,
        error=result.error,
    )


def _run_to_legacy(run: dict) -> AutonomousResponse:
    steps = run.get("steps", [])
    done = [f"{st['n']}:{st['tool']}" for st in steps if st["status"] == "ok"]
    failed = [f"{st['n']}:{st['tool']}" for st in steps if st["status"] not in ("ok", "dry_run", "needs_approval")]
    status = run.get("status", "failed")
    return AutonomousResponse(
        success=status == "done" and not failed,
        steps_completed=done,
        steps_failed=failed,
        summary=run.get("answer") or run.get("error") or ("Waiting for your approval" if status == "awaiting_approval" else ""),
        timestamp=datetime.now(timezone.utc).isoformat(),
        error=run.get("error"),
        run_id=run.get("id"),
        status=status,
        approval=run.get("approval"),
    )


@app.post("/api/runs")
def start_run(req: RunRequest) -> dict:
    agent = _require_agent()
    with _agent_lock:
        return agent.act(req.goal, dry_run=req.dry_run)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = _require_agent().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    return run


@app.post("/api/runs/{run_id}/resume")
def resume_run(run_id: str) -> dict:
    agent = _require_agent()
    with _agent_lock:
        run = agent.resume_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    return run


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str) -> dict:
    agent = _require_agent()
    stack = agent.actions
    if stack.loop.cancel(run_id) is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    return agent.get_run(run_id) or {}


@app.get("/api/approvals")
def list_approvals(status: str | None = None) -> list[dict]:
    return [a.public() for a in _require_agent().actions.broker.list(status)]


def _decide(approval_id: str, approve: bool) -> dict:
    broker = _require_agent().actions.broker
    try:
        return broker.decide(approval_id, approve, decided_by="ui").public()
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown approval") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.post("/api/approvals/{approval_id}/approve")
def approve_action(approval_id: str) -> dict:
    return _decide(approval_id, True)


@app.post("/api/approvals/{approval_id}/deny")
def deny_action(approval_id: str) -> dict:
    return _decide(approval_id, False)


@app.get("/api/tools")
def list_tools() -> dict:
    stack = _require_agent().actions
    return {"tools": stack.registry.catalog(), "policy": stack.policy.name,
            "policy_error": stack.policy_error,
            "allowed_dirs": list(_require_agent().config.actions.allowed_dirs)}


@app.get("/api/mcp")
def mcp_status() -> dict:
    stack = _require_agent().actions
    return {"servers": stack.mcp.status() if stack.mcp else [], "error": stack.mcp_error,
            "config": _require_agent().config.actions.mcp_config}


@app.get("/api/audit")
def audit_tail(limit: int = 50) -> dict:
    audit = _require_agent().actions.audit
    return {"entries": audit.tail(limit), "verify": audit.verify()}


@app.post("/api/autonomous", response_model=AutonomousResponse)
def autonomous_endpoint(req: AutonomousRequest) -> AutonomousResponse:
    """Compatibility wrapper over ``/api/runs`` for the existing desktop/mobile clients."""
    agent = _require_agent()
    with _agent_lock:
        run = agent.act(req.goal, dry_run=req.dry_run)
    return _run_to_legacy(run)


@app.get("/api/models", response_model=list[ModelInfo])
def models_endpoint() -> list[ModelInfo]:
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
def tts_backends_endpoint() -> list[dict]:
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


# ── Phone access (desktop-only: a paired phone is never allowed to reach these) ──────────

class PhoneEnable(BaseModel):
    port: int | None = Field(default=None, ge=1024, le=65535)


def _phone() -> PhoneAccess:
    global _phone_access
    agent = _require_agent()
    with _agent_lock:
        if _phone_access is None:
            _phone_access = PhoneAccess(agent.config.data_dir, app, lambda: app.state.security.token)
        return _phone_access


@app.get("/api/phone")
def phone_status() -> dict:
    return _phone().status()


@app.post("/api/phone/enable")
def phone_enable(req: PhoneEnable | None = None) -> dict:
    ph = _phone()
    try:
        ph.enable(agent_config().phone.host, (req.port if req and req.port else agent_config().phone.port))
    except PhoneError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return ph.status()


@app.post("/api/phone/disable")
def phone_disable() -> dict:
    ph = _phone()
    ph.disable()
    return ph.status()


@app.post("/api/phone/pairing")
def phone_pairing() -> dict:
    try:
        return _phone().new_pairing()
    except PhoneError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.delete("/api/devices/{device_id}")
def phone_revoke(device_id: str) -> dict:
    if not _phone().devices.revoke(device_id):
        raise HTTPException(status_code=404, detail="That phone isn't paired (any more).")
    return {"status": "removed"}


def agent_config() -> DumboConfig:
    return _require_agent().config


@app.get("/api/health")
def health() -> JSONResponse:
    return JSONResponse({"status": "ok", "agent_loaded": _agent is not None})


@app.post("/api/shutdown")
def shutdown_endpoint() -> JSONResponse:
    global _agent
    with _agent_lock:
        if _agent:
            _agent.close()
            _agent = None
    return JSONResponse({"status": "shutting down"})


# ── CLI ──────────────────────────────────────────────────────────────────

def _watch_parent(pid: int) -> None:
    """Hard-exit if the parent process dies (e.g. killed by Ctrl+C or a crash)."""
    import os

    def _loop() -> None:
        while True:
            time.sleep(2)
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                os._exit(0)
            except PermissionError:
                pass  # process exists, owned by someone else

    threading.Thread(target=_loop, daemon=True, name="parent-watchdog").start()


def main() -> None:
    parser = argparse.ArgumentParser(description="Dumbo Core Sidecar")
    parser.add_argument("--port", type=int, default=8765, help="HTTP port")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (keep it loopback unless you know why)")
    parser.add_argument(
        "--parent-pid", type=int, default=None,
        help="Exit when this process disappears (so a killed app never orphans the sidecar)",
    )
    args = parser.parse_args()

    if args.parent_pid:
        _watch_parent(args.parent_pid)

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
