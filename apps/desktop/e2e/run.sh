#!/bin/bash
# End-to-end UI test: the real built React app, driven in a headless browser, against a real
# sidecar + the real local model — all in a throwaway data directory. Stops only what it started.
#
#   cd apps/desktop && npm run build && e2e/run.sh
#
# Needs: packages/core/.venv (the sidecar), and Playwright for Python (see e2e/README.md).
# Set DIST to test a different build, PW_PY for the Python that has Playwright, E2E_BROWSER for a Chromium.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
DESKTOP="$(dirname "$HERE")"
CORE="$(cd "$DESKTOP/../../packages/core" && pwd)"
PW_PY="${PW_PY:-python3}"
DIST="${DIST:-$DESKTOP/dist}"
TMPD=$(mktemp -d "${TMPDIR:-/tmp}/dumbo-ui-XXXX")
TOKEN=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
DOCS_PARENT=$(mktemp -d "${TMPDIR:-/tmp}/dumbo-ui-docs-XXXX"); DOCS="$DOCS_PARENT/Notes"; mkdir -p "$DOCS"
printf '# Hollyhock Project\n\nThe Hollyhock Project launch review is on 14 March in Room Calypso, with Marta chairing.\n\n## Budget\n\nThe Hollyhock budget is capped at 40 thousand euros.\n' > "$DOCS/hollyhock.md"
printf '# Garden\n\n## Tomatoes\n\nWater the tomatoes every morning before the sun is high. They need a deep soak at the roots.\n' > "$DOCS/garden.md"
UPPORT="${E2E_CORE_PORT:-18770}"; WEBPORT="${E2E_WEB_PORT:-18771}"

if pgrep -x Calculator >/dev/null; then
  echo "Calculator is open — the launch tests would be meaningless and must not touch your app. Close it and retry."; exit 2
fi

cd "$CORE"
DUMBO_DATA_DIR=$TMPD DUMBO_API_TOKEN=$TOKEN DUMBO_PHONE_HOST=127.0.0.1 DUMBO_PHONE_PORT=0 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m dumbo.sidecar --port "$UPPORT" >"$TMPD/sidecar.log" 2>&1 &
SPID=$!
for i in $(seq 1 120); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$UPPORT/api/health")" = "200" ] && break
  sleep 1
done
DUMBO_API_TOKEN=$TOKEN python3 "$HERE/bridge.py" "$DIST" "$UPPORT" "$WEBPORT" >"$TMPD/bridge.log" 2>&1 &
BPID=$!
sleep 1
E2E_DATA="$TMPD" E2E_DOCS="$DOCS" BASE=http://127.0.0.1:$WEBPORT UP=http://127.0.0.1:$UPPORT DUMBO_API_TOKEN=$TOKEN "$PW_PY" "$HERE/drive.py"
RC=$?
kill $BPID $SPID 2>/dev/null; wait $BPID $SPID 2>/dev/null
if [ $RC -eq 0 ]; then rm -rf "$TMPD" "$DOCS_PARENT"; echo "sidecar $SPID and bridge $BPID stopped"; else echo "sidecar $SPID and bridge $BPID stopped — logs kept in $TMPD (documents in $DOCS_PARENT)"; fi
exit $RC
