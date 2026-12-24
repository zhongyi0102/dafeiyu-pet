# -*- coding: utf-8 -*-
"""recall_router.py — 双时间线有效事实格式化与检索路由器（零 Qt）。

- 将 `FactLedger.query_active_facts()` 输出格式化为紧凑 YAML 文本段，供末尾
  `<runtime_context>` 与 `recall_memory` 工具使用；
- 支持 `BITEMPORAL_MEMORY=0` 一键秒切回旧记忆检索。
"""
from __future__ import annotations

import os
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Sequence

from petcore.memory.fact_ledger import FactLedger


def is_bitemporal_memory_enabled() -> bool:
    """是否启用双时间线事实账本检索（默认开启；BITEMPORAL_MEMORY=0 切回旧检索）。"""
    raw = str(os.environ.get("BITEMPORAL_MEMORY", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


_SELF_ENTITIES = frozenset({"pet", "self", "assistant", "bot", "桌宠", "大肥鱼", "你", "ai"})


def _entity_label(ent: str) -> str:
    e = (ent or "user").strip().lower()
    if e in _SELF_ENTITIES:
        return "【关于你自己】"
    if e == "user":
        return "【关于用户】"
    return ""


def format_active_facts_yaml(
    facts: Sequence[Dict[str, Any]],
    *,
    max_chars: int = 800,
    labeled: bool = False,
) -> str:
    """将当前有效事实按 entity 分组格式化为紧凑 YAML 文本段。

    labeled=True 时为用户/桌宠自身两类分组前加【关于用户】/【关于你自己】标签（旧条目默认归用户）。
    """
    if not facts:
        return ""
    grouped: "OrderedDict[str, List[tuple[str, str]]]" = OrderedDict()
    for f in facts:
        ent = str(f.get("entity") or "user").strip()
        att = str(f.get("attr") or "").strip()
        val = str(f.get("value") or "").strip()
        if not att or not val:
            continue
        grouped.setdefault(ent, []).append((att, val))

    lines: List[str] = []
    total = 0
    for ent, pairs in grouped.items():
        header = f"{ent}:"
        if total + len(header) + 1 > max_chars:
            break
        if labeled:
            tag = _entity_label(ent)
            if tag and tag not in lines:
                lines.append(tag)
                total += len(tag) + 1
        lines.append(header)
        total += len(header) + 1
        for att, val in pairs:
            row = f"  {att}: {val}"
            if total + len(row) + 1 > max_chars:
                return "\n".join(lines)
            lines.append(row)
            total += len(row) + 1
    return "\n".join(lines)


class RecallRouter:
    """统一事实检索路由器：优先双时间线账本，支持 `BITEMPORAL_MEMORY=0` 秒切旧检索。"""

    def __init__(
        self,
        ledger: FactLedger | None,
        *,
        legacy_recall: Callable[[str], str] | None = None,
    ) -> None:
        self.ledger = ledger
        self._legacy_recall = legacy_recall

    def build_runtime_facts_block(self, query: str = "", *, limit: int = 20) -> str:
        """供 `<runtime_context>` 注入的紧凑有效事实段。"""
        if not is_bitemporal_memory_enabled() or self.ledger is None:
            return self._legacy_recall(query) if self._legacy_recall else ""
        facts = self.ledger.query_active_facts(limit=limit)
        if facts:
            return format_active_facts_yaml(facts, labeled=True)
        return self._legacy_recall(query) if self._legacy_recall else ""

    def recall_for_tool(self, query: str, *, limit: int = 12) -> str:
        """供 `recall_memory` 工具调用的检索入口。"""
        if not is_bitemporal_memory_enabled() or self.ledger is None:
            return self._legacy_recall(query) if self._legacy_recall else ""
        q = (query or "").strip()
        matched = self.ledger.query_active_facts(query=q, limit=limit) if q else []
        if not matched:
            matched = self.ledger.query_active_facts(limit=limit)
        if matched:
            return format_active_facts_yaml(matched)
        return self._legacy_recall(query) if self._legacy_recall else ""
