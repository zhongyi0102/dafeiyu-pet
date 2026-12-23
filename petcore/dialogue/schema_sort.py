# -*- coding: utf-8 -*-
"""schema_sort.py — 工具 Schema 与系统前缀的确定性排序与指纹计算（零 Qt）。

确保 tools 定义与 system 前缀在字节级 100% 稳定，避免因 dict 键序或列表顺序漂移
击穿 LLM Prompt Prefix Cache。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, List


def _deep_sort(obj: Any) -> Any:
    """递归对 dict 按键字典序排序，保留 list 内既有顺序（仅对内部对象递归排序）。"""
    if isinstance(obj, dict):
        return {k: _deep_sort(obj[k]) for k in sorted(obj.keys(), key=str)}
    if isinstance(obj, (list, tuple)):
        return [_deep_sort(item) for item in obj]
    return obj


def _tool_sort_key(schema: Any) -> str:
    """提取工具名称作为主排序键（兼容 OpenAI function schema 与扁平 schema）。"""
    if isinstance(schema, dict):
        fn = schema.get("function")
        if isinstance(fn, dict) and fn.get("name"):
            return str(fn["name"])
        if schema.get("name"):
            return str(schema["name"])
    return str(schema)


def sort_tool_schemas(tools: Iterable[Any] | None) -> List[Any]:
    """对工具 schema 列表按工具名字典序排序，并对每个 schema 内部键递归排序。"""
    if not tools:
        return []
    normalized = [_deep_sort(item) for item in tools]
    normalized.sort(key=_tool_sort_key)
    return normalized


def canonical_json(obj: Any) -> str:
    """输出字节级稳定的紧凑 JSON 字符串（键有序、无多余空格）。"""
    return json.dumps(
        _deep_sort(obj),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def prefix_fingerprint(system_text: str, tools: Iterable[Any] | None = None) -> str:
    """计算 (system_text, sorted_tools) 的 SHA-256 十六进制指纹（前 16 位）。"""
    payload = {
        "system": str(system_text or ""),
        "tools": sort_tool_schemas(tools),
    }
    raw = canonical_json(payload).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]
