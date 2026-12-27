# -*- coding: utf-8 -*-
"""attention_gate.py — 主动触达注意力门禁（纯 Python，零 Qt）。

统一裁决「此刻能否主动打扰用户」：
  1. 紧急来源 / urgent 标记：一律放行
  2. 手动一键安静：拦截
  3. 系统免打扰 DND：拦截
  4. 全屏专注自动安静（可配置）：拦截
  5. 跨来源全局冷却 min_gap_sec：拦截
  6. 每小时总预算 max_per_hour：拦截

状态（quiet_until 与最近 1 小时触发时间戳）以原子写持久化到 state_path；
state_path 为空时纯内存运行。文件损坏时先备份为 ``<path>.corrupt.<ts>``
再安全回退到空状态。
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta
from typing import Any, Callable

from petcore import json_store

LOG = logging.getLogger(__name__)

URGENT_SOURCES = frozenset({"urgent_todo", "todo_urgent", "alarm"})

WINDOW_SEC = 3600.0
DEFAULT_MIN_GAP_SEC = 300.0
DEFAULT_MAX_PER_HOUR = 4
DEFAULT_FULLSCREEN_AUTO_QUIET = True


@dataclass(frozen=True)
class AttentionDecision:
    """一次注意力裁决结果。"""

    allowed: bool
    reason: str = ""
    quiet_until: float = 0.0


def _safe_float(value: Any, default: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(num):
        return float(default)
    return num


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _safe_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return bool(default)


def _call_flag(fn: Callable[[], Any] | None) -> bool:
    """安全调用布尔探测函数；异常或未提供视为 False。"""
    if fn is None:
        return False
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001 - 探测失败不应阻断门禁
        LOG.debug("attention gate flag probe failed", exc_info=True)
        return False


class AttentionGate:
    """主动触达注意力门禁（线程安全，JSON 原子持久化）。"""

    def __init__(
        self,
        state_path: str = "",
        *,
        cfg_getter: Callable[[], dict] | None = None,
        is_dnd_fn: Callable[[], Any] | None = None,
        is_fullscreen_fn: Callable[[], Any] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.state_path = os.fspath(state_path) if state_path else ""
        self._cfg_getter = cfg_getter
        self._is_dnd_fn = is_dnd_fn
        self._is_fullscreen_fn = is_fullscreen_fn
        self._clock = clock if callable(clock) else time.time
        self._lock = threading.RLock()
        self._quiet_until = 0.0
        self._recent_fires: list[float] = []
        self._load_from_disk()

    # ── 时间与配置 ────────────────────────────────────────────

    def _now(self, now: float | None) -> float:
        if now is not None:
            return _safe_float(now, 0.0)
        return _safe_float(self._clock(), 0.0)

    def _cfg(self) -> dict[str, Any]:
        """读取 attention_gate 配置段并补全默认值。"""
        raw_cfg: Any = {}
        if callable(self._cfg_getter):
            try:
                raw_cfg = self._cfg_getter()
            except Exception:  # noqa: BLE001 - 配置读取失败回落默认
                LOG.debug("attention gate cfg_getter failed", exc_info=True)
                raw_cfg = {}
        section = raw_cfg.get("attention_gate") if isinstance(raw_cfg, dict) else None
        if not isinstance(section, dict):
            section = {}
        min_gap = max(0.0, _safe_float(section.get("min_gap_sec"), DEFAULT_MIN_GAP_SEC))
        max_per_hour = max(0, _safe_int(section.get("max_per_hour"), DEFAULT_MAX_PER_HOUR))
        fullscreen = _safe_bool(
            section.get("fullscreen_auto_quiet"), DEFAULT_FULLSCREEN_AUTO_QUIET
        )
        return {
            "min_gap_sec": min_gap,
            "max_per_hour": max_per_hour,
            "fullscreen_auto_quiet": fullscreen,
        }

    # ── 持久化 ────────────────────────────────────────────────

    def _load_from_disk(self) -> None:
        path = self.state_path
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, ValueError, UnicodeDecodeError):
            self._backup_corrupt(path)
            return
        if not isinstance(data, dict):
            self._backup_corrupt(path)
            return
        self._quiet_until = _safe_float(data.get("quiet_until"), 0.0)
        fires = data.get("recent_fires")
        if isinstance(fires, list):
            self._recent_fires = [
                _safe_float(item, 0.0)
                for item in fires
                if isinstance(item, (int, float)) and math.isfinite(_safe_float(item, 0.0))
            ]
        else:
            self._recent_fires = []

    @staticmethod
    def _backup_corrupt(path: str) -> None:
        """损坏文件先复制为 .corrupt.<ts>，保留现场再回退。"""
        stamp = int(time.time())
        target = "%s.corrupt.%d" % (path, stamp)
        suffix = 1
        while os.path.exists(target):
            target = "%s.corrupt.%d.%d" % (path, stamp, suffix)
            suffix += 1
        try:
            shutil.copy2(path, target)
        except OSError:
            LOG.debug("attention gate corrupt backup failed", exc_info=True)

    def _save_locked(self) -> None:
        if not self.state_path:
            return
        payload = {
            "quiet_until": self._quiet_until,
            "recent_fires": list(self._recent_fires),
        }
        if not json_store.save(self.state_path, payload):
            LOG.debug("attention gate state save failed: %s", self.state_path)

    def _prune_fires_locked(self, now: float) -> None:
        cutoff = now - WINDOW_SEC
        self._recent_fires = [
            ts for ts in self._recent_fires if ts > cutoff and ts <= now
        ]

    # ── 安静控制 ──────────────────────────────────────────────

    def set_quiet_for(self, hours: float = 1.0, now: float | None = None) -> float:
        """设置手动一键安静若干小时，返回安静截止时间戳。"""
        current = self._now(now)
        duration = max(0.0, _safe_float(hours, 1.0)) * 3600.0
        with self._lock:
            self._quiet_until = current + duration
            self._save_locked()
            return self._quiet_until

    def set_quiet_until_tomorrow(self, wake_hour: int = 8, now: float | None = None) -> float:
        """安静到次日（若当前早于 wake_hour 则当日）wake_hour:00。"""
        current = self._now(now)
        hour = min(23, max(0, _safe_int(wake_hour, 8)))
        local_now = datetime.fromtimestamp(current)
        target_day = datetime.combine(local_now.date(), dtime(hour, 0))
        if local_now >= target_day:
            target_day = datetime.combine(
                local_now.date() + timedelta(days=1), dtime(hour, 0)
            )
        with self._lock:
            self._quiet_until = target_day.timestamp()
            self._save_locked()
            return self._quiet_until

    def clear_quiet(self) -> None:
        """清除手动安静并保存。"""
        with self._lock:
            self._quiet_until = 0.0
            self._save_locked()

    def is_quiet(self, now: float | None = None) -> bool:
        """当前是否处于手动一键安静期。"""
        current = self._now(now)
        with self._lock:
            return self._quiet_until > current

    def quiet_label(self, now: float | None = None) -> str:
        """安静期的展示文案；非安静期返回空串。"""
        current = self._now(now)
        with self._lock:
            until = self._quiet_until
        if until <= current:
            return ""
        local_now = datetime.fromtimestamp(current)
        local_until = datetime.fromtimestamp(until)
        clock_text = "%02d:%02d" % (local_until.hour, local_until.minute)
        if local_until.date() == local_now.date():
            return "安静中（至 %s）" % clock_text
        return "安静中（至 明日 %s）" % clock_text

    # ── 门禁裁决 ──────────────────────────────────────────────

    def allow(
        self,
        source: str,
        *,
        now: float | None = None,
        urgent: bool = False,
    ) -> AttentionDecision:
        """裁决此刻是否允许 source 发起主动触达。"""
        current = self._now(now)
        if urgent or source in URGENT_SOURCES:
            return AttentionDecision(True, "urgent")
        with self._lock:
            quiet_until = self._quiet_until
        if quiet_until > current:
            return AttentionDecision(False, "manual_quiet", quiet_until)
        if _call_flag(self._is_dnd_fn):
            return AttentionDecision(False, "dnd")
        cfg = self._cfg()
        if cfg["fullscreen_auto_quiet"] and _call_flag(self._is_fullscreen_fn):
            return AttentionDecision(False, "fullscreen_focus")
        with self._lock:
            self._prune_fires_locked(current)
            fires = list(self._recent_fires)
        if fires and (current - max(fires)) < cfg["min_gap_sec"]:
            return AttentionDecision(False, "global_cooldown")
        if len(fires) >= cfg["max_per_hour"]:
            return AttentionDecision(False, "hourly_budget")
        return AttentionDecision(True, "ok")

    def record_fire(self, source: str, now: float | None = None) -> None:
        """记录一次非紧急主动触发时间戳并持久化；紧急来源直接忽略。"""
        if source in URGENT_SOURCES:
            return
        current = self._now(now)
        with self._lock:
            self._prune_fires_locked(current)
            self._recent_fires.append(current)
            self._save_locked()

    def snapshot(self, now: float | None = None) -> dict:
        """返回当前门禁状态摘要。"""
        current = self._now(now)
        cfg = self._cfg()
        with self._lock:
            self._prune_fires_locked(current)
            fires = list(self._recent_fires)
            quiet_until = self._quiet_until
        return {
            "quiet_until": quiet_until,
            "is_quiet": quiet_until > current,
            "quiet_label": self.quiet_label(current),
            "recent_fires": fires,
            "fires_last_hour": len(fires),
            "last_fire": max(fires) if fires else 0.0,
            "min_gap_sec": cfg["min_gap_sec"],
            "max_per_hour": cfg["max_per_hour"],
            "fullscreen_auto_quiet": cfg["fullscreen_auto_quiet"],
        }
