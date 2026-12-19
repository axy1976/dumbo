# Dumbo Architecture

> Local-first, autonomous personal AI agent. Runs 100% on-device with free, open-source resources.

## Design Principles

1. **Local-first, cloud-second** — All inference runs on-device. Cloud only for optional encrypted sync.
2. **Privacy by default** — Your memory, voice, and conversations never leave your device unless you explicitly sync them.
3. **Cross-device continuity** — Start a conversation on desktop, continue on mobile.
4. **Autonomous action** — Dumbo plans and executes tasks on your behalf across devices and smart home.
5. **Extensible** — Plugin SDK for actions; swappable models for LLM/STT/TTS.
6. **Observable** — You can inspect what dumbo remembers, why it felt an emotion, and what it plans to do.
7. **Lightweight by default** — Quantized small models (1B–4B params), CPU-first, no heavy PyTorch at runtime. Runs on modest hardware.
8. **Zero cost** — All components are open-source, free for commercial use, no API keys required.

---

## System Components

### 1. Dumbo Core (`packages/core`)

The agent brain. Responsibilities:

- **LLM Interface** — Abstraction over `llama.cpp`, `MLX`, `Ollama`, or remote API fallback.
  - Default: **Llama 3.2 1B Q4_K_M** (~800 MB, CPU)
  - Alternatives: Qwen3.5 4B, Gemma 4 E2B, Phi-4-mini
- **Memory Layer** — Short-term (conversation window) + long-term (vector store + knowledge graph).
  - SQLite + `sqlite-vec` for embeddings (local, serverless)
  - 4 tiers: working, episodic, semantic, procedural
- **Emotion Model** — Valence/arousal/dominance state machine that steers tone and word choice.
- **Intent Parser** — Extracts intent + required entities. If confidence < threshold, asks clarifying questions.
- **Action Planner** — Converts intents into plugin calls (calendar.create_event, filesystem.read, etc.).
- **Voice Pipeline** — STT (faster-whisper) → LLM → TTS (Kokoro-82M or Piper).
- **Context Compressor** — Summarizes old conversations to fit context window while preserving key facts.
- **Autonomous Agent** — TaskPlanner + SafetyGuard + DeviceController for acting on your behalf.

### 2. Memory (`packages/memory`)

- SQLite + `sqlite-vec` for embeddings (local, serverless)
- Knowledge graph for people/projects/preferences (e.g., "user prefers morning meetings")
- Memory tiers:
  - **Working:** current conversation (last N messages)
  - **Episodic:** past conversations, tagged by topic/date
  - **Semantic:** facts about the user (preferences, relationships, goals)
  - **Procedural:** how the user likes tasks done (email style, coding conventions)

### 3. Device Control (`packages/device-control`)

Cross-platform device access via OS-native backends:

| Platform | Backend | Actions |
|----------|---------|---------|
| macOS | AppleScript (osascript) | Open apps, messages, battery, volume, sleep, files |
| Windows | PowerShell | Open apps, battery, volume, sleep, files |
| Linux | dbus + shell + xdotool | Open apps, battery, volume, sleep, files |
| Android | ADB | Open apps, battery, SMS, volume, power, files |
| iPhone | Shortcuts + URL schemes | Run shortcuts, open URLs |

**Safety model:** Low/Medium/High/Critical risk levels with confirmation requirements and audit log.

### 4. Home Automation (`packages/home-automation`)

Smart home ecosystem bridge:

| Backend | Protocol | Devices |
|---------|----------|---------|
| Matter/Thread | IP-based local | Any Matter-certified device (lights, locks, cameras, TVs) |
| Home Assistant | REST API + WebSocket | All HA integrations |
| HomeKit | HAP (Apple) | HomeKit accessories |
| Direct APIs | HTTP/CEC/IR | TVs, cameras with local APIs |

**Device classes:** SmartLight, SmartLock, SmartTV, SecurityCamera, SmartThermostat, SmartSpeaker, SmartDoorbell.

