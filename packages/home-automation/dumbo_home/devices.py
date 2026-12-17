"""Smart home device abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class DeviceState:
    device_id: str
    online: bool
    properties: dict[str, Any]


class BaseDevice(ABC):
    def __init__(self, device_id: str, bridge) -> None:
        self.device_id = device_id
        self.bridge = bridge

    @abstractmethod
    def get_state(self) -> DeviceState:
        ...


class SmartLight(BaseDevice):
    def turn_on(self, brightness: int | None = None) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="turn_on",
            params={"brightness": brightness},
            risk_level="medium",
        )

    def turn_off(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="turn_off",
            params={},
            risk_level="medium",
        )

    def set_brightness(self, level: int) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="set_brightness",
            params={"level": level},
            risk_level="medium",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)


class SmartLock(BaseDevice):
    def lock(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="lock",
            params={},
            risk_level="high",
        )

    def unlock(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="unlock",
            params={},
            risk_level="high",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)


class SmartTV(BaseDevice):
    def turn_on(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="turn_on",
            params={},
            risk_level="medium",
        )

    def turn_off(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="turn_off",
            params={},
            risk_level="medium",
        )

    def set_volume(self, level: int) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="set_volume",
            params={"level": level},
            risk_level="low",
        )

    def set_input(self, input_name: str) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="set_input",
            params={"input": input_name},
            risk_level="low",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)


class SecurityCamera(BaseDevice):
    def get_snapshot(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="get_snapshot",
            params={},
            risk_level="low",
        )

    def get_stream_url(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="get_stream",
            params={},
            risk_level="low",
        )

    def arm(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="arm",
            params={},
            risk_level="critical",
        )

    def disarm(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="disarm",
            params={},
            risk_level="critical",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)


class SmartThermostat(BaseDevice):
    def set_temperature(self, temp: float) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="set_temperature",
            params={"temperature": temp},
            risk_level="medium",
        )

    def set_mode(self, mode: str) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="set_mode",
            params={"mode": mode},
            risk_level="medium",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)


class SmartSpeaker(BaseDevice):
    def play(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="play",
            params={},
            risk_level="low",
        )

    def pause(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="pause",
            params={},
            risk_level="low",
        )

    def set_volume(self, level: int) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="set_volume",
            params={"level": level},
            risk_level="low",
        )

    def announce(self, text: str) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="announce",
            params={"text": text},
            risk_level="low",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)


class SmartDoorbell(BaseDevice):
    def ring(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="ring",
            params={},
            risk_level="medium",
        )

    def get_snapshot(self) -> dict[str, Any]:
        return self.bridge.execute(
            device_id=self.device_id,
            action="get_snapshot",
            params={},
            risk_level="low",
        )

    def get_state(self) -> DeviceState:
        return self.bridge.get_state(self.device_id)
