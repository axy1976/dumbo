"""Cross-platform device controller.

Abstracts OS-specific backends behind a unified interface.
"""

from __future__ import annotations

import platform
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ActionResult:
    success: bool
    action: str
    output: str | None = None
    error: str | None = None
    data: dict[str, Any] | None = None


class BaseDeviceController(ABC):
    @abstractmethod
    def execute(self, action: str, params: dict[str, Any]) -> ActionResult:
        ...

    @abstractmethod
    def supports(self, action: str) -> bool:
        ...


class MacOSController(BaseDeviceController):
    """macOS control via AppleScript (osascript)."""

    def execute(self, action: str, params: dict[str, Any]) -> ActionResult:
        script = self._build_script(action, params)
        if not script:
            return ActionResult(
                success=False,
                action=action,
                error=f"Unknown action for macOS: {action}",
            )

        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode != 0:
                return ActionResult(
                    success=False,
                    action=action,
                    error=result.stderr.strip(),
                )
            return ActionResult(
                success=True,
                action=action,
                output=result.stdout.strip(),
            )
        except Exception as exc:  # pragma: no cover
            return ActionResult(
                success=False,
                action=action,
                error=str(exc),
            )

    def _build_script(self, action: str, params: dict[str, Any]) -> str | None:
        if action == "open_app":
            app_name = params.get("app_name", "")
            return f'tell application "{app_name}" to activate'
        if action == "get_battery":
            return "do shell script \"pmset -g batt | grep -Eo '\\d+%'\""
        if action == "send_message":
            contact = params.get("contact", "")
            text = params.get("text", "")
            return (
                f'tell application "Messages" to send "{text}" '
                f'to buddy "{contact}"'
            )
        if action == "volume_up":
            return "set volume output volume ((output volume of (get volume settings)) + 10)"
        if action == "volume_down":
            return "set volume output volume ((output volume of (get volume settings)) - 10)"
        if action == "sleep":
            return "tell application \"System Events\" to sleep"
        if action == "list_files":
            path = params.get("path", "~")
            return f'do shell script "ls {path}"'
        if action == "read_file":
            path = params.get("path", "")
            return f'do shell script "cat {path}"'
        return None

    def supports(self, action: str) -> bool:
        return action in {
            "open_app", "get_battery", "send_message", "volume_up",
            "volume_down", "sleep", "list_files", "read_file",
        }


class WindowsController(BaseDeviceController):
    """Windows control via PowerShell."""

    def execute(self, action: str, params: dict[str, Any]) -> ActionResult:
        cmd = self._build_command(action, params)
        if not cmd:
            return ActionResult(
                success=False,
                action=action,
                error=f"Unknown action for Windows: {action}",
            )

        try:
            result = subprocess.run(
                ["powershell", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode != 0:
                return ActionResult(
                    success=False,
                    action=action,
                    error=result.stderr.strip(),
                )
            return ActionResult(
                success=True,
                action=action,
                output=result.stdout.strip(),
            )
        except Exception as exc:  # pragma: no cover
            return ActionResult(
                success=False,
                action=action,
                error=str(exc),
            )

    def _build_command(self, action: str, params: dict[str, Any]) -> str | None:
        if action == "open_app":
            app = params.get("app_name", "")
            return f'Start-Process "{app}"'
        if action == "get_battery":
            return "Get-WmiObject -Class Win32_Battery | Select-Object EstimatedChargeRemaining"
        if action == "send_message":
            # Windows doesn't have a built-in Messages app scriptable via PS easily
            return f'Write-Host "Send message not natively supported via PowerShell"'
        if action == "volume_up":
            return "(New-Object -ComObject WScript.Shell).SendKeys([char]175)"
        if action == "volume_down":
            return "(New-Object -ComObject WScript.Shell).SendKeys([char]174)"
        if action == "sleep":
            return "rundll32.exe powrprof.dll,SetSuspendState 0,1,0"
        if action == "list_files":
            path = params.get("path", ".")
            return f'Get-ChildItem -Path "{path}" | Select-Object Name'
        if action == "read_file":
            path = params.get("path", "")
            return f'Get-Content -Path "{path}"'
        return None

    def supports(self, action: str) -> bool:
        return action in {
            "open_app", "get_battery", "send_message", "volume_up",
            "volume_down", "sleep", "list_files", "read_file",
        }


class LinuxController(BaseDeviceController):
    """Linux control via dbus, xdotool, and shell."""

    def execute(self, action: str, params: dict[str, Any]) -> ActionResult:
        cmd = self._build_command(action, params)
        if not cmd:
            return ActionResult(
                success=False,
                action=action,
                error=f"Unknown action for Linux: {action}",
            )

        try:
            result = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=30
            )
            if result.returncode != 0:
                return ActionResult(
                    success=False,
                    action=action,
                    error=result.stderr.strip(),
                )
            return ActionResult(
                success=True,
                action=action,
                output=result.stdout.strip(),
            )
        except Exception as exc:  # pragma: no cover
            return ActionResult(
                success=False,
                action=action,
                error=str(exc),
            )

    def _build_command(self, action: str, params: dict[str, Any]) -> str | None:
        if action == "open_app":
            app = params.get("app_name", "")
            return f"{app} &"
        if action == "get_battery":
            return "cat /sys/class/power_supply/*/capacity 2>/dev/null | head -1"
        if action == "send_message":
            return 'echo "Linux send_message requires a notification daemon integration"'
        if action == "volume_up":
            return "amixer set Master 10%+"
        if action == "volume_down":
            return "amixer set Master 10%-"
        if action == "sleep":
            return "systemctl suspend"
        if action == "list_files":
            path = params.get("path", ".")
            return f"ls {path}"
        if action == "read_file":
            path = params.get("path", "")
            return f"cat {path}"
        return None

    def supports(self, action: str) -> bool:
        return action in {
            "open_app", "get_battery", "send_message", "volume_up",
            "volume_down", "sleep", "list_files", "read_file",
        }


class AndroidController(BaseDeviceController):
    """Android control via ADB."""

    def execute(self, action: str, params: dict[str, Any]) -> ActionResult:
        cmd = self._build_command(action, params)
        if not cmd:
            return ActionResult(
                success=False,
                action=action,
                error=f"Unknown action for Android: {action}",
            )

        try:
            result = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=30
            )
            if result.returncode != 0:
                return ActionResult(
                    success=False,
                    action=action,
                    error=result.stderr.strip(),
                )
            return ActionResult(
                success=True,
                action=action,
                output=result.stdout.strip(),
            )
        except Exception as exc:  # pragma: no cover
            return ActionResult(
                success=False,
                action=action,
                error=str(exc),
            )

    def _build_command(self, action: str, params: dict[str, Any]) -> str | None:
        if action == "open_app":
            pkg = params.get("package_name", "")
            return f"adb shell monkey -p {pkg} -c android.intent.category.LAUNCHER 1"
        if action == "get_battery":
            return "adb shell dumpsys battery | grep level"
        if action == "send_message":
            number = params.get("number", "")
            text = params.get("text", "")
            return f'adb shell am start -a android.intent.action.SEND -d "sms:{number}" --es sms_body "{text}"'
        if action == "volume_up":
            return "adb shell input keyevent VOLUME_UP"
        if action == "volume_down":
            return "adb shell input keyevent VOLUME_DOWN"
        if action == "sleep":
            return "adb shell input keyevent KEYCODE_POWER"
        if action == "list_files":
            path = params.get("path", "/sdcard/")
            return f"adb shell ls {path}"
        if action == "read_file":
            path = params.get("path", "")
            return f"adb shell cat {path}"
        return None

    def supports(self, action: str) -> bool:
        return action in {
            "open_app", "get_battery", "send_message", "volume_up",
            "volume_down", "sleep", "list_files", "read_file",
        }


