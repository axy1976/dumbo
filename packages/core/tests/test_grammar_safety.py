"""Schemas reach llama.cpp's grammar converter, which can SIGSEGV the whole process.

Measured during P2: a ``maxLength`` of 400 on one string made llama.cpp print
"grammar recursion depth limit exceeded (max 256)" and then crash (exit 139). The sidecar
would have died the moment a tool with such a schema was offered to the planner.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from dumbo.llm import grammar_safe_schema


def test_length_and_pattern_bounds_never_reach_the_grammar():
    out = grammar_safe_schema({"type": "object", "properties": {
        "s": {"type": "string", "maxLength": 400, "minLength": 1, "pattern": "^a+$", "format": "uri"},
        "l": {"type": "array", "items": {"type": "string", "maxLength": 9999}, "maxItems": 5000},
    }, "required": ["s"], "description": "x", "title": "y"})
    assert out == {"type": "object", "properties": {"s": {"type": "string"},
                                                    "l": {"type": "array", "items": {"type": "string"}}},
                   "required": ["s"]}


def test_structure_is_kept():
    schema = {"anyOf": [{"type": "object", "properties": {"tool": {"const": "a"}, "args": {
        "type": "object", "properties": {"mode": {"enum": ["up", "down"]}, "n": {"type": "integer", "minimum": 0, "maximum": 100}},
        "required": ["mode"], "additionalProperties": False}}, "required": ["tool", "args"]}]}
    assert grammar_safe_schema(schema) == schema


def test_hostile_schemas_are_bounded():
    deep: dict = {"type": "string"}
    for _ in range(30):
        deep = {"type": "object", "properties": {"a": deep}}
    assert "string" not in str(grammar_safe_schema(deep))  # cut off, replaced by "anything"

    wide = {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(100)}, "required": [f"p{i}" for i in range(100)]}
    out = grammar_safe_schema(wide)
    assert len(out["properties"]) == 16 and set(out["required"]) <= set(out["properties"])

    assert len(grammar_safe_schema({"anyOf": [{"type": "string"}] * 500})["anyOf"]) == 24
    assert "enum" not in grammar_safe_schema({"enum": list(range(1000))})
    assert "maximum" not in grammar_safe_schema({"type": "integer", "maximum": 10**15})
    assert grammar_safe_schema("not a schema") == {} and grammar_safe_schema(None) == {}


def _find_model() -> str | None:
    from dumbo.config import resolve_model_path
    return resolve_model_path()


MODEL = _find_model()  # resolved at import, before the per-test fixture sandboxes HOME


@pytest.mark.skipif(not MODEL, reason="needs a local .gguf model")
def test_a_huge_max_length_no_longer_kills_the_process():
    """Run in a subprocess: the failure mode under test is a segfault, which pytest can't catch."""
    code = textwrap.dedent("""
        import json
        from dumbo.config import DumboConfig
        from dumbo.llm import create_llm
        llm = create_llm(DumboConfig())
        schema = {"type": "object", "properties": {"path": {"type": "string", "maxLength": 400}},
                  "required": ["path"], "additionalProperties": False}
        out = llm.generate_json([{"role": "user", "content": "Give me the path /tmp/a.txt as JSON"}], schema, max_tokens=40)
        print("RESULT", json.dumps(out))
    """)
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "DUMBO_MODEL_PATH": MODEL or ""}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=240, env=env,
                       cwd=Path(__file__).resolve().parents[1])
    assert r.returncode == 0, f"exit {r.returncode}: {r.stderr[-300:]}"
    assert "RESULT" in r.stdout
