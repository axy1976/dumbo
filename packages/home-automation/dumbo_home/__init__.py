"""Dumbo Home Automation — smart home ecosystem bridge."""

__version__ = "0.1.0"

from dumbo_home.bridge import HomeAutomationBridge
from dumbo_home.devices import (
    SmartLight,
    SmartLock,
    SmartTV,
    SecurityCamera,
    SmartThermostat,
    SmartSpeaker,
    SmartDoorbell,
)

__all__ = [
    "HomeAutomationBridge",
    "SmartLight",
    "SmartLock",
    "SmartTV",
    "SecurityCamera",
    "SmartThermostat",
    "SmartSpeaker",
    "SmartDoorbell",
]
