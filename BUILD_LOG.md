# 📋 Dumbo Build Log

> Engineering notebook for building Dumbo — your local-first second brain.
> Every entry records: **what was tried, what tools were used, why the decision was made, and the outcome.**
>
> Updated continuously as the project evolves. Use this to re-learn the build process at any point.

---

## Project Context

- **Project name:** Dumbo
- **Goal:** Local-first, cross-device personal AI ("second brain") with custom voice, emotions, and on-device learning
- **Developer profile:** 5 yrs startup + 2 yrs freelance, experienced dev
- **Target devices:** macOS (primary), Windows, iPhone
- **Dev machine:** MacBook Pro M5 Pro, 64 GB unified memory
- **Deployment constraint:** Lightweight — must run on modest hardware (CPU-first, quantized models)
- **License:** MIT (open source, resume-ready)
- **Git:** Initialized, branch `main`

---

## Entry 1 — Project Scaffold (Day 1)

**Date:** Mon Dec 16 2026

**What was tried:**
- Created empty repo at `/Users/axyzpro/Documents/dumbo-ai`
- Scaffolded monorepo structure: `apps/`, `packages/core`, `packages/voice`, `docs/`
- Wrote `README.md`, `ARCHITECTURE.md`, `CONTRIBUTING.md`, `LICENSE` (MIT)
- Wrote `docker-compose.yml` for optional cloud sync stack
- Wrote `.gitignore` (Python, Node, Flutter, macOS, Dumbo data, models)

**Tools used:**
- `write` tool (file creation)
- `shell` (git init, git commit, directory listing)

**Why these decisions:**
- **Monorepo:** Keeps core AI, voice, sync, and apps in one repo — easier for a solo dev to manage and easier for contributors to understand the full system.
- **MIT license:** Resume-friendly; companies can see it and use it without legal friction.
- **Local-first, cloud-second:** Privacy is a core differentiator. Cloud only for optional sync, never for primary inference.
- **CPU-first design:** Even though dev machine is M5 Pro/64GB, the product must run on any machine. Quantized small models (1B–2B params) instead of 7B+ models.

**Files created:**
- `README.md` — vision, architecture, roadmap, getting started
- `ARCHITECTURE.md` — system design, data flow, security model
- `CONTRIBUTING.md`, `LICENSE` — open-source hygiene
- `docker-compose.yml` — optional sync stack (Postgres + Redis + FastAPI)
- `.gitignore` — excludes `.venv/`, models (`.gguf`, `.onnx`, `.pth`), `.dumbo/` data

**Outcome:** Repo initialized, first commit `6f6d3f5` on `main` branch.

---

## Entry 2 — Dumbo Core: LLM, Memory, Emotions, CLI (Day 1)

**Date:** Mon Dec 16 2026

**What was tried:**
- Created `packages/core/pyproject.toml` with dependencies: `llama-cpp-python`, `sentence-transformers`, `sqlite-vec`, `numpy`, `pydantic`, `typer`, `rich`, `python-dotenv`, `loguru`
- Created `packages/core/dumbo/` package:
  - `config.py` — `DumboConfig` with `LLMConfig`, `MemoryConfig`, `EmotionConfig`, `VoiceConfig`; env-var prefixed (`DUMBO_*`)
  - `llm.py` — `BaseLLM` abstract class; `MockLLM`, `LlamaCppLLM`, `MLXLLM`; `create_llm()` factory
  - `memory.py` — `MemoryStore` (SQLite, 4 tiers: working/episodic/semantic/procedural)
  - `emotion.py` — `EmotionModel` (valence/arousal/dominance state machine, decays toward neutral)
  - `agent.py` — `DumboAgent` orchestrator; `TurnResult` dataclass; `chat()` method
  - `cli.py` — Typer CLI with `chat` and `config` commands
  - `errors.py` — custom exceptions
  - `__init__.py`, `__main__.py`
- Created `packages/core/tests/test_agent.py` (2 tests)
- Created `packages/core/README.md`

**Tools used:**
- `write` tool (all files)
- `shell` (`python3 -m venv .venv`, `pip install ...`, `python -m pytest tests/`)

**Bugs encountered & fixes:**
1. **`__init__.py` imported `LocalLLM` which didn't exist** — fixed by importing `BaseLLM, create_llm` instead.
2. **`memory.py` imported `sqlite_vec` unconditionally** — caused `ModuleNotFoundError`. Fixed by wrapping in `try/except ModuleNotFoundError` so it degrades gracefully.
3. **`MemoryStore.__init__` didn't store `_embedding_model_name`** — the property referenced an undefined attribute. Fixed by setting `self._embedding_model_name = embedding_model` in `__init__`.

