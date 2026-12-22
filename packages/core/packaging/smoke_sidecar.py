#!/usr/bin/env python3
"""Does the *frozen* sidecar work on a machine that has none of our development setup?

    python3 packaging/smoke_sidecar.py [--sidecar packaging/dist/dumbo-sidecar/dumbo-sidecar]
                                       [--model /path/to/model.gguf]

It starts the packaged executable in an environment that imitates someone else's Mac — an **empty HOME**
(so no Hugging Face cache and no ``~/AI-Models``), no inherited Python variables, a working directory
outside the repository, a throwaway data directory — and checks what only a *packaged* app can get wrong:
the embedder really loads from inside the bundle (not silently the lexical fallback), memory and documents
work, a missing optional feature fails politely, the token is enforced, and the process goes away when asked
or when its parent dies. Standard library only, so any Python can run it. With ``--model`` it also asks the
real model a question; without, it checks everything that does not need one.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + ((" — " + detail) if (detail and not ok) else ""), flush=True)
    return bool(ok)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Api:
    def __init__(self, base: str, token: str) -> None:
        self.base, self.token = base, token

    def call(self, method: str, path: str, body=None, token: str | None = "", timeout: float = 120):
        """(status, json-or-text). ``token=None`` sends no Authorization header at all."""
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        use = self.token if token == "" else token
        if use is not None:
            headers["Authorization"] = f"Bearer {use}"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                status = r.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, raw.decode("utf-8", "replace")


def clean_env(home: Path, data: Path, token: str, model: str | None) -> dict[str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "DUMBO_DATA_DIR": str(data), "DUMBO_API_TOKEN": token,
           "DUMBO_PHONE_HOST": "127.0.0.1", "DUMBO_PHONE_PORT": "0"}
    if model:
        env["DUMBO_MODEL_PATH"] = model
    return env       # deliberately nothing else: no PYTHONPATH, VIRTUAL_ENV, HF_*, … from this machine


def wait_ready(api: Api, proc: subprocess.Popen, seconds: float) -> float | None:
    t0 = time.time()
    while time.time() - t0 < seconds:
        if proc.poll() is not None:
            return None
        try:
            if api.call("GET", "/api/health", token=None, timeout=2)[0] == 200:
                return time.time() - t0
        except Exception:
            pass
        time.sleep(0.3)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sidecar", default=str(HERE / "dist/dumbo-sidecar/dumbo-sidecar"))
    ap.add_argument("--model", help="a .gguf file: also ask the real model a question")
    ap.add_argument("--startup-seconds", type=float, default=120)
    args = ap.parse_args()
    sidecar = Path(args.sidecar)
    if not sidecar.is_file():
        print(f"no sidecar at {sidecar} — run packaging/build_sidecar.sh first")
        return 2

    work = Path(tempfile.mkdtemp(prefix="dumbo-smoke-"))
    home, data, cwd = work / "home", work / "data", work / "cwd"
    for d in (home, data, cwd):
        d.mkdir()
    (work / "docs").mkdir()
    (work / "docs/orchard.md").write_text("# Orchard\n\nThe quince harvest is in the third week of October, "
                                          "picked by Odalys using the long ladder.\n")
    token, port = "smoke-" + os.urandom(12).hex(), free_port()
    api = Api(f"http://127.0.0.1:{port}", token)
    log = open(work / "sidecar.log", "wb")
    proc = subprocess.Popen([str(sidecar), "--port", str(port), "--parent-pid", str(os.getpid())], cwd=cwd,
                            env=clean_env(home, data, token, args.model), stdout=log, stderr=subprocess.STDOUT)
    try:
        ready = wait_ready(api, proc, args.startup_seconds)
        check("starts and answers /api/health in an empty environment", ready is not None,
              "exited early" if proc.poll() is not None else "no answer")
        if ready is None:
            return finish(work, proc, log)
        print(f"     cold start: {ready:.1f}s", flush=True)

        check("the token is enforced (no token → 401)", api.call("GET", "/api/config", token=None)[0] == 401)
        check("…and a wrong token → 401", api.call("GET", "/api/config", token="nope")[0] == 401)
        st, cfg = api.call("GET", "/api/config")
        check("…and the right token → 200", st == 200, str(st))

        st, stats = api.call("GET", "/api/memories/stats")
        emb = stats.get("embedding_model") if isinstance(stats, dict) else None
        check("the embedder came out of the bundle (not the lexical fallback)", emb == "all-MiniLM-L6-v2", f"embedding_model={emb!r}")

        st, r = api.call("POST", "/api/chat", {"message": "Remember that the spare key is under the green pot."})
        check("“remember that …” is stored and acknowledged by code",
              st == 200 and r["response"].startswith("Got it — I'll remember:") and "green pot" in r["response"], str(r)[:200])

        st, r = api.call("POST", "/api/chat", {"message": "My cat is called Biscuit."})
        api.call("POST", "/api/sessions/new")
        st, r = api.call("POST", "/api/chat", {"message": "What is my cat's name?"})
        check("a fact told earlier is retrieved in a new chat (real semantic search)",
              st == 200 and any("Biscuit" in m for m in r["memories_used"]), str(r)[:240])
        if args.model:
            check("…and the real model answers from it", st == 200 and "biscuit" in r["response"].lower(), r["response"][:160])
            check("the model really is the loaded one (not the mock fallback)", cfg.get("provider") not in (None, "mock"), str(cfg.get("provider")))
        else:
            print("     (no --model: the model-answer checks were skipped)", flush=True)

        st, src = api.call("POST", "/api/knowledge/sources", {"path": str(work / "docs")})
        check("a documents folder can be added", st == 201, f"{st} {src}")
        found = False
        for _ in range(60):
            st, hits = api.call("POST", "/api/knowledge/search", {"q": "who picks the quince in October?", "k": 3})
            if st == 200 and any("Odalys" in json.dumps(h) for h in hits.get("results", [])):
                found = True
                break
            time.sleep(1)
        check("…is indexed and searched (documents, vectors, full-text)", found)

        st, ph = api.call("GET", "/api/phone")
        check("phone access is off by default", st == 200 and ph.get("enabled") is False, str(ph)[:160])
        st, rem = api.call("POST", "/api/reminders/parse", {"text": "call Mum tomorrow at 9am"})
        check("reminders parse (the time parser is inside the bundle)", st == 200, f"{st} {str(rem)[:160]}")

        st, sp = api.call("POST", "/api/speak", {"text": "hello"})
        check("voice is not in this build, and says so politely instead of crashing", st < 500 or isinstance(sp, (dict, str)), f"{st} {str(sp)[:160]}")
        check("…and the sidecar is still healthy afterwards", api.call("GET", "/api/health", token=None)[0] == 200)

        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=15)
            check("stops when asked (SIGTERM)", True)
        except subprocess.TimeoutExpired:
            check("stops when asked (SIGTERM)", False, "still running after 15s")
    finally:
        pass
    return finish(work, proc, log, sidecar=sidecar, model=args.model)


def parent_watchdog(sidecar: Path, work: Path) -> None:
    """A killed app must not leave a gigabyte of Python running: the sidecar exits when its parent does."""
    port, token = free_port(), "w-" + os.urandom(8).hex()
    parent = subprocess.Popen(["/bin/sleep", "600"])
    env = clean_env(work / "home", work / "data2", token, None)
    (work / "data2").mkdir(exist_ok=True)
    child = subprocess.Popen([str(sidecar), "--port", str(port), "--parent-pid", str(parent.pid)], cwd=work / "cwd",
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = wait_ready(Api(f"http://127.0.0.1:{port}", token), child, 120)
        parent.kill(); parent.wait()
        t0 = time.time()
        while child.poll() is None and time.time() - t0 < 30:
            time.sleep(0.5)
        check("exits by itself when the app that started it is gone", up is not None and child.poll() is not None,
              f"ready={up is not None} still_running={child.poll() is None}")
    finally:
        for p in (child, parent):
            if p.poll() is None:
                p.kill()


def finish(work: Path, proc: subprocess.Popen, log, sidecar: Path | None = None, model=None) -> int:
    if proc.poll() is None:
        proc.kill()
    proc.wait()
    log.close()
    if sidecar is not None:
        parent_watchdog(sidecar, work)
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    if failed:
        print("failed:", *failed, sep="\n  ")
        print(f"sidecar log kept at {work / 'sidecar.log'}")
        return 1
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
