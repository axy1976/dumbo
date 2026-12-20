<p align="center"><img src="../../assets/brand/dumbo-mascot-512.png" width="140" alt="Dumbo" /></p>

# Dumbo Desktop (Tauri + React)

Cross-platform desktop app for macOS, Windows and Linux. A React UI inside a Tauri
shell, talking to the local `dumbo-core` Python sidecar. No cloud, no accounts.

## Run it

From the repo root (recommended):

```bash
./run.sh
```

Or manually:

```bash
cd apps/desktop
npm install
npm run tauri dev        # uses the locally installed @tauri-apps/cli — no `cargo install` needed
npm run build            # frontend only → apps/desktop/dist
npm run tauri build      # production bundle (.app / .msi / .deb)
```

Prerequisites: Node 20+, Rust (rustup), and the Python 3.12 venv at `packages/core/.venv`
(created by `./run.sh`).

## Architecture

```
React UI  ←invoke→  Tauri (Rust)  ←HTTP→  dumbo-core sidecar (Python / FastAPI)
```

- **Frontend** (`src/`): React + Vite. Components: `App.tsx` (chat), `Mascot.tsx`
  (animated brain), `voice.ts` (mic + VAD + WAV + playback), `shortcuts.ts`, `WindowControls.tsx`, `Typewriter.tsx` (typing effect), `SettingsPanel.tsx`, `settings.ts`
  (persisted settings + themes), `gaze.ts` (shared cursor tracking), `index.css` / `mascot.css`.
- **Backend** (`src-tauri/src/commands.rs`): async commands `dumbo_chat`, `dumbo_config`,
  `dumbo_speak`, `dumbo_voice`, `dumbo_autonomous`, `dumbo_models`, `dumbo_shutdown`.
  Calls run on a blocking thread so the window never freezes while the model loads.
- **Sidecar lifecycle**: started lazily on the first command on a free port, health-checked at
  `/api/health`, killed when the app exits. The sidecar also exits by itself if the app dies
  (`--parent-pid` watchdog), so no orphaned Python processes.
- **Python** is picked in this order: `$DUMBO_PYTHON` → `packages/core/.venv/bin/python` → `python3`.
  Core dir: `$DUMBO_MODULE_DIR` or the repo's `packages/core`.

## The mascot

`Mascot.tsx` is a vector character in the style of the reference sheet: a pink brain with soft folds,
thin round navy glasses with big eyes, and navy arms, hands, legs and feet. It is a small **rig** — arms,
hands and legs are drawn from code each frame (`Mascot.tsx`: `POSES` + `ANIMS`), so every mood has its
own body language and tweens smoothly between poses. Tiny avatars (< 56 px) show just the brain.

| Group | Moods |
|-------|-------|
| Functional | idle (breathing, blinking, looks around), listening (hand to ear), thinking (hand on chin), talking (gesturing) |
| Emoji | 😊 smile · 😄 happy · 😂 laugh · 😏 smirk · 😉 wink · 😑 deadpan · 😔 sad · 😮 surprised · 😍 love · 😴 sleepy · 😠 angry · 😎 cool |
| Situations | 💪 workout (dumbbells + headband; used when an answer takes > 6 s) · 😰 worried (errors) · 💡 idea · 🥵 exhausted (lying down) · 🙌 cheer · 🏃 run · 🪢 jump rope |
| Desktop pet | dragged (dangling), falling (arms up, screaming), land (squash) |

Props (sweat, sparkles, bulb, hearts, swirls, steam, flames, Zs, tears, shake lines, headband, dumbbells, rope)
appear with the pose. Dumbo picks a pose for each reply (`reactions.ts`: emoji in the text → keywords → mood
valence) and throws in an occasional wink or smirk when idle. Preview all of them in Settings → *Expressions*.
Cursor tracking uses one shared `requestAnimationFrame` loop (`gaze.ts`); *Reduce motion* stops animation.

## Floating mascot (desktop pet)

When the main window is closed or hidden (close button, ⌘⇧D, menu-bar icon), Dumbo appears in a second
small transparent, always-on-top window (`pet` in `tauri.conf.json`, `src-tauri/src/pet.rs`, `src/Pet.tsx`):

- It **drops from where your window was and falls to the bottom of the screen** (work area, so above the Dock).
- **Drag** it anywhere; **throw** it and it flies, bounces off the walls and falls back down. It reacts to
  what's happening — dangling while held, panicking while falling, squashing on landing, running when it walks.
