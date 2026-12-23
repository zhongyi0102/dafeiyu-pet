# -*- coding: utf-8 -*-
"""fact_extractor.py — 后台异步防抖事实抽取与冲突消解（零 Qt）。

机制：
  - `enqueue_turn(user_text, assistant_text)` 零阻塞入队；
  - 停顿 `debounce_sec`（默认 3.0s）或累计满 `batch_turns`（默认 3 轮）自动触发后台批处理；
  - 内置确定性轻量规则抽取 + 支持注入可选便宜模型抽取器 `llm_extractor(turns)`；
  - 抽取结果直接通过 `FactLedger.upsert_fact()` 事务落盘并自动消解冲突。
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Any, Callable, Dict, List, Sequence

from petcore.memory.fact_ledger import FactLedger

_log = logging.getLogger(__name__)

_RULE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("user", "city", re.compile(r"(?:我现在住|我住在|我搬到|我在|常驻|坐标)[\s：:]*([\u4e00-\u9fa5]{2,8}?)(?:市|了|这边|附近|[，。！？\s]|$)")),
    ("user", "nickname", re.compile(r"(?:以后叫我|你可以叫我|叫我|我叫)[\s：:]*([\u4e00-\u9fa5A-Za-z0-9_]{1,12}?)(?:就好|吧|呀|哦|[，。！？\s]|$)")),
    ("user", "favorite_food", re.compile(r"(?:我最喜欢吃|我喜欢吃|我爱吃)[\s：:]*([\u4e00-\u9fa5A-Za-z0-9]{1,14}?)(?:了|呀|呢|[，。！？\s]|$)")),
    ("user", "dislike", re.compile(r"(?:我不吃|我讨厌吃|我讨厌|我过敏)[\s：:]*([\u4e00-\u9fa5A-Za-z0-9]{1,14}?)(?:了|呀|呢|[，。！？\s]|$)")),
    ("user", "occupation", re.compile(r"(?:我的工作是|我是做|我是一名)[\s：:]*([\u4e00-\u9fa5A-Za-z0-9]{2,16}?)(?:的|工作|[，。！？\s]|$)")),
)


def extract_facts_by_rules(turns: Sequence[Dict[str, str]]) -> List[Dict[str, Any]]:
    """从对话轮次中做零延迟、零网络轻量规则抽取。"""
    found: List[Dict[str, Any]] = []
    for turn in turns or ():
        text = str(turn.get("user") or "").strip()
        if not text:
            continue
        for entity, attr, pat in _RULE_PATTERNS:
            m = pat.search(text)
            if m:
                val = (m.group(1) or "").strip()
                if val:
                    found.append({
                        "entity": entity,
                        "attr": attr,
                        "value": val,
                        "confidence": 0.85,
                        "source": "rule_extractor",
                    })
    return found


class AsyncFactExtractor:
    """后台异步防抖事实抽取队列（停顿 3s 或满 3 轮触发，绝不阻塞主对话）。"""

    def __init__(
        self,
        ledger: FactLedger,
        *,
        debounce_sec: float = 3.0,
        batch_turns: int = 3,
        llm_extractor: Callable[[Sequence[Dict[str, str]]], Sequence[Dict[str, Any]]] | None = None,
    ) -> None:
        self.ledger = ledger
        self.debounce_sec = max(0.02, float(debounce_sec))
        self.batch_turns = max(1, int(batch_turns))
        self._llm_extractor = llm_extractor
        self._lock = threading.Lock()
        self._pending: List[Dict[str, str]] = []
        self._timer: threading.Timer | None = None
        self._closed = False
        self.flush_count = 0

    def enqueue_turn(self, user_text: str, assistant_text: str = "") -> None:
        """零阻塞入队一轮对话；达到轮次阈值立刻异步派发，否则重置防抖定时器。"""
        u = (user_text or "").strip()
        if not u:
            return
        should_spawn = False
        batch: List[Dict[str, str]] = []
        with self._lock:
            if self._closed:
                return
            self._pending.append({"user": u, "assistant": (assistant_text or "").strip()})
            if len(self._pending) >= self.batch_turns:
                self._cancel_timer_locked()
                batch = list(self._pending)
                self._pending.clear()
                should_spawn = True
            else:
                self._cancel_timer_locked()
                t = threading.Timer(self.debounce_sec, self._on_debounce_fire)
                t.daemon = True
                self._timer = t
                t.start()
        if should_spawn:
            th = threading.Thread(target=self._process_batch, args=(batch,), daemon=True)
            th.start()

    def _on_debounce_fire(self) -> None:
        batch: List[Dict[str, str]] = []
        with self._lock:
            self._timer = None
            if not self._pending:
                return
            batch = list(self._pending)
            self._pending.clear()
        self._process_batch(batch)

    def _process_batch(self, batch: Sequence[Dict[str, str]]) -> int:
        written = 0
        try:
            facts = extract_facts_by_rules(batch)
            if self._llm_extractor is not None:
                try:
                    extra = list(self._llm_extractor(batch) or ())
                    facts.extend(extra)
                except Exception as ex:
                    _log.warning("[FactExtractor] 模型抽取失败，已保留规则结果: %s", ex)
            for item in facts:
                row_id = self.ledger.upsert_fact(
                    str(item.get("entity") or "user"),
                    str(item.get("attr") or ""),
                    str(item.get("value") or ""),
                    confidence=float(item.get("confidence", 0.85)),
                    source=str(item.get("source") or "extractor"),
                )
                if row_id > 0:
                    written += 1
            with self._lock:
                self.flush_count += 1
        except Exception as ex:
            _log.warning("[FactExtractor] 批处理落盘异常: %s", ex)
        return written

    def flush(self) -> int:
        """同步刷出当前队列中尚未处理的轮次（供测试或退出收尾用）。"""
        with self._lock:
            self._cancel_timer_locked()
            batch = list(self._pending)
            self._pending.clear()
        if not batch:
            return 0
        return self._process_batch(batch)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cancel_timer_locked()
            self._pending.clear()

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            try:
                self._timer.cancel()
            except Exception:
                pass
            self._timer = None
