# Releasing Dumbo (macOS, Apple silicon)

Written for the person who will press the buttons: the owner. Everything below was built and run on one
machine (Apple M5 Pro, Python 3.12.0, macOS 27); the parts that need an Apple Developer identity or GitHub could
not be run and are marked **unproven**. Read "What is proven" first — it is the honest part.

## What is proven, and what is not

| | State |
|---|---|
| Freeze the Python sidecar (PyInstaller, folder form) | **built, 860 MB**, self-test gate passes (embedder from inside the bundle, Metal llama.cpp, SQLite FTS5, every route imports, phone/PDF/MCP) |
| Run the frozen sidecar as a stranger's Mac would see it (`packaging/smoke_sidecar.py`: empty `HOME`, no Python variables, throwaway data) | **17/17 with the real 1B model, 15/15 without one**; `/api/health` after 2.7–3.4 s |
| Build the desktop app and put the sidecar in it | **built unsigned, 842 MB on disk, 351 MB zipped** |
| Launch that app: Rust shell finds the bundled sidecar, starts it on loopback only, and it stops when the app quits | **run once, by hand**, with a throwaway data directory (the real `~/.dumbo` was not touched) |
| `sign_and_notarize.sh` | **dry-run only** against the real built app (269 Mach-O files listed, commands in the right order); the order and flags are also tested against stand-in tools. **Never signed, uploaded, stapled or assessed by Gatekeeper.** |
| `entitlements.*.plist` | **unverified** — written from Apple's rules and PyInstaller's guidance; no notarized build has run with them |
| `.github/workflows/release.yml` | **never run**; parsed and structurally tested only |
| The `.dmg` | **never made** (only `--bundles app` was built) |
| Intel Macs, macOS older than the build machine, a Mac with nothing of ours on it | **not tried** |

## Build it yourself

```bash
cd packages/core
python -m pip install -e '.[build,pdf,phone,mcp]'
packaging/build_sidecar.sh                      # ~2 min. Fails, loudly, if the self-test fails.
python3 packaging/smoke_sidecar.py --model ~/AI-Models/<any>.gguf     # optional but worth it

cd ../../apps/desktop && npm ci && npx tauri build --bundles app
cd ../.. && packages/core/packaging/embed_sidecar.sh \
    --app apps/desktop/src-tauri/target/release/bundle/macos/Dumbo.app
```

`build_sidecar.sh` never downloads anything. The embedder (`sentence-transformers/all-MiniLM-L6-v2`, 87 MB) must
already be in the local Hugging Face cache; if it is not, the script stops and says so rather than shipping an
app that cannot remember. (CI downloads it explicitly in its own step.)

## Sign and notarize (needs you)

You need an Apple Developer Program membership and a **Developer ID Application** certificate in your keychain
(`security find-identity -v -p codesigning`), plus notarization credentials: either
`xcrun notarytool store-credentials` once (then `DUMBO_NOTARY_PROFILE=<name>`), or an Apple ID, team ID and an
app-specific password.

```bash
export DUMBO_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)"
export DUMBO_NOTARY_PROFILE=dumbo
APP=apps/desktop/src-tauri/target/release/bundle/macos/Dumbo.app
packages/core/packaging/sign_and_notarize.sh --app "$APP" --dmg Dumbo.dmg --dry-run   # read what it will do
packages/core/packaging/sign_and_notarize.sh --app "$APP" --dmg Dumbo.dmg
```

Apple rejects an app if *any* executable inside it is unsigned, lacks the hardened runtime or lacks a secure
timestamp — and the sidecar holds 269 of them. The script signs inside-out (libraries → the sidecar executable
with its entitlements → the app), never uses `--deep`, notarizes, staples, and only then builds the disk image
from the finished app. **The first real run will probably need a fix.** The most likely one: if the signed app
dies at launch with a code-signing error, add `com.apple.security.cs.allow-jit` to
`packaging/entitlements.sidecar.plist`. When Apple answers *Invalid*, `xcrun notarytool log <id>` names the file.

## CI

`.github/workflows/release.yml` runs on a version tag (`git tag v0.1.0 && git push --tags`, your call) or by
hand: tests → freeze → smoke → app → embed → sign (only if the secrets exist) → artifact. For a tag it makes a
**draft** release; nothing is public until you press *Publish*. Secrets are listed at the top of the file.
Pin the actions to commit SHAs once it has run green.

