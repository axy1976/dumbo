"""Home automation bridge — connects to Matter, Home Assistant, HomeKit."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any

from dumbo_device.controller import ActionResult
from dumbo_home.devices import DeviceState


class BaseBridge(ABC):
    @abstractmethod
    def execute(
        self,
        device_id: str,
        action: str,
        params: dict[str, Any],
        risk_level: str = "medium",
    ) -> dict[str, Any]:
        ...

    @abstractmethod
    def get_state(self, device_id: str) -> DeviceState:
        ...


class MatterBridge(BaseBridge):
    """Matter/Thread bridge — local IP-based smart home control."""

    def __init__(self, config_path: str | None = None) -> None:
        self.config_path = config_path or os.path.expanduser(
            "~/.dumbo/matter/config.json"
        )
        self._matter_client = None

    def execute(
        self,
        device_id: str,
        action: str,
        params: dict[str, Any],
        risk_level: str = "medium",
    ) -> dict[str, Any]:
        # Placeholder: actual Matter integration via python-matter-server
        return {
            "success": False,
            "device_id": device_id,
            "action": action,
            "error": "Matter backend not yet installed. Run: pip install python-matter-server",
        }

    def get_state(self, device_id: str) -> DeviceState:
        return DeviceState(
            device_id=device_id,
            online=False,
            properties={"error": "Matter not initialized"},
        )


class HomeAssistantBridge(BaseBridge):
    """Home Assistant REST API bridge."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
    ) -> None:
        self.base_url = base_url or os.getenv("DUMBO_HA_URL", "")
        self.token = token or os.getenv("DUMBO_HA_TOKEN", "")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def execute(
        self,
        device_id: str,
        action: str,
        params: dict[str, Any],
        risk_level: str = "medium",
    ) -> dict[str, Any]:
        # Placeholder: actual HA integration via httpx
        return {
            "success": False,
            "device_id": device_id,
            "action": action,
            "error": "Home Assistant not configured. Set DUMBO_HA_URL and DUMBO_HA_TOKEN",
        }

    def get_state(self, device_id: str) -> DeviceState:
        return DeviceState(
            device_id=device_id,
            online=False,
            properties={"error": "Home Assistant not configured"},
        )


class HomeAutomationBridge:
    """Unified bridge that selects the right backend."""

    def __init__(
        self,
        backend: str = "home_assistant",
        config_path: str | None = None,
    ) -> None:
        self.backend_name = backend
        if backend == "matter":
            self._bridge: BaseBridge = MatterBridge(config_path=config_path)
        elif backend == "home_assistant":
            self._bridge = HomeAssistantBridge()
        else:
            raise ValueError(f"Unknown backend: {backend}")

    def execute(
        self,
        device_id: str,
        action: str,
        params: dict[str, Any] | None = None,
        risk_level: str = "medium",
    ) -> dict[str, Any]:
        return self._bridge.execute(
            device_id=device_id,
            action=action,
            params=params or {},
            risk_level=risk_level,
        )

    def get_state(self, device_id: str) -> DeviceState:
        return self._bridge.get_state(device_id)
