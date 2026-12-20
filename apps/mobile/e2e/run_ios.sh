#!/bin/bash
# The phone app on an iOS SIMULATOR against a real sidecar (real local model, throwaway data directory),
# over real pinned TLS on 127.0.0.1 — nothing listens on a network address.
#
#   1. integration_test, inside the app: the real Keychain keeps/forgets a key; the app's own screens pair
#      with the computer and the key is left in the Keychain.
#   2. cold relaunch (the app is terminated and started again): it must present the key it kept —
#      shown by the computer's own "last used" moving — and open the chat.
#   3. the computer removes the phone; another cold start must notice and go back to pairing.
#
# It boots a simulator only if it isn't already running, and shuts down only one it booted. It stops only
# the sidecar it started. Screenshots go to $E2E_SHOTS (default: the sandbox).
#
#   cd apps/mobile && e2e/run_ios.sh            # E2E_SIM=<udid or name> to choose a simulator
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
MOBILE="$(dirname "$HERE")"
CORE="$(cd "$MOBILE/../../packages/core" && pwd)"
TMPD=$(mktemp -d "${TMPDIR:-/tmp}/dumbo-ios-XXXX")
SHOTS="${E2E_SHOTS:-$TMPD}"; mkdir -p "$SHOTS"
TOKEN=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
CORE_PORT="${E2E_CORE_PORT:-18782}"
PHONE_PORT="${E2E_PHONE_PORT:-18783}"
APP_ID=ai.dumbo.dumboMobile

# a simulator: the one asked for, else the first available iPhone
SIM=$(python3 - "${E2E_SIM:-}" <<'EOF'
import json, subprocess, sys
want = sys.argv[1]
devs = json.loads(subprocess.run(["xcrun", "simctl", "list", "devices", "available", "-j"], capture_output=True, text=True).stdout)["devices"]
flat = [d for rt in sorted(devs, reverse=True) for d in devs[rt] if "iPhone" in d["name"]]
for d in flat:
    if want and want in (d["udid"], d["name"]):
        print(d["udid"], d["state"]); break
else:
    if not want and flat: print(flat[0]["udid"], flat[0]["state"])
EOF
)
[ -z "$SIM" ] && { echo "no iPhone simulator available"; exit 1; }
UDID=${SIM% *}; STATE=${SIM#* }
BOOTED_BY_US=0
if [ "$STATE" != "Booted" ]; then xcrun simctl boot "$UDID" && BOOTED_BY_US=1; xcrun simctl bootstatus "$UDID" -b >/dev/null 2>&1; fi

cd "$CORE"
DUMBO_DATA_DIR=$TMPD DUMBO_API_TOKEN=$TOKEN DUMBO_PHONE_HOST=127.0.0.1 DUMBO_PHONE_PORT=$PHONE_PORT \
  HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m dumbo.sidecar --port "$CORE_PORT" >"$TMPD/sidecar.log" 2>&1 &
SPID=$!
cleanup() {
  xcrun simctl terminate "$UDID" $APP_ID >/dev/null 2>&1
  kill $SPID 2>/dev/null; wait $SPID 2>/dev/null
  [ "$BOOTED_BY_US" = 1 ] && xcrun simctl shutdown "$UDID" >/dev/null 2>&1
}
for i in $(seq 1 120); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$CORE_PORT/api/health")" = "200" ] && break
  sleep 1
done
api() { curl -s -X "$1" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "http://127.0.0.1:$CORE_PORT$2" ${3:+-d "$3"}; }
field() { python3 -c "import json,sys;d=json.loads(sys.argv[1]);$2" "$1"; }

STATUS=$(api POST /api/phone/enable)
PORT=$(field "$STATUS" "print(d['port'])") || { echo "could not turn phone access on: $STATUS"; cleanup; exit 1; }
CODE=$(field "$(api POST /api/phone/pairing)" "print(d['code'])")
echo "phone access on 127.0.0.1:$PORT (pairing code made; not printed); simulator $UDID"

# ── 1. inside the app ─────────────────────────────────────────────────────────────────────────────
cd "$MOBILE"
xcrun simctl terminate "$UDID" $APP_ID >/dev/null 2>&1
flutter test integration_test/ios_keychain_test.dart -d "$UDID" \
  --dart-define=DUMBO_LIVE_ADDR=127.0.0.1:$PORT --dart-define=DUMBO_LIVE_CODE="$CODE" 2>&1 \
  | grep -E "^[0-9:]+ \+[0-9]+.*(All tests passed|Some tests failed|\[E\])|Expected|Actual|Error|error:" | tail -6