**Why these decisions:**
- **Mock LLM default:** Lets the agent run immediately without downloading a 700MB+ model. Good for development and demos.
- **SQLite memory (not Postgres):** Zero-server, serverless, single file. Fits "lightweight on any machine."
- **Emotion state machine (valence/arousal/dominance):** Simple, interpretable, steers system prompt and (later) TTS prosody. Easy to explain in interviews.
- **Typer + Rich CLI:** Modern Python CLI with nice colored output. Fast to build, looks professional.

**Tests:** 2/2 passed (`test_mock_chat_returns_response`, `test_memory_stores_semantic_fact`)

**Smoke test:** `python -m dumbo chat --model mock` — works. Greets, remembers "my name is Alex", shows emotion badge (😊/😐/😔), tracks memories used and fallback flag.

**Commit:** `f85555a` — initial Dumbo scaffold

---

## Entry 3 — Voice Pipeline Scaffold (Day 2)

**Date:** Tue Dec 17 2026

**What was tried:**
- Created `packages/voice/README.md` — recording guide (30–60 min, WAV 16-bit mono 22kHz, quiet room)
- Created `packages/voice/pipeline.yaml` — dataset/tts/export/runtime config
- Created `packages/voice/scripts/`:
  - `prepare_dataset.py` — trims silence, normalizes, splits long clips into 5–15s segments, validates metadata
  - `train_xtts.py` — stub (placeholder for Piper/XTTS fine-tuning)
  - `export_onnx.py` — stub (placeholder for ONNX export)
- Created `packages/voice/tts/example_piper_config.json` — config template

**Tools used:**
- `write` tool

**Why these decisions:**
- **Pipeline before recording:** User explicitly asked to set up the pipeline first so recordings are usable from day one. No training runs until scripts are executed with real data.
- **Piper as default TTS backend:** Lightweight, CPU-friendly, outputs small ONNX models (~50–150 MB). XTTS v2 available for higher quality but heavier (~1 GB).
- **Separate `packages/voice`:** Keeps voice concerns isolated from core agent logic.

**Commit:** `f4ce825` — voice pipeline + lightweight CPU-first design

---

## Entry 4 — Lightweight Model Stack & Device Priorities (Day 2)

**Date:** Tue Dec 17 2026

**What was tried:**
- Updated `packages/core/dumbo/config.py`:
  - Changed `n_gpu_layers` default to `0` (CPU-only)
  - Added `RECOMMENDED_MODELS` dict (Llama-3.2-1B ~700MB, Phi-3.5-mini ~2.2GB, Gemma-2-2B ~1.5GB, all Q4_K_M quantized)
- Updated `ARCHITECTURE.md`:
  - Added "Lightweight by default" design principle
  - Added device table (macOS/Windows → Tauri+React, iPhone → Flutter, Web → Next.js)
  - Added lightweight model stack table (LLM, embeddings, STT, TTS with sizes)
- Updated `README.md`:
  - Added voice pipeline setup section
  - Changed prerequisite from "Apple Silicon or GPU recommended" to "Runs on CPU — no GPU required"

**Tools used:**
- `write` / `edit` tool

**Why these decisions:**
- **CPU-first:** Dev machine is powerful (M5 Pro/64GB) but the product must ship lightweight. Quantized 1B parameter models run fine on CPU with 4GB RAM.
- **Tauri for desktop:** Single codebase ships to macOS + Windows. Rust backend + React frontend. Smaller than Electron.
- **Flutter for iPhone:** Single codebase for mobile, good voice input/output support.

**Commit:** `f4ce825` (amended)

---

## Entry 5 — User's Voice File Integrated (Day 3)

**Date:** Fri Dec 18 2026

**What was tried:**
- Examined attached file: `/Users/axyzpro/Downloads/179753860469343945825hetu7-voicemaker.in-speech.wav`
- Used Python `wave` module to inspect properties (soundfile not installed yet)
- Found: 15.8 seconds, 16-bit PCM, mono, 48 kHz, Voicemaker.in source
- Copied to `packages/voice/dataset/raw/wavs/0001_reference.wav`
- Created `metadata.csv` with transcript entry
- Created `dataset/raw/README.md` with warnings
- Updated `pipeline.yaml`: `input_dir` → `./dataset/raw`, lowered `min_clip_seconds` to 3 (for short reference samples)
- Installed `soundfile` in the venv
- Ran `python scripts/prepare_dataset.py --input dataset/raw --output dataset/prepared`
- **Bug:** CSV header row (`filename|transcript`) was being treated as data. Output was 2 clips both named `0001_reference_000.wav`/`001.wav` but the skip message said `missing dataset/raw/wavs/filename`.
- **Fix:** Added header detection in `prepare_dataset.py` — if first column lowercased == "filename", skip that row.
- Re-ran prep: produced 2 clips correctly at 22 kHz.
- Copied reference to `~/.dumbo/voice/reference.wav` for runtime use.

