# -*- coding: utf-8 -*-
"""event_timeline.py — 事件驱动轻量视觉时间线（纯 Python，零 Qt）。

设计原则：
  - 纯陪伴导向：记录用户生活节律、兴趣氛围与当前场景的一行纯文本摘要，
    不做常驻录屏、不存截图、不做办公监工；
  - 隐私绝对优先：密码管理器、银行/支付、无痕浏览器、微信/QQ 私聊窗口等
    在入口 100% 短路丢弃（不入缓存、不落盘、不发事件）；
  - 轻量上限：单日最多 200 条纯文本摘要，默认回溯近 30 分钟供 `<runtime_context>` 尾段注入。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, Iterable, List

from petcore.events import (
    EVT_VISION_EVENT_LOGGED,
    PetEvent,
    PetEventBus,
    get_event_bus,
    is_privacy_sensitive,
)

_WS_RE = re.compile(r"\s+")

_EXTRA_VISUAL_PRIVACY = (
    "微信",
    "wechat",
    "qq",
    "tim",
    "钉钉私聊",
    "飞书私聊",
    "支付宝",
    "alipay",
    "微信支付",
    "付款",
    "网银",
    "招商银行",
    "工商银行",
    "建设银行",
    "中国银行",
    "农业银行",
    "密码",
    "password",
    "1password",
    "keepass",
    "bitwarden",
    "lastpass",
    "inprivate",
    "incognito",
    "无痕",
    "隐私浏览",
)

_VIBE_HINTS = (
    (("bilibili", "b站", "youtube", "爱奇艺", "腾讯视频", "优酷", "电影", "番剧"), "video", "看视频放松"),
    (("网易云", "qq音乐", "spotify", "foobar", "music", "汽水音乐"), "music", "听歌氛围"),
    (("steam", "epic", "原神", "星穹铁道", "minecraft", "游戏"), "game", "玩游戏"),
    (("kindle", "微信读书", "小说", "漫画", "知乎", "豆瓣", "小红书"), "reading", "逛内容/阅读"),
    (("画", "photoshop", "blender", "剪映", "达芬奇", "音乐制作"), "creative", "创作/灵感"),
)


def _clean_line(text: Any, max_len: int = 120) -> str:
    return _WS_RE.sub(" ", str(text or "")).strip()[:max_len]


def _infer_category_vibe(app_name: str, summary: str) -> tuple[str, str]:
    low = f"{app_name} {summary}".lower()
    for keys, cat, vibe in _VIBE_HINTS:
        if any(k in low for k in keys):
            return cat, vibe
    return "casual", "日常浏览"


def _atomic_write_json(path: str, data: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


class VisualEventTimeline:
    """事件驱动轻量环形视觉时间线（纯文本单行摘要，单日 ≤200 条）。"""

    def __init__(
        self,
        app_dir: str = "",
        *,
        daily_limit: int = 200,
        event_bus: PetEventBus | None = None,
        extra_privacy_keywords: Iterable[str] = (),
        persist: bool = True,
    ) -> None:
        self.app_dir = os.path.abspath(app_dir) if app_dir else ""
        self.persist = bool(persist and self.app_dir)
        self.store_path = (
            os.path.join(self.app_dir, "memory", "visual_timeline.json") if self.persist else ""
        )
        self.daily_limit = max(1, min(200, int(daily_limit)))
        self.event_bus = event_bus
        self._extra_privacy = tuple(
            list(_EXTRA_VISUAL_PRIVACY)
            + [str(k).strip().lower() for k in extra_privacy_keywords if str(k).strip()]
        )
        self._lock = threading.Lock()
        self._events: Deque[Dict[str, Any]] = deque(maxlen=self.daily_limit)
        self._day_counts: Dict[str, int] = {}
        if self.persist:
            self._load()

    def _bus(self) -> PetEventBus:
        return self.event_bus if self.event_bus is not None else get_event_bus()

    def _load(self) -> None:
        if not self.store_path or not os.path.isfile(self.store_path):
            return
        try:
            with open(self.store_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            items = data.get("events", []) if isinstance(data, dict) else []
            for it in items[-self.daily_limit :]:
                if isinstance(it, dict) and it.get("summary"):
                    self._events.append(it)
                    day = str(it.get("date") or "")
                    if day:
                        self._day_counts[day] = self._day_counts.get(day, 0) + 1
        except Exception:
            pass

    def _save_locked(self) -> None:
        if not self.persist or not self.store_path:
            return
        try:
            _atomic_write_json(self.store_path, {"version": 1, "events": list(self._events)})
        except Exception:
            pass

    def is_blocked(self, *, app_name: str = "", window_title: str = "", summary: str = "") -> bool:
        """检查是否命中隐私黑名单（命中时入口 100% 短路丢弃）。"""
        return is_privacy_sensitive(
            summary,
            app_name=app_name,
            window_title=window_title,
            extra_keywords=self._extra_privacy,
        )

    def log_event(
        self,
        summary: str,
        *,
        app_name: str = "",
        window_title: str = "",
        category: str = "",
        vibe: str = "",
        now_ts: float | None = None,
    ) -> Dict[str, Any] | None:
        """记录一条轻量视觉事件；命中隐私黑名单或超单日上限时短路返回 None。"""
        clean_sum = _clean_line(summary, 120)
        clean_app = _clean_line(app_name, 48)
        clean_title = _clean_line(window_title, 80)
        if not clean_sum:
            return None
        if self.is_blocked(app_name=clean_app, window_title=clean_title, summary=clean_sum):
            return None

        ts = float(time.time() if now_ts is None else now_ts)
        day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        inf_cat, inf_vibe = _infer_category_vibe(clean_app, clean_sum)
        cat = _clean_line(category, 24) or inf_cat
        vb = _clean_line(vibe, 32) or inf_vibe

        with self._lock:
            count_today = self._day_counts.get(day, 0)
            if count_today >= self.daily_limit:
                return None
            # 紧邻完全相同的单行摘要去重（60 秒内）
            if self._events:
                last = self._events[-1]
                if (
                    last.get("summary") == clean_sum
                    and last.get("app_name") == clean_app
                    and abs(ts - float(last.get("ts", 0.0))) < 60.0
                ):
                    return dict(last)

            entry = {
                "ts": ts,
                "date": day,
                "hhmm": datetime.fromtimestamp(ts).strftime("%H:%M"),
                "app_name": clean_app,
                "category": cat,
                "vibe": vb,
                "summary": clean_sum,
            }
            self._events.append(entry)
            self._day_counts[day] = count_today + 1
            self._save_locked()

        try:
            self._bus().publish(
                PetEvent(
                    type=EVT_VISION_EVENT_LOGGED,
                    source="visual_timeline",
                    payload=dict(entry),
                    priority=40,
                )
            )
        except Exception:
            pass
        return entry

    def recent_events(
        self,
        *,
        minutes: int = 30,
        limit: int = 10,
        now_ts: float | None = None,
    ) -> List[Dict[str, Any]]:
        """回溯近 N 分钟内的轻量纯文本视觉事件（默认近 30 分钟）。"""
        now = float(time.time() if now_ts is None else now_ts)
        cutoff = now - max(1, int(minutes)) * 60.0
        lim = max(1, min(self.daily_limit, int(limit)))
        with self._lock:
            matched = [dict(e) for e in self._events if float(e.get("ts", 0.0)) >= cutoff]
        return matched[-lim:]

    def format_recent_context(
        self,
        *,
        minutes: int = 30,
        limit: int = 5,
        now_ts: float | None = None,
    ) -> str:
        """格式化近期视觉摘要供 `<runtime_context>` 尾段回溯使用。"""
        items = self.recent_events(minutes=minutes, limit=limit, now_ts=now_ts)
        if not items:
            return ""
        parts: List[str] = []
        for it in items:
            hhmm = str(it.get("hhmm") or "")
            app = str(it.get("app_name") or "").strip()
            summ = str(it.get("summary") or "").strip()
            prefix = f"{hhmm} {app}: " if app else f"{hhmm} "
            parts.append(f"{prefix}{summ}".strip())
        return "[recent_visual] " + " | ".join(parts)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._day_counts.clear()
            self._save_locked()
