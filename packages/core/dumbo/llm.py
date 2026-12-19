"""Local LLM interface with cloud fallback.

Supports llama.cpp (default), MLX (Apple Silicon), and a mock provider
for development when no model is downloaded yet.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class LLMResponse:
    text: str
    model: str
    tokens_used: int | None = None
    fallback: bool = False


class BaseLLM(ABC):
    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str, **kwargs: Any) -> LLMResponse:
        ...


class MockLLM(BaseLLM):
    """Development stub. Returns deterministic responses so you can
    develop the rest of Dumbo before downloading a model."""

    def generate(self, system_prompt: str, user_prompt: str, **kwargs: Any) -> LLMResponse:
        u = user_prompt.lower()
        if "hello" in u or "hi" in u:
            text = "Hello! I'm Dumbo, your local second brain. I'm running in mock mode — download a model to enable real inference."
        elif "remember" in u:
            text = "I'll remember that. What would you like me to store?"
        elif "emotion" in u or "feel" in u:
            text = "I can reflect emotional tone in my responses. Tell me how you're feeling and I'll adjust."
        elif "voice" in u:
            text = "Custom voice support is coming in Phase 2. Train your voice with the pipeline in packages/voice."
        else:
            text = f"Mock response to: {user_prompt[:80]}... (configure a real LLM in config.py)"
        return LLMResponse(text=text, model="mock", fallback=True)


class LlamaCppLLM(BaseLLM):
    """Real local inference via llama-cpp-python."""

    def __init__(self, config) -> None:
        try:
            from llama_cpp import Llama
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "llama-cpp-python not installed. Run: pip install llama-cpp-python"
            ) from exc

        llm_cfg = config.llm
        self.llm = Llama(
            model_path=llm_cfg.model_path,
            n_ctx=llm_cfg.n_ctx,
            n_gpu_layers=llm_cfg.n_gpu_layers,
            verbose=False,
        )
        self.config = config

    def generate(self, system_prompt: str, user_prompt: str, **kwargs: Any) -> LLMResponse:
        prompt = f"system: {system_prompt}\nuser: {user_prompt}\nassistant:"
        result = self.llm(
            prompt,
            max_tokens=kwargs.get("max_tokens", self.config.llm.max_tokens),
            temperature=kwargs.get("temperature", self.config.llm.temperature),
            stop=["\nuser:", "\nsystem:"],
        )
        return LLMResponse(
            text=result["choices"][0]["text"].strip(),
            model=self.config.llm.model_path or "llama-cpp",
            tokens_used=result.get("usage", {}).get("total_tokens"),
        )


class MLXLLM(BaseLLM):
    """Apple Silicon inference via mlx-lm."""

    def __init__(self, config) -> None:
        try:
            from mlx_lm import load, generate
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "mlx-lm not installed. Run: pip install mlx-lm"
            ) from exc

        llm_cfg = config.llm
        self.model, self.tokenizer = load(llm_cfg.model_path or "mlx-community/Llama-3.2-3B-Instruct-4bit")
        self.generate_fn = generate
        self.config = config

    def generate(self, system_prompt: str, user_prompt: str, **kwargs: Any) -> LLMResponse:
        prompt = f"system: {system_prompt}\nuser: {user_prompt}\nassistant:"
        response = self.generate_fn(
            self.model,
            self.tokenizer,
            prompt=prompt,
            verbose=False,
            max_tokens=kwargs.get("max_tokens", self.config.llm.max_tokens),
            temp=kwargs.get("temperature", self.config.llm.temperature),
        )
        return LLMResponse(text=response, model="mlx", tokens_used=None)


def create_llm(config) -> BaseLLM:
    provider = config.llm.provider.lower()
    if provider == "mock":
        return MockLLM()
    if provider == "llama-cpp":
        return LlamaCppLLM(config)
    if provider == "mlx":
        return MLXLLM(config)
    raise ValueError(f"Unknown LLM provider: {provider}")