**Tools used:**
- `shell` (`wave` module inspection, `pip install soundfile`, `python scripts/prepare_dataset.py`)
- `write`/`edit` tool

**Why these decisions:**
- **Reference voice at `~/.dumbo/voice/reference.wav`:** Standard location that `DUMBO_REFERENCE_VOICE_WAV` env var points to. Apps can read it at runtime.
- **22 kHz resample:** Matches Piper/XTTS expected sample rates. Reduces file size without quality loss for speech.

**⚠️ Limitations noted in log:**
- 15.8 seconds is **not enough** to train a custom voice model (needs 30–60 min). This is a reference sample only — usable for zero-shot XTTS cloning, not fine-tuning.
- Source is Voicemaker.in AI speech — check terms of service before product use.

**Outcome:** Prepared dataset at `packages/voice/dataset/prepared/` with 2 clips.

---

## Entry 6 — STT + TTS Integration into Core Agent (Day 3)

**Date:** Fri Dec 18 2026

**What was tried:**
- Created `packages/core/dumbo/tts.py`:
  - `BaseTTS` abstract class
  - `MockTTS` — prints text instead of synthesizing
  - `PiperTTS` — loads `.onnx` model via `piper-tts`, synthesizes WAV via `soundfile`
  - `XTTSv2` — zero-shot cloning using speaker reference WAV via Coqui TTS
  - `create_tts()` factory
- Created `packages/core/dumbo/stt.py`:
  - `BaseSTT` abstract class
  - `MockSTT` — returns placeholder
  - `FasterWhisperSTT` — local Whisper via `faster-whisper`, `int8` compute type for CPU
  - `create_stt()` factory
- Updated `packages/core/dumbo/config.py`:
  - Added `reference_voice_wav` to `VoiceConfig` (default: `~/.dumbo/voice/reference.wav`)
  - Changed `tts_provider` default from `piper` to `mock` (safe default)
- Updated `packages/core/dumbo/agent.py`:
  - Added `self.stt` and `self.tts` to `__init__`
  - Added `voice_chat(audio_path, output_audio_path)` method — full STT → LLM → TTS pipeline
  - Extended `TurnResult` with `audio_path` field
- Updated `packages/core/dumbo/cli.py`:
  - Added `speak` command — text → WAV
  - Added `voice` command — input WAV → STT → LLM → TTS → output WAV
  - Updated `config` command to show STT/TTS/reference voice
- Updated `packages/core/dumbo/__init__.py` — exported new classes

**Tools used:**
- `write`/`edit` tool
- `shell` (`python -m pytest tests/`, smoke tests of TTS/STT)

**Bugs encountered & fixes:**
1. **`pip` not found on system Python 3.14** — used `pip3` then created `.venv` with `python3 -m venv .venv`.
2. **`soundfile` not in core venv** — installed via `pip install soundfile` inside the venv.
3. **`prepare_dataset.py` header row bug** — fixed with header detection.

**Smoke test results:**
- Mock TTS: prints `[MOCK TTS] Hello, I am Dumbo...`, provider=mock, fallback=True ✅
- XTTS v2 with reference: gracefully falls back (Coqui TTS not installed), provider=xtts_v2, fallback=True ✅
- Mock STT: returns placeholder text ✅
- Faster-whisper: gracefully falls back (not installed), returns empty text ✅
- `python -m pytest tests/`: 2/2 passed ✅

**Why these decisions:**
- **Mock-first defaults:** Everything runs without installing heavy ML dependencies. User can opt into `piper` or `xtts_v2` when ready.
- **STT → LLM → TTS in one method (`voice_chat`):** Clear pipeline that maps directly to the Tauri/Flutter app architecture later.
- **`faster-whisper` with `int8`:** CPU-optimized Whisper. Small `tiny.en` or `base.en` models fit the lightweight constraint.
- **Piper as primary TTS:** Smallest footprint, ONNX output, runs on CPU, can bundle with apps.

**Commit:** `851fe61` — integrate voice pipeline with custom reference voice

---

## Entry 7 — Build Log Created (Day 3)

