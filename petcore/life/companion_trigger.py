# -*- coding: utf-8 -*-
"""companion_trigger.py — 防剧透守卫与媒体伴随防打扰冷却锁（纯 Python 零 Qt）。

核心能力：
  1. `SpoilerGuard`：将媒体伴随上下文锁定在 `position_sec` 时间戳上限之前，
     硬注入 `[严格防剧透: 仅可评论当前进度之前的内容，严禁剧透后续剧情]`；
  2. `MediaCompanionTrigger`：播放中默认静默陪伴，仅在切歌/切视频、暂停、片尾
     或距上次轻气泡间隔 ≥120s 时才允许触发，并与 `InterruptibilityScorer` / 全屏免打扰门控联动。
"""
from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Dict, Optional

from petcore.life.media_observer import MediaSnapshot
from petcore.proactive.interruptibility import (
    InterruptibilityInput,
    InterruptibilityScorer,
)

SPOILER_GUARD_DIRECTIVE = "[严格防剧透: 仅可评论当前进度之前的内容，严禁剧透后续剧情]"
DEFAULT_MIN_INTERVAL_SEC = 120.0
ENDING_RATIO_THRESHOLD = 0.92
ENDING_REMAINING_SEC = 15.0


def format_timecode(seconds: float) -> str:
    sec = max(0, int(round(float(seconds or 0.0))))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class SpoilerGuard:
    """时间戳防剧透守卫：将可讨论范围硬锁定在 `position_sec` 之前。"""

    def is_timestamp_allowed(self, target_sec: float, snap: MediaSnapshot) -> bool:
        return float(target_sec) <= float(snap.position_sec)

    def build_companion_context(
        self,
        snap: MediaSnapshot,
        *,
        extra_note: str = "",
        max_chars: int = 240,
    ) -> str:
        """拼装发给模型的伴随上下文，强制注入防剧透硬约束。"""
        pos_tc = format_timecode(snap.position_sec)
        dur_tc = format_timecode(snap.duration_sec) if snap.duration_sec > 0 else "--:--"
        who = f" - {snap.artist}" if snap.artist else ""
        head = f"[一起听/看] {snap.platform}｜《{snap.title}》{who} ({pos_tc}/{dur_tc}, {snap.status})"
        parts = [head]
        if (extra_note or "").strip():
            parts.append(extra_note.strip()[:60])
        parts.append(SPOILER_GUARD_DIRECTIVE)
        text = " ".join(parts)
        limit = max(len(SPOILER_GUARD_DIRECTIVE) + 32, int(max_chars))
        if len(text) > limit:
            budget = limit - len(SPOILER_GUARD_DIRECTIVE) - 2
            prefix = " ".join(parts[:-1])[:budget].rstrip() + "…"
            text = f"{prefix} {SPOILER_GUARD_DIRECTIVE}"
        return text


@dataclass(frozen=True)
class CompanionDecision:
    should_trigger: bool
    reason: str
    event_kind: str
    delivery_level: str
    companion_context: str = ""


class MediaCompanionTrigger:
    """播放伴随防打扰冷却锁 + InterruptibilityScorer 联动门控。"""

    def __init__(
        self,
        *,
        min_interval_sec: float = DEFAULT_MIN_INTERVAL_SEC,
        scorer: Optional[InterruptibilityScorer] = None,
        spoiler_guard: Optional[SpoilerGuard] = None,
    ) -> None:
        self.min_interval_sec = max(30.0, float(min_interval_sec))
        self.scorer = scorer if scorer is not None else InterruptibilityScorer()
        self.spoiler_guard = spoiler_guard if spoiler_guard is not None else SpoilerGuard()
        self._last_snapshot: Optional[MediaSnapshot] = None
        self._last_trigger_ts: Optional[float] = None

    def _classify_event(self, prev: Optional[MediaSnapshot], curr: MediaSnapshot) -> str:
        if prev is None or prev.track_key != curr.track_key:
            return "track_changed"
        if prev.status == "playing" and curr.status == "paused":
            return "paused"
        if curr.duration_sec >= 60.0 and curr.status == "playing":
            remaining = max(0.0, curr.duration_sec - curr.position_sec)
            if curr.progress_ratio >= ENDING_RATIO_THRESHOLD or remaining <= ENDING_REMAINING_SEC:
                return "ending"
        return "playing_steady"

    def evaluate(
        self,
        snap: MediaSnapshot,
        *,
        signals: InterruptibilityInput | Dict[str, Any] | None = None,
        now: Optional[float] = None,
    ) -> CompanionDecision:
        """评估当前媒体状态是否允许触发轻浮气泡，绝不在播放中高频打扰。"""
        ts = time.time() if now is None else float(now)
        prev = self._last_snapshot
        event_kind = self._classify_event(prev, snap)
        self._last_snapshot = snap

        if not snap.title or snap.status in ("closed", "stopped"):
            return CompanionDecision(False, "inactive_media", event_kind, "silent")

        # 1) 全屏 / 免打扰 / 隐私 / 高专注负荷一票否决
        inter = self.scorer.evaluate(signals)
        if inter.vetoed or inter.level not in ("speak", "bubble"):
            return CompanionDecision(
                False,
                f"interruptibility_blocked:{inter.reason}",
                event_kind,
                inter.level,
            )

        # 2) 播放中默认静默陪伴：仅切歌、暂停、片尾或间隔 >= 120s 才放行
        elapsed = (ts - self._last_trigger_ts) if self._last_trigger_ts is not None else None
        if event_kind == "playing_steady":
            if elapsed is None or elapsed < self.min_interval_sec:
                return CompanionDecision(
                    False,
                    "silent_accompany_cooldown",
                    event_kind,
                    "silent",
                )
        elif event_kind == "ending" and elapsed is not None and elapsed < 30.0:
            return CompanionDecision(False, "ending_already_triggered", event_kind, "silent")

        self._last_trigger_ts = ts
        ctx = self.spoiler_guard.build_companion_context(snap)
        return CompanionDecision(
            should_trigger=True,
            reason=f"allowed:{event_kind}",
            event_kind=event_kind,
            delivery_level=inter.level,
            companion_context=ctx,
        )


