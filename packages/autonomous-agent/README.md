> **DEPRECATED (2026-12-20).** This package is no longer imported by Dumbo. Its safety layer
> had `eval()`-based policy conditions, `shell=True` / string-built AppleScript, caller-supplied
> approval flags and a crash on the CRITICAL path (see `BUILD_LOG.md` Entry 19, findings F5/F6,
> and Entry 23). The replacement lives in `packages/core/dumbo/actions/`. It is kept only so the
> original code stays readable; do not run it. Safe to delete once you have looked.

# Dumbo Autonomous Agent

Dumbo doesn't just chat — it plans and executes tasks on your behalf across
your devices and smart home ecosystem.

## Architecture

```
User Goal → TaskPlanner → Ordered Steps → SafetyGuard → DeviceController
                            ↓                          ↓
                    Home Automation ←────────────── Execution Results
                            ↓
                    Progress Report → User
```

## How It Works

1. **Intent parsing:** User says "Turn off the lights and lock the front door at 11 PM"
2. **Task decomposition:** Planner breaks it into steps:
   - Step 1: Check current light status
   - Step 2: Turn off lights (home automation)
   - Step 3: Check door lock status
   - Step 4: Lock front door (home automation, high risk)
   - Step 5: Schedule confirmation for 11 PM
3. **Safety evaluation:** Each step checked against risk level
4. **Execution:** Steps executed in order, with retries and rollback
5. **Report:** User gets a summary of what was done

## Action Types

| Type | Examples | Default Risk |
|------|----------|--------------|
| `device_control` | open app, send message, get battery | medium |
| `home_automation` | turn off lights, lock door, arm security | high |
| `file_system` | read file, write file, delete file | medium/high |
| `communication` | send email, send SMS, make call | medium |
| `web` | search, fill form, click button | low |
| `system` | shutdown, sleep, change settings | high |

## Safety

- **Low risk:** Auto-executed
- **Medium risk:** One-time confirmation per session
- **High risk:** Confirmation every time
- **Critical risk:** Explicit approval required (disarm security, send money, etc.)

All actions logged to `~/.dumbo/audit.log`.

## Usage

```python
from autonomous_agent import AutonomousAgent, TaskPlanner, SafetyGuard

agent = AutonomousAgent()

result = agent.autonomous(
    goal="Turn off all lights and lock the front door",
    confirmed=False,  # will ask for confirmation
)

# result: {success: True, steps_completed: [...], summary: "..."}
```