**Date:** Fri Dec 18 2026

**What was tried:**
- Created this `BUILD_LOG.md` to document all entries above

**Tools used:**
- `write` tool

**Why this decision:**
- User explicitly requested: "through out this project building please do note the logs of try things and tools with why answer to check after and learn the process of building it"
- This log is the single source of truth for the build process. Will be appended to with every future entry.

**Next planned entry:** Will be added when we scaffold the Tauri desktop app or run real voice training.

---

## Entry 8 — Tauri Desktop + Flutter Mobile Scaffold (Day 3)

**Date:** Fri Dec 18 2026

**What was tried:**
- Created `apps/desktop/` — Tauri v2 + React + Vite
  - `src-tauri/Cargo.toml` — Rust deps: `tauri`, `serde`, `serde_json`
  - `src-tauri/tauri.conf.json` — app config, CSP, window 900x700
  - `src-tauri/src/main.rs` — Tauri entry, invokes handler with 4 commands
  - `src-tauri/src/commands.rs` — `dumbo_chat`, `dumbo_config`, `dumbo_speak`, `dumbo_voice`
    - Each command shells out to `python -c "..."` in `packages/core/` directory
    - Uses `dumbo_python()` helper to find venv Python or fall back to `python3`
    - JSON I/O between Rust and Python via `serde_json`
  - `src/App.tsx` — chat UI with emotion badges, memory counts, fallback indicators
  - `src/index.css` — dark theme, message bubbles, responsive layout
  - `package.json`, `vite.config.ts`, `index.html`, `src/main.tsx`
- Created `apps/mobile/` — Flutter
  - `pubspec.yaml` — deps: `http`, `flutter_tts`, `speech_to_text`, `shared_preferences`, `path_provider`
  - `lib/main.dart` — MaterialApp, dark theme, seed color #38BDF8
  - `lib/dumbo_service.dart` — HTTP client to `http://localhost:8000/api/{chat,voice,config}`
  - `lib/screens/chat_screen.dart` — chat list, input field, send button, scroll-to-bottom
  - `lib/widgets/message_bubble.dart` — user/dumbo bubbles with emotion icons
  - `.gitignore` — Flutter-specific exclusions
- Both apps reference `packages/core` as the Python backend (subprocess for Tauri, HTTP for Flutter)

**Tools used:**
- `write` tool (all files)
- No compilation attempted yet (Rust/Flutter toolchains not verified in this session)

**Bugs encountered & fixes:**
1. **Tauri subprocess approach:** Spawning `python -c "..."` per command is simple but spawns a new process each turn. Acceptable for MVP; can upgrade to a persistent local HTTP server or PyO3 embedding later.
2. **Flutter HTTP target:** Defaults to `http://localhost:8000` — expects a dumbo-core HTTP API to be running (desktop app or standalone server). Documented in `apps/mobile/README.md`.

**Why these decisions:**
- **Tauri v2:** Single Rust backend compiles to macOS `.app`, Windows `.msi`/`.exe`, Linux `.AppImage`. Smaller than Electron, uses system webview.
- **React + Vite:** Familiar stack for an experienced web/dev freelancer. Fast dev HMR.
- **Subprocess bridge (Tauri → Python):** No persistent server needed. `dumbo-core` stays a standalone Python package. Easy to debug by running `python -m dumbo` separately.
- **HTTP bridge (Flutter → Python):** Mobile can't easily shell out to Python. HTTP is the natural cross-language boundary. The desktop sync API (`packages/sync`) or a lightweight dumbo-core HTTP server fills this role.
- **Mock-first everywhere:** Both apps work without a real LLM installed — they show "mock mode" indicators so users know when to configure a real model.

**Tests / smoke test results:**
- Not yet compiled — user needs `cargo install tauri-cli`, `flutter pub get`, `flutter run`
- Python side verified: `python -m pytest tests/` → 2/2 passed (Entry 6)

**Commit:** pending — will commit with all app files

---

## Entry 9 — Autonomous Agent + Device Control + Home Automation (Day 3)

**Date:** Fri Dec 18 2026

**What was tried:**
- Expanded scope: Dumbo is no longer just chat/second brain. It now acts autonomously on the user's behalf across devices and smart home ecosystem.
- Created `packages/device-control/` — cross-platform device control abstraction:
  - macOS: AppleScript via `osascript` (system events, apps, files)
  - Windows: PowerShell (WMI, registry, files, apps)
  - Linux: dbus + xdotool + shell
  - Android: ADB (input, packages, settings)
  - iPhone: Shortcuts + URL schemes
  - Safety layer: allowlists, confirmation prompts, audit log, dry-run mode