def normalize_watch_along_signals(
    info_map: Mapping[str, Any] | None,
    *,
    island_music: Any = None,
    media_snap: Any = None,
    direct_title: str = "",
    player_title: str = "",
    player_artist: str = "",
    cfg: Any = None,
    fallback_mode: str = "",
) -> dict[str, Any]:
    """将多源宿主信号归一化为共时陪伴所需的轻量信号字典（零 Qt、零异常传播）。"""
    out: dict[str, Any] = {}
    try:
        info = info_map if isinstance(info_map, Mapping) else {}
        win_title = str(info.get("window_title") or info.get("title") or "").strip()
        app_name = str(info.get("app_name") or info.get("proc") or "").strip()
        if win_title:
            out["window_title"] = win_title
        if app_name:
            out["app_name"] = app_name
        if info.get("dwell_sec") is not None:
            out["dwell_sec"] = float(info.get("dwell_sec") or 0.0)
        if info.get("vision_allowed") is not None:
            out["vision_allowed"] = bool(info.get("vision_allowed"))
        if info.get("visual_hint"):
            out["visual_hint"] = str(info.get("visual_hint") or "").strip()
        if info.get("gaming") or info.get("is_gaming"):
            out["is_gaming"] = True
    except Exception:
        pass
    try:
        if isinstance(island_music, Mapping) and island_music.get("playing"):
            i_title = str(island_music.get("title") or "").strip()
            i_artist = str(island_music.get("artist") or "").strip()
            if i_title:
                out["music_title"] = i_title
                if i_artist:
                    out["music_artist"] = i_artist
        if "music_title" not in out:
            d_title = str(direct_title or "").strip()
            if d_title:
                out["music_title"] = d_title
        if media_snap is not None:
            out["media_info"] = media_snap
        p_title = str(player_title or "").strip()
        if p_title and "music_title" not in out:
            out["music_title"] = p_title
            p_artist = str(player_artist or "").strip()
            if p_artist:
                out["music_artist"] = p_artist
    except Exception:
        pass
    try:
        if isinstance(cfg, Mapping):
            if cfg.get("watch_along_mode"):
                out["watch_along_mode"] = str(cfg.get("watch_along_mode"))
            if "watch_along_vision_allowed" in cfg and "vision_allowed" not in out:
                out["vision_allowed"] = bool(cfg.get("watch_along_vision_allowed"))
            if cfg.get("watch_along_enabled") is False:
                out["watch_along_enabled"] = False
        elif fallback_mode:
            out["watch_along_mode"] = str(fallback_mode)
    except Exception:
        pass
    return out


def evaluate_watch_along_trigger(
    signals: Mapping[str, Any],
    *,
    mode: str = "light",
    recent_titles: Sequence[str] = (),
    trigger: MediaCompanionTrigger | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """共时陪伴触发裁决唯一入口：先过硬门禁/去重，再经冷却锁与防剧透守卫。"""
    from petcore.proactive.watch_along_companion import detect_watch_along_candidate

    candidate = detect_watch_along_candidate(signals, mode=mode, recent_titles=recent_titles)
    if candidate is None:
        return None
    media_snap = signals.get("media_info") if isinstance(signals, Mapping) else None
    is_snapshot = media_snap is not None and hasattr(media_snap, "track_key") and hasattr(
        media_snap, "position_sec"
    )
    if trigger is None or not is_snapshot:
        return candidate
    decision = trigger.evaluate(media_snap, signals=signals, now=now)
    if not decision.should_trigger:
        return None
    if decision.companion_context:
        candidate = dict(candidate)
        candidate["spoiler_safe_context"] = decision.companion_context
    return candidate
