# -*- coding: utf-8 -*-
"""adaptive_pacer.py — 主动能力反馈自适应节流器（纯 Python，零 Qt）。

根据用户对主动触达的反馈动态调节冷却倍率：
  - 被回应 / 被接受：适度升温（倍率 × 0.9，下限 0.6）
  - 被忽略 / 被拒绝：自动降温（倍率 × 1.35，上限 3.0；累计连续忽略次数）

硬红线：``effective_cooldown()`` 返回值永远 >= ``min_hard_sec``（默认 60 秒）。
节流器只影响「冷却时长」，绝不绕过最小冷却、每日上限、静默规则、
全屏/隐私保护与启动保护——那些门禁由调用方 / CapabilityRouter 独立执行。
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from typing import Any

from petcore import json_store

LOG = logging.getLogger(__name__)

MIN_MULTIPLIER = 0.6
MAX_MULTIPLIER = 3.0
DEFAULT_MULTIPLIER = 1.0
ENGAGE_FACTOR = 0.9
IGNORE_FACTOR = 1.35
DEFAULT_MIN_HARD_SEC = 60.0

_STATE_VERSION = 1


def _clamp_multiplier(value: Any) -> float | None:
    """把倍率转换并锁死在 [0.6, 3.0]；非法值返回 None。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    num = min(MAX_MULTIPLIER, max(MIN_MULTIPLIER, num))
    return round(num, 4)


def _safe_non_negative(value: Any, default: float) -> float:
    """转成非负有限浮点数；非法值回落 default。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(num):
        return float(default)
    return max(0.0, num)


def _safe_count(value: Any, default: int = 0) -> int:
    """转成非负整数；非法值回落 default。"""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return max(0, int(default))


def _safe_timestamp(value: Any, default: float = 0.0) -> float:
    """转成有限时间戳；非法值回落 default。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(num):
        return float(default)
    return num


