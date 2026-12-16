# Dumbo Architecture

## Design Principles

1. **Local-first, cloud-second** — All inference runs on-device. Cloud only for sync and optional heavy fallback.
2. **Privacy by default** — Your memory, voice, and conversations never leave your device unless you explicitly sync them.
3. **Cross-device continuity** — Start a conversation on desktop, continue on mobile.
4. **Extensible** — Plugin SDK for actions; swappable models for LLM/STT/TTS.
5. **Observable** — You can inspect what dumbo remembers, why it felt an emotion, and what it plans to do.
6. **Lightweight by default** — Quantized small models (1B–2B params), CPU-first, no heavy PyTorch at runtime. Runs on modest hardware, not just your M5 Pro.

## System Components

### 1. Dumbo Core (`packages/core`)

The agent brain. Responsibilities:

- **LLM Interface** — Abstraction over `llama.cpp`, `MLX`, `Ollama`, or remote API fallback.
- **Memory Layer** — Short-term (conversation window) + long-term (vector store + knowledge graph).
- **Emotion Model** — A small state machine (valence/arousal/dominance) updated by sentiment analysis of user input and internal events.
- **Intent Parser** — Extracts intent + required entities. If confidence < threshold, asks clarifying questions.
- **Action Planner** — Converts intents into plugin calls (calendar.create_event, filesystem.read, etc.).
- **Voice Pipeline** — STT (whisper) → LLM → TTS (your custom voice).
- **Context Compressor** — Summarizes old conversations to fit context window while preserving key facts.

### 2. Memory (`packages/memory`)

- SQLite + `sqlite-vec` for embeddings (local, serverless)
- Knowledge graph for people/projects/preferences (e.g., "user prefers morning meetings")
- Memory tiers:
  - **Working:** current conversation (last N messages)
  - **Episodic:** past conversations, tagged by topic/date
  - **Semantic:** facts about the user (preferences, relationships, goals)
  - **Procedural:** how the user likes tasks done (email style, coding conventions)

### 3. Sync (`packages/sync`)

- End-to-end encrypted; you control the keys
- Conflict-free Replicated Data Types (CRDTs) or last-write-wins with timestamps
- Transport: WebSocket relay or WebRTC P2P
- Selective sync: choose which devices receive which memory categories

### 4. Apps

| App | Framework | Devices | Role |
|-----|-----------|---------|------|
| Desktop | Tauri (Rust) + React | macOS, Windows | Primary local host; runs core LLM |
| Mobile | Flutter | iPhone | Voice-first companion; offline cache |
| Web | Next.js | Browser | Fallback; no local LLM (uses sync API) |

### Lightweight Model Stack

| Component | Choice | Size | Runtime |
|-----------|--------|------|---------|
| LLM | Llama-3.2-1B-Instruct (GGUF Q4_K_M) | ~700 MB | llama-cpp-python (CPU) |
| Embeddings | all-MiniLM-L6-v2 | ~80 MB | sentence-transformers |
| STT | faster-whisper `base.en` | ~150 MB | CPU |
| TTS | Piper ONNX (your voice) | ~50–150 MB | ONNX Runtime |

All models are quantized. GPU is optional acceleration — nothing requires it.

### 5. Voice (`packages/voice`)

- STT: `faster-whisper` (local) or `OpenAI Whisper API` (cloud fallback)
- TTS: `XTTS v2` / `Piper` / `Kokoro` with your fine-tuned voice
- Voice training: dataset curation → fine-tune → export ONNX → bundle with apps

### 6. Plugin SDK (`packages/plugin-sdk`)

Type-safe interface for actions:

```ts
interface DumboPlugin {
  name: string;
  description: string;
  parameters: JsonSchema;
  execute: (params: any) => Promise<ActionResult>;
}
```

Example plugins: `calendar`, `email`, `filesystem`, `github`, `notion`, `code-runner`.

## Data Flow (Example: "Remind me to call Mom tomorrow at 9am")

1. **STT** (mobile): audio → text ("remind me to call mom tomorrow at 9am")
2. **Core**: intent = `create_reminder`; entities = {person: "Mom", time: "tomorrow 9am"}
3. **Memory**: look up "Mom" in semantic memory → relationship: mother, last contacted: 2 weeks ago
4. **Emotion**: user tone = caring → dumbo valence shifts slightly positive
5. **Action**: `calendar.create_event({title: "Call Mom", time: "2026-12-17T09:00", reminder: true})`
6. **TTS**: "Got it. I've set a reminder to call Mom tomorrow at 9 AM." (your voice)
7. **Sync**: event + memory update encrypted and pushed to other devices

## Security Model

- Local models run in-process; no network required for basic chat
- Sync traffic is TLS 1.3 + E2E encryption (libsodium / Age)
- Voice models stay on-device; never uploaded unless you choose to share them
- Plugin permissions are granular (e.g., "calendar:read" vs "calendar:write")

## Scaling Philosophy

Start small: one device, one model, text-only. Add devices, voice, emotions, and cloud sync incrementally. Each phase should be independently useful.
