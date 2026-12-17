"""Dumbo Plugin SDK — extensible action plugins for autonomous agent."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PluginParameter:
    name: str
    type: str  # "string" | "number" | "boolean" | "object" | "array"
    required: bool = False
    description: str = ""
    enum: list[str] | None = None


@dataclass
class ActionResult:
    success: bool
    output: Any | None = None
    error: str | None = None


class DumboPlugin(ABC):
    """Base class for Dumbo action plugins."""

    @property
    @abstractmethod
    def name(self) -> str:
        ...

    @property
    @abstractmethod
    def description(self) -> str:
        ...

    @property
    @abstractmethod
    def parameters(self) -> list[PluginParameter]:
        ...

    @property
    @abstractmethod
    def risk_level(self) -> str:
        """low | medium | high | critical"""

    @abstractmethod
    def execute(self, params: dict[str, Any]) -> ActionResult:
        ...


@dataclass
class PluginRegistry:
    plugins: dict[str, DumboPlugin] = field(default_factory=dict)

    def register(self, plugin: DumboPlugin) -> None:
        self.plugins[plugin.name] = plugin

    def get(self, name: str) -> DumboPlugin | None:
        return self.plugins.get(name)

    def list(self) -> list[str]:
        return list(self.plugins.keys())
