# Dumbo Mobile (Flutter)

Cross-platform mobile app for iPhone and Android. Voice-first companion for Dumbo.

## Prerequisites

- Flutter SDK (stable): https://docs.flutter.dev/get-started/install
- Xcode (for iOS builds) or Android Studio (for Android builds)
- Python `dumbo-core` running locally (desktop app or HTTP sync API)

## Install & Run

```bash
cd apps/mobile
flutter pub get
flutter run               # iPhone simulator / Android emulator
flutter run -d macos      # macOS desktop (Flutter supports this too)
```

## Architecture

```
Flutter UI  ←→  DumboService (HTTP client)  ←→  dumbo-core HTTP API
```

- `DumboService` in `lib/dumbo_service.dart` wraps `/api/chat`, `/api/voice`, `/api/config`
- The HTTP endpoint defaults to `http://localhost:8000` — run the Tauri desktop app or a standalone dumbo-core HTTP server on that port
- For offline use, embed dumbo-core via Python-on-Flutter or use the sync API

## Notes

- iOS requires microphone permission (`NSMicrophoneUsageDescription` in `ios/Runner/Info.plist`) for voice input
- Android requires `INTERNET` and `RECORD_AUDIO` permissions
