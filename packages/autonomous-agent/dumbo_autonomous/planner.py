"""Task planner — decomposes user goals into ordered executable steps."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionType(str, Enum):
    DEVICE_CONTROL = "device_control"
    HOME_AUTOMATION = "home_automation"
    FILE_SYSTEM = "file_system"
    COMMUNICATION = "communication"
    WEB = "web"
    SYSTEM = "system"


@dataclass
class TaskStep:
    id: str
    action_type: ActionType
    device_action: str  # e.g. "turn_off_lights", "lock_door"
    params: dict[str, Any]
    risk_level: str = "medium"
    depends_on: list[str] = field(default_factory=list)
    completed: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None


class TaskPlanner:
    """Decomposes a user goal into ordered task steps.

    This is a rule-based planner. Future versions can use an LLM
    for more sophisticated decomposition.
    """

    def __init__(self) -> None:
        self._step_counter = 0

    def _next_id(self) -> str:
        self._step_counter += 1
        return f"step_{self._step_counter}"

    def plan(self, goal: str, context: dict[str, Any] | None = None) -> list[TaskStep]:
        """Break a goal into steps. Returns steps in execution order."""

        goal_lower = goal.lower()
        context = context or {}
        steps: list[TaskStep] = []

        # --- Home automation patterns ---
        if any(w in goal_lower for w in ["lock", "unlock"]) and any(
            w in goal_lower for w in ["door", "front door", "back door"]
        ):
            device = "front_door" if "front" in goal_lower else "back_door"
            action = "lock" if "lock" in goal_lower else "unlock"
            steps.append(
                TaskStep(
                    id=self._next_id(),
                    action_type=ActionType.HOME_AUTOMATION,
                    device_action=f"{action}_door",
                    params={"device": device},
                    risk_level="high",
                )
            )

        if any(w in goal_lower for w in ["light", "lights"]) and any(
            w in goal_lower for w in ["off", "on", "turn"]
        ):
            state = "off" if "off" in goal_lower else "on"
            steps.append(
                TaskStep(
                    id=self._next_id(),
                    action_type=ActionType.HOME_AUTOMATION,
                    device_action=f"set_lights",
                    params={"state": state, "area": "all"},
                    risk_level="medium",
                )
            )

        if any(w in goal_lower for w in ["security", "alarm"]) and any(
            w in goal_lower for w in ["arm", "disarm"]
        ):
            mode = "armed" if "arm" in goal_lower else "disarmed"
            steps.append(
                TaskStep(
                    id=self._next_id(),
                    action_type=ActionType.HOME_AUTOMATION,
                    device_action=f"set_security",
                    params={"mode": mode},
                    risk_level="critical",
                )
            )

        if any(w in goal_lower for w in ["tv", "television"]) and any(
            w in goal_lower for w in ["on", "off", "turn", "volume"]
        ):
            if "off" in goal_lower:
                steps.append(
                    TaskStep(
                        id=self._next_id(),
                        action_type=ActionType.HOME_AUTOMATION,
                        device_action="turn_off_tv",
                        params={},
                        risk_level="medium",
                    )
                )
            elif "on" in goal_lower:
                steps.append(
                    TaskStep(
                        id=self._next_id(),
                        action_type=ActionType.HOME_AUTOMATION,
                        device_action="turn_on_tv",
                        params={},
                        risk_level="medium",
                    )
                )

        # --- Device control patterns ---
        if any(w in goal_lower for w in ["open", "launch"]) and any(
            w in goal_lower for w in ["app", "application"]
        ):
            # Extract app name (naive: last word after "open"/"launch")
            for trigger in ["open ", "launch "]:
                if trigger in goal_lower:
                    app_name = goal_lower.split(trigger)[-1].strip()
                    steps.append(
                        TaskStep(
                            id=self._next_id(),
                            action_type=ActionType.DEVICE_CONTROL,
                            device_action="open_app",
                            params={"app_name": app_name},
                            risk_level="medium",
                        )
                    )
                    break

        if any(w in goal_lower for w in ["message", "text", "sms"]) and any(
            w in goal_lower for w in ["send", "text"]
        ):
            steps.append(
                TaskStep(
                    id=self._next_id(),
                    action_type=ActionType.COMMUNICATION,
                    device_action="send_message",
                    params={},
                    risk_level="medium",
                )
            )

        # --- File system patterns ---
        if any(w in goal_lower for w in ["delete", "remove"]) and any(
            w in goal_lower for w in ["file"]
        ):
            steps.append(
                TaskStep(
                    id=self._next_id(),
                    action_type=ActionType.FILE_SYSTEM,
                    device_action="delete_file",
                    params={},
                    risk_level="high",
                )
            )

        # If no pattern matched, create a single general step
        if not steps:
            steps.append(
                TaskStep(
                    id=self._next_id(),
                    action_type=ActionType.DEVICE_CONTROL,
                    device_action="general",
                    params={"goal": goal},
                    risk_level="medium",
                )
            )

        return steps