- **Tap** it to reopen the main window. Hover for a mic button, or use the global talk shortcut / the
  menu-bar “Talk to Dumbo” — it listens, thinks, answers out loud and shows the reply in a speech bubble. The
  exchange is added to the chat history for when you reopen the window.
- Settings → *Menu bar & shortcuts*: **Floating mascot** on/off and **Let it wander**. With it on, closing the
  window keeps the app running even if the menu-bar icon is hidden.
- Physics runs in the web layer (60 fps rAF loop) and moves the window through the `pet_move` command.
- `DUMBO_START_HIDDEN=1 ./run.sh` starts with the window already tucked away (handy for trying the pet).

## Voice

- **Mic button** in the composer, or the global shortcut (default **⌘⇧Space**, set in Settings).
  *Hold to talk* (release sends) or *press to start / stop* (a pause also ends it).
- **Conversation mode** (“Start conversation” under the composer, or Settings → Voice): after each
  reply Dumbo listens again automatically. **Esc** cancels / interrupts. Two empty turns in a row pauses it.
- Recording happens in the webview (`voice.ts`: mono mic → energy-based voice-activity detection →
  16 kHz 16-bit WAV). The WAV goes to the sidecar (`dumbo_voice_b64`): Whisper (faster-whisper) →
  LLM → TTS (Kokoro, falling back to the OS voice — `say` on macOS) and the spoken reply plays back.
- **First use downloads the Whisper model** (`base.en`, ~145 MB) from Hugging Face anonymously.
  To stay fully offline, point `DUMBO_STT_MODEL` at a local CTranslate2 model folder.
- macOS asks for microphone permission once (`Info.plist` has the usage text). If you declined,
  enable it in System Settings → Privacy & Security → Microphone.

## Menu bar, shortcuts & frameless window

- The window is **frameless and transparent** with its own rounded shell; the mac-style buttons
  (close / minimise / zoom) are drawn in the header, which is also the drag area.
- **Menu-bar icon** (`src-tauri/src/tray.rs`, a monochrome template image so it adapts to light/dark
  bars): left-click toggles the window; the menu has Show, Talk, Settings…, Quit.
  Settings → *Menu bar & shortcuts* → **Show in menu bar** hides/shows it; **Keep running when closed**
  decides whether the close button hides the window (default) or quits.
- **Global shortcuts** (`@tauri-apps/plugin-global-shortcut`): *Talk* (⌘⇧Space) and *Show/Hide window*
  (⌘⇧D). Click a shortcut in Settings and press the new combination (needs a modifier; Esc cancels).

## Settings

Gear icon (top right). Saved in `localStorage` (`dumbo.settings.v2`).

- **Theme**: Paper (warm, default) · Ink (dark) · Glass (frosted pastels) · Sage; **Accent**: 5 colours
- **Expressions**: live preview of every emoji mood, react-to-replies, idle expressions
- **Menu bar & shortcuts**, **Voice** (see above)
- **Text size**, **Reduce motion**, **Mascot reacts**
- **Typing effect** on/off and speed (20–240 chars/s), **Enter to send**, mood & memories under replies
- Read-only view of the core (model, speech, memory), clear conversation, reset settings

## Icons

The dock/app icon, tray icon, favicon and README logo are all generated from the mascot:

```bash
node scripts/build-brand.mjs   # SVGs → ../../assets/brand, public/favicon.svg
scripts/build-icons.sh         # rasterise + `tauri icon` → src-tauri/icons (incl. tray.png), mobile copy
```

(`build-icons.sh` needs Google Chrome/Chromium for SVG → PNG; set `CHROME=/path` otherwise.
The menu-bar icon is the brain silhouette only — limbs would be unreadable at 18 px.)

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `Dumbo core not available: sidecar did not become ready` | Check the terminal for `[sidecar]` lines; make sure `packages/core/.venv` exists (`./run.sh --setup`) |
| Blank window | The error boundary shows the message; open DevTools (right-click → Inspect in dev) |
| `tauri.conf.json … useFrontendDevCommand` | Not a Tauri v2 key — removed; use `beforeDevCommand` |
| `kokoro` won't install | Kokoro needs Python ≤ 3.12; use the 3.12 venv that `run.sh` creates |
| Mic does nothing / "Microphone access is blocked" | System Settings → Privacy & Security → Microphone → enable Dumbo (or your terminal in dev) |
| Shortcut doesn't fire | Another app owns that combination — pick a different one in Settings |
| Hugging Face "unauthenticated" warning | Harmless; models load from the local cache. `HF_HUB_OFFLINE=1` silences network checks |
