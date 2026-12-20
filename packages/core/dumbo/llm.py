"""Local LLM interface.

Providers: llama.cpp (default, any GGUF), MLX (Apple Silicon), and a mock for
development. Every provider offers three calls:

* ``chat(messages)``            — one reply, using the *model's own chat template*
* ``stream(messages)``          — the same reply, token by token
* ``generate_json(messages, schema)`` — output **constrained to a JSON schema**
  (llama.cpp grammar), so structured calls (fact extraction, tool selection)
  work on any model, including the 1B floor, without relying on a particular
  model's tool-calling template.

``messages`` are OpenAI-style dicts: ``{"role": "system"|"user"|"assistant", "content": str}``.

v1 sent a hand-built ``"system: …\\nuser: …\\nassistant:"`` string, which no
instruct model was trained on (BUILD_LOG Entry 19, F2).
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from dumbo.errors import ModelNotFoundError, ProviderError

Message = dict[str, str]


@dataclass
class LLMResponse:
    text: str
    model: str
    tokens_used: int | None = None
    fallback: bool = False
    finish_reason: str | None = None  # "stop" | "length" | None


# ── helpers ──────────────────────────────────────────────────────────────

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


def strip_thinking(text: str) -> str:
    """Remove ``<think>…</think>`` reasoning blocks (Qwen3-style models emit them)."""
    text = _THINK_RE.sub("", text)
    if "<think>" in text.lower():  # unterminated block (hit the token limit while thinking)
        text = re.split(r"<think>", text, flags=re.IGNORECASE)[0]
    return text.strip()


class ThinkFilter:
    """Streaming-safe removal of ``<think>…</think>`` blocks."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while True:
            if self._inside:
                end = self._buf.lower().find(self.CLOSE)
                if end == -1:
                    self._buf = self._buf[-(len(self.CLOSE) - 1):]  # keep a possible partial tag
                    break
                self._buf = self._buf[end + len(self.CLOSE):].lstrip()
                self._inside = False
            else:
                start = self._buf.lower().find(self.OPEN)
                if start == -1:
                    keep = _partial_suffix(self._buf, self.OPEN)
                    out.append(self._buf[: len(self._buf) - keep])
                    self._buf = self._buf[len(self._buf) - keep:]
                    break
                out.append(self._buf[:start])
                self._buf = self._buf[start + len(self.OPEN):]
                self._inside = True
        return "".join(out)

    def flush(self) -> str:
        rest, self._buf = ("" if self._inside else self._buf), ""
        return rest


def _partial_suffix(text: str, tag: str) -> int:
    """Length of the longest suffix of ``text`` that is a proper prefix of ``tag``."""
    low = text.lower()
    for n in range(min(len(tag) - 1, len(low)), 0, -1):
        if tag.startswith(low[-n:]):
            return n
    return 0


