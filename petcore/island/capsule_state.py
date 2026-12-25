# -*- coding: utf-8 -*-
"""capsule_state.py — 灵动岛折叠态双任务胶囊纯逻辑（零 Qt 依赖）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from petcore.island.companion_sync import compute_island_companion_notice

CAPSULE_TEXT_MAX_LEN = 20


def _truncate_text(text: str, max_len: int = CAPSULE_TEXT_MAX_LEN) -> str:
    """超长文案优雅截断，确保最终字符数不超过 max_len。"""
    s = str(text or "").strip()
    if max_len <= 0:
        return ""
    if len(s) <= max_len:
        return s
    if max_len == 1:
        return "…"
    return s[: max_len - 1].rstrip() + "…"


def _to_non_neg_int(value: Any) -> int:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def compute_capsule_state(app: Any, now_playing: Any = None) -> dict[str, Any]:
    """计算折叠态灵动岛胶囊状态（优先级：未读通知 > Folia 活跃曲目 > 常规摘要）。"""
    notice = compute_island_companion_notice(app)
    if notice is not None:
        return {
            "mode": "notice",
            "notice_kind": str(notice.get("kind") or ""),
            "left_text": str(notice.get("summary") or ""),
            "controls": [],
        }

    if now_playing is not None:
        active = bool(getattr(now_playing, "active", False))
        title = str(getattr(now_playing, "title", "") or "").strip()
        if active and title:
            playing = bool(getattr(now_playing, "playing", False))
            artist = str(getattr(now_playing, "artist", "") or "").strip()
            if playing:
                body = f"{title} · {artist}" if artist else title
                left_text = _truncate_text(f"🎵 {body}", CAPSULE_TEXT_MAX_LEN)
            else:
                left_text = _truncate_text(f"⏸ {title}", CAPSULE_TEXT_MAX_LEN)
            return {
                "mode": "media",
                "playing": playing,
                "left_text": left_text,
                "title": title,
                "artist": artist,
                "controls": ["pause_toggle", "next"],
            }

    return {
        "mode": "normal",
        "left_text": "",
        "controls": [],
    }


def hit_test_capsule_control(
    rel_x: float,
    width: float,
    controls: Sequence[str],
    *,
    btn_w: float = 24.0,
    right_pad: float = 10.0,
) -> str | None:
    """纯几何命中判定：点击折叠胶囊右侧极简播控区返回控制名，其余返回 None。"""
    if not controls or width <= 0 or btn_w <= 0:
        return None
    if rel_x < 0 or rel_x > width:
        return None
    right_edge = float(width) - float(right_pad)
    start_x = right_edge - len(controls) * float(btn_w)
    if rel_x < start_x or rel_x >= right_edge:
        return None
    idx = int((rel_x - start_x) // float(btn_w))
    if 0 <= idx < len(controls):
        return str(controls[idx])
    return None


def _fmt_ms(ms: int) -> str:
    sec = max(0, int(ms)) // 1000
    return f"{sec // 60:02d}:{sec % 60:02d}"


def format_media_progress(position_ms: int, duration_ms: int) -> tuple[str, str, int]:
    """格式化播放进度，返回 (当前时间, 总时长, 0..1000 千分比)。"""
    dur = _to_non_neg_int(duration_ms)
    pos = _to_non_neg_int(position_ms)
    if dur > 0:
        pos = min(pos, dur)
        permille = min(1000, max(0, int(round(pos * 1000 / dur))))
    else:
        permille = 0
    return _fmt_ms(pos), _fmt_ms(dur), permille
