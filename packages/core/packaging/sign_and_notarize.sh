#!/bin/bash
# Sign, notarize and staple a built Dumbo.app (and optionally a .dmg made from it).
#
#   packaging/sign_and_notarize.sh --app path/to/Dumbo.app [--dmg Dumbo.dmg] [--skip-notarize] [--dry-run]
#
# STATUS: written, never run against Apple. It was written on a machine with no Developer ID identity and no
# notarization credentials, so the signing and notarization steps are unproven. What *was* checked: `--dry-run`
# against a real built Dumbo.app (it prints every command and runs none), and the order of the commands with
# stand-ins for codesign/xcrun (tests/test_packaging.py). Expect to adjust it on the first real run, and read
# docs/RELEASE.md first.
#
# You need
#   DUMBO_SIGN_IDENTITY   the certificate's name, e.g. "Developer ID Application: Your Name (TEAMID)"
#                         (`security find-identity -v -p codesigning` lists what the keychain holds)
#   and for notarization, one of
#   DUMBO_NOTARY_PROFILE  a keychain profile made once with `xcrun notarytool store-credentials`, or
#   APPLE_ID + APPLE_TEAM_ID + APPLE_APP_PASSWORD   (an app-specific password, not the account password)
#
# Why this order. Apple's notary service rejects an app if *any* Mach-O file inside it is unsigned, lacks the
# hardened runtime, or lacks a secure timestamp — including every library inside the Python sidecar. A signature
# also covers the files inside what it signs, so it must be applied inside-out: libraries, then the sidecar
# executable, then the app. (`codesign --deep` is deliberately not used: it signs in an order and with options
# nobody chose, and Apple recommends against it.)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
APP=""; DMG=""; DRY=0; NOTARIZE=1
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; }
while [ $# -gt 0 ]; do
  case "$1" in
    --app) APP="${2:-}"; shift 2 ;;
    --dmg) DMG="${2:-}"; shift 2 ;;
    --skip-notarize) NOTARIZE=0; shift ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done
[ -n "$APP" ] || { echo "--app is required" >&2; usage >&2; exit 2; }
APP="${APP%/}"
SIDECAR_DIR="$APP/Contents/Resources/sidecar"
SIDECAR_EXE="$SIDECAR_DIR/dumbo-sidecar"
[ -d "$APP/Contents/MacOS" ] || { echo "$APP is not a built .app (no Contents/MacOS)" >&2; exit 1; }
[ -f "$SIDECAR_EXE" ] || { echo "the app has no bundled sidecar at $SIDECAR_EXE — run packaging/build_sidecar.sh, then packaging/embed_sidecar.sh --app <the .app>" >&2; exit 1; }

if [ "$DRY" -eq 0 ]; then
  : "${DUMBO_SIGN_IDENTITY:?set DUMBO_SIGN_IDENTITY to your Developer ID Application certificate name}"
  if [ "$NOTARIZE" -eq 1 ] && [ -z "${DUMBO_NOTARY_PROFILE:-}" ]; then
    : "${APPLE_ID:?notarization needs DUMBO_NOTARY_PROFILE, or APPLE_ID + APPLE_TEAM_ID + APPLE_APP_PASSWORD (or pass --skip-notarize)}"
    : "${APPLE_TEAM_ID:?set APPLE_TEAM_ID}"
    : "${APPLE_APP_PASSWORD:?set APPLE_APP_PASSWORD (an app-specific password)}"
  fi
fi
ID="${DUMBO_SIGN_IDENTITY:-<DUMBO_SIGN_IDENTITY>}"

# Every command goes through here, so --dry-run is one `if`, not a promise made in a dozen places.
run() {
  printf '+'; prev=""
  for arg in "$@"; do                              # never write the app-specific password into a log
    if [ "$prev" = "--password" ]; then printf ' ***'; else printf ' %q' "$arg"; fi
    prev="$arg"
  done
  printf '\n'
  if [ "$DRY" -eq 0 ]; then "$@"; fi
}
step() { printf '\n== %s\n' "$*"; }

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
SIGN_OPTS="--force --timestamp --options runtime"

