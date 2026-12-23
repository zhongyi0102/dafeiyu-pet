# -*- coding: utf-8 -*-
"""interruptibility.py — 打扰代价评估器（纯 Python，零 Qt，单次计算 <1ms）。

综合键鼠输入频率、前台窗口类别（休闲/看视频/听歌/聊天 vs 专注/全屏/游戏/会议）、
连续专注时长与近期被无视/划走次数，计算打扰代价 `score ∈ [0.0, 1.0]`
并映射为分级触达策略 `level ∈ {"speak", "bubble", "badge_only", "silent"}`。
全屏 / 免打扰 / 隐私黑名单绝对一票否决（强制返回 `silent`）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

from petcore.events.gate import is_privacy_sensitive

_CATEGORY_BASE_COST: Dict[str, float] = {
    "casual": 0.08,
    "music": 0.08,
    "video": 0.14,
    "reading": 0.16,
    "chat": 0.22,
    "creative": 0.28,
    "focus": 0.34,
    "coding": 0.34,
    "game": 0.48,
    "meeting": 0.55,
}


@dataclass(frozen=True)
class InterruptibilityInput:
    keys_per_min: float = 0.0
    clicks_per_min: float = 0.0
    window_category: str = "casual"
    focus_minutes: float = 0.0
    recent_ignored_count: int = 0
    fullscreen: bool = False
    dnd: bool = False
    privacy_blocked: bool = False
    app_name: str = ""
    window_title: str = ""


@dataclass(frozen=True)
class InterruptibilityResult:
    score: float
    level: str
    reason: str
    vetoed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "score": self.score,
            "level": self.level,
            "reason": self.reason,
            "vetoed": self.vetoed,
        }


class InterruptibilityScorer:
    """零 IO、微秒级打扰代价评估器。"""

    def __init__(
        self,
        *,
        speak_max: float = 0.30,
        bubble_max: float = 0.55,
        badge_max: float = 0.80,
    ) -> None:
        self.speak_max = float(speak_max)
        self.bubble_max = float(bubble_max)
        self.badge_max = float(badge_max)

    def _map_level(self, score: float) -> str:
        if score < self.speak_max:
            return "speak"
        if score < self.bubble_max:
            return "bubble"
        if score < self.badge_max:
            return "badge_only"
        return "silent"

    def evaluate(self, signals: InterruptibilityInput | Dict[str, Any] | None = None) -> InterruptibilityResult:
        """评估当前打扰代价与触达等级（单次 <1ms）。"""
        if signals is None:
            sig = InterruptibilityInput()
        elif isinstance(signals, InterruptibilityInput):
            sig = signals
        else:
            sig = InterruptibilityInput(
                keys_per_min=float(signals.get("keys_per_min", 0.0)),
                clicks_per_min=float(signals.get("clicks_per_min", 0.0)),
                window_category=str(signals.get("window_category", "casual")),
                focus_minutes=float(signals.get("focus_minutes", 0.0)),
                recent_ignored_count=int(signals.get("recent_ignored_count", 0)),
                fullscreen=bool(signals.get("fullscreen", False)),
                dnd=bool(signals.get("dnd", False)),
                privacy_blocked=bool(signals.get("privacy_blocked", False)),
                app_name=str(signals.get("app_name", "")),
                window_title=str(signals.get("window_title", "")),
            )

        # 一票否决：全屏 / 免打扰 / 隐私黑名单
        if sig.fullscreen:
            return InterruptibilityResult(1.0, "silent", "fullscreen_veto", vetoed=True)
        if sig.dnd:
            return InterruptibilityResult(1.0, "silent", "dnd_veto", vetoed=True)
        if sig.privacy_blocked or is_privacy_sensitive(
            app_name=sig.app_name,
            window_title=sig.window_title,
        ):
            return InterruptibilityResult(1.0, "silent", "privacy_veto", vetoed=True)

        cat = (sig.window_category or "casual").strip().lower()
        cat_cost = _CATEGORY_BASE_COST.get(cat, 0.18)

        # 键鼠输入负荷（0..0.35）
        kpm = max(0.0, float(sig.keys_per_min))
        cpm = max(0.0, float(sig.clicks_per_min))
        key_load = min(1.0, kpm / 160.0)
        click_load = min(1.0, cpm / 45.0)
        input_cost = 0.35 * max(key_load, click_load * 0.85)

        # 连续专注时长（0..0.20）
        focus_min = max(0.0, float(sig.focus_minutes))
        focus_cost = min(0.20, (focus_min / 90.0) * 0.20)

        # 近期被无视/划走退避（0..0.35）
        ignored = max(0, int(sig.recent_ignored_count))
        ignore_cost = min(0.35, ignored * 0.14)

        total = round(max(0.0, min(1.0, cat_cost + input_cost + focus_cost + ignore_cost)), 4)
        level = self._map_level(total)
        reason = f"cat={cat},input={input_cost:.2f},focus={focus_cost:.2f},ignored={ignored}"
        return InterruptibilityResult(score=total, level=level, reason=reason, vetoed=False)
