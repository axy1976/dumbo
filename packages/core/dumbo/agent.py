"""DumboAgent — the main orchestrator.

Wires together LLM, long-term memory, conversation history, emotion, STT and TTS
into one conversational agent that learns over time.

Turn flow
---------
1. emotion decays, then is nudged by the user's tone
2. relevant long-term memories are retrieved (hybrid search, dated)
3. prompt = system (persona + emotion + memories) + recent conversation + the user's message,
   trimmed to the model's context window (oldest history dropped first)
4. the model answers (``chat``) or streams the answer (``chat_stream``)
5. the exchange is appended to the persisted conversation
6. in the **background**, durable facts the user stated are extracted and stored —
   after the reply, so memory-writing never adds latency to the answer
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from dumbo.actions.stack import ActionStack, build_action_stack
from dumbo.config import DumboConfig
from dumbo.conversation import ConversationStore
from dumbo.emotion import EmotionModel, EmotionState
from dumbo.facts import ExtractedFact, FactExtractor, explicit_only
from dumbo.knowledge import KnowledgeStore, passages_block
from dumbo.llm import BaseLLM, MockLLM, create_llm
from dumbo.memory import MemoryStore
from dumbo.reminders import ReminderStore, read_request
from dumbo.timeparse import describe
from dumbo.stt import BaseSTT, create_stt
from dumbo.tts import BaseTTS, FallbackTTS, SystemTTS, create_tts

log = logging.getLogger("dumbo.agent")

SYSTEM_PROMPT = (
    "You are Dumbo, the user's personal AI assistant and second brain. You run privately on their own "
    "devices. Be warm, direct and concise; talk like a thoughtful friend, not a manual.\n"
    "Answer questions about the world (facts, maths, advice) normally. Anything about the user themselves — "
    "their name, age, health, family, belongings, plans — you know only from what they told you; if it isn't "
    "in the notes or this conversation, say you don't know and ask — never invent facts about the user. If you "
    "are unsure what the user wants, ask one short clarifying question. You cannot take actions on devices "
    "unless a tool is explicitly connected."
)

# What the user told Dumbo before goes in the message *next to the question*, not up in the system prompt.
# Measured on the real 1B model (evals/just_told.py items, 3 modes): the same notes in the system prompt were
# used 49% of the time, beside the question 86%. Dated lines matter too: with them a later correction
# ("actually her name is Mochi now") wins 79% of the time; without, 8%. A written-out rule about
# conflicting notes made it *worse* (the model reasoned aloud and got it wrong), so there is none.
NOTES_HEADER = "Notes the user has told you (answer from these when they answer the question):"


@dataclass
class TurnResult:
    response: str
    emotion: EmotionState
    memories_used: list[str]
    fallback: bool = False
    audio_path: str | None = None  # path to synthesized TTS audio
    transcription: str = ""  # what STT heard (voice turns)
    error: str | None = None  # voice-pipeline problem, if any
    session_id: str = ""
    # Passages from the user's documents that were put in front of the model for this turn. Built by
    # code from what was actually quoted in the prompt — not from anything the model says it used.
    sources: list[dict[str, Any]] = field(default_factory=list)
    # A one-tap action offered by this reply (today: "Set reminder"). Built by code; nothing happens until the user taps.
    suggestion: dict[str, Any] | None = None


class DumboAgent:
    def __init__(self, config: DumboConfig | None = None, *, llm: BaseLLM | None = None) -> None:
        self.config = config or DumboConfig()
        self.config.ensure_dirs()

        self.llm: BaseLLM = llm or create_llm(self.config)
        self.memory: MemoryStore = MemoryStore(
            db_path=self.config.memory.db_path,
            embedding_model=self.config.memory.embedding_model,
        )
        # Rows from the v1 schema have no embeddings: fill them in the background so
        # the first message isn't blocked and old memories become searchable.
        if self.memory.needs_backfill():
            threading.Thread(target=self._backfill, name="memory-backfill", daemon=True).start()

        self.conversation = ConversationStore(self.memory.conn, self.memory._lock)
        self.session_id: str = self.conversation.current_session()
        self.extractor = FactExtractor(self.llm)

        self.emotion: EmotionModel = EmotionModel(
            decay_rate=self.config.emotion.decay_rate,
            enabled=self.config.emotion.enabled,
        )
        self.stt: BaseSTT = create_stt(
            provider=self.config.voice.stt_provider,
            model_size=self.config.voice.stt_model,
        )
        primary_tts = create_tts(
            provider=self.config.voice.tts_provider,
            model_path=self.config.voice.tts_model_path,
            speaker_wav=self.config.voice.reference_voice_wav,
        )
        # If the chosen engine can't speak (not installed / weights missing),
        # fall back to the OS voice so replies are still spoken, fully offline.
        self.tts: BaseTTS = (
            primary_tts
            if self.config.voice.tts_provider.lower() == "mock"
            else FallbackTTS(primary_tts, SystemTTS())
        )

        # Action layer (tools + policy + approvals + audit), built on first use
        self._actions: ActionStack | None = None
        self._actions_lock = threading.Lock()
        self._knowledge: KnowledgeStore | None = None
        self._knowledge_lock = threading.Lock()
        self._reminders: ReminderStore | None = None
        self._reminders_lock = threading.Lock()
        self._remembered_runs: deque[str] = deque(maxlen=200)  # runs already written to memory

        # The model is not thread-safe: foreground turns and background fact extraction share it.
        self._llm_lock = threading.RLock()
        self._bg = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dumbo-bg")
        self._pending: set[Future] = set()
        self._last_stream_result: TurnResult | None = None
        self.system_prompt = SYSTEM_PROMPT
        if self.config.knowledge.enabled and Path(self.config.knowledge.db_path).exists():
            try:
                self.knowledge  # re-scan the folders already added: files may have changed while we were closed
            except Exception:
                log.exception("could not open the document index")

    # ── background work ─────────────────────────────────────────────────

    def _backfill(self) -> None:
        try:
            self.memory.backfill_embeddings()
        except Exception:  # store closed during shutdown, or a transient error: harmless
            pass

    def _submit(self, fn, *args) -> None:
        future = self._bg.submit(fn, *args)
        self._pending.add(future)
        future.add_done_callback(self._pending.discard)

    def wait_idle(self, timeout: float | None = 60.0) -> bool:
        """Block until queued background work (fact extraction) has finished."""
        _done, not_done = wait(list(self._pending), timeout=timeout)
        return not not_done

    # ── documents ───────────────────────────────────────────────────────

    @property
    def knowledge(self) -> KnowledgeStore:
        """The user's indexed documents. Built on first use; folders already added are re-scanned so
        changes made while the app was closed show up."""
        with self._knowledge_lock:
            if self._knowledge is None:
                cfg = self.config.knowledge
                self._knowledge = KnowledgeStore(cfg.db_path, lambda: self.memory.embedder, data_dir=self.config.data_dir)
                if self._knowledge.sources():
                    self._knowledge.scan_async()
            return self._knowledge

    def _passages(self, user_message: str) -> list:
        """Relevant document passages for this turn. Costs nothing until the user has added a folder."""
        cfg = self.config.knowledge
        if not cfg.enabled or (self._knowledge is None and not Path(cfg.db_path).exists()):
            return []
        try:
            ks = self.knowledge
            return [] if ks.is_empty() else ks.search(user_message, k=cfg.top_k)
        except Exception:
            log.exception("document search failed")  # chat must still work without it
            return []

    def _capture(self, user_message: str) -> list[tuple[ExtractedFact, Any]]:
        """Keep what the user said, in their words, *now* — before the reply goes out, so the very next
        message (typed a second later) finds it. Deterministic and quick: no model call."""
        stored: list[tuple[ExtractedFact, Any]] = []
        try:
            for fact in self.extractor.capture(user_message):
                item = self.memory.add(
                    fact.tier, fact.text,
                    {"source": "stated", "session": self.session_id},
                    importance=fact.importance,
                )
                stored.append((fact, item))
        except Exception:
            log.exception("could not store what the user said")
        return stored

    def _enrich(self, user_message: str, stored: list[tuple[ExtractedFact, Any]]) -> None:
        """Ask the model for more (off the reply path). It can add facts and refine importance; it can't
        remove or replace what ``_capture`` kept."""
        try:
            with self._llm_lock:
                extra, rescored = self.extractor.enrich(user_message, [f for f, _ in stored])
            for i, importance in rescored.items():
                item = stored[i][1]
                # ``add`` hands back the *existing* memory for a repeated statement (access_count > 0), and
                # that one may be pinned or hand-tuned: the model only scores what was newly stored.
                if item.access_count == 0 and not item.pinned:
                    self.memory.update(item.id, importance=importance)
            for fact in extra:
                self.memory.add(
                    fact.tier, fact.text,
                    {"source": "extracted", "session": self.session_id},
                    importance=fact.importance,
                )
        except Exception:
            log.exception("fact extraction failed")

    # ── conversation ────────────────────────────────────────────────────

    @staticmethod
    def _notes(memories) -> str:
        """The retrieved memories as dated notes ("" when there are none)."""
        if not memories:
            return ""
        lines = "\n".join(f"- (noted {m.created_at[:10]}) {m.content}" for m in memories)
        return f"{NOTES_HEADER}\n{lines}\n\n"

    def _prepare(self, user_message: str):
        """Steps 1-3: returns ``(messages, memories, sources)``."""
        self.emotion.decay()
        delta_v, delta_a = self.emotion.analyze_sentiment(user_message)
        self.emotion.nudge(delta_valence=delta_v, delta_arousal=delta_a)

        memories = self.memory.search(user_message, top_k=self.config.memory.top_k)
        system = f"{self.system_prompt}\n\nCurrent emotional state: {self.emotion.state.to_prompt_injection()}"
        hits = self._passages(user_message)
        if hits:
            system += "\n\n" + passages_block(hits)
        history = self.conversation.recent(self.session_id, limit=self.config.memory.history_turns * 2, for_model=True)
        messages = [{"role": "system", "content": system}, *history,
                    {"role": "user", "content": self._notes(memories) + user_message}]
        return self.llm.fit_messages(messages), memories, [h.public(n) for n, h in enumerate(hits, 1)]

    def _reminder_turn(self, user_message: str) -> tuple[str, dict[str, Any] | None] | None:
        """"Remind me to call Mum tomorrow at 9am" typed into the chat.

        A 1B model answers "Sure, I'll remind you!" and does nothing — a promise nobody keeps. So code
        answers instead: what it understood (or what is missing), and a one-tap *Set reminder* that
        saves exactly that. Nothing is saved until the user taps, and the model isn't consulted.
        """
        if not self.config.reminders.enabled:
            return None
        req = read_request(user_message)
        if req is None:
            return None
        if not req.ok:
            return req.say, None
        shown = describe(req.when.due, req.when.repeat)
        return (f"I can set that reminder: “{req.text}” — {shown}. Nothing is saved until you confirm.",
                {"kind": "reminder", "sentence": user_message, "text": req.text, "display": shown})

    def _remember_turn(self, user_message: str) -> tuple[str, list[tuple[ExtractedFact, Any]]] | None:
        """"Remember that the spare key is under the green pot" — the whole message is an instruction to
        keep something.

        A 1B model answers "I'll keep that in mind" and has kept nothing. So the statement is stored
        by code first, and the reply says exactly what was stored; it can't be a promise nobody keeps.
        """
        if explicit_only(user_message) is None:
            return None
        stored = self._capture(user_message)
        if not stored:
            return None  # nothing could be stored: let the model answer rather than claim it was
        lines = [fact.text for fact, _ in stored]
        said = f"“{lines[0]}”" if len(lines) == 1 else "\n" + "\n".join(f"- {line}" for line in lines)
        return f"Got it — I'll remember: {said}", stored

    def _finish(self, user_message: str, text: str, model: str, memories, fallback: bool,
                interrupted: bool = False, sources: list[dict[str, Any]] | None = None,
                suggestion: dict[str, Any] | None = None, remember: bool = True,
                stored: list[tuple[ExtractedFact, Any]] | None = None, enrich: bool = True) -> TurnResult:
        """Steps 5-6: persist the exchange, keep what the user said, and queue the model's extra pass.

        ``stored`` is passed when the caller already kept the user's statements (an explicit "remember
        that …" is acknowledged only after it is really stored)."""
        self.conversation.append(self.session_id, "user", user_message)
        meta: dict[str, Any] = {"model": model}
        if interrupted:
            meta["interrupted"] = True
        self.conversation.append(self.session_id, "assistant", text, meta)
        if remember:
            if stored is None:
                stored = self._capture(user_message)
            if enrich and self.extractor.use_llm:
                self._submit(self._enrich, user_message, stored)
        return TurnResult(
            response=text,
            emotion=self.emotion.state,
            memories_used=[m.content for m in memories],
            fallback=fallback,
            session_id=self.session_id,
            sources=sources or [],
            suggestion=suggestion,
        )

    def _local_turn(self, user_message: str, text: str, suggestion: dict[str, Any] | None) -> TurnResult:
        """A reply written by code. No model, no memory search, and no memory *written* from it: the
        user asked for a reminder; that isn't a fact about them."""
        return self._finish(user_message, text, "code", [], False, suggestion=suggestion, remember=False)

    def chat(self, user_message: str) -> TurnResult:
        """Process one user text turn and return Dumbo's response."""
        local = self._reminder_turn(user_message)
        if local is not None:
            return self._local_turn(user_message, *local)
        kept = self._remember_turn(user_message)
        if kept is not None:
            return self._finish(user_message, kept[0], "code", [], False, stored=kept[1], enrich=False)
        messages, memories, sources = self._prepare(user_message)
        with self._llm_lock:
            response = self.llm.chat(messages)
        text = response.text.strip()
        empty = not text
        return self._finish(
            user_message,
            text or "I'm not sure how to answer that — could you rephrase?",
            response.model, memories, response.fallback or empty, sources=sources,
        )

    def chat_stream(self, user_message: str) -> Iterator[tuple[str, Any]]:
        """Like ``chat`` but yields ``("token", str)`` pieces, then ``("done", TurnResult)``.

        Consume from a single thread (the model lock is held across yields). Closing the
        generator early (client went away) stops generation; what was said so far is
        still recorded, so the history matches what the user saw.
        """
        local = self._reminder_turn(user_message)
        if local is not None:
            self._last_stream_result = self._local_turn(user_message, *local)
            yield "token", local[0]
            yield "done", self._last_stream_result
            return
        kept = self._remember_turn(user_message)
        if kept is not None:
            self._last_stream_result = self._finish(user_message, kept[0], "code", [], False, stored=kept[1], enrich=False)
            yield "token", kept[0]
            yield "done", self._last_stream_result
            return
        messages, memories, sources = self._prepare(user_message)
        parts: list[str] = []
        stream = None
        completed = False
        try:
            with self._llm_lock:
                stream = self.llm.stream(messages)
                for piece in stream:
                    parts.append(piece)
                    yield "token", piece
                completed = True
        finally:
            if stream is not None and hasattr(stream, "close"):
                stream.close()
            text = "".join(parts).strip()
            self._last_stream_result = None
            if text:
                self._last_stream_result = self._finish(
                    user_message, text, getattr(self.llm, "model_name", "llm"), memories,
                    isinstance(self.llm, MockLLM), interrupted=not completed, sources=sources,
                )
        yield "done", self._last_stream_result

    def new_session(self) -> str:
        """Start a fresh conversation ("new chat"). Long-term memory is untouched."""
        self.session_id = self.conversation.new_session()
        return self.session_id

    def history(self, limit: int = 100) -> list[dict[str, str]]:
        return self.conversation.recent(self.session_id, limit=limit)

    # ── voice ───────────────────────────────────────────────────────────

    def voice_chat(self, audio_path: str, output_audio_path: str | None = None) -> TurnResult:
        """Full voice pipeline: STT → LLM → TTS.

        1. Transcribe the user's audio
        2. Process through the normal chat flow
        3. Synthesize the response with your custom voice
        """

        # 1. STT: audio → text
        stt_result = self.stt.transcribe(audio_path)
        user_message = stt_result.text.strip()

        if not user_message:
            # Nothing intelligible: don't send a fake message to the LLM.
            return TurnResult(
                response="",
                emotion=self.emotion.state,
                memories_used=[],
                fallback=True,
                transcription="",
                error=stt_result.error or "No speech detected",
                session_id=self.session_id,
            )

        # 2. LLM + memory + emotion
        result = self.chat(user_message)
        result.transcription = user_message

        # 3. TTS: text → audio (your custom voice)
        if output_audio_path:
            tts_result = self.tts.synthesize(result.response, output_audio_path)
            result.audio_path = tts_result.audio_path
            result.fallback = result.fallback or tts_result.fallback

        return result

    # ── autonomous (reworked in plan phase P2) ──────────────────────────

    # ── reminders ───────────────────────────────────────────────────────

    @property
    def reminders(self) -> ReminderStore:
        """The user's reminders (their own file). Opened on first use."""
        with self._reminders_lock:
            if self._reminders is None:
                self._reminders = ReminderStore(self.config.reminders.db_path)
            return self._reminders

    # ── actions ─────────────────────────────────────────────────────────

    @property
    def actions(self) -> ActionStack:
        """The action layer. Built lazily so chat-only use never touches it."""
        with self._actions_lock:
            if self._actions is None:
                reminders = self.reminders if self.config.reminders.enabled else None
                self._actions = build_action_stack(self.config, self.llm, self.memory, reminders=reminders)
            return self._actions

    def act(self, goal: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Start an action run for ``goal``; returns the run's public state.

        There is no way to pass approval in here. If a step needs the human's yes, the run
        pauses as ``awaiting_approval`` and the UI grants it through the approvals API.
        """
        if not self.config.actions.enabled:
            return {"status": "failed", "error": "Actions are turned off (DUMBO_ACTIONS=0).",
                    "steps": [], "answer": "", "goal": goal}
        stack = self.actions
        with self._llm_lock:
            run = stack.loop.start(goal, dry_run=dry_run)
        self._remember_run(run, stack)
        return run.public(stack.broker)

    def _remember_run(self, run: Any, stack: ActionStack) -> None:
        """Keep a note of what Dumbo actually *did* for the user once a run has settled.

        Memory should say what happened, not what was asked: a request that was previewed,
        declined, cancelled or refused changed nothing and is not remembered. Harmless reads
        (battery, listing a folder) aren't worth a memory either. The sentence is built from the
        code-written step summaries, never from the model's own account of the run.
        """
        if run.dry_run or run.status in ("running", "awaiting_approval") or run.id in self._remembered_runs:
            return
        did = []
        for step in run.steps:
            tool = stack.registry.get(step.tool)
            if step.status == "ok" and tool is not None and tool.risk != "low":
                did.append(step.summary)
        if not did:
            return
        self._remembered_runs.append(run.id)
        self.memory.add("episodic", ("Dumbo did this for the user: " + "; ".join(did))[:400], {"run": run.id})

    def resume_run(self, run_id: str) -> dict[str, Any] | None:
        stack = self.actions
        if stack.loop.get(run_id) is None:
            return None
        with self._llm_lock:
            run = stack.loop.resume(run_id)
        self._remember_run(run, stack)
        return run.public(stack.broker)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        stack = self.actions
        run = stack.loop.get(run_id)
        return run.public(stack.broker) if run else None

    def close(self) -> None:
        self.wait_idle(timeout=10)
        if self._actions is not None:
            self._actions.close()
        if self._knowledge is not None:
            self._knowledge.close()
        if self._reminders is not None:
            self._reminders.close()
        self._bg.shutdown(wait=False, cancel_futures=True)
        self.memory.close()
