#!/bin/bash
# Put the frozen sidecar inside a built Dumbo.app:  <App>.app/Contents/Resources/sidecar/dumbo-sidecar
#
#   packaging/embed_sidecar.sh --app apps/desktop/src-tauri/target/release/bundle/macos/Dumbo.app
#
# Why this is a step of our own and not Tauri's `bundle.resources`: the frozen sidecar contains symbolic links
# (PyInstaller links libtorch.dylib & co. from the top of _internal/ to torch/lib/), and Tauri's resource copy
# follows links — measured here: it turned an 860 MB folder into 1,282 MB by writing every linked library twice,
# and left two copies of libtorch to be loaded under two paths. `ditto` keeps the links as links.
# Run it after `tauri build --bundles app` and before signing (packaging/sign_and_notarize.sh).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${DUMBO_SIDECAR_DIST:-$HERE/dist/dumbo-sidecar}"
APP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --app) APP="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ -n "$APP" ] || { echo "--app is required" >&2; exit 2; }
APP="${APP%/}"
[ -d "$APP/Contents/MacOS" ] || { echo "$APP is not a built .app (no Contents/MacOS) — run: tauri build --bundles app" >&2; exit 1; }
[ -x "$SRC/dumbo-sidecar" ] && [ -d "$SRC/_internal" ] || { echo "no frozen sidecar at $SRC — run packaging/build_sidecar.sh first" >&2; exit 1; }

DEST="$APP/Contents/Resources/sidecar"
mkdir -p "$APP/Contents/Resources"
rm -rf "$DEST"
ditto "$SRC" "$DEST"

# Trust, but check: what arrived must be what was sent, links included.
LINKS_SRC=$(find "$SRC" -type l | wc -l | tr -d ' ')
LINKS_DEST=$(find "$DEST" -type l | wc -l | tr -d ' ')
FILES_SRC=$(find "$SRC" -type f | wc -l | tr -d ' ')
FILES_DEST=$(find "$DEST" -type f | wc -l | tr -d ' ')
if [ "$LINKS_SRC" != "$LINKS_DEST" ] || [ "$FILES_SRC" != "$FILES_DEST" ]; then
  echo "the copy differs from the original: links $LINKS_SRC -> $LINKS_DEST, files $FILES_SRC -> $FILES_DEST" >&2
  exit 1
fi
[ -x "$DEST/dumbo-sidecar" ] || { echo "the copied sidecar is not executable" >&2; exit 1; }
echo "embedded the sidecar: $FILES_DEST files and $LINKS_DEST links, $(du -sh "$DEST" | cut -f1) -> $DEST"
