#!/bin/bash
# Freeze the Dumbo sidecar into packaging/dist/dumbo-sidecar/ (a folder: the executable + _internal/).
#
#   cd packages/core && packaging/build_sidecar.sh          # from the project's virtualenv
#   DUMBO_BUNDLE_VOICE=1 packaging/build_sidecar.sh         # include speech-to-text / text-to-speech (large)
#
# Needs: .venv with the core's dependencies and PyInstaller (`pip install -e '.[build]'`), and the
# embedder model already in the local Hugging Face cache. Nothing is downloaded: if the model is
# missing this stops and says how to get it, rather than quietly shipping an app without it.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
CORE="$(dirname "$HERE")"
PY="${PY:-$CORE/.venv/bin/python}"
cd "$CORE"

"$PY" -c "import PyInstaller" 2>/dev/null || { echo "PyInstaller is not installed in $PY — run: $PY -m pip install -e '.[build]'"; exit 1; }

STAGE="$HERE/build/staged-models"
rm -rf "$STAGE"; mkdir -p "$STAGE"
SNAP=$("$PY" - <<'PYEOF' 2>/dev/null || true
from huggingface_hub import snapshot_download
print(snapshot_download("sentence-transformers/all-MiniLM-L6-v2", local_files_only=True))
PYEOF
)
if [ -z "$SNAP" ] || [ ! -f "$SNAP/model.safetensors" ]; then
  echo "The embedder model (sentence-transformers/all-MiniLM-L6-v2) is not in the local Hugging Face cache."
  echo "Run the app or the core once online so it is cached, then build again. (Nothing was downloaded.)"
  exit 1
fi
cp -RL "$SNAP" "$STAGE/all-MiniLM-L6-v2"      # -L: the cache is symlinks into blobs/; the app needs real files
rm -f "$STAGE/all-MiniLM-L6-v2/README.md"

export DUMBO_STAGED_MODELS="$STAGE"
"$PY" -m PyInstaller --noconfirm --clean \
  --distpath "$HERE/dist" --workpath "$HERE/build/work" "$HERE/dumbo_sidecar.spec"

OUT="$HERE/dist/dumbo-sidecar"
# The gate: load every native part from inside the bundle, with an *empty* HOME so nothing can come from this
# machine's caches. A build that fails this is not shipped, whatever PyInstaller said.
SELF_HOME=$(mktemp -d)
if ! env -i PATH=/usr/bin:/bin HOME="$SELF_HOME" "$OUT/dumbo-sidecar" --selftest; then
  rm -rf "$SELF_HOME"; echo "SELFTEST FAILED — the bundle is incomplete (see above)."; exit 1
fi
rm -rf "$SELF_HOME"
"$PY" - "$OUT" <<'PYEOF'
import json, os, platform, subprocess, sys
out = sys.argv[1]
size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs if not os.path.islink(os.path.join(d, f)))
json.dump({"bytes": size, "machine": platform.machine(), "python": platform.python_version(),
           "voice": os.environ.get("DUMBO_BUNDLE_VOICE") == "1"}, open(os.path.join(out, "BUILD.json"), "w"), indent=1)
print(f"built {out}  ({size / 1e6:.0f} MB)")
PYEOF