# ---- 1. every Mach-O file inside the sidecar, deepest first ------------------------------------------------------
step "1/6  libraries and executables inside the sidecar"
{ find "$SIDECAR_DIR" -type f -print0 | xargs -0 file | grep 'Mach-O' | grep -v '(for architecture' || true; } \
  | sed 's/: *Mach-O.*$//' | awk -F/ '{ print NF "\t" $0 }' | sort -rn | cut -f2- > "$WORK/macho.txt"
COUNT=$(wc -l < "$WORK/macho.txt" | tr -d ' ')
echo "$COUNT Mach-O files to sign"
[ "$COUNT" -gt 0 ] || { echo "found no Mach-O files in $SIDECAR_DIR — is this the right app?" >&2; exit 1; }
while IFS= read -r f; do
  [ "$f" = "$SIDECAR_EXE" ] && continue          # the executable is signed last, with its entitlements
  run codesign $SIGN_OPTS --sign "$ID" "$f"
done < "$WORK/macho.txt"

# ---- 2. the sidecar executable -----------------------------------------------------------------------------------
step "2/6  the sidecar executable (with its entitlements)"
run codesign $SIGN_OPTS --entitlements "$HERE/entitlements.sidecar.plist" --sign "$ID" "$SIDECAR_EXE"

# ---- 3. the app --------------------------------------------------------------------------------------------------
step "3/6  the app"
run codesign $SIGN_OPTS --entitlements "$HERE/entitlements.app.plist" --sign "$ID" "$APP"
run codesign --verify --strict --verbose=2 "$APP"

notarize() {                                      # $1: file to submit (a .zip or .dmg)
  if [ -n "${DUMBO_NOTARY_PROFILE:-}" ]; then
    run xcrun notarytool submit "$1" --keychain-profile "$DUMBO_NOTARY_PROFILE" --wait
  else
    run xcrun notarytool submit "$1" --apple-id "${APPLE_ID:-<APPLE_ID>}" --team-id "${APPLE_TEAM_ID:-<APPLE_TEAM_ID>}" \
      --password "${APPLE_APP_PASSWORD:-<APPLE_APP_PASSWORD>}" --wait
  fi
}

if [ "$NOTARIZE" -eq 1 ]; then
  # ---- 4. notarize the app -------------------------------------------------------------------------------------
  step "4/6  notarize the app (uploads it to Apple)"
  ZIP="$WORK/Dumbo-notarize.zip"
  run ditto -c -k --keepParent --sequesterRsrc "$APP" "$ZIP"
  notarize "$ZIP"
  echo "If Apple says Invalid, the reason is in:  xcrun notarytool log <submission id> --keychain-profile <profile>"
  step "5/6  staple the ticket to the app"
  run xcrun stapler staple "$APP"
  run xcrun stapler validate "$APP"
  run spctl --assess --type execute --verbose=4 "$APP"
else
  step "4-5/6  notarization skipped (--skip-notarize): the app is signed but Gatekeeper will still warn"
fi

# ---- 6. the disk image, from the *finished* app ------------------------------------------------------------------
if [ -n "$DMG" ]; then
  step "6/6  disk image"
  run hdiutil create -volname Dumbo -srcfolder "$APP" -ov -format UDZO "$DMG"
  run codesign --force --timestamp --sign "$ID" "$DMG"
  if [ "$NOTARIZE" -eq 1 ]; then
    notarize "$DMG"
    run xcrun stapler staple "$DMG"
    run xcrun stapler validate "$DMG"
  fi
else
  step "6/6  no --dmg given: nothing to package"
fi
[ "$DRY" -eq 1 ] && echo && echo "dry run: nothing was signed, uploaded or changed."
exit 0
