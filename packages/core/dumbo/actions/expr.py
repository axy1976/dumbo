"""A tiny, safe expression language for policy conditions.

Policy rules are written by people (and may one day be edited by a UI), so a condition
must never be able to do anything but *compare values*. The previous engine used
``eval(condition, {"__builtins__": {}}, ctx)`` — which is **not** a sandbox: attribute
walks such as ``().__class__.__base__.__subclasses__()`` escape it.

Here a condition is parsed with :mod:`ast` and only a whitelist of node types is accepted:

    and / or / not,  == != < <= > >= in "not in",
    string / number / bool / None constants,  list / tuple / set of constants,
    names from a fixed set of variables,
    ``params['key']`` (a constant key, missing -> None),
    calls to a handful of pure helper functions (``startswith`` ...).

Everything else — attribute access, other calls, comprehensions, lambdas, f-strings,
arithmetic, walrus — is rejected **when the policy loads**, not silently at run time.
Unknown variable names are rejected too, so a typo in a ``deny`` rule can't turn into a
rule that quietly never matches.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Callable

MAX_LENGTH = 600
MAX_NODES = 80


class ExpressionError(ValueError):
    """The condition is not a valid, safe policy expression."""


def _startswith(value: Any, prefix: Any) -> bool:
    return isinstance(value, str) and isinstance(prefix, str) and value.startswith(prefix)


def _endswith(value: Any, suffix: Any) -> bool:
    return isinstance(value, str) and isinstance(suffix, str) and value.endswith(suffix)


def _contains(value: Any, part: Any) -> bool:
    return isinstance(value, str) and isinstance(part, str) and part in value


def _contains_any(value: Any, parts: Any) -> bool:
    return isinstance(value, str) and isinstance(parts, (list, tuple)) and any(
        isinstance(p, str) and p in value for p in parts)


def _endswith_any(value: Any, suffixes: Any) -> bool:
    return isinstance(value, str) and isinstance(suffixes, (list, tuple)) and any(
        isinstance(x, str) and value.endswith(x) for x in suffixes)


def _lower(value: Any) -> Any:
    return value.lower() if isinstance(value, str) else value


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "startswith": _startswith,
    "endswith": _endswith,
    "contains": _contains,
    "contains_any": _contains_any,
    "endswith_any": _endswith_any,
    "lower": _lower,
}

_ALLOWED_CMP = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn)


@dataclass(frozen=True)
class Expression:
    source: str
    tree: ast.Expression

    def evaluate(self, variables: dict[str, Any]) -> bool:
        return bool(_eval(self.tree.body, variables))


def compile_expression(source: str, allowed_names: set[str] | frozenset[str]) -> Expression:
    """Parse and validate ``source``; raises :class:`ExpressionError` if it is not safe."""
    if not isinstance(source, str) or not source.strip():
        raise ExpressionError("empty condition")
    if len(source) > MAX_LENGTH:
        raise ExpressionError(f"condition longer than {MAX_LENGTH} characters")
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"syntax error: {exc.msg}") from None

    count = 0
    for node in ast.walk(tree):
        count += 1
        if count > MAX_NODES:
            raise ExpressionError("condition is too complex")
        _check_node(node, allowed_names)
    return Expression(source=source.strip(), tree=tree)


def _check_node(node: ast.AST, names: set[str] | frozenset[str]) -> None:
    if isinstance(node, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.Not, ast.UnaryOp,
                         ast.Compare, ast.Load, ast.List, ast.Tuple, ast.Set)):
        if isinstance(node, ast.UnaryOp) and not isinstance(node.op, ast.Not):
            raise ExpressionError("only 'not' is allowed as a unary operator")
        return
    if isinstance(node, _ALLOWED_CMP):
        return
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (str, int, float, bool, type(None))):
            raise ExpressionError(f"constant of type {type(node.value).__name__} is not allowed")
        return
    if isinstance(node, ast.Name):
        if node.id not in names and node.id not in FUNCTIONS:
            raise ExpressionError(f"unknown name '{node.id}'")
        return
    if isinstance(node, ast.Subscript):
        if not (isinstance(node.value, ast.Name) and node.value.id == "params"):
            raise ExpressionError("only params['key'] subscripts are allowed")
        if not (isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)):
            raise ExpressionError("params[...] needs a constant string key")
        return
    if isinstance(node, ast.Call):
        if not (isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS) or node.keywords:
            raise ExpressionError("only the built-in helper functions can be called: "
                                  + ", ".join(sorted(FUNCTIONS)))
        return
    raise ExpressionError(f"'{type(node).__name__}' is not allowed in a condition")


def _eval(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in FUNCTIONS:
            raise ExpressionError(f"function '{node.id}' used as a value")
        return None
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        items = [_eval(e, env) for e in node.elts]
        return items if not isinstance(node, ast.Set) else set(items)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval(v, env) for v in node.values)
        return any(_eval(v, env) for v in node.values)
    if isinstance(node, ast.UnaryOp):  # only 'not' survives validation
        return not _eval(node.operand, env)
    if isinstance(node, ast.Subscript):
        params = env.get("params") or {}
        return params.get(node.slice.value) if isinstance(params, dict) else None  # type: ignore[union-attr]
    if isinstance(node, ast.Call):
        args = [_eval(a, env) for a in node.args]
        return FUNCTIONS[node.func.id](*args)  # type: ignore[union-attr]
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval(comparator, env)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    raise ExpressionError(f"cannot evaluate {type(node).__name__}")  # unreachable after validation


def _compare(op: ast.cmpop, a: Any, b: Any) -> bool:
    if isinstance(op, ast.Eq):
        return a == b
    if isinstance(op, ast.NotEq):
        return a != b
    if isinstance(op, ast.In):
        return a in b if isinstance(b, (list, tuple, set, str)) else False
    if isinstance(op, ast.NotIn):
        return a not in b if isinstance(b, (list, tuple, set, str)) else True
    # ordering comparisons: raise TypeError on mixed types; the policy engine treats that as
    # "rule errored" and fails toward the stricter outcome.
    if isinstance(op, ast.Lt):
        return a < b
    if isinstance(op, ast.LtE):
        return a <= b
    if isinstance(op, ast.Gt):
        return a > b
    return a >= b