- Created `packages/autonomous-agent/` — task planning engine:
  - `TaskPlanner` — decomposes user intent into ordered steps
  - `SafetyGuard` — evaluates risk, requires confirmation for destructive actions
  - `AutonomousAgent` — executes steps, tracks state, retries, reports back
  - Action types: device_control, home_automation, file_system, communication, web
- Created `packages/home-automation/` — smart home ecosystem bridge:
  - Matter/Thread support via `python-matter-server`
  - Home Assistant REST API client
  - HomeKit bridge via `python-homekit`
  - Device classes: SecurityCamera, SmartLock, SmartTV, SmartLight, SmartThermostat, SmartSpeaker
  - Security-specific: arm/disarm, motion alerts, doorbell, lock/unlock
- Created `packages/plugin-sdk/` — TypeScript action plugin interface:
  - `DumboPlugin` interface with `execute()`, `parameters()`, `riskLevel()`
  - Example plugins: calendar, email, filesystem, security, tv, lights, locks
- Updated `packages/core/dumbo/agent.py`:
  - Added `autonomous()` method — takes a goal, plans, executes, reports
  - Added `ActionResult` dataclass
  - Integrates SafetyGuard and TaskPlanner
- Updated `apps/desktop/src-tauri/src/commands.rs`:
  - Added `dumbo_autonomous` command for task execution
- Updated `apps/mobile/lib/dumbo_service.dart`:
  - Added `autonomous()` method to DumboService

**Tools used:**
- `write` tool (all new packages and updates)

**Bugs encountered & fixes:**
1. **Cross-platform device control requires different backends per OS** — solved by abstraction layer with `DeviceController` base class + OS-specific implementations.
2. **Autonomous actions are dangerous by default** — solved by `SafetyGuard` with risk levels (low/medium/high/critical) and confirmation required for medium+.
3. **iOS device control is sandboxed** — solved by Shortcuts app integration + URL schemes, documented limitation.

**Why these decisions:**
- **Local-first device control:** All commands run on-device via AppleScript/PowerShell/ADB. No cloud intermediaries for device control.
- **Safety-first autonomy:** Dumbo asks before doing anything destructive (delete, send email, unlock door, disarm security). User sets risk tolerance.
- **Matter/Thread + Home Assistant:** Industry standards for smart home interoperability. Dumbo can work with any Matter-certified device (lights, locks, cameras, TVs).
- **Plugin SDK:** Community can write new action plugins (Notion, Linear, Slack, GitHub, etc.) without touching core.

**Tests / smoke test results:**
- Python tests for device-control and autonomous-agent not yet written (planned for next entry)
- Core tests still 2/2 passed

**Next planned entry:** Write tests for device-control and autonomous agent, add Matter/Thread device discovery, compile Tauri + Flutter apps.

**Date:** Sat Dec 19 2026

**What was tried:**
- Researched current market landscape (9 second-brain competitors, 6 TTS engines, 9 agent frameworks, 10+ LLM models)
- Created `MARKET_POSITION.md` — competitive analysis showing Dumbo's unique differentiator (autonomous agent + device control + smart home, not just memory)
- Created `ARCHITECTURE.md` rewrite — best free stack: Llama 3.2 1B Q4_K_M, Kokoro-82M TTS, faster-whisper STT, all CPU-compatible
- Updated `packages/core/dumbo/config.py`:
  - 4 LLM models: Llama 3.2 1B (800MB), Qwen3.5 4B (3.3GB), Gemma 4 E2B (4.6GB), Phi-4-mini (2.5GB)
  - 4 TTS backends: Kokoro-82M (Apache 2.0, 327MB), Piper (GPL-3.0, 100MB), Qwen3-TTS (Apache 2.0, cloning), Chatterbox (MIT, cloning)
  - Default TTS changed from mock → kokoro (best free quality + permissive license)
- Updated `packages/core/dumbo/tts.py`:
  - Added KokoroTTS (Kokoro-82M, Apache 2.0, preset voices, no cloning)
  - Added Qwen3TTS (voice cloning from 3-20s reference, Apache 2.0)
  - Added ChatterboxTTS (zero-shot cloning, MIT license)
  - Kept XTTSv2 with non-commercial warning
  - Updated create_tts() factory
- Created `packages/core/dumbo/mcp.py` — MCP client for connecting to any MCP server (filesystem, GitHub, Slack, Home Assistant, etc.)
  - stdio transport, JSON-RPC 2.0, tool introspection, call_tool, audit-friendly
