# Desktop UI end-to-end test

Drives the **real built React app** in headless Chromium against a **real sidecar and the real
local model**, in a throwaway data directory (your `~/.dumbo` is never touched).

```bash
python3 -m venv ~/.venvs/dumbo-e2e && ~/.venvs/dumbo-e2e/bin/pip install playwright
~/.venvs/dumbo-e2e/bin/playwright install chromium        # once (or set E2E_BROWSER to a Chromium)
cd apps/desktop && npm run build
PW_PY=~/.venvs/dumbo-e2e/bin/python e2e/run.sh
```

What it checks (46 assertions): token-by-token streaming, Stop (and that the core really stops),
new chat / restoring the conversation, the memory panel (add, search by meaning, edit, pin, forget),
and the actions panel (safe action, approval → allow / deny / cancel, badge, preview, audit chain).
Screenshots land in `e2e/shots/` (light and dark).

**What it is not:** the Tauri shell. `bridge.py` stands in for `src-tauri/src/proxy.rs` (token +
path allow-list) so a browser can talk to the sidecar; the Rust proxy has its own tests
(`cargo test`, plus an `--ignored` live test). The native window, tray, global shortcuts and
microphone are not covered.

It opens the **Calculator** app once (after an explicit "Allow once") and quits it again; it
refuses to run if Calculator is already open so it never touches your own window.

`mutate_ui.py` is the test of the test: it breaks one behaviour at a time in the React source,
rebuilds, and checks that this suite fails (14/14 mutants killed when written).
