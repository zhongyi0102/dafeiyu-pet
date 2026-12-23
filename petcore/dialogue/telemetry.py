# -*- coding: utf-8 -*-
"""telemetry.py — Deep Dialogue V2 轻量结构化可观测性（零 Qt）。

记录每轮：
  - `ttft_ms`: 首字延迟（毫秒）
  - `cached_tokens` / `prompt_tokens` / `cache_hit_ratio`: 前缀缓存命中率
  - `tool_calls`: 工具调用明细（名称/源/耗时/是否熔断）
  - `esm_tag`: 当轮情感标签
写入结构化 JSONL 日志并提供内存滚动统计。
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Sequence


@dataclass
class TurnTelemetry:
    """单轮对话可观测性记录。"""
    ts: float
    mode: str = "text"
    ttft_ms: float = 0.0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    cache_hit_ratio: float = 0.0
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    esm_tag: str = ""
    steps_used: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_cache_hit_ratio(prompt_tokens: int, cached_tokens: int) -> float:
    p = max(0, int(prompt_tokens or 0))
    c = max(0, int(cached_tokens or 0))
    if p <= 0:
        return 0.0
    return round(min(1.0, c / float(p)), 4)


class DialogueTelemetry:
    """线程安全的对话指标采集器与 JSONL 日志记录器。"""

    def __init__(self, log_path: str = "", *, max_memory_records: int = 200) -> None:
        self.log_path = os.path.abspath(log_path) if log_path else ""
        self._max_records = max(10, int(max_memory_records))
        self._lock = threading.Lock()
        self._records: List[TurnTelemetry] = []

    def record_turn(
        self,
        *,
        mode: str = "text",
        ttft_ms: float = 0.0,
        usage: Dict[str, Any] | None = None,
        tool_calls: Sequence[Dict[str, Any]] | None = None,
        esm_tag: str = "",
        steps_used: int = 1,
        now_ts: float | None = None,
    ) -> TurnTelemetry:
        u = usage or {}
        prompt_toks = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        cached_toks = int(u.get("cached_tokens") or u.get("cache_read_tokens") or 0)
        rec = TurnTelemetry(
            ts=float(time.time() if now_ts is None else now_ts),
            mode="voice" if mode == "voice" else "text",
            ttft_ms=round(max(0.0, float(ttft_ms or 0.0)), 1),
            prompt_tokens=prompt_toks,
            cached_tokens=cached_toks,
            cache_hit_ratio=compute_cache_hit_ratio(prompt_toks, cached_toks),
            tool_calls=[dict(tc) for tc in (tool_calls or ())],
            esm_tag=(esm_tag or "").strip(),
            steps_used=max(1, int(steps_used or 1)),
        )
        with self._lock:
            self._records.append(rec)
            if len(self._records) > self._max_records:
                self._records = self._records[-self._max_records:]
        self._append_jsonl(rec)
        return rec

    def _append_jsonl(self, rec: TurnTelemetry) -> None:
        if not self.log_path:
            return
        try:
            parent = os.path.dirname(self.log_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            line = json.dumps(rec.to_dict(), ensure_ascii=False) + "\n"
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            return [r.to_dict() for r in self._records[-max(1, int(limit)):]]

    def summary_stats(self) -> Dict[str, Any]:
        with self._lock:
            recs = list(self._records)
        if not recs:
            return {
                "total_turns": 0,
                "avg_ttft_ms": 0.0,
                "avg_cache_hit_ratio": 0.0,
                "tool_call_count": 0,
                "circuit_open_count": 0,
            }
        n = len(recs)
        avg_ttft = round(sum(r.ttft_ms for r in recs) / n, 1)
        avg_hit = round(sum(r.cache_hit_ratio for r in recs) / n, 4)
        tc_count = sum(len(r.tool_calls) for r in recs)
        cb_count = sum(
            1 for r in recs for tc in r.tool_calls if tc.get("circuit_open")
        )
        return {
            "total_turns": n,
            "avg_ttft_ms": avg_ttft,
            "avg_cache_hit_ratio": avg_hit,
            "tool_call_count": tc_count,
            "circuit_open_count": cb_count,
        }
