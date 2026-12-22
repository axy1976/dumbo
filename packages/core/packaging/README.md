# Packaging the sidecar

Everything here turns the Python core into something a person can run without a Python setup. How to use it,
what is proven and what is not: [`docs/RELEASE.md`](../../../docs/RELEASE.md). This file is the map.

| File | What it is |
|---|---|
| `build_sidecar.sh` | Stages the embedder from the local Hugging Face cache (never downloads), freezes with PyInstaller, then **runs the self-test and fails the build if it fails**. Writes `dist/dumbo-sidecar/` and `BUILD.json`. |
| `dumbo_sidecar.spec` | The PyInstaller recipe: a *folder* (onedir) build; native packages PyInstaller cannot see (`llama_cpp`, `sqlite_vec`, `kernels`, …); what is left out and why (voice, MLX, Tk, video decoding, locale tables). |
| `sidecar_entry.py` | The frozen entry point. `--selftest` loads every native part from inside the bundle (embedder, Metal llama.cpp, SQLite FTS5, routes, phone/PDF/MCP) and exits non-zero with the real traceback. Otherwise it is `python -m dumbo.sidecar`. |
| `pyi_compat.py` | Build-time workaround for CPython 3.12.0's `code.replace()` bug, which made frozen torch and scipy fail to import. A no-op on interpreters without the bug. |
| `smoke_sidecar.py` | Starts the *frozen* sidecar in an imitation of someone else's Mac (empty `HOME`, no Python variables, throwaway data) and checks what only a packaged app can get wrong. Standard library only. |
| `embed_sidecar.sh` | Puts `dist/dumbo-sidecar/` into `Dumbo.app/Contents/Resources/sidecar/`, keeping symbolic links (Tauri's own resource copy does not). |
| `sign_and_notarize.sh`, `entitlements.*.plist` | Developer ID signing inside-out, notarization, stapling, `.dmg`. **Never run for real.** `--dry-run` prints the plan. |

## Things that will surprise you

- The embedder is loaded from `<bundle>/models/all-MiniLM-L6-v2` by `dumbo.memory._SentenceEmbedder`
  (`dumbo.config.bundled_resource`). It keeps the name `all-MiniLM-L6-v2`, because memories are stamped with the
  embedder that wrote them and a different name would re-embed everything.
- `get_embedder` still falls back to a keyword-only embedder if the real one cannot load. In a packaged app that
  would be a silent loss of recall, which is why the self-test and the smoke test both assert the real one.
- The Rust shell picks the sidecar in this order: `$DUMBO_PYTHON` → the bundled sidecar → `<source checkout>/.venv` →
  `python3`. Only the bundled one is expected on another machine.
- `DUMBO_RESOURCE_DIR` stands in for the bundle folder in tests; `DUMBO_BUNDLE_VOICE=1` adds voice to the build.
- Rebuilding: `build_sidecar.sh` passes `--clean`; do not remove that, a stale `build/` cache can resurrect a
  module compiled before `pyi_compat` was active.
