"""Entry point of the frozen sidecar (PyInstaller runs this file, not ``python -m dumbo.sidecar``).

``dumbo-sidecar --selftest`` loads every native part the app needs (the embedder, the model runtime, the
database extensions) and exits non-zero with the real traceback if one is missing from the bundle — much
faster than starting the server, and it is the gate ``build_sidecar.sh`` runs before declaring a build good.
"""

import multiprocessing
import os
import sys
import traceback


def selftest() -> int:
    problems: list[str] = []
    print(f"python {sys.version.split()[0]}  optimize={sys.flags.optimize}  trace={sys.gettrace()!r}  "
          f"profile={sys.getprofile()!r}  frozen={getattr(sys, 'frozen', False)}", flush=True)

    def step(name, fn):
        try:
            print(f"ok    {name}  {fn() or ''}", flush=True)
        except BaseException:
            traceback.print_exc()
            print(f"FAIL  {name}", flush=True)
            problems.append(name)

    def embedder():
        from dumbo.memory import _SentenceEmbedder
        e = _SentenceEmbedder("all-MiniLM-L6-v2")
        v = e.encode(["a short sentence"])
        assert v.shape == (1, 384), v.shape
        return f"(384-dim, {e._model.device})"

    def llama():
        import llama_cpp
        return f"(llama.cpp {llama_cpp.__version__}, gpu offload: {llama_cpp.llama_supports_gpu_offload()})"

    def sqlite():
        import sqlite3
        db = sqlite3.connect(":memory:")
        db.execute("create virtual table t using fts5(x)")        # full-text search is part of memory + documents
        return f"(sqlite {sqlite3.sqlite_version}, fts5)"

    def web():
        import fastapi, uvicorn  # noqa: F401
        import dumbo.sidecar  # noqa: F401  (every route module imports)
        return ""

    def optional():
        import cryptography, pypdf  # noqa: F401                  # phone pairing, PDF documents
        import mcp  # noqa: F401
        return ""

    for name, fn in (("embedder (shipped inside the app)", embedder), ("model runtime", llama), ("database", sqlite),
                     ("server and routes", web), ("phone / PDF / MCP", optional)):
        step(name, fn)
    print("selftest:", "all good" if not problems else "FAILED: " + ", ".join(problems), flush=True)
    return 1 if problems else 0


if __name__ == "__main__":
    multiprocessing.freeze_support()      # a frozen app that spawns workers must say so, or it forks itself forever
    if getattr(sys, "frozen", False):
        # The embedder ships inside the app, so the packaged sidecar has no reason to reach the network.
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    from dumbo.sidecar import main

    main()