class AdaptivePacer:
    """主动触发冷却倍率的自适应调节器（线程安全，JSON 原子持久化）。"""

    def __init__(self, state_path: str | os.PathLike[str] | None = None) -> None:
        self.state_path = os.fspath(state_path) if state_path else ""
        self._lock = threading.RLock()
        self._multiplier = DEFAULT_MULTIPLIER
        self._consecutive_ignored = 0
        self._engaged_count = 0
        self._accepted_count = 0
        self._ignored_count = 0
        self._rejected_count = 0
        self._updated_at = 0.0
        self._load_from_disk()

    # ── 只读属性 ──────────────────────────────────────────────

    @property
    def cooldown_multiplier(self) -> float:
        """当前冷却倍率，始终位于 [0.6, 3.0]。"""
        with self._lock:
            return self._multiplier

    @property
    def consecutive_ignored(self) -> int:
        """连续被忽略/拒绝的次数（被回应/接受后清零）。"""
        with self._lock:
            return self._consecutive_ignored

    @property
    def consecutive_ignored_count(self) -> int:
        """``consecutive_ignored`` 的别名，便于调用方按 count 命名读取。"""
        return self.consecutive_ignored

    # ── 反馈记录 ──────────────────────────────────────────────

    def _apply_multiplier_locked(self, factor: float) -> float:
        clamped = _clamp_multiplier(self._multiplier * factor)
        if clamped is not None:
            self._multiplier = clamped
        self._updated_at = time.time()
        self._save_locked()
        return self._multiplier

    def record_engaged(self) -> float:
        """用户对主动触达有回应：适度升温（倍率 × 0.9，不低于 0.6）。"""
        with self._lock:
            self._engaged_count += 1
            self._consecutive_ignored = 0
            return self._apply_multiplier_locked(ENGAGE_FACTOR)

    def record_accepted(self) -> float:
        """用户接受了主动建议：适度升温（倍率 × 0.9，不低于 0.6）。"""
        with self._lock:
            self._accepted_count += 1
            self._consecutive_ignored = 0
            return self._apply_multiplier_locked(ENGAGE_FACTOR)

    def record_ignored(self) -> float:
        """主动触达被忽略：自动降温（倍率 × 1.35，不超过 3.0）。"""
        with self._lock:
            self._ignored_count += 1
            self._consecutive_ignored += 1
            return self._apply_multiplier_locked(IGNORE_FACTOR)

    def record_rejected(self) -> float:
        """主动建议被拒绝：自动降温（倍率 × 1.35，不超过 3.0）。"""
        with self._lock:
            self._rejected_count += 1
            self._consecutive_ignored += 1
            return self._apply_multiplier_locked(IGNORE_FACTOR)

    # ── 硬红线护栏 ────────────────────────────────────────────

    def effective_cooldown(
        self,
        base_sec: float,
        *,
        min_hard_sec: float = DEFAULT_MIN_HARD_SEC,
    ) -> float:
        """计算经倍率调节后的冷却时长；返回值永远 >= ``min_hard_sec``。

        只调节冷却时长本身：每日上限、静默规则、全屏/隐私保护、启动保护
        等硬门禁由调用方独立校验，本方法无权也不得放行它们。
        """
        hard = _safe_non_negative(min_hard_sec, DEFAULT_MIN_HARD_SEC)
        base = _safe_non_negative(base_sec, 0.0)
        with self._lock:
            multiplier = self._multiplier
        scaled = base * multiplier
        if not math.isfinite(scaled):
            return float(hard)
        result = max(hard, scaled)
        rounded = round(result, 4)
        if rounded < hard:
            return float(hard)
        return float(rounded)

    # ── 持久化与快照 ──────────────────────────────────────────

    def _snapshot_locked(self) -> dict[str, Any]:
        return {
            "version": _STATE_VERSION,
            "cooldown_multiplier": self._multiplier,
            "consecutive_ignored": self._consecutive_ignored,
            "engaged_count": self._engaged_count,
            "accepted_count": self._accepted_count,
            "ignored_count": self._ignored_count,
            "rejected_count": self._rejected_count,
            "updated_at": self._updated_at,
        }

    def snapshot(self) -> dict[str, Any]:
        """返回可持久化 / 可序列化的状态快照副本。"""
        with self._lock:
            return self._snapshot_locked()

    def _apply_state(self, data: dict[str, Any]) -> None:
        with self._lock:
            raw_mult = data.get("cooldown_multiplier")
            if raw_mult is None:
                raw_mult = data.get("multiplier")
            if raw_mult is not None:
                clamped = _clamp_multiplier(raw_mult)
                if clamped is None:
                    LOG.debug("[adaptive_pacer] 忽略非法倍率字段: %r", raw_mult)
                else:
                    self._multiplier = clamped
            self._consecutive_ignored = _safe_count(
                data.get("consecutive_ignored", data.get("consecutive_ignored_count")),
                self._consecutive_ignored,
            )
            self._engaged_count = _safe_count(data.get("engaged_count"), self._engaged_count)
            self._accepted_count = _safe_count(data.get("accepted_count"), self._accepted_count)
            self._ignored_count = _safe_count(data.get("ignored_count"), self._ignored_count)
            self._rejected_count = _safe_count(data.get("rejected_count"), self._rejected_count)
            self._updated_at = _safe_timestamp(data.get("updated_at"), self._updated_at)

    def _load_from_disk(self) -> bool:
        if not self.state_path or not os.path.exists(self.state_path):
            return False
        data = json_store.load(self.state_path, None)
        if not isinstance(data, dict):
            LOG.debug("[adaptive_pacer] 状态文件不可读或格式异常，使用默认值: %s", self.state_path)
            return False
        self._apply_state(data)
        return True

    def _save_locked(self) -> bool:
        if not self.state_path:
            return False
        ok = json_store.save(self.state_path, self._snapshot_locked())
        if not ok:
            LOG.warning("[adaptive_pacer] 状态写入失败: %s", self.state_path)
        return ok

    def restore(self, data: dict[str, Any] | None = None) -> bool:
        """从快照恢复；不传 data 时从 ``state_path`` 重新读取。

        任何非法字段一律回落当前值，绝不抛异常。
        """
        if data is None:
            with self._lock:
                if not self.state_path or not os.path.exists(self.state_path):
                    return False
                loaded = json_store.load(self.state_path, None)
                if not isinstance(loaded, dict):
                    LOG.debug("[adaptive_pacer] 无法从磁盘恢复状态: %s", self.state_path)
                    return False
                self._apply_state(loaded)
                return True
        if not isinstance(data, dict):
            LOG.debug("[adaptive_pacer] restore 忽略非字典数据: %s", type(data).__name__)
            return False
        self._apply_state(data)
        with self._lock:
            self._save_locked()
        return True

    def summary(self) -> dict[str, Any]:
        """给日志 / 观测用的精简摘要。"""
        with self._lock:
            return {
                "cooldown_multiplier": self._multiplier,
                "consecutive_ignored": self._consecutive_ignored,
                "engaged_count": self._engaged_count,
                "accepted_count": self._accepted_count,
                "ignored_count": self._ignored_count,
                "rejected_count": self._rejected_count,
            }