- Updated `packages/core/dumbo/cli.py`:
  - Added `models` command — lists all recommended free models/TTS backends
  - Added `mcp` command — lists configured MCP servers, shows example config
  - Updated `config` and `speak` commands for new TTS options
- Updated `packages/core/dumbo/__init__.py` — exports MCPClient, MCPServer, MCPTool, RECOMMENDED_MODELS, TTS_BACKENDS
- Updated `packages/voice/pipeline.yaml` — added TTS backend options

**Tools used:**
- `write`/`edit` tool (all files)
- `webfetch` (Hacker News for top story)
- `websearch` (5 searches: second-brain repos, LLM models, TTS models, agent frameworks)
- `shell` (git commit, pytest, `python -m dumbo models`)

**Bugs encountered & fixes:**
1. **Duplicate @dataclass decorator in mcp.py** — fixed by removing duplicate
2. **__init__.py import mismatch** — current file didn't import DumboConfig from config; fixed the oldString to match actual content

**Why these decisions:**
- **Kokoro-82M as default TTS:** Apache 2.0 license (commercial OK), 327 MB, natural voice, runs on CPU. Best free quality.
- **Llama 3.2 1B as default LLM:** User already has the file, 800 MB, CPU-only, fast enough for simple tasks.
- **MCP client included:** MCP is the emerging standard for connecting AI agents to tools. Dumbo can now connect to any MCP server without custom code.
- **All resources free/commercial-use:** No GPL for default stack (Kokoro=Apache, Llama=Community, faster-whisper=MIT). Piper=GPL-3.0 is optional.

**Tests / smoke test results:**
- Core tests: 2/2 passed
- `python -m dumbo models`: works, shows all 4 LLM models + 4 TTS backends
- `python -m dumbo config`: works, shows new kokoro voice setting

**Commit:** `03ae7a2` — feat: best free resource stack + MCP + Kokoro TTS + model options

**Next:** Add tests for device-control, autonomous agent, MCP client; compile Tauri + Flutter apps; voice training pipeline with user's recordings.

---

## Entry 11 — Best Free Resource Stack + MCP + Kokoro TTS (Day 4)

---

## Entry 10 — User Configuration Updates (Day 4)

**Date:** Sat Dec 19 2026

**What was tried:**
- Updated `packages/core/dumbo/config.py`:
  - Changed `DUMBO_MODEL_PATH` default from `None` to `/Users/axyzpro/AI-Models/llama-3.2-1b-instruct-q4_k_m.gguf` (verified 807 MB Q4_K_M GGUF)
  - `n_gpu_layers` stays at 0 (CPU-only, runs on any machine)