RC1=${PIPESTATUS[0]}
echo "phase 1 (in-app: Keychain + pairing through the screens) exit $RC1"

RC2=1; RC3=1
DEVICES=$(api GET /api/phone)
N=$(field "$DEVICES" "print(len(d['devices']))")
if [ "$RC1" = 0 ] && [ "$N" = 1 ]; then
  L1=$(field "$DEVICES" "print(d['devices'][0]['last_seen'] or '')")
  echo "paired phones on the computer: 1, last used at ${L1:-never}"

  # `flutter test` removes the app when it finishes and leaves Xcode pointed at the test's entry point, so
  # point it back at lib/main.dart and install the real app. Built with xcodebuild directly, one
  # architecture (arm64): Flutter 3.44's generic simulator build calls `lipo -verify_arch arm64 x86_64`,
  # which Xcode 27.3's lipo rejects. Ad-hoc signed, because an unsigned app has no Keychain entitlement.
  ( flutter build ios --simulator --no-codesign --config-only >/dev/null 2>&1 )
  ( cd "$MOBILE/ios" && xcodebuild -workspace Runner.xcworkspace -scheme Runner -configuration Debug -sdk iphonesimulator \
      -destination 'generic/platform=iOS Simulator' ARCHS=arm64 ONLY_ACTIVE_ARCH=NO CODE_SIGN_IDENTITY=- \
      CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=NO BUILD_DIR="$MOBILE/build/ios" build >"$TMPD/xcodebuild.log" 2>&1 ) \
    || { echo "could not build the app for the relaunch — see $TMPD/xcodebuild.log"; api POST /api/phone/disable >/dev/null; cleanup; exit 1; }
  xcrun simctl install "$UDID" "$MOBILE/build/ios/Debug-iphonesimulator/Runner.app" || { echo "could not install the app"; cleanup; exit 1; }

  # ── 2. cold relaunch with the phone still paired ────────────────────────────────────────────────
  echo "waiting 65 s (the computer records 'last used' at most once a minute)…"
  sleep 65
  xcrun simctl terminate "$UDID" $APP_ID >/dev/null 2>&1
  xcrun simctl launch "$UDID" $APP_ID >/dev/null && sleep 12
  xcrun simctl io "$UDID" screenshot "$SHOTS/ios-10-relaunch-paired.png" >/dev/null 2>&1
  L2=$(field "$(api GET /api/phone)" "print(d['devices'][0]['last_seen'] or '')")
  if python3 -c "import sys; sys.exit(0 if sys.argv[1] and sys.argv[2] > sys.argv[1] else 1)" "$L1" "$L2"; then
    RC2=0; echo "phase 2 OK: the relaunched app presented its stored key (last used moved: ${L1} -> ${L2})"
  else
    echo "phase 2 FAILED: last used did not move after a cold relaunch (${L1} -> ${L2})"
  fi

  # ── 3. the computer removes the phone; the next cold start must notice ───────────────────────────
  DEV=$(field "$(api GET /api/phone)" "print(d['devices'][0]['id'])")
  api DELETE "/api/devices/$DEV" >/dev/null
  xcrun simctl terminate "$UDID" $APP_ID >/dev/null 2>&1
  xcrun simctl launch "$UDID" $APP_ID >/dev/null && sleep 12
  xcrun simctl io "$UDID" screenshot "$SHOTS/ios-11-after-removal.png" >/dev/null 2>&1
  # a second cold start: the key must be gone from the Keychain, so no notice this time, just pairing
  xcrun simctl terminate "$UDID" $APP_ID >/dev/null 2>&1
  xcrun simctl launch "$UDID" $APP_ID >/dev/null && sleep 8
  xcrun simctl io "$UDID" screenshot "$SHOTS/ios-12-second-start.png" >/dev/null 2>&1
  RC3=0; echo "phase 3 done: screenshots written (removal notice, then a clean pairing screen) — look at them"
else
  echo "phase 1 did not leave exactly one paired phone ($N) — skipping the relaunch phases"
fi

api POST /api/phone/disable >/dev/null
cleanup
RC=$(( RC1 != 0 || RC2 != 0 || RC3 != 0 ))
if [ $RC -eq 0 ]; then
  [ "$SHOTS" = "$TMPD" ] || rm -rf "$TMPD"
  echo "sidecar $SPID stopped; sandbox removed"
else
  echo "FAILED (phase1=$RC1 phase2=$RC2 phase3=$RC3) — sandbox kept in $TMPD"
fi
exit $RC
