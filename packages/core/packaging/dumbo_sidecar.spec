# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the Dumbo sidecar (one *folder*, not one file — see packaging/README.md).

Run through ``build_sidecar.sh``; it stages the embedder model first (``DUMBO_STAGED_MODELS``).
Voice (speech-to-text, text-to-speech) is left out of the default build — it is a separate, heavy,
optional feature (plan P6). ``DUMBO_BUNDLE_VOICE=1`` puts it back.
"""
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = os.path.dirname(os.path.abspath(SPEC))          # noqa: F821  (SPEC is provided by PyInstaller)
sys.path.insert(0, HERE)
import pyi_compat                                       # noqa: E402
# CPython 3.12.0 + PyInstaller's filename rewriting = modules that lose their own globals (see pyi_compat.py).
print("pyi_compat: recompiling modules from source" if pyi_compat.install() else "pyi_compat: not needed on this Python")
STAGED = os.environ["DUMBO_STAGED_MODELS"]              # <dir>/all-MiniLM-L6-v2/…
VOICE = os.environ.get("DUMBO_BUNDLE_VOICE") == "1"

datas, binaries, hiddenimports = [], [], []

# Packages that carry native libraries or data files PyInstaller can't see from the imports alone.
for pkg in ("llama_cpp", "sqlite_vec", "certifi", "jsonschema_specifications", "kernels"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

# Imported by name at run time (lazy modules, plugin-style loading).
for pkg in ("dumbo", "uvicorn", "sentence_transformers", "transformers.models.bert", "mcp"):
    hiddenimports += collect_submodules(pkg)

datas += [(os.path.join(STAGED, "all-MiniLM-L6-v2"), os.path.join("models", "all-MiniLM-L6-v2"))]

excludes = [
    "tkinter", "matplotlib", "IPython", "pytest", "torchvision", "torchaudio", "ruff", "black",
    "mlx", "mlx_lm",                                    # Apple-only alternative LLM backend: llama.cpp is the shipped one
    "av", "babel",                                      # a video decoder and locale tables that nothing here uses (the selftest is the judge)
]
if not VOICE:
    excludes += ["faster_whisper", "kokoro", "piper", "soundfile", "onnxruntime", "ctranslate2", "spacy"]

a = Analysis(                                           # noqa: F821
    [os.path.join(HERE, "sidecar_entry.py")],
    pathex=[os.path.dirname(HERE)],
    binaries=binaries, datas=datas, hiddenimports=hiddenimports,
    hookspath=[], runtime_hooks=[], excludes=excludes, noarchive=False,
)
pyz = PYZ(a.pure)                                       # noqa: F821
exe = EXE(                                              # noqa: F821
    pyz, a.scripts, [], exclude_binaries=True, name="dumbo-sidecar",
    debug=False, strip=False,
    upx=False,                  # UPX rewrites binaries and breaks code signing / notarization
    console=True,               # no window: it is a background server whose log the app reads
    target_arch=None,           # the architecture of the Python that builds it (arm64 here)
    codesign_identity=None,     # signing is a separate, explicit step (packaging/sign_and_notarize.sh)
)
coll = COLLECT(a.binaries, a.datas, exe, strip=False, upx=False, name="dumbo-sidecar")   # noqa: F821
