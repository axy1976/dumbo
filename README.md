<p align="center">
  <img src="assets/brand/dumbo-mascot-512.png" alt="Dumbo — a friendly brain in nerd glasses" width="220" />
</p>

<h1 align="center">Dumbo — Your Local-First Second Brain</h1>

> An open-source, personal AI assistant that runs **locally first**, syncs across all your devices, learns from you, speaks with your voice, and develops its own emotional personality.

**Dumbo** is designed to be your "second brain" — it remembers what you ask, understands context on its own, takes action for you, and grows more useful over time. Everything stays on your devices by default; the cloud is only used for backup sync and heavy fallback tasks.

---

## ✨ Vision

| Goal | How Dumbo Delivers |
|------|-------------------|
| **All devices** | Desktop (macOS/Windows/Linux), Mobile (iOS/Android), Web — one continuous conversation |
| **Second brain** | Local vector memory + knowledge graph; remembers preferences, projects, people |
| **Learns & acts** | Learns from your requests; can execute tasks (calendar, email, files, code) via plugins |
| **Understands on its own** | Intent parsing + requirement clarification — it asks when unsure, acts when confident |
| **Emotions** | Emotional state model that colors tone, word choice, and voice prosody |
| **Custom voice** | Voice cloning pipeline you train separately; dumbo speaks *as you* (or however you want) |
| **Local first, cloud second** | LLM/STT/TTS run on-device; cloud only for cross-device sync and optional heavy fallback |

---

## 🏗️ Architecture (Local-First)

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Mobile    │     │  Desktop    │     │    Web      │
│  (Flutter)  │     │   (Tauri)   │     │  (Next.js)  │
└──────┬──────┘     └──────┬──────┘     └──────┬──────┘
       │                   │                   │
       └───────────────────┴───────────────────┘
                         │
              ┌──────────▼──────────┐
              │  Sync Layer (Cloud) │  ← optional, encrypted end-to-end
              │  (WebSocket/CRDT)   │
              └──────────┬──────────┘
                         │
              ┌──────────▼──────────┐
              │   Dumbo Core        │
              │  (Python/Rust)      │
              │  • Local LLM        │
              │  • Memory (Vector)  │
              │  • Emotion Model    │
              │  • Voice (TTS/STT)  │
              │  • Action Plugins   │
              └─────────────────────┘
```

**Local stack (default):**
- LLM: `llama.cpp` / `MLX` / `Ollama` (Llama-3.2, Phi-3, Gemma-2)
- Memory: `sqlite-vec` / `ChromaDB` (local)
- STT: `faster-whisper` / `MLX-Whisper`
- TTS: `Piper` / `XTTS v2` / `Kokoro`
- Emotions: lightweight state machine + sentiment steering

**Cloud stack (sync/fallback only):**
- Sync server: `FastAPI` + `PostgreSQL` + `Redis`
- End-to-end encrypted sync; you host it or use Dumbo's relay

---

## 📂 Monorepo Structure

```
dumbo-ai/
├── run.sh              # One command: set up + launch the desktop app and AI core
├── assets/brand/       # Mascot, logo and app-icon sources (SVG + PNG)
├── apps/
│   ├── desktop/        # Tauri + React (macOS/Win/Linux)
│   ├── mobile/         # Flutter (iOS/Android)
│   └── web/            # Next.js (browser fallback)
├── packages/
│   ├── core/           # Python AI agent (LLM, memory, emotions, voice)
│   ├── sync/           # Go/FastAPI sync server
│   ├── voice/          # TTS/STT + voice-training pipelines
│   ├── memory/         # Vector DB + knowledge graph
│   └── plugin-sdk/     # Action plugin system (calendar, email, filesystem, code)
├── docs/               # Architecture, deployment, voice-training guides
├── docker-compose.yml  # Local cloud stack (sync server + DB)
├── .github/            # CI/CD, issue templates
├── LICENSE             # MIT
└── README.md
```

---

## 🚀 Roadmap

| Phase | Focus | Deliverable |
|-------|-------|-------------|
| **1. Core Brain** | Local LLM + memory + basic chat | `dumbo-core` responds to text, remembers context |
| **2. Voice** | STT → LLM → TTS with your custom voice | Speak to dumbo, hear it answer |
| **3. Emotions** | Emotional state + tone modulation | Dumbo sounds happy/serious/curious based on context |
| **4. Devices** | Desktop + mobile + web apps | Same conversation continues across devices |
| **5. Actions** | Plugin system (calendar, email, filesystem) | Dumbo *does* things, not just chats |
| **6. Sync** | Encrypted cloud sync | Your second brain follows you everywhere |
| **7. Open Source** | Docs, examples, contributor guide | Ready for GitHub stars and your résumé |

---

## 🎙️ Custom Voice Pipeline (set up before recording)

Dumbo includes a voice-training pipeline under `packages/voice/`. Record your voice
once, then fine-tune and export it:

1. **Record** 30–60 min of clean speech (WAV, 16-bit, mono, 22 kHz) — see `packages/voice/README.md`
2. **Prepare** the dataset (`scripts/prepare_dataset.py`)
3. **Fine-tune** Piper or XTTS v2 (`scripts/train_xtts.py`)
4. **Export** to ONNX (`scripts/export_onnx.py`)
5. **Bundle** the `.onnx` + speaker wav into each app

Full guide: `packages/voice/README.md`  
Config: `packages/voice/pipeline.yaml`

Your voice model stays on your machine unless you choose to sync it.

---

## 👨‍💻 Who This Is For

Built by an experienced developer (5 yrs startup + 2 yrs freelance) who wants:

- A **real AI product** to ship, not a tutorial toy
- A **GitHub showcase** that proves you can ship full-stack AI systems
- Something **resume-worthy**: local LLMs, vector memory, cross-platform apps, voice pipelines, E2E sync

---

## 🛠️ Getting Started

### Prerequisites
- **Python 3.12** (Kokoro TTS supports 3.10–3.12; `run.sh` creates the venv for you)
- Node.js 20+ and the Rust toolchain ([rustup](https://rustup.rs)) for the desktop app
- A local GGUF model, e.g. Llama-3.2-1B-Instruct — point `DUMBO_MODEL_PATH` at it (see `packages/core/dumbo/config.py`; all settings are `DUMBO_*` env vars)
- Flutter SDK (mobile, optional) · Docker (sync server, optional)
- Runs on CPU — no GPU required (Apple Silicon or any x64 machine works)

### Quick start — one command

```bash
git clone https://github.com/YOUR_USERNAME/dumbo.git
cd dumbo
./run.sh            # sets up anything missing, then launches the desktop app
```

`run.sh` will:
1. create `packages/core/.venv` with Python 3.12 and install `dumbo-core` (+ Kokoro, dev tools),
2. run `npm install` in `apps/desktop`,
3. start `npm run tauri dev` — the Tauri app launches the Python sidecar itself and stops it on exit.

`./run.sh --setup` only prepares the environment without launching.
First run takes a few minutes (llama-cpp-python and the Rust app compile once).

Overrides: `DUMBO_PYTHON=/path/to/python`, `DUMBO_MODULE_DIR=/path/to/packages/core`,
`HF_HUB_OFFLINE=1` (forbid any Hugging Face network access once models are cached).

### Run pieces separately

```bash
# AI core only (HTTP sidecar)
source packages/core/.venv/bin/activate
cd packages/core && python -m dumbo.sidecar --port 8765

