# Dumbo Desktop (Tauri + React)

Cross-platform desktop app for macOS, Windows, and Linux. Connects to `dumbo-core`
(Python) via a local subprocess bridge — no cloud required for chat.

## Prerequisites

- Node.js 20+
- Rust toolchain (`curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh`)
- Tauri CLI: `cargo install tauri-cli`
- Python 3.11+ with `dumbo-core` dependencies installed (see `packages/core/`)

## Install & Run

```bash
cd apps/desktop
npm install
cargo install tauri-cli   # if not already installed
npm run tauri dev         # dev mode
npm run build             # production build
```

## Architecture

```
React frontend  ←→  Tauri Rust backend  ←→  Python dumbo-core (subprocess)
        HTTP/JSON-RPC            stdio / -c script
```

- Frontend: React + Vite, served by Tauri's webview
- Backend: Rust, exposes `dumbo_chat`, `dumbo_speak`, `dumbo_voice`, `dumbo_config` commands
- AI core: `dumbo-core` Python package (LLM, memory, emotions, STT/TTS)
- Each command spawns a short-lived Python process (`python -c "..."`) — simple, no persistent server needed

## Production Build

```bash
npm run build
cargo build --release
```

Output: `src-tauri/target/release/dumbo-desktop` (or `.app` on macOS, `.msi` on Windows)
