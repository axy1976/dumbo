#!/usr/bin/env bash
# Rasterise the brand SVGs and generate every desktop app icon (icns/ico/png).
#   1. node scripts/build-brand.mjs   (SVG from the React mascot)
#   2. scripts/build-icons.sh         (this file)
# Needs Google Chrome/Chromium for SVG → PNG (override with CHROME=/path).
set -euo pipefail

DESKTOP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$(cd "$DESKTOP/../.." && pwd)"
BRAND="$ROOT/assets/brand"

CHROME="${CHROME:-}"
for c in "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" "$(command -v google-chrome || true)" "$(command -v chromium || true)"; do
  [ -z "$CHROME" ] && [ -n "$c" ] && [ -x "$c" ] && CHROME="$c"
done
[ -n "$CHROME" ] || { echo "Chrome/Chromium not found (set CHROME=/path)"; exit 1; }

render() { # svg png size_w size_h
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=1 \
    --default-background-color=00000000 --window-size="$3,$4" \
    --screenshot="$2" "file://$1" >/dev/null 2>&1
}

render "$BRAND/dumbo-icon.svg"   "$BRAND/dumbo-icon-1024.png"   1024 1024
render "$BRAND/dumbo-mascot.svg" "$BRAND/dumbo-mascot-512.png"  512 442
render "$BRAND/dumbo-tray.svg"   "$DESKTOP/src-tauri/icons/tray.png"  288 226   # macOS menu-bar template icon

cd "$DESKTOP"
npx tauri icon "$BRAND/dumbo-icon-1024.png" -o src-tauri/icons >/dev/null
rm -rf src-tauri/icons/ios src-tauri/icons/android   # desktop only
mkdir -p "$ROOT/apps/mobile/assets/brand"
cp "$BRAND/dumbo-icon-1024.png" "$ROOT/apps/mobile/assets/brand/dumbo-icon-1024.png"
echo "Icons updated: src-tauri/icons/, assets/brand/, apps/mobile/assets/brand/"
