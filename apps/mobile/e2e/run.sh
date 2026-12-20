#!/bin/bash
# End-to-end phone test: the real Dart client against the real sidecar (real local model, throwaway
# data directory), over real pinned TLS on 127.0.0.1. Nothing listens on a network address, and it
# stops only the sidecar it started.
#
#   cd apps/mobile && e2e/run.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
MOBILE="$(dirname "$HERE")"
CORE="$(cd "$MOBILE/../../packages/core" && pwd)"
TMPD=$(mktemp -d "${TMPDIR:-/tmp}/dumbo-phone-XXXX")
TOKEN=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
CORE_PORT="${E2E_CORE_PORT:-18780}"
PHONE_PORT="${E2E_PHONE_PORT:-18781}"

cd "$CORE"
DUMBO_DATA_DIR=$TMPD DUMBO_API_TOKEN=$TOKEN DUMBO_PHONE_HOST=127.0.0.1 DUMBO_PHONE_PORT=$PHONE_PORT \
  HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m dumbo.sidecar --port "$CORE_PORT" >"$TMPD/sidecar.log" 2>&1 &
SPID=$!
cleanup() { kill $SPID 2>/dev/null; wait $SPID 2>/dev/null; }
for i in $(seq 1 120); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$CORE_PORT/api/health")" = "200" ] && break
  sleep 1
done
api() { curl -s -X "$1" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "http://127.0.0.1:$CORE_PORT$2" ${3:+-d "$3"}; }

STATUS=$(api POST /api/phone/enable)
PORT=$(python3 -c "import json,sys;print(json.loads(sys.argv[1])['port'])" "$STATUS") || { echo "could not turn phone access on: $STATUS"; cleanup; exit 1; }
CODE=$(python3 -c "import json,sys;print(json.loads(sys.argv[1])['code'])" "$(api POST /api/phone/pairing)")
echo "phone access on 127.0.0.1:$PORT (pairing code made; not printed)"

cd "$MOBILE"
flutter test test/live/live_phase1_test.dart --dart-define=DUMBO_LIVE_ADDR=127.0.0.1:$PORT --dart-define=DUMBO_LIVE_CODE="$CODE" --dart-define=DUMBO_LIVE_OUT="$TMPD/device.json" 2>&1 | grep -v "CocoaPods\|Swift Packages\|pod \|Podfile\|xcconfig\|^$\|ios/\|Removing\|available)\|Resolving\|Downloading\|Got dependencies\|Try .flutter"
RC1=${PIPESTATUS[0]}

# the computer removes the phone, then the phone must notice
DEV=$(python3 -c "import json,sys;d=json.loads(sys.argv[1])['devices'];print(d[0]['id'] if d else '')" "$(api GET /api/phone)")
RC2=1
if [ -n "$DEV" ]; then
  api DELETE "/api/devices/$DEV" >/dev/null
  flutter test test/live/live_phase2_test.dart --dart-define=DUMBO_LIVE_DEVICE="$TMPD/device.json" 2>&1 | grep -E "^[0-9:]+ \+[0-9]+.*(All tests passed|Some tests failed|-[0-9])|Expected|Actual" | tail -3
  RC2=${PIPESTATUS[0]}
else
  echo "no paired device to remove — phase 1 did not pair"
fi
api POST /api/phone/disable >/dev/null
cleanup
RC=$(( RC1 != 0 || RC2 != 0 ))
if [ $RC -eq 0 ]; then rm -rf "$TMPD"; echo "sidecar $SPID stopped; sandbox removed"; else echo "FAILED (phase1=$RC1 phase2=$RC2) — sandbox kept in $TMPD"; fi
exit $RC
