"""AutonomousAgent — executes task plans on the user's behalf."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from dumbo_device.controller import DeviceController
from dumbo_autonomous.planner import TaskPlanner, TaskStep, ActionType
from dumbo_autonomous.safety import AutonomousSafetyGuard, ExecutionContext


@dataclass
class ActionResult:
    success: bool
    step_id: str
    action: str
    output: str | None = None
    error: str | None = None


@dataclass
class ExecutionReport:
    goal: str
    success: bool
    steps_completed: list[str]
    steps_failed: list[str]
    summary: str
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class AutonomousAgent:
    """Plans and executes tasks autonomously with safety guards."""

    def __init__(
        self,
        device_controller: DeviceController | None = None,
        safety_guard: AutonomousSafetyGuard | None = None,
        task_planner: TaskPlanner | None = None,
    ) -> None:
        self.device = device_controller or DeviceController(
            safety_guard=None  # type: ignore[arg-type]
        )
        self.safety = safety_guard or AutonomousSafetyGuard()
        self.planner = task_planner or TaskPlanner()

    def autonomous(
        self,
        goal: str,
        context: dict[str, Any] | None = None,
        confirmed: bool = False,
        explicit_approval: bool = False,
        dry_run: bool = False,
    ) -> ExecutionReport:
        """Plan and execute a goal autonomously."""

        context = context or {}
        steps = self.planner.plan(goal, context)
        steps_completed: list[str] = []
        steps_failed: list[str] = []

        for step in steps:
            # Safety check
            decision = self.safety.assess_step(step)
            decision["user_confirmed"] = confirmed
            decision["explicit_approval"] = explicit_approval

            if not decision["allowed"]:
                steps_failed.append(step.id)
                continue

            # Execute
            if dry_run:
                result = self.device.execute(
                    step.device_action,
                    step.params,
                    risk_level=step.risk_level,
                    dry_run=True,
                )
            else:
                result = self.device.execute(
                    step.device_action,
                    step.params,
                    risk_level=step.risk_level,
                    confirmed=confirmed,
                    explicit_approval=explicit_approval,
                )

            step.result = {
                "success": result.success,
                "output": result.output,
                "error": result.error,
            }
            step.completed = result.success

            if result.success:
                steps_completed.append(step.id)
                self.safety.record_confirmation(step.id, True)
            else:
                steps_failed.append(step.id)
                step.error = result.error

        overall_success = len(steps_failed) == 0 and len(steps_completed) > 0
        summary = self._build_summary(goal, steps_completed, steps_failed)

        return ExecutionReport(
            goal=goal,
            success=overall_success,
            steps_completed=steps_completed,
            steps_failed=steps_failed,
            summary=summary,
        )

    def _build_summary(
        self,
        goal: str,
        completed: list[str],
        failed: list[str],
    ) -> str:
        parts = [f"Goal: {goal}"]
        if completed:
            parts.append(f"Completed: {len(completed)} step(s)")
        if failed:
            parts.append(f"Failed: {len(failed)} step(s)")
        return ". ".join(parts)
