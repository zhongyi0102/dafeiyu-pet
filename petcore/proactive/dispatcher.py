# -*- coding: utf-8 -*-
"""dispatcher.py — 陪伴型分级主动触达调度器（纯 Python，零 Qt）。

结合：
  - `InterruptibilityScorer`（打扰代价评估 + 一票否决）
  - `RelationshipStageEngine`（动态关系阶段、称呼与关心尺度）
  - `PetEventBus`（事件通知 `proactive.delivered`）

按分级触达策略（`speak` / `bubble` / `badge_only` / `silent`）调度轻柔陪伴关心；
当用户开始打字或开口说话时，立即回调淡出停止当前主动触达。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict

from petcore.events import EVT_PROACTIVE_DELIVERED, PetEvent, PetEventBus, get_event_bus
from petcore.memory.relationship_stage import RelationshipStageEngine
from petcore.proactive.interruptibility import InterruptibilityInput, InterruptibilityScorer

DeliveryCallback = Callable[[str, Dict[str, Any]], Any]
FadeOutCallback = Callable[[str], Any]


class ProactiveCompanionDispatcher:
    """纯陪伴导向的分级主动触达调度器。"""

    def __init__(
        self,
        *,
        scorer: InterruptibilityScorer | None = None,
        relationship: RelationshipStageEngine | None = None,
        event_bus: PetEventBus | None = None,
        on_speak: DeliveryCallback | None = None,
        on_bubble: DeliveryCallback | None = None,
        on_badge: DeliveryCallback | None = None,
        on_fade_out: FadeOutCallback | None = None,
    ) -> None:
        self.scorer = scorer if scorer is not None else InterruptibilityScorer()
        self.relationship = relationship
        self.event_bus = event_bus
        self._on_speak = on_speak
        self._on_bubble = on_bubble
        self._on_badge = on_badge
        self._on_fade_out = on_fade_out
        self._lock = threading.Lock()
        self._recent_ignored = 0
        self._active_delivery: Dict[str, Any] | None = None

    def _bus(self) -> PetEventBus:
        return self.event_bus if self.event_bus is not None else get_event_bus()

    def record_ignored(self) -> int:
        """记录一次主动关心被无视/划走，用于平滑退避。"""
        with self._lock:
            self._recent_ignored = min(10, self._recent_ignored + 1)
            self._active_delivery = None
            return self._recent_ignored

    def record_engaged(self) -> None:
        """用户回应了主动关心，清零退避计数。"""
        with self._lock:
            self._recent_ignored = 0
            self._active_delivery = None

    def on_user_activity(self, kind: str = "typing") -> bool:
        """用户开始打字或开口时，立即触发淡出停止当前活跃的主动触达。"""
        with self._lock:
            active = self._active_delivery
            self._active_delivery = None
        if active is None:
            return False
        if callable(self._on_fade_out):
            try:
                self._on_fade_out(str(kind or "typing"))
            except Exception:
                pass
        return True

    def _prepare_signals(
        self,
        signals: InterruptibilityInput | Dict[str, Any] | None,
    ) -> Dict[str, Any]:
        with self._lock:
            tracked_ignored = self._recent_ignored
        if signals is None:
            return {"recent_ignored_count": tracked_ignored}
        if isinstance(signals, InterruptibilityInput):
            base = {
                "keys_per_min": signals.keys_per_min,
                "clicks_per_min": signals.clicks_per_min,
                "window_category": signals.window_category,
                "focus_minutes": signals.focus_minutes,
                "recent_ignored_count": max(signals.recent_ignored_count, tracked_ignored),
                "fullscreen": signals.fullscreen,
                "dnd": signals.dnd,
                "privacy_blocked": signals.privacy_blocked,
                "app_name": signals.app_name,
                "window_title": signals.window_title,
            }
            return base
        merged = dict(signals)
        merged["recent_ignored_count"] = max(
            int(merged.get("recent_ignored_count", 0)),
            tracked_ignored,
        )
        return merged

    def dispatch(
        self,
        message: str,
        *,
        signals: InterruptibilityInput | Dict[str, Any] | None = None,
        topic: str = "companion",
        priority: int = 50,
    ) -> Dict[str, Any]:
        """按打扰代价与关系阶段执行分级主动触达。"""
        text = str(message or "").strip()
        if not text:
            return {"delivered": False, "level": "silent", "score": 1.0, "reason": "empty_message"}

        sig = self._prepare_signals(signals)
        eval_res = self.scorer.evaluate(sig)
        stage_view = self.relationship.get_state() if self.relationship is not None else {}
        meta = {
            "topic": str(topic or "companion"),
            "level": eval_res.level,
            "score": eval_res.score,
            "reason": eval_res.reason,
            "stage_id": str(stage_view.get("stage_id") or "stranger"),
            "preferred_address": str(stage_view.get("preferred_address") or ""),
            "care_boundary": str(stage_view.get("care_boundary") or ""),
            "ts": time.time(),
        }

        if eval_res.level == "silent":
            return {
                "delivered": False,
                "level": "silent",
                "score": eval_res.score,
                "reason": eval_res.reason,
                "vetoed": eval_res.vetoed,
                "stage_id": meta["stage_id"],
            }

        cb_map = {
            "speak": self._on_speak,
            "bubble": self._on_bubble,
            "badge_only": self._on_badge,
        }
        cb = cb_map.get(eval_res.level)
        with self._lock:
            self._active_delivery = {"text": text, "meta": meta}

        if callable(cb):
            try:
                cb(text, meta)
            except Exception:
                pass

        try:
            self._bus().publish(
                PetEvent(
                    type=EVT_PROACTIVE_DELIVERED,
                    source="proactive_dispatcher",
                    payload={"topic": meta["topic"], "level": eval_res.level, "score": eval_res.score},
                    priority=priority,
                ),
                context={
                    "fullscreen": bool(sig.get("fullscreen", False)),
                    "dnd": bool(sig.get("dnd", False)),
                    "privacy_blocked": bool(sig.get("privacy_blocked", False)),
                },
            )
        except Exception:
            pass

        return {
            "delivered": True,
            "level": eval_res.level,
            "score": eval_res.score,
            "reason": eval_res.reason,
            "vetoed": False,
            "stage_id": meta["stage_id"],
        }
