# -*- coding: utf-8 -*-
"""companion_score.py — 陪看「陪伴开口分」0–100 纯函数门控（零 Qt）。

综合媒体状态（刚暂停 / 切集 / 片尾 <=90s / 正常播放 / 空闲）、视觉画面变化
（dHash 汉明距离、暗场/低对比度检测）、打扰代价（InterruptibilityScorer）、
开口冷却（<45s）与防剧透守卫（SpoilerGuard 一票否决），输出三段策略：
  - score >= 65          -> action="speak"（主动开口陪伴）
  - 45 <= score < 65     -> action="react_silent"（仅桌宠静默表情反应，不弹窗不花 Token）
  - score < 45           -> action="silent"（完全静默）
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from petcore.life.companion_trigger import SpoilerGuard
from petcore.life.media_observer import MediaSnapshot
from petcore.proactive.interruptibility import (
    InterruptibilityInput,
    InterruptibilityResult,
    InterruptibilityScorer,
)

SPEAK_THRESHOLD = 65.0
REACT_SILENT_THRESHOLD = 45.0
ENDING_WINDOW_SEC = 90.0
VISUAL_DELTA_HAMMING_MIN = 18
SPEAK_COOLDOWN_SEC = 45.0

_FOCUS_CATEGORIES = frozenset({"focus", "coding", "game", "meeting"})


@dataclass(frozen=True)
class SpeakDecision:
    """陪伴开口分决策结果。"""

    score: float
    action: str
    reason: str


def _calc_state_score(
    media_snap: Optional[MediaSnapshot],
    prev_media_snap: Optional[MediaSnapshot],
    *,
    just_paused: bool = False,
    episode_changed: bool = False,
) -> tuple[float, str]:
    if media_snap is None or not (media_snap.title or "").strip():
        return 0.0, "idle"
    status = (media_snap.status or "").strip().lower()
    if status in ("closed", "stopped", ""):
        return 0.0, "idle"

    paused_now = just_paused or (
        prev_media_snap is not None
        and (prev_media_snap.status or "").lower() == "playing"
        and status == "paused"
    )
    if paused_now:
        return 50.0, "just_paused"

    switched_now = episode_changed or (
        prev_media_snap is not None
        and bool(prev_media_snap.title)
        and prev_media_snap.track_key != media_snap.track_key
    )
    if switched_now:
        return 50.0, "episode_changed"

    if media_snap.duration_sec > 0.0:
        remaining = max(0.0, float(media_snap.duration_sec) - float(media_snap.position_sec))
        if remaining <= ENDING_WINDOW_SEC:
            return 50.0, "near_ending"

    if status == "playing":
        return 15.0, "playing"
    if status == "paused":
        return 50.0, "paused"
    return 0.0, "idle"


def _calc_interrupt_factor(
    signals: InterruptibilityInput | InterruptibilityResult | Dict[str, Any] | None,
    scorer: Optional[InterruptibilityScorer] = None,
) -> tuple[float, str]:
    if signals is None:
        return 1.0, "casual"

    if isinstance(signals, InterruptibilityResult):
        if signals.vetoed or signals.level in ("silent", "badge_only"):
            return 0.2, f"busy:{signals.reason}"
        return 1.0, f"open:{signals.level}"

    sig = (
        signals
        if isinstance(signals, InterruptibilityInput)
        else InterruptibilityInput(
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
    )
    cat = (sig.window_category or "casual").strip().lower()
    if sig.fullscreen or sig.dnd or sig.privacy_blocked:
        return 0.2, "fullscreen_or_veto"
    if cat in _FOCUS_CATEGORIES or sig.keys_per_min >= 80.0:
        return 0.2, f"focus_or_typing:{cat}"

    active_scorer = scorer if scorer is not None else InterruptibilityScorer()
    res = active_scorer.evaluate(sig)
    if res.vetoed or res.level in ("silent", "badge_only"):
        return 0.2, f"inter_low:{res.reason}"
    return 1.0, f"open:{res.level}"


def compute_speak_score(
    *,
    media_snap: Optional[MediaSnapshot] = None,
    prev_media_snap: Optional[MediaSnapshot] = None,
    just_paused: bool = False,
    episode_changed: bool = False,
    hamming_dist: int = 0,
    is_dark_or_low_contrast: bool = False,
    signals: InterruptibilityInput | InterruptibilityResult | Dict[str, Any] | None = None,
    since_last_speak_sec: Optional[float] = None,
    spoiler_hit: bool = False,
    candidate_timestamp_sec: Optional[float] = None,
    spoiler_guard: Optional[SpoilerGuard] = None,
    scorer: Optional[InterruptibilityScorer] = None,
) -> SpeakDecision:
    """计算陪看场景 0–100「陪伴开口分」，返回 `SpeakDecision(score, action, reason)`。"""
    state_score, state_tag = _calc_state_score(
        media_snap,
        prev_media_snap,
        just_paused=just_paused,
        episode_changed=episode_changed,
    )

    if is_dark_or_low_contrast:
        visual_score = -15.0
        visual_tag = "dark_frame"
    elif int(hamming_dist) >= VISUAL_DELTA_HAMMING_MIN:
        visual_score = 30.0
        visual_tag = f"scene_delta({int(hamming_dist)})"
    else:
        visual_score = 0.0
        visual_tag = "visual_steady"

    inter_factor, inter_tag = _calc_interrupt_factor(signals, scorer=scorer)

    cooldown_penalty = 0.0
    cooldown_tag = ""
    if since_last_speak_sec is not None and float(since_last_speak_sec) < SPEAK_COOLDOWN_SEC:
        cooldown_penalty = -60.0
        cooldown_tag = f"cooldown({float(since_last_speak_sec):.0f}s)"

    guard = spoiler_guard if spoiler_guard is not None else SpoilerGuard()
    is_spoiler = bool(spoiler_hit)
    if not is_spoiler and candidate_timestamp_sec is not None and media_snap is not None:
        is_spoiler = not guard.is_timestamp_allowed(float(candidate_timestamp_sec), media_snap)
    spoiler_penalty = -100.0 if is_spoiler else 0.0

    raw = (state_score + visual_score) * inter_factor + cooldown_penalty + spoiler_penalty
    score = round(max(0.0, min(100.0, raw)), 2)

    if is_spoiler:
        action = "silent"
    elif score >= SPEAK_THRESHOLD:
        action = "speak"
    elif score >= REACT_SILENT_THRESHOLD:
        action = "react_silent"
    else:
        action = "silent"

    parts = [
        f"state={state_tag}({state_score:+.0f})",
        f"visual={visual_tag}({visual_score:+.0f})",
        f"inter={inter_tag}(x{inter_factor:.1f})",
    ]
    if cooldown_tag:
        parts.append(f"{cooldown_tag}(-60)")
    if is_spoiler:
        parts.append("spoiler_veto(-100)")

    return SpeakDecision(score=score, action=action, reason=", ".join(parts))
