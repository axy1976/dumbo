# Dumbo Mobile (Flutter)

<p align="center"><img src="assets/brand/dumbo-icon-1024.png" width="120" alt="Dumbo app icon" /></p>

A small window onto **your own computer's Dumbo**, for your phone. It talks to the Dumbo desktop app over your
home Wi-Fi: nothing goes through the internet and there is no account.

What the phone can do: chat (replies stream in word by word, with a Stop button), see and manage reminders, and
read the daily brief. What it can't do, by design: read your memories, documents or audit log, approve actions,
or change settings. The computer refuses those routes outright, whatever the phone says.

## Using it

1. On the computer: Dumbo → **Phone** (the phone icon in the header) → **Turn on phone access**.
   It is off by default and switches itself off when Dumbo quits. Only do this on a network you trust.
2. **Make a pairing code.** It is good for one use and three minutes.
3. On the phone: open Dumbo → type the address shown on the computer (like `192.168.1.5:8766`) and the code.
4. The phone checks the computer is the one it should talk to *before* sending the secret half of the code
   (see below). Then it is paired. To end it, press **Remove** next to the phone on the computer, or
   **Forget this computer** in the phone's menu.

## How the pairing stays safe

- The pairing code is 16 characters. The first 8 are the secret; the last 8 are the first 40 bits of the SHA-256
  of the computer's TLS certificate. The phone compares those 8 to the certificate it was actually shown, and
  stops if they differ, so an impostor on the Wi-Fi never receives the secret. After that the phone pins the full
  certificate fingerprint; ordinary certificate authorities are not trusted for this connection at all.
- The phone is given its own token (stored in the iOS Keychain / Android Keystore via `flutter_secure_storage`).
  The computer keeps only a hash, so a stolen database can't impersonate a phone. Removing the phone makes its
  token useless at once; the app notices (HTTP 401) and returns to the pairing screen.
- The 40-bit check is a short-code design, not a QR code: it is meant to stop a casual or accidental
  impostor, not a determined attacker who can grind certificates. If that matters to you, don't enable phone
  access on a shared network.

## Run it

Prerequisites: Flutter (stable, Dart ≥ 3.3) and Xcode (iOS) or Android Studio (Android).

```bash
cd apps/mobile
flutter pub get
flutter run               # an iPhone simulator or a connected device
```

A simulator on the same Mac can reach the desktop app at `127.0.0.1:<port>` if you start the sidecar with
`DUMBO_PHONE_HOST=127.0.0.1` (the Phone drawer shows the port).

### iOS notes (found by building it on Xcode 27.3 / Flutter 3.44)

- **Minimum iOS is 15.0.** The generated project said 13.0, which current Xcode refuses to build. Set in the
  Xcode project and the `Podfile` (which also lifts every pod to 15).
- **Plugins build through CocoaPods**, not Swift Package Manager (`pubspec.yaml` → `flutter: config:`). The
  secure-storage plugin's Swift package doesn't depend on Flutter's own package, so `import Flutter` can't
  resolve under SPM. Remove that line once the plugin catches up.
- **`flutter run -d <simulator>` and `flutter test -d <simulator>` work. The generic `flutter build ios
  --simulator` does not** on Xcode 27.3: it calls `lipo -verify_arch arm64 x86_64`, which this lipo rejects
  although the binary has both. To build a simulator app without running it, call `xcodebuild` for one
  architecture (this is what `e2e/run_ios.sh` does):
  `xcodebuild -workspace ios/Runner.xcworkspace -scheme Runner -configuration Debug -sdk iphonesimulator
  -destination 'generic/platform=iOS Simulator' ARCHS=arm64 CODE_SIGN_IDENTITY=- CODE_SIGNING_ALLOWED=YES
  CODE_SIGNING_REQUIRED=NO BUILD_DIR=$PWD/build/ios build` (an absolute `BUILD_DIR`; a relative one is
  resolved per Xcode project and the pods build somewhere else).
- **An app signed with `CODE_SIGNING_ALLOWED=NO` has no Keychain entitlement** (error -34018). The app says so
  on screen, with a "Try again" button, instead of spinning forever — but sign it (ad-hoc is enough for a
  simulator).
- The pairing key is stored "this device only" (`first_unlock_this_device`), so restoring an encrypted backup
  onto another phone does not copy the pairing.

## Tests

```bash
flutter test              # 75 tests: pin maths, SSE parsing, the client against real local TLS servers, screens, the vault
flutter analyze
e2e/run.sh                # the real client against the real sidecar and local model, over pinned TLS on 127.0.0.1
e2e/run_ios.sh            # the app on an iOS simulator: real Keychain, pairing through its screens, cold relaunches
```

`e2e/run.sh` uses a throwaway data directory, never opens anything beyond loopback, and stops only the sidecar
it started. The client tests spin up TLS servers with certificates made by `openssl` (so it must be on `PATH`).

## Layout

```
lib/pairing.dart        pin maths (matches dumbo.phone.pin_of), code + address parsing
lib/sse.dart            Server-Sent-Events parser for the streaming chat
lib/dumbo_client.dart   pinned-TLS client, pairing, DeviceVault (Keychain/Keystore), typed errors
lib/screens/            pair, chat (streaming, Stop, reminder offers), today (brief + reminders)
test/                   unit, client-vs-real-TLS and widget tests; test/live/ is the live e2e's Dart side
```

## What is not here yet

- **Voice** — the earlier mobile prototype's text-to-speech and speech-to-text were unused and dropped; voice on
  the phone is a later step.
- Run on the **iOS simulator** against a sidecar on loopback (real Keychain, real pairing, cold relaunch,
  removal). Not yet exercised: a real phone on a real Wi-Fi network (including iOS's Local Network
  permission prompt), the Keychain on a physical device, and an Android build (the toolchain here lacks the
  Android command-line tools).
- iOS asks for **Local Network** permission the first time it connects (`NSLocalNetworkUsageDescription`). Android
  release builds declare `INTERNET` and turn off app backup so the token can't be restored onto another phone.
- The phone sees the same conversation as the desktop (one shared history).

## App icon

The brand icon lives in `assets/brand/dumbo-icon-1024.png` (generated from the shared mascot, see
`apps/desktop/scripts/build-icons.sh`) and is shown in the chat app bar. Generate launcher icons from it
(for example with `flutter_launcher_icons`) before a store build.