# Core tests
cd packages/core && python -m pytest tests -q

# Sync stack (optional)
docker-compose up -d

# Web / Mobile
cd apps/web && npm install && npm run dev
cd apps/mobile && flutter run
```

---

## 🖥️ Desktop app

- **Meet Dumbo** — a pink, textured brain in thin round glasses with navy arms and legs, redrawn in
  the style of the supplied reference sheet. It has **21 poses/expressions** (😊 😄 😂 😏 😉 😑 😔 😮 😍 😴 😠 😎 🤔 🙂
  plus workout 💪, worried 😰, idea 💡, exhausted 🥵, cheer 🙌, run 🏃, jump-rope), and its arms, hands and legs
  change with the situation — dumbbells while it works on a slow answer, a light bulb for an idea, lying down
  when tired, on fire when angry. Eyes follow your cursor.
- **Floating mascot** — close the window and Dumbo drops onto your screen as a little desktop pet. Gravity pulls
  it to the bottom of the screen; drag it, throw it anywhere and it falls back down; it strolls around now and
  then. Tap it to reopen the window, or talk to it with the mic button / global shortcut.
- **Talk to it** — click the mic or press the global shortcut (**⌘⇧Space**, hold to talk) from any app.
  Speech → local Whisper → local LLM → local voice, then it answers out loud. *Conversation mode*
  keeps listening after each reply, like a real call (Esc ends it).
- **Menu-bar icon** — Dumbo lives in the macOS menu bar (tray on Windows/Linux); show or hide it in
  Settings. The window is frameless, and closing it keeps Dumbo running in the menu bar.
- **Typing effect** for replies (speed adjustable, click a reply to skip).
- **Themes** — Paper, Ink, Glass and Sage, plus five accent colours, text size,
  reduced-motion, Enter-to-send behaviour and more, all under the settings button.
- **Local only** — chat, memory, speech recognition and voice run on your machine; no accounts or tokens.

Details and troubleshooting: [`apps/desktop/README.md`](apps/desktop/README.md).

### Brand assets

Logo, favicon and app icons are generated from the same React mascot used on screen:

```bash
cd apps/desktop
node scripts/build-brand.mjs     # assets/brand/*.svg, public/favicon.svg
scripts/build-icons.sh           # PNGs + Tauri icons (icns/ico) + mobile copy
```

---

## 🎙️ Training Your Custom Voice (Phase 2)

Dumbo includes a voice-training pipeline under `packages/voice/`:

1. Record ~30–60 minutes of clean audio (you speaking)
2. Run the preprocessing script
3. Fine-tune XTTS v2 or Piper on your voice
4. Point `dumbo-core` at your `.onnx` / `.pth` model

Full guide: `docs/voice-training.md`

---

## 🤝 Contributing

Dumbo is MIT-licensed and built in public. We welcome:

- New action plugins (GitHub, Notion, Slack, Linear, etc.)
- Better local models (quantization, small-language-models)
- Mobile UI improvements
- Emotion-model experiments
- Documentation & translations

See `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md`.

---

## 📄 License

MIT License. Build on it, ship it, put it on your résumé.

---

## 🔗 Connect

If you're building Dumbo too, open an issue or discussion. Let's make personal AI that actually belongs to the person using it.

**Project:** dumbo  
**License:** MIT  
**Status:** Early development (Phase 1 scaffolding)
