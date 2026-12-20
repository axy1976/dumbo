> **DEPRECATED (2026-12-20).** This package is no longer imported by Dumbo. Its safety layer
> had `eval()`-based policy conditions, `shell=True` / string-built AppleScript, caller-supplied
> approval flags and a crash on the CRITICAL path (see `BUILD_LOG.md` Entry 19, findings F5/F6,
> and Entry 23). The replacement lives in `packages/core/dumbo/actions/`. It is kept only so the
> original code stays readable; do not run it. Safe to delete once you have looked.

# Dumbo Device Control

Cross-platform device control for Dumbo's autonomous agent. Dumbo can access and
control your devices on your behalf — macOS, Windows, Linux, Android, iPhone —
all locally, all with your permission.

## Architecture

```
Dumbo Agent → SafetyGuard → DeviceController → OS-specific backend
                                    │
              ┌──────────┬──────────┼──────────┬──────────┐
              │          │          │          │          │
         macOS       Windows    Linux      Android     iPhone
      (osascript)   (PowerShell)  (dbus)      (ADB)   (Shortcuts)
```

## Supported Actions

| Domain | macOS | Windows | Linux | Android | iPhone |
|--------|-------|---------|-------|---------|--------|
| Open app | ✅ | ✅ | ✅ | ✅ | ✅ (Shortcuts) |
| File read/write | ✅ | ✅ | ✅ | ✅ | ✅ (limited) |
| Send message | ✅ (Messages) | ✅ | ✅ | ✅ | ✅ (Shortcuts) |
| System settings | ✅ | ✅ | ✅ | ✅ | ⚠️ (limited) |
| Screen control | ✅ | ✅ | ✅ | ✅ (ADB) | ⚠️ (limited) |
| Volume/media | ✅ | ✅ | ✅ | ✅ | ✅ (Shortcuts) |

## Safety Model

- **Low risk:** Read-only (check battery, list files, get status) — auto-execute
- **Medium risk:** Write to files, open apps, send messages — confirm once per session
- **High risk:** Delete files, change system settings, unlock doors — confirm every time
- **Critical risk:** Disarm security, send money, modify passwords — require explicit approval + reason

All actions are logged to `~/.dumbo/audit.log` with timestamp, action, result, and user decision.

## Usage

```python
from device_control import DeviceController, SafetyGuard

controller = DeviceController()
guard = SafetyGuard(risk_tolerance="medium")

# Low risk - auto-executes
result = controller.execute("get_battery_level", platform="darwin")

# Medium risk - asks for confirmation
result = controller.execute("send_message", contact="Mom", text="I'm running late")

# Dry-run mode - see what would happen without doing it
result = controller.execute("delete_file", path="/tmp/old.log", dry_run=True)
```

## Setup

### macOS
Grant accessibility permissions: System Settings → Privacy & Security → Accessibility → add your terminal/IDE.

### Windows
PowerShell execution policy may need adjusting: `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`

### Android
Enable USB debugging and authorize the computer: `adb devices`

### iPhone
Install the Dumbo Shortcuts shortcut from `packages/device-control/ios/` and add it to your Share Sheet.
