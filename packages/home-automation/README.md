> **DEPRECATED (2026-12-20).** This package is no longer imported by Dumbo. Its safety layer
> had `eval()`-based policy conditions, `shell=True` / string-built AppleScript, caller-supplied
> approval flags and a crash on the CRITICAL path (see `BUILD_LOG.md` Entry 19, findings F5/F6,
> and Entry 23). The replacement lives in `packages/core/dumbo/actions/`. It is kept only so the
> original code stays readable; do not run it. Safe to delete once you have looked.

# Dumbo Home Automation

Smart home ecosystem bridge for Dumbo. Connects to Matter/Thread devices,
Home Assistant, HomeKit, and local device APIs.

## Supported Device Types

| Device | Actions | Risk |
|--------|---------|------|
| SmartLight | on, off, brightness, color | medium |
| SmartLock | lock, unlock, status | high |
| SmartTV | on, off, volume, input | medium |
| SecurityCamera | status, snapshot, arm, disarm | critical |
| SmartThermostat | temperature, mode, status | medium |
| SmartSpeaker | play, pause, volume, announce | low |
| SmartDoorbell | ring, snapshot, talk | medium |

## Backends

1. **Matter/Thread** — Local, IP-based smart home standard. Works with any
   Matter-certified device (Apple Home, Google Home, Samsung SmartThings,
   Amazon Alexa, etc.)
2. **Home Assistant** — REST API + WebSocket for local Home Assistant instances
3. **HomeKit** — Apple HomeKit via HAP-python
4. **Direct device APIs** — Some TVs/cameras have local HTTP/CEC/IR APIs

## Security Focus

Dumbo can act as a home security agent:
- Arm/disarm security system (critical — requires explicit approval)
- Check camera feeds (low — read-only)
- Lock/unlock doors (high — confirmation required)
- Get motion sensor alerts (low — read-only)
- Turn on lights when motion detected (automation)

## Usage

```python
from home_automation import HomeAutomationBridge, SmartLock, SecurityCamera

bridge = HomeAutomationBridge(backend="matter")

lock = SmartLock(device_id="front_door_lock", bridge=bridge)
result = lock.lock()  # high risk — needs confirmation

camera = SecurityCamera(device_id="front_door_cam", bridge=bridge)
snapshot = camera.get_snapshot()  # low risk — auto
```

## Matter Setup

```bash
# Install Matter SDK dependencies
pip install python-matter-server

# Start Matter node
dumbo-matter-server --config ~/.dumbo/matter/config.json
```

## Home Assistant Setup

Set environment variables:
```bash
export DUMBO_HA_URL="http://homeassistant.local:8123"
export DUMBO_HA_TOKEN="your_long_lived_access_token"
```