class iPhoneController(BaseDeviceController):
    """iPhone control via Shortcuts app and URL schemes.

    Limited by iOS sandboxing. Requires the Dumbo Shortcuts shortcut installed.
    """

    def execute(self, action: str, params: dict[str, Any]) -> ActionResult:
        # iOS actions are typically triggered via Shortcuts URL scheme
        shortcut_name = params.get("shortcut_name", "Dumbo")
        input_text = params.get("input", "")

        url = (
            f"shortcuts://run-shortcut?name={shortcut_name}"
            f"&input={input_text}"
        )

        # On macOS, we can open the URL which triggers iPhone via Handoff/Universal Control
        # On iPhone itself, this would be handled by the Flutter app
        try:
            result = subprocess.run(
                ["open", url],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode != 0:
                return ActionResult(
                    success=False,
                    action=action,
                    error=result.stderr.strip(),
                )
            return ActionResult(
                success=True,
                action=action,
                output=f"Triggered iPhone shortcut: {shortcut_name}",
            )
        except Exception as exc:  # pragma: no cover
            return ActionResult(
                success=False,
                action=action,
                error=str(exc),
            )

    def _build_command(self, action: str, params: dict[str, Any]) -> str | None:
        return None  # iPhone uses URL scheme, not shell commands

    def supports(self, action: str) -> bool:
        return action in {"run_shortcut", "open_url"}


class DeviceController:
    """Unified device controller that picks the right OS backend."""

    def __init__(self, safety_guard) -> None:
        self.safety = safety_guard
        self.system = platform.system().lower()
        self._backend: BaseDeviceController | None = None

    @property
    def backend(self) -> BaseDeviceController:
        if self._backend is None:
            if self.system == "darwin":
                self._backend = MacOSController()
            elif self.system == "windows":
                self._backend = WindowsController()
            elif self.system == "linux":
                self._backend = LinuxController()
            else:
                raise RuntimeError(f"Unsupported platform: {self.system}")
        return self._backend

    def execute(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        risk_level: str = "medium",
        confirmed: bool = False,
        explicit_approval: bool = False,
        dry_run: bool = False,
    ) -> ActionResult:
        """Execute a device action with safety checks."""

        params = params or {}
        risk = RiskLevel(risk_level.lower())

        # Safety assessment
        decision = self.safety.assess(
            action=action,
            risk_level=risk,
            context={
                "confirmed": confirmed,
                "explicit_approval": explicit_approval,
            },
        )

        if not decision.allowed:
            return ActionResult(
                success=False,
                action=action,
                error=f"Blocked by safety: {decision.reason}",
                data={"requires_confirmation": decision.requires_confirmation},
            )

        if dry_run:
            return ActionResult(
                success=True,
                action=action,
                output=f"[DRY RUN] Would execute: {action} with params {params}",
                data={"dry_run": True},
            )

        # Execute via backend
        result = self.backend.execute(action, params)
        result.data = result.data or {}
        result.data["safety_decision"] = {
            "risk_level": decision.risk_level.value,
            "reason": decision.reason,
        }
        return result

    def supports(self, action: str) -> bool:
        return self.backend.supports(action)

    def record_confirmation(self, action: str, confirmed: bool) -> None:
        self.safety.record_confirmation(action, confirmed)


# Lazy import to avoid circular issues
from dumbo_device.safety import RiskLevel  # noqa: E402