def _default_for_schema(schema: dict) -> Any:
    """A schema-valid empty value (used by the mock)."""
    kind = schema.get("type")
    if kind == "object":
        return {k: _default_for_schema(v) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    if kind == "string":
        return (schema.get("enum") or [""])[0]
    if kind in ("integer", "number"):
        return 0
    if kind == "boolean":
        return False
    return None


# ── interface ────────────────────────────────────────────────────────────

class BaseLLM(ABC):
    n_ctx: int = 4096
    default_max_tokens: int = 512

    @abstractmethod
    def chat(self, messages: list[Message], **kwargs: Any) -> LLMResponse:
        ...

    def stream(self, messages: list[Message], **kwargs: Any) -> Iterator[str]:
        """Yield the reply in pieces. Default: one piece (providers override)."""
        yield self.chat(messages, **kwargs).text

    def generate_json(self, messages: list[Message], schema: dict, **kwargs: Any) -> dict:
        """Reply constrained to ``schema``; returns the parsed object."""
        raise NotImplementedError(f"{type(self).__name__} does not support constrained JSON output")

    def generate(self, system_prompt: str, user_prompt: str, **kwargs: Any) -> LLMResponse:
        """v1-compatible single-turn call."""
        return self.chat(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            **kwargs,
        )

    # token budgeting -----------------------------------------------------

    def count_tokens(self, text: str) -> int:
        return len(text) // 4 + 1  # rough; providers with a tokenizer override

    def count_messages(self, messages: list[Message]) -> int:
        return sum(self.count_tokens(m["content"]) + 4 for m in messages) + 8

    def fit_messages(self, messages: list[Message], reserve: int | None = None) -> list[Message]:
        """Drop the *oldest* non-system turns until the prompt fits the context window.

        Always keeps the system message(s) and the final message (the user's question).
        ``reserve`` tokens are left free for the reply.
        """
        reserve = self.default_max_tokens if reserve is None else reserve
        budget = self.n_ctx - reserve
        msgs = list(messages)
        while self.count_messages(msgs) > budget:
            drop = next((i for i, m in enumerate(msgs[:-1]) if m["role"] != "system"), None)
            if drop is None:
                break
            del msgs[drop]
        return msgs



# ── grammar safety ───────────────────────────────────────────────────────

_GRAMMAR_KEEP = {"type", "properties", "required", "items", "enum", "const", "minimum", "maximum",
                 "additionalProperties", "anyOf", "oneOf"}
_MAX_GRAMMAR_DEPTH = 5
_MAX_ALTERNATIVES = 24
_MAX_PROPERTIES = 16
_MAX_ENUM = 64


def grammar_safe_schema(schema: Any, _depth: int = 0) -> Any:
    """Reduce a JSON Schema to what llama.cpp's schema→grammar converter handles *safely*.

    llama.cpp expands ``maxLength: N`` into N nested grammar rules and aborts the **whole
    process** (SIGSEGV, not an exception) once nesting passes 256 — measured: a ``maxLength``
    of 400 on one string killed the sidecar. A tool schema from a third-party MCP server could
    do the same on purpose. So lengths, patterns and formats never reach the grammar; the
    caller validates the *generated* object against the full schema afterwards.
    """
    if not isinstance(schema, dict) or _depth > _MAX_GRAMMAR_DEPTH:
        return {}
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key not in _GRAMMAR_KEEP:
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {k: grammar_safe_schema(v, _depth + 1) for k, v in list(value.items())[:_MAX_PROPERTIES]}
        elif key in ("anyOf", "oneOf") and isinstance(value, list):
            out[key] = [grammar_safe_schema(v, _depth + 1) for v in value[:_MAX_ALTERNATIVES]]
        elif key == "items":
            out[key] = grammar_safe_schema(value, _depth + 1)
        elif key == "enum":
            if isinstance(value, list) and len(value) <= _MAX_ENUM and all(
                    isinstance(v, (str, int, float, bool)) or v is None for v in value):
                out[key] = value
        elif key in ("minimum", "maximum"):
            if isinstance(value, (int, float)) and abs(value) < 10**9:
                out[key] = value
        elif key == "required":
            if isinstance(value, list):
                out[key] = [r for r in value if isinstance(r, str)]
        else:
            out[key] = value
    if "properties" in out and "required" in out:  # don't require what we had to drop
        out["required"] = [r for r in out["required"] if r in out["properties"]]
    return out


# ── mock ─────────────────────────────────────────────────────────────────

class MockLLM(BaseLLM):
    """Development stub: deterministic replies so the rest of Dumbo can be built
    before a model is downloaded."""

    def chat(self, messages: list[Message], **kwargs: Any) -> LLMResponse:
        last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        u = last_user.lower()
        if "hello" in u or re.search(r"\bhi\b", u):
            text = "Hello! I'm Dumbo, your local second brain. I'm running in mock mode — download a model to enable real inference."
        elif "remember" in u:
            text = "I'll remember that. What would you like me to store?"
        elif "emotion" in u or "feel" in u:
            text = "I can reflect emotional tone in my responses. Tell me how you're feeling and I'll adjust."
        elif "voice" in u:
            text = "Custom voice support is coming in Phase 2. Train your voice with the pipeline in packages/voice."
        else:
            text = f"Mock response to: {last_user[:80]}... (configure a real LLM in config.py)"
        return LLMResponse(text=text, model="mock", fallback=True, finish_reason="stop")

    def stream(self, messages: list[Message], **kwargs: Any) -> Iterator[str]:
        words = self.chat(messages, **kwargs).text.split(" ")
        for i, w in enumerate(words):
            yield w + (" " if i < len(words) - 1 else "")

    def generate_json(self, messages: list[Message], schema: dict, **kwargs: Any) -> dict:
        return _default_for_schema(schema) or {}


class ScriptedLLM(BaseLLM):
    """Test double: replies come from a script, calls are recorded.

    ``replies`` is a list consumed in order (str for ``chat``/``stream``, dict or JSON
    str for ``generate_json``) or a callable ``(messages, schema|None) -> str | dict``.
    """

    def __init__(self, replies: list[Any] | Callable[..., Any] | None = None, n_ctx: int = 4096) -> None:
        self._replies = replies if callable(replies) else list(replies or [])
        self.calls: list[dict[str, Any]] = []
        self.n_ctx = n_ctx

    def _next(self, messages: list[Message], schema: dict | None) -> Any:
        self.calls.append({"messages": [dict(m) for m in messages], "schema": schema})
        if callable(self._replies):
            return self._replies(messages, schema)
        if not self._replies:
            raise AssertionError("ScriptedLLM ran out of scripted replies")
        return self._replies.pop(0)

    def chat(self, messages: list[Message], **kwargs: Any) -> LLMResponse:
        reply = self._next(messages, None)
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(text=text, model="scripted", finish_reason="stop")

    def stream(self, messages: list[Message], **kwargs: Any) -> Iterator[str]:
        text = self.chat(messages, **kwargs).text
        for i in range(0, len(text), 4):
            yield text[i:i + 4]

    def generate_json(self, messages: list[Message], schema: dict, **kwargs: Any) -> dict:
        reply = self._next(messages, schema)
        return json.loads(reply) if isinstance(reply, str) else reply


# ── llama.cpp ────────────────────────────────────────────────────────────

class LlamaCppLLM(BaseLLM):
    """Real local inference via llama-cpp-python (any GGUF; Metal/CUDA when built with it)."""

    def __init__(self, config) -> None:
        try:
            from llama_cpp import Llama
        except ImportError as exc:  # pragma: no cover
            raise ImportError("llama-cpp-python not installed. Run: pip install llama-cpp-python") from exc

        cfg = config.llm
        if not cfg.model_path:
            raise ModelNotFoundError(
                "No model configured. Put a .gguf file in ~/.dumbo/models or set DUMBO_MODEL_PATH."
            )
        if not Path(cfg.model_path).expanduser().is_file():
            raise ModelNotFoundError(f"Model file not found: {cfg.model_path}")

        self.config = config
        self.n_ctx = cfg.n_ctx
        self.default_max_tokens = cfg.max_tokens
        self.model_name = Path(cfg.model_path).name
        # verbose=False silences llama.cpp's per-token chatter; the chat template comes
        # from the GGUF's own metadata (``tokenizer.chat_template``).
        self.llm = Llama(
            model_path=str(Path(cfg.model_path).expanduser()),
            n_ctx=cfg.n_ctx,
            n_gpu_layers=cfg.n_gpu_layers,
            verbose=False,
        )

    # -- params ---------------------------------------------------------

    def _params(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        return {
            "max_tokens": kwargs.get("max_tokens", self.config.llm.max_tokens),
            "temperature": kwargs.get("temperature", self.config.llm.temperature),
            "top_p": kwargs.get("top_p", 0.95),
        }

    def count_tokens(self, text: str) -> int:
        return len(self.llm.tokenize(text.encode("utf-8"), add_bos=False))

    # -- calls ----------------------------------------------------------

    def chat(self, messages: list[Message], **kwargs: Any) -> LLMResponse:
        params = self._params(kwargs)
        messages = self.fit_messages(messages, reserve=params["max_tokens"])
        try:
            result = self.llm.create_chat_completion(messages=messages, **params)
        except Exception as exc:
            raise ProviderError(f"llama.cpp generation failed: {exc}") from exc
        choice = result["choices"][0]
        return LLMResponse(
            text=strip_thinking(choice["message"]["content"] or ""),
            model=self.model_name,
            tokens_used=result.get("usage", {}).get("total_tokens"),
            finish_reason=choice.get("finish_reason"),
        )

    def stream(self, messages: list[Message], **kwargs: Any) -> Iterator[str]:
        params = self._params(kwargs)
        messages = self.fit_messages(messages, reserve=params["max_tokens"])
        think = ThinkFilter()
        try:
            for chunk in self.llm.create_chat_completion(messages=messages, stream=True, **params):
                piece = chunk["choices"][0].get("delta", {}).get("content")
                if piece:
                    out = think.feed(piece)
                    if out:
                        yield out
        except Exception as exc:
            raise ProviderError(f"llama.cpp generation failed: {exc}") from exc
        tail = think.flush()
        if tail:
            yield tail

    def generate_json(self, messages: list[Message], schema: dict, **kwargs: Any) -> dict:
        params = self._params(kwargs)
        params["temperature"] = kwargs.get("temperature", 0.0)  # structured output: be deterministic
        messages = self.fit_messages(messages, reserve=params["max_tokens"])
        try:
            result = self.llm.create_chat_completion(
                messages=messages,
                response_format={"type": "json_object", "schema": grammar_safe_schema(schema)},
                **params,
            )
            content = strip_thinking(result["choices"][0]["message"]["content"] or "")
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"model returned invalid JSON (likely truncated): {exc}") from exc
        except Exception as exc:
            raise ProviderError(f"llama.cpp generation failed: {exc}") from exc


# ── MLX ──────────────────────────────────────────────────────────────────

class MLXLLM(BaseLLM):
    """Apple Silicon inference via mlx-lm. (Kept as a seam: llama.cpp is the default
    until MLX is benchmarked on the target machine — see docs/PLAN.md §2.)"""

    def __init__(self, config) -> None:
        try:
            from mlx_lm import load, generate
        except ImportError as exc:  # pragma: no cover
            raise ImportError("mlx-lm not installed. Run: pip install mlx-lm") from exc

        self.config = config
        self.n_ctx = config.llm.n_ctx
        self.default_max_tokens = config.llm.max_tokens
        self.model, self.tokenizer = load(config.llm.model_path or "mlx-community/Llama-3.2-3B-Instruct-4bit")
        self._generate = generate

    def chat(self, messages: list[Message], **kwargs: Any) -> LLMResponse:
        messages = self.fit_messages(messages, reserve=kwargs.get("max_tokens", self.config.llm.max_tokens))
        prompt = self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        text = self._generate(
            self.model, self.tokenizer, prompt=prompt, verbose=False,
            max_tokens=kwargs.get("max_tokens", self.config.llm.max_tokens),
        )
        return LLMResponse(text=strip_thinking(text), model="mlx")


def create_llm(config) -> BaseLLM:
    provider = config.llm.provider.lower()
    if provider == "mock":
        return MockLLM()
    if provider == "llama-cpp":
        return LlamaCppLLM(config)
    if provider == "mlx":
        return MLXLLM(config)
    raise ValueError(f"Unknown LLM provider: {provider}")