## Decisions, and what they were based on

- **A folder, not one file** (PyInstaller "onedir"). *Reasoning, not measured:* a one-file build unpacks itself
  to a temporary folder on **every** launch; at 860 MB that is a long, disk-heavy start. The folder starts in about 3 s.
- **Tauri `externalBin` rejected.** It ships one file; the sidecar is a folder (`_internal/` next to the executable).
- **Tauri `bundle.resources` rejected — measured.** It copies by *following* symbolic links. PyInstaller links
  `libtorch.dylib` and friends from the top of `_internal/` into `torch/lib/`; the copy wrote each twice:
  **860 MB became 1,282 MB** and two copies of libtorch were on disk under two paths.
  `packaging/embed_sidecar.sh` copies with `ditto`, keeps the links, checks file and link counts, and is tested
  against a copier that flattens them.
- **The embedder ships inside the app.** Otherwise the first launch needs the internet and, if it fails, the
  memory silently falls back to a keyword-only index. The frozen self-test refuses a build where that happens.
- **Python 3.12.0 has a bug that broke the first frozen builds** (`packaging/pyi_compat.py`). PyInstaller rewrites
  the file name inside every module with `code.replace()`; on 3.12.0 that drops a flag on list-comprehension
  variables, so a module that reuses such a name as a loop variable loses it the first time it calls `vars()`,
  `dir()` or `exec()` — torch and scipy do. The build now recompiles from source on an affected interpreter and
  does nothing on a fixed one. (Only two interpreters were available to test: 3.12.0 has the bug, 3.14.0 does not; the build decides with a probe, not a version number. CI uses the current 3.12.x.) Found by reading the traceback's frame state,
  after four wrong theories — see BUILD_LOG Entry 30.

## What is big, and what could be small

842 MB on disk, 351 MB as a zip (a `.dmg` was never made, so its size is not known). `torch` is **459 MB** of it; the embedder weights 87 MB, `transformers` 48,
`llama_cpp` 37, `scipy` 32, `sklearn` 17. torch exists only to run a 22-million-parameter embedder. Running that
model through ONNX Runtime or llama.cpp's embedding mode would cut the app by roughly half. That is a design
change with a quality check (recall must not drop) and a one-time re-embed, so it is **not done**; it is the
single biggest improvement available to the download size.

## What the app does not carry

- **The language model.** A fresh install has none and runs in *mock mode* ("download a model to enable real
  inference"). The model belongs in `~/.dumbo/models/*.gguf` (or `DUMBO_MODEL_PATH`). A first-run download and
  chooser is the unbuilt "model manager" — and which model to ship is the owner's decision.
- **Voice** (speech-to-text, text-to-speech): excluded; `DUMBO_BUNDLE_VOICE=1 packaging/build_sidecar.sh` puts it back, unverified, at a much larger size. Voice quality is plan item P6.
- Auto-update, an installer UI, Windows and Linux builds.

## Release checklist

1. `pytest` (761 here), `cargo test`, `npm run typecheck` green.
2. Version bumped in `apps/desktop/src-tauri/tauri.conf.json`, `apps/desktop/src-tauri/Cargo.toml`, `apps/desktop/package.json`, `packages/core/pyproject.toml`.
3. Build + smoke test (above); note the sizes from `packaging/dist/dumbo-sidecar/BUILD.json`.
4. Sign, notarize, staple; then on a **different** Mac: open the downloaded `.dmg`, drag, launch — Gatekeeper must not warn.
5. Run it once with a real model and say "remember that my cat is called Biscuit", then ask in a new chat.
6. Tag, let CI make the draft, attach notes, publish.

## Release notes template

```
## Dumbo <version>

**Install:** open the .dmg, drag Dumbo to Applications. Apple silicon Macs only.
**First run:** Dumbo needs a language model (a .gguf file) in ~/.dumbo/models/ — <how to get one>.

### New
- …
### Fixed
- …
### Known limits
- Without a model Dumbo answers in mock mode.
- Voice is not included in this build.
- The app is large (<N> MB): it carries its own embedding model and runtime.

SHA-256 of Dumbo-macos-arm64.dmg: <hash>
```
