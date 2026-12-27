# -*- coding: utf-8 -*-
"""有界安全公式求值器（纯逻辑，零 Qt / 零项目内依赖）。

使用 ``ast.parse(..., mode="eval")`` + 白名单节点求值，绝不调用 eval/exec/compile。
任何非法语法、未知变量、除零、溢出、非有限值均安全返回 ``None``，绝不抛异常。
"""
from __future__ import annotations

import ast
import math
import re

MAX_EXPR_LEN = 256
MAX_NODES = 128
MAX_DEPTH = 16
MAX_ABS_EXP = 64.0
MAX_ABS_VALUE = 1e15

_CONSTANTS = {"pi": math.pi, "e": math.e}
_IF_ALIAS = "dfy_if"
_ALLOWED_FUNCS = frozenset(
    {"abs", "min", "max", "round", "floor", "ceil", "clamp", "sqrt", "pow", "if", _IF_ALIAS}
)
_BIN_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Mod: lambda a, b: a % b,
    ast.BitXor: lambda a, b: _safe_pow(a, b),
    ast.Pow: lambda a, b: _safe_pow(a, b),
}
_CMP_OPS = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
}
_UNARY_OPS = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
}


class _FormulaError(Exception):
    """内部求值异常，统一由 eval_formula 捕获转为 None。"""


