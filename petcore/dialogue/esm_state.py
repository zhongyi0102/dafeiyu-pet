# -*- coding: utf-8 -*-
"""esm_state.py — 内存驻留 ESM 情感状态机（零 Qt）。

核心维度：
  - valence   ∈ [-1.0, 1.0]  情绪正负向（默认 0.2）
  - arousal   ∈ [ 0.0, 1.0]  唤醒度/活力（默认 0.4）
  - affection ∈ [ 0.0, 1.0]  亲密度（默认 0.5）
  - fatigue   ∈ [ 0.0, 1.0]  疲惫度（默认 0.15）

演化规则：
  1. 距上次互动时长的半衰期自然衰减（向平静基线回归）；
  2. 指数平滑更新：`next = 0.7 * curr + 0.3 * delta`；
  3. 每 60s 或状态跳变（|diff| >= 0.2）异步落盘，零阻塞主对话；
  4. 输出 1 行极短标签注入 `<runtime_context>`。
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from typing import Any, Callable, Dict

_BASELINE = {
    "valence": 0.20,
    "arousal": 0.40,
    "affection": 0.50,
    "fatigue": 0.15,
}
_HALFLIFE_HOURS = {
    "valence": 4.0,
    "arousal": 2.0,
    "affection": 72.0,
    "fatigue": 3.0,
}
_BOUNDS = {
    "valence": (-1.0, 1.0),
    "arousal": (0.0, 1.0),
    "affection": (0.0, 1.0),
    "fatigue": (0.0, 1.0),
}


def _clamp(name: str, val: float) -> float:
    lo, hi = _BOUNDS[name]
    return max(lo, min(hi, float(val)))


class ESMStateMachine:
    """线程安全、内存驻留的轻量情感状态机。"""

    def __init__(
        self,
        persist_path: str = "",
        *,
        persist_interval_sec: float = 60.0,
        jump_threshold: float = 0.20,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.persist_path = os.path.abspath(persist_path) if persist_path else ""
        self.persist_interval_sec = max(0.05, float(persist_interval_sec))
        self.jump_threshold = max(0.01, float(jump_threshold))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self.state: Dict[str, float] = dict(_BASELINE)
        self.last_interaction_ts: float = self._clock()
        self._last_persist_ts: float = 0.0
        self._dirty = False
        self._load_if_exists()

    def _load_if_exists(self) -> None:
        if not self.persist_path or not os.path.isfile(self.persist_path):
            return
        try:
            with open(self.persist_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in _BASELINE:
                    if k in data:
                        self.state[k] = _clamp(k, float(data[k]))
                if "last_interaction_ts" in data:
                    self.last_interaction_ts = float(data["last_interaction_ts"])
        except Exception:
            pass

    def apply_decay(self, now_ts: float | None = None) -> Dict[str, float]:
        """按距上次互动时长做半衰期自然衰减（向基线平滑回归）。"""
        now = self._clock() if now_ts is None else float(now_ts)
        with self._lock:
            elapsed_h = max(0.0, (now - self.last_interaction_ts) / 3600.0)
            if elapsed_h > 0.0:
                for k, base in _BASELINE.items():
                    hl = _HALFLIFE_HOURS[k]
                    factor = math.pow(0.5, elapsed_h / hl)
                    self.state[k] = _clamp(k, base + (self.state[k] - base) * factor)
                self.last_interaction_ts = now
            return dict(self.state)

    def update(
        self,
        *,
        valence: float | None = None,
        arousal: float | None = None,
        affection: float | None = None,
        fatigue: float | None = None,
        now_ts: float | None = None,
    ) -> Dict[str, float]:
        """先衰减再按 `next = 0.7 * curr + 0.3 * delta` 指数平滑更新，按需异步落盘。"""
        now = self._clock() if now_ts is None else float(now_ts)
        self.apply_decay(now_ts=now)
        inputs = {
            "valence": valence,
            "arousal": arousal,
            "affection": affection,
            "fatigue": fatigue,
        }
        max_jump = 0.0
        should_persist = False
        snapshot: Dict[str, Any] = {}

        with self._lock:
            for k, delta in inputs.items():
                if delta is None:
                    continue
                curr = self.state[k]
                nxt = _clamp(k, 0.7 * curr + 0.3 * float(delta))
                max_jump = max(max_jump, abs(nxt - curr))
                self.state[k] = nxt
            self.last_interaction_ts = now
            self._dirty = True
            elapsed_save = now - self._last_persist_ts
            if self.persist_path and (max_jump >= self.jump_threshold or elapsed_save >= self.persist_interval_sec):
                self._last_persist_ts = now
                self._dirty = False
                should_persist = True
                snapshot = dict(self.state)
                snapshot["last_interaction_ts"] = self.last_interaction_ts
            out = dict(self.state)

        if should_persist:
            th = threading.Thread(target=self._write_snapshot, args=(snapshot,), daemon=True)
            th.start()
        return out

    def flush_now(self) -> bool:
        """同步落盘当前状态（供测试或退出收尾使用）。"""
        if not self.persist_path:
            return False
        with self._lock:
            snapshot = dict(self.state)
            snapshot["last_interaction_ts"] = self.last_interaction_ts
            self._last_persist_ts = self._clock()
            self._dirty = False
        return self._write_snapshot(snapshot)

    def _write_snapshot(self, snapshot: Dict[str, Any]) -> bool:
        try:
            parent = os.path.dirname(self.persist_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = self.persist_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.persist_path)
            return True
        except Exception:
            return False

    def format_runtime_tag(self) -> str:
        """输出 1 行极短标签注入 `<runtime_context>`。"""
        with self._lock:
            v = self.state["valence"]
            a = self.state["arousal"]
            aff = self.state["affection"]
            fat = self.state["fatigue"]
        mood = "warm" if v >= 0.35 else ("down" if v <= -0.2 else "steady")
        energy = "lively" if a >= 0.65 else ("quiet" if a <= 0.25 else "calm")
        close = "high" if aff >= 0.7 else ("low" if aff <= 0.25 else "mid")
        tired = "high" if fat >= 0.65 else ("low" if fat <= 0.3 else "mid")
        return f"[ESM: mood={mood} energy={energy} closeness={close} fatigue={tired}]"