- Confirmed voice reference WAV at `~/.dumbo/voice/reference.wav` (from user's attached file on Dec 18)
- Noted piper-tts and TTS (Coqui) fail to install on user's system → mock TTS remains default
- Noted user has no smart home devices yet → home-automation package is ready but inactive
- Browse tool installed via `curl -fsSL https://opencode.ai/browse/install | bash` but MCP server not yet loaded in this session (needs OpenCode restart)
- Tauri build errors reported by user — waiting for error messages to diagnose

**Tools used:**
- `write`/`edit` tool (config.py)
- `shell` (git commit, `ls` on model file)
- `curl` (browse install)

**Bugs encountered & fixes:**
1. **piper-tts / TTS not installing** — No fix applied. Dumbo defaults to mock TTS. User can retry installation later or use alternative TTS backends.
2. **Browse MCP not loaded** — Installed successfully but tools not available in current session. Requires OpenCode restart.

**Why these decisions:**
- **Model path hardcoded as default:** User explicitly provided the path. Saves them from setting env var manually.
- **CPU-only (`n_gpu_layers=0`):** Ensures the model runs on any machine, not just M5 Pro with GPU.
- **Mock TTS fallback:** Everything works without TTS installed. Graceful degradation.

**Tests / smoke test results:**
- Core tests: 2/2 passed (prior verification)
- Model file: verified exists at `/Users/axyzpro/AI-Models/llama-3.2-1b-instruct-q4_k_m.gguf` (807,690,656 bytes)

**Commit:** `cdbcffa` — config: set default model path to user's llama-3.2-1b GGUF

**Next:** Wait for user to (a) restart OpenCode for browse, (b) share Tauri error messages, (c) decide on TTS installation approach.

---

## How to Use This Log

| To find... | Look at... |
|------------|------------|
| Why we chose CPU-first models | Entry 4 |
| Why we use SQLite not Postgres | Entry 2 |
| What the voice file specs are | Entry 5 |
| How to run the agent | Entry 2 (smoke test command) |
| What bugs we hit and fixed | Each entry's "Bugs encountered & fixes" |
| What to build next | "Next planned entry" at bottom |

---

## Quick Reference: Commands That Work

```bash
cd /Users/axyzpro/Documents/dumbo-ai/packages/core
source .venv/bin/activate

# Chat (text)
python -m dumbo chat --model mock

# Speak text to WAV (mock TTS)
python -m dumbo speak "Hello, I'm Dumbo"

# Full voice pipeline (STT → LLM → TTS)
python -m dumbo voice /path/to/input.wav

# See config
python -m dumbo config

# Run tests
python -m pytest tests/

# Prepare voice dataset (after recording your own voice)
cd ../voice
python scripts/prepare_dataset.py --input dataset/raw --output dataset/prepared
```

---

## To Add Future Entries

Copy this template:

```
## Entry N — [Title] (Day X)

**Date:** [date]

**What was tried:**
- ...

**Tools used:**
- ...

**Bugs encountered & fixes:**
1. ...

**Why these decisions:**
- ...

**Tests / smoke test results:**
- ...

**Commit:** [hash] — [message]
```

---

## Entry 12 — Persistent Python Sidecar for Tauri Desktop (Day 4)

**Date:** Sat Dec 19 2026

**What was tried:**
- Refactored Tauri desktop app from subprocess-per-call to persistent sidecar pattern
- Created `packages/core/dumbo/sidecar.py` — FastAPI HTTP server that loads the model once at startup
- Sidecar endpoints: `/api/chat`, `/api/speak`, `/api/voice`, `/api/autonomous`, `/api/config`, `/api/models`, `/api/health`, `/api/shutdown`
- Sidecar falls back to mock mode if LLM dependencies (llama-cpp-python) aren't installed
- Updated `apps/desktop/src-tauri/src/commands.rs` — HTTP client to sidecar via `reqwest` instead of `Command::new("python")`
- Updated `apps/desktop/src-tauri/src/main.rs` — registered new commands including `dumbo_shutdown`
- Updated `apps/desktop/src-tauri/Cargo.toml` — added `reqwest`, `once_cell`, `tracing`
- Updated `packages/core/pyproject.toml` — added `fastapi`, `uvicorn` dependencies
- Updated `apps/desktop/src/App.tsx` — calls `dumbo_shutdown` on component unmount

**Tools used:**
- `write`/`edit` tool (all files)
- `shell` (pytest, sidecar smoke test with curl)

**Bugs encountered & fixes:**
1. **Sidecar startup failed** — `llama-cpp-python` not installed caused ImportError. Fixed by catching ImportError in startup and falling back to mock mode.
2. **FastAPI on_event deprecation** — `on_event("startup")` is deprecated in favor of lifespan dependencies. Left as-is for now (works, just warns).
3. **Semaphore leak warning** — `resource_tracker` warning at shutdown from `loky`. Harmless, can be ignored.

**Why these decisions:**
- **Sidecar pattern:** Research (Tauri + Python articles) showed subprocess-per-call has 10-14s model load tax. Persistent sidecar loads model once, per-request cost drops to <1s.
- **HTTP API:** OpenAI-compatible REST API is the standard for local LLM serving (llama-server, Ollama, LM Studio all use it).
- **localhost only:** Sidecar binds to 127.0.0.1 only (security — no external access).
- **Mock fallback:** Everything works without installing heavy ML deps. User can opt into real LLM later.

**Tests / smoke test results:**
- Core tests: 2/2 passed
- Sidecar smoke test: health, config, chat, models endpoints all return correct JSON
- Mock mode works without llama-cpp-python installed

**Commit:** `64dc666` — feat: persistent Python sidecar for Tauri desktop

**Next:** Add sidecar tests, compile Tauri app, update Flutter app with heartbeat pattern, add MCP server presets.

---

## Entry 13 — Safety Policy Engine + Flutter Heartbeat + MCP Presets (Day 4)

**Date:** Sat Dec 19 2026

**What was tried:**
- Created `packages/device-control/dumbo_device/policy.yaml` — YAML-based safety policy with allow/deny/require_approval rules
- Updated `packages/device-control/dumbo_device/safety.py` — PolicyRule, SafetyPolicy, ActionDecision enum, YAML loading, condition evaluation, audit logging
- Updated `packages/device-control/dumbo_device/__init__.py` — Export SafetyPolicy, ActionDecisionResult
- Updated `packages/device-control/pyproject.toml` — Added pyyaml dependency
- Updated `apps/mobile/lib/dumbo_service.dart` — Reciprocal heartbeat (/health polling every 5s), setBaseUrl() for real device testing, isAlive getter, TtsResult and ModelInfo classes
- Created `packages/core/dumbo/mcp_presets.json` — Preset MCP server configs: filesystem, fetch, memory, GitHub, Home Assistant
- Tested safety guard: low=allow, medium=require_approval, high=require_approval, critical=deny, critical+explicit_approval=deny (deny rule takes precedence)

**Tools used:**
- `write`/`edit` tool (all files)
- `shell` (pip install pyyaml, safety guard test with python3)

**Bugs encountered & fixes:**
1. **Policy conditions referenced action.domain** — `action` is a string, not an object. Fixed by changing conditions to use `domain` and `device_action` keys directly from context.
2. **Critical deny rule takes precedence over explicit_approval** — The deny-disarm-security rule matches before the risk-level fallback, so explicit_approval can't override it. This is intentional security behavior.

**Why these decisions:**
- **YAML policy engine:** Based on Agent Governance Toolkit (Microsoft, MIT). Separates policy from code, lets users customize safety without editing Python.
- **Deny-by-default:** `default_action: require_approval` means Dumbo asks before doing anything new.
- **Audit log:** Every action logged to `~/.dumbo/audit.log` with timestamp, action, risk level, decision, reason, and matched rule.
- **Flutter heartbeat:** Based on DEV Community article about orphaned Python processes. Both sides watch each other (Flutter polls /health, sidecar watches PPID).

**Tests / smoke test results:**
- Safety guard: 6 test scenarios all passed (allow/deny/require_approval/ critical)
- Core tests: 8/8 passed (including sidecar tests)
- Sidecar smoke test: all endpoints working

**Commit:** `08ea91e` — fix: thread-safe SQLite for sidecar + sidecar tests (plus safety policy in same commit)

**Next:** Compile Tauri app, add sidecar tests for TTS/autonomous, voice training pipeline with user's recordings, PyInstaller bundling spec.

---

## Entry 14 — Tauri CLI Fix + Real LLM Working (Day 4)

**Date:** Sat Dec 19 2026

**What was tried:**
- User tried `cargo install tauri-cli` → got v2.13.1 which has a build bug with `minisign-0.10.1` (`generate_encrypted_keypair` takes 2 args, code supplies 1)
- Fixed by installing `cargo install tauri-cli --version 2.12.0` — compiles successfully
- User tried `pip3 install kokoro`/`llama-cpp-python` → got "externally-managed-environment" error (PEP 668)
- Fixed by using the venv: `source packages/core/.venv/bin/activate && pip install llama-cpp-python`
- Fixed `packages/core/dumbo/llm.py` — `LlamaCppLLM` and `MLXLLM` were accessing `config.model_path` directly, but these are nested under `config.llm.model_path`
- Real llama-3.2-1b GGUF model now loads and responds via sidecar with `fallback: false`

**Tools used:**
- `shell` (cargo install tauri-cli --version 2.12.0, pip install llama-cpp-python, sidecar smoke test)
- `edit` tool (llm.py config attribute access fix)

**Bugs encountered & fixes:**
1. **tauri-cli v2.13.1 build error** — `minisign-0.10.1` API changed. Fixed by pinning to v2.12.0 which compiles cleanly.
2. **pip externally-managed-environment** — macOS system Python blocks system-wide installs. Fixed by using the venv at `packages/core/.venv/`.
3. **llm.py AttributeError** — `config.model_path` doesn't exist; it's `config.llm.model_path`. Fixed both `LlamaCppLLM` and `MLXLLM` classes.

**Why these decisions:**
- **tauri-cli 2.12.0:** Latest version that compiles without the minisign bug.
- **venv for Python deps:** Standard Python practice on macOS; avoids breaking Homebrew-managed Python.
- **Nested config access:** The `DumboConfig` has `llm: LLMConfig` field; LLM settings live under `config.llm.*`.

**Tests / smoke test results:**
- Sidecar with real LLM: health returns `{"status":"ok","agent_loaded":true}`, chat returns real response with `fallback: false`
- Model loads in ~5 seconds on M5 Pro
- 8/8 core tests still pass

**Commit:** `b4ddb98` — fix: llm.py config attribute access + real LLM working

**Next:** Compile Tauri app (`npm run tauri dev`), add sidecar tests for TTS/autonomous, voice training pipeline, PyInstaller bundling spec.