def _check_finite(value: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise _FormulaError("non-numeric")
    out = float(value)
    if not math.isfinite(out) or abs(out) > MAX_ABS_VALUE:
        raise _FormulaError("non-finite")
    return out


def _safe_pow(base: float, exp: float) -> float:
    base = _check_finite(base)
    exp = _check_finite(exp)
    if abs(exp) > MAX_ABS_EXP:
        raise _FormulaError("exponent too large")
    if base < 0 and not float(exp).is_integer():
        raise _FormulaError("complex result")
    try:
        return _check_finite(math.pow(base, exp))
    except (OverflowError, ValueError) as exc:
        raise _FormulaError("pow failed") from exc


def _fn_round(args: list[float]) -> float:
    if len(args) == 1:
        return float(round(args[0]))
    if len(args) == 2:
        digits = args[1]
        if not float(digits).is_integer() or abs(digits) > 10:
            raise _FormulaError("bad digits")
        return float(round(args[0], int(digits)))
    raise _FormulaError("round arity")


def _fn_clamp(args: list[float]) -> float:
    if len(args) != 3:
        raise _FormulaError("clamp arity")
    lo, hi = args[1], args[2]
    if lo > hi:
        lo, hi = hi, lo
    return min(max(args[0], lo), hi)


def _fn_min(args: list[float]) -> float:
    if not args:
        raise _FormulaError("min arity")
    return min(args)


def _fn_max(args: list[float]) -> float:
    if not args:
        raise _FormulaError("max arity")
    return max(args)


def _fn_abs(args: list[float]) -> float:
    if len(args) != 1:
        raise _FormulaError("abs arity")
    return abs(args[0])


def _fn_floor(args: list[float]) -> float:
    if len(args) != 1:
        raise _FormulaError("floor arity")
    return float(math.floor(args[0]))


def _fn_ceil(args: list[float]) -> float:
    if len(args) != 1:
        raise _FormulaError("ceil arity")
    return float(math.ceil(args[0]))


def _fn_sqrt(args: list[float]) -> float:
    if len(args) != 1 or args[0] < 0:
        raise _FormulaError("sqrt domain")
    return math.sqrt(args[0])


def _fn_pow(args: list[float]) -> float:
    if len(args) != 2:
        raise _FormulaError("pow arity")
    return _safe_pow(args[0], args[1])


_FUNCS = {
    "abs": _fn_abs,
    "min": _fn_min,
    "max": _fn_max,
    "round": _fn_round,
    "floor": _fn_floor,
    "ceil": _fn_ceil,
    "clamp": _fn_clamp,
    "sqrt": _fn_sqrt,
    "pow": _fn_pow,
}


def _valid_name(name: str) -> bool:
    return bool(name) and name.isidentifier() and not name.startswith("_") and "__" not in name


class _Evaluator:
    def __init__(self, env: dict[str, float]):
        self.env: dict[str, float] = {}
        for key, val in (env or {}).items():
            if not isinstance(key, str) or not _valid_name(key):
                continue
            try:
                self.env[key] = _check_finite(val)
            except _FormulaError:
                continue

    def evaluate(self, node: ast.AST, depth: int = 0) -> float:
        if depth > MAX_DEPTH:
            raise _FormulaError("depth")
        if isinstance(node, ast.Expression):
            return self.evaluate(node.body, depth + 1)
        if isinstance(node, ast.Constant):
            return _check_finite(node.value)
        if isinstance(node, ast.Name):
            return self._eval_name(node.id)
        if isinstance(node, ast.BinOp):
            fn = _BIN_OPS.get(type(node.op))
            if fn is None:
                raise _FormulaError("binop")
            return _check_finite(fn(self.evaluate(node.left, depth + 1), self.evaluate(node.right, depth + 1)))
        if isinstance(node, ast.UnaryOp):
            fn = _UNARY_OPS.get(type(node.op))
            if fn is None:
                raise _FormulaError("unary")
            return _check_finite(fn(self.evaluate(node.operand, depth + 1)))
        if isinstance(node, ast.Compare):
            left = self.evaluate(node.left, depth + 1)
            result = True
            for op, comp in zip(node.ops, node.comparators):
                cmp_fn = _CMP_OPS.get(type(op))
                if cmp_fn is None:
                    raise _FormulaError("cmp")
                right = self.evaluate(comp, depth + 1)
                if not cmp_fn(left, right):
                    result = False
                    break
                left = right
            return 1.0 if result else 0.0
        if isinstance(node, ast.Call):
            return self._eval_call(node, depth)
        raise _FormulaError("disallowed node")

    def _eval_name(self, name: str) -> float:
        if not _valid_name(name):
            raise _FormulaError("bad name")
        if name in self.env:
            return self.env[name]
        if name in _CONSTANTS:
            return _CONSTANTS[name]
        raise _FormulaError("unknown name")

    def _eval_call(self, node: ast.Call, depth: int) -> float:
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise _FormulaError("call target")
        fname = node.func.id
        if fname not in _ALLOWED_FUNCS or not _valid_name(fname):
            raise _FormulaError("unknown func")
        if fname in ("if", _IF_ALIAS):
            if len(node.args) != 3:
                raise _FormulaError("if arity")
            cond = self.evaluate(node.args[0], depth + 1)
            branch = node.args[1] if cond != 0.0 else node.args[2]
            return _check_finite(self.evaluate(branch, depth + 1))
        args = [self.evaluate(arg, depth + 1) for arg in node.args]
        return _check_finite(_FUNCS[fname](args))


def _count_nodes(tree: ast.AST) -> int:
    return sum(1 for _ in ast.walk(tree))


def _paren_depth_ok(text: str) -> bool:
    depth = 0
    for ch in text:
        if ch in "([{":
            depth += 1
            if depth > MAX_DEPTH:
                return False
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def eval_formula(expr: str, env: dict[str, float]) -> float | None:
    """安全求值表达式；失败一律返回 None。"""
    try:
        if not isinstance(expr, str):
            return None
        text = expr.strip()
        if not text or len(text) > MAX_EXPR_LEN or not _paren_depth_ok(text):
            return None
        text = re.sub(r"\bif\s*\(", _IF_ALIAS + "(", text)
        tree = ast.parse(text, mode="eval")
        if _count_nodes(tree) > MAX_NODES:
            return None
        value = _Evaluator(env).evaluate(tree)
        return _check_finite(value)
    except (_FormulaError, SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError, RecursionError, MemoryError):
        return None


def evaluate_calc_map(data: dict, calc: dict) -> dict[str, float]:
    """按书写顺序求值派生字段，后项可引用前项；失败字段跳过。"""
    env: dict[str, float] = {}
    if isinstance(data, dict):
        for key, val in data.items():
            if not isinstance(key, str) or not _valid_name(key):
                continue
            try:
                env[key] = _check_finite(val)
            except _FormulaError:
                continue
    derived: dict[str, float] = {}
    if not isinstance(calc, dict):
        return derived
    for key, expr in calc.items():
        if not isinstance(key, str) or not _valid_name(key):
            continue
        value = eval_formula(expr if isinstance(expr, str) else str(expr), env)
        if value is None:
            continue
        env[key] = value
        derived[key] = value
    return derived


def format_metric_value(val: float | None, *, digits: int = 0, prefix: str = "", suffix: str = "") -> str:
    """千分位格式化；None / 非有限值显示为 '—'。"""
    try:
        if val is None or isinstance(val, bool):
            return "—"
        num = float(val)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(num):
        return "—"
    try:
        d = max(0, min(6, int(digits)))
    except (TypeError, ValueError):
        d = 0
    text = f"{num:,.{d}f}"
    return f"{prefix}{text}{suffix}"