### 5. Sync (`packages/sync`)

- End-to-end encrypted; you control the keys
- Conflict-free Replicated Data Types (CRDTs) or last-write-wins with timestamps
- Transport: WebSocket relay or WebRTC P2P
- Selective sync: choose which devices receive which memory categories

### 6. Apps

| App | Framework | Devices | Role |
|-----|-----------|---------|------|
| Desktop | Tauri (Rust) + React | macOS, Windows, Linux | Primary local host; runs core LLM |
| Mobile | Flutter | iPhone, Android | Voice-first companion; offline cache |
| Web | Next.js | Browser | Fallback; no local LLM (uses sync API) |

### 7. Voice (`packages/voice`)

- **STT:** `faster-whisper` `base.en` (int8, CPU, ~150 MB) — local speech-to-text
- **TTS:** `Kokoro-82M` (Apache 2.0, 327 MB, natural voice) or `Piper` (GPL-3.0, 63–137 MB/voice, fastest)
- **Voice cloning:** Your reference WAV → fine-tune with Qwen3-TTS 0.6B (Apache 2.0) or Chatterbox (MIT)
- **Voice training:** dataset curation → fine-tune → export ONNX → bundle with apps

### 8. Plugin SDK (`packages/plugin-sdk`)

Type-safe interface for actions:

```ts
interface DumboPlugin {
  name: string;
  description: string;
  parameters: JsonSchema;
  riskLevel: "low" | "medium" | "high" | "critical";
  execute: (params: any) => Promise<ActionResult>;
}
```

**Built-in plugins:** calendar, email, filesystem, security, tv, lights, locks, github, notion, slack.

---

## Data Flow (Example: "Lock the front door and turn off all lights")

1. **STT** (mobile/desktop): audio → text ("lock the front door and turn off all lights")
2. **Core**: intent = `autonomous_task`; goal = "lock the front door and turn off all lights"
3. **TaskPlanner**: decomposes into steps:
   - Step 1: `lock_door` (home_automation, high risk)
   - Step 2: `set_lights_off` (home_automation, medium risk)
4. **SafetyGuard**: Step 1 = high risk → requires confirmation. Step 2 = medium risk → confirm once per session.
5. **Home Automation Bridge**: Matter/Thread → lock front door, turn off lights
6. **TTS**: "Front door locked and all lights turned off." (your voice)
7. **Sync**: actions encrypted and pushed to other devices
8. **Audit Log**: timestamped record of both actions

---

## Security Model

- Local models run in-process; no network required for basic chat
- Sync traffic is TLS 1.3 + E2E encryption (libsodium / Age)
- Voice models stay on-device; never uploaded unless you choose to share them
- Plugin permissions are granular (e.g., "calendar:read" vs "calendar:write")
- Device actions require safety confirmation based on risk level
- Audit log at `~/.dumbo/audit.log` records every action

---

## Lightweight Model Stack (All Free)

| Component | Choice | Size | License | Runtime |
|-----------|--------|------|---------|---------|
| LLM | Llama-3.2-1B-Instruct (GGUF Q4_K_M) | ~800 MB | Llama Community | llama-cpp-python (CPU) |
| LLM Alt | Qwen3.5-4B (Q4_K_M) | ~3.3 GB | Apache 2.0 | llama-cpp-python (CPU) |
| Embeddings | all-MiniLM-L6-v2 | ~80 MB | Apache 2.0 | sentence-transformers |
| STT | faster-whisper `base.en` | ~150 MB | MIT | CPU (int8) |
| TTS | Kokoro-82M | ~327 MB | Apache 2.0 | CPU |
| TTS Alt | Piper (per voice) | 63–137 MB | GPL-3.0 | CPU (ONNX) |
| Voice Clone | Qwen3-TTS 0.6B | ~2 GB | Apache 2.0 | CPU/GPU |

All models are quantized. GPU is optional acceleration — nothing requires it.
