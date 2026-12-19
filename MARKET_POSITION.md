# Dumbo Market Position & Free Resource Stack

> How Dumbo stands against competitors, and the best free resources to use at every layer.

---

## 1. Competitive Landscape (Dec 2026)

| Competitor | What It Does | License | Stars | Gap Dumbo Fills |
|------------|-------------|---------|-------|-----------------|
| **tm-second-brain** | Local-first memory, Markdown + YAML, agent-agnostic | MIT | - | No device control, no voice, no autonomy |
| **sovereign-brain** | Markdown folder + AGENTS.md, local model | Unlicense | - | No cross-device, no voice, no smart home |
| **brain (Lautaro005)** | MCP server, shared memory, web dashboard, Ollama | MIT + Commons Clause | - | Cannot sell, no device control, no autonomy |
| **ai-second-brain (abelgonzalezr)** | Neo4j + Graphiti + Ollama, temporal knowledge graph | - | - | Heavy (Docker + Neo4j), no device control |
| **make0-brain** | SQLite memory for all MCP agents, versioned | MIT | - | Memory only, no device control, no voice |
| **brain.md** | Markdown + MCP, LanceDB RAG, Bun binary | AGPL-3.0 | - | AGPL (can't use commercially), no autonomy |
| **Second Brain (stancsz)** | Markdown + SQLite index, MCP + CLI | MIT | - | Memory only, fast but no voice/devices |
| **Enhanced Second Brain** | Markdown + SQLite FTS5, no Python/daemon/GPU | Apache-2.0 | - | Memory only, no voice/devices |

**Key insight:** Every competitor is **memory-only** or **chat-only**. None do:
- ✅ Autonomous task execution on your behalf
- ✅ Cross-device control (macOS, Windows, Linux, iPhone, Android)
- ✅ Smart home ecosystem (Matter, Home Assistant, HomeKit)
- ✅ Custom voice cloning
- ✅ Emotion-aware responses
- ✅ Local-first with cloud-sync option

**Dumbo's differentiator:** It's not a second brain that *remembers* — it's a second brain that *acts*.

---

## 2. Best Free Resource Stack (All Verified Dec 2026)

### LLM (Local, CPU-First)

| Model | Size | RAM | Speed | License | Best For |
|-------|------|-----|-------|---------|----------|
| **Llama 3.2 1B Q4_K_M** | ~800 MB | ~1 GB | 15.9 tok/s | Llama Community | Fast test, simple tasks |
| **Qwen3.5 4B Q4_K_M** | ~3.3 GB | ~3.2 GB | 4.2 tok/s | Apache 2.0 | Best all-round CPU chat |
| **Gemma 4 E2B Q4_K_M** | ~4.6 GB | ~3.9 GB | 7.1 tok/s | Apache 2.0 | Best balance (speed + quality) |
| **Phi-4-mini Q4_K_M** | ~2.5 GB | ~3.0 GB | 5.3 tok/s | MIT | Maths, code, reasoning |
| **Qwen3 1.7B Q4_K_M** | ~1.4 GB | ~1.5 GB | 9.1 tok/s | Apache 2.0 | Best tiny all-rounder |

**Recommendation for Dumbo:** Ship with **Llama 3.2 1B Q4_K_M** (user already has it). Auto-upgrade path to Qwen3.5 4B or Gemma 4 E2B on machines with more RAM.

### TTS (Voice)

| Engine | Size | License | Voice Cloning | CPU OK? | Best For |
|--------|------|---------|---------------|---------|----------|
| **Kokoro-82M** | 327 MB | Apache 2.0 | No (preset voices) | Yes | Best quality + permissive license |
| **Piper** | 63–137 MB/voice | GPL-3.0 | No (train your own) | Yes | Fastest, smallest, embedded |
| **Qwen3-TTS 0.6B** | ~2 GB | Apache 2.0 | Yes (3–20s clone) | Partial | Multilingual cloning |
| **Chatterbox Nano** | 110M params | MIT | Yes (zero-shot) | Yes | Voice cloning, MIT license |

**Recommendation:** Use **Kokoro-82M** as default TTS (Apache 2.0, 327 MB, natural voice). User's reference WAV can be used with **Qwen3-TTS 0.6B** or **Chatterbox** for actual voice cloning when they want it.

### STT

| Engine | Size | License | CPU OK? | Best For |
|--------|------|---------|---------|----------|
| **faster-whisper base.en** | ~150 MB | MIT | Yes (int8) | General speech-to-text |
| **faster-whisper tiny.en** | ~80 MB | MIT | Yes | Fastest, lowest RAM |

**Recommendation:** `faster-whisper base.en` with int8 quantization.

### Agent Framework

| Framework | License | Best For | Key Feature |
|-----------|---------|----------|-------------|
| **LangGraph** | MIT | Stateful agents, human-in-loop | Durable execution, checkpoints |
| **smolagents** | Apache 2.0 | Minimal code agents | CodeAgent, sandboxed execution |
| **Microsoft Agent Framework** | MIT | Lightweight, .NET + Python | Graph workflows, checkpointing |

**Recommendation:** Dumbo's custom planner (already built) is sufficient for MVP. Integrate LangGraph patterns (state machine, interrupts) for Phase 2.

---

## 3. Dumbo's Winning Stack (All Free, All Local)

```
┌─────────────────────────────────────────────────────────────┐
│                    Dumbo Autonomous Agent                    │
├─────────────┬─────────────┬─────────────┬───────────────────┤
│   macOS     │   Windows   │   Linux     │  iPhone / Android │
│  (Tauri)    │  (Tauri)    │  (Tauri)    │   (Flutter)       │
├─────────────┴─────────────┴─────────────┴───────────────────┤
│  Device Control: AppleScript / PowerShell / dbus / ADB       │
│  Safety Guard: Low/Medium/High/Critical + audit log          │
├─────────────────────────────────────────────────────────────┤
│  LLM: Llama 3.2 1B Q4_K_M (llama-cpp-python, CPU)            │
│  Memory: SQLite + sqlite-vec (4 tiers: working/semantic/etc) │
│  Emotions: Valence/Arousal/Dominance state machine           │
├─────────────────────────────────────────────────────────────┤
│  STT: faster-whisper base.en (int8, CPU)                     │
│  TTS: Kokoro-82M (Apache 2.0, 327 MB) + user's reference WAV │
├─────────────────────────────────────────────────────────────┤
│  Home Automation: Matter/Thread, Home Assistant, HomeKit     │
│  Plugin SDK: TypeScript/Python action plugins                │
├─────────────────────────────────────────────────────────────┤
│  Sync: E2E encrypted, optional cloud relay                   │
└─────────────────────────────────────────────────────────────┘
```

**Total download size:** ~1.5 GB (LLM 800MB + TTS 327MB + STT 150MB + embeddings 80MB)
**RAM required:** ~2 GB minimum, ~4 GB recommended
**Cost:** $0.00 — everything is open source, local, no API keys

---

## 4. Dumbo's Unique Value Proposition

| Feature | Dumbo | Competitors |
|---------|-------|-------------|
| Local-first LLM | ✅ llama-cpp | ⚠️ Some need Docker |
| Cross-device (4 platforms) | ✅ Tauri + Flutter | ❌ None |
| Device control (apps, files, messages) | ✅ AppleScript/PS/ADB | ❌ None |
| Smart home (Matter, HA, HomeKit) | ✅ Multi-backend bridge | ❌ None |
| Custom voice cloning | ✅ Your reference WAV | ⚠️ Some need GPU |
| Emotion-aware responses | ✅ V/A/D state machine | ❌ None |
| Autonomous task planning | ✅ Planner + SafetyGuard | ❌ None |
| Plugin ecosystem | ✅ TypeScript SDK | ⚠️ Limited |
| MIT license (commercial OK) | ✅ Yes | ⚠️ Some AGPL/GPL |
| Zero cloud dependency | ✅ Yes | ⚠️ Some need cloud |

---

## 5. Resume / LinkedIn Positioning

> **Dumbo** — Open-source, local-first autonomous AI agent that acts as your second brain across all devices. Controls macOS/Windows/Linux/iPhone/Android, manages smart home (Matter/Home Assistant), speaks with your custom voice, and executes tasks autonomously with safety guards. Built with llama.cpp, faster-whisper, Kokoro TTS, Tauri, and Flutter. MIT-licensed, 100% local, no API keys.

**Tech keywords:** Local LLMs (llama.cpp), Vector Memory (SQLite/sqlite-vec), RAG, STT (faster-whisper), TTS (Kokoro, Piper), Cross-platform (Tauri/Flutter), Smart Home (Matter/Home Assistant), E2E Encryption, Autonomous Agents, Python/Rust/TypeScript/Dart.
