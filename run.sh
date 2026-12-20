#!/usr/bin/env bash
# One command to run all of Dumbo (desktop app + Python core sidecar).
#
#   ./run.sh           # set up anything missing, then start the app in dev mode
#   ./run.sh --setup   # only set up (venv, python deps, npm deps), don't launch
#
# The Tauri app starts the Python sidecar itself and stops it on exit.
# Override the interpreter with DUMBO_PYTHON, or the core dir with DUMBO_MODULE_DIR.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE="$ROOT/packages/core"
DESKTOP="$ROOT/apps/desktop"
VENV="$CORE/.venv"

log() { printf '\033[1;35m[dumbo]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[dumbo] %s\033[0m\n' "$*" >&2; exit 1; }

command -v node  >/dev/null || die "Node.js 20+ is required (https://nodejs.org)"
command -v cargo >/dev/null || die "Rust is required (https://rustup.rs)"

# --- Python 3.12 venv (kokoro TTS supports 3.10-3.12 only) ------------------
find_python312() {
  for c in python3.12 "$HOME/.pyenv/versions/3.12"*/bin/python3 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))' 2>/dev/null; then
      command -v "$c"; return 0
    fi
  done
  return 1
}

if [ ! -x "$VENV/bin/python" ]; then
  PY="$(find_python312)" || die "Python 3.12 not found. Install it (e.g. 'pyenv install 3.12' or 'brew install python@3.12')."
  log "Creating $VENV with $PY"
  "$PY" -m venv "$VENV"
fi

if ! "$VENV/bin/python" -c 'import dumbo, fastapi, llama_cpp, faster_whisper' >/dev/null 2>&1; then
  log "Installing Python deps (first run takes a few minutes)…"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -e "$CORE[kokoro,whisper,dev]"
fi

# --- Desktop (Tauri + React) -------------------------------------------------
if [ ! -d "$DESKTOP/node_modules" ]; then
  log "Installing npm deps…"
  (cd "$DESKTOP" && npm install)
fi

if [ "${1:-}" = "--setup" ]; then
  log "Setup complete."
  exit 0
fi

log "Starting Dumbo (first run compiles the Rust app — a few minutes)…"
cd "$DESKTOP"
exec npm run tauri dev
