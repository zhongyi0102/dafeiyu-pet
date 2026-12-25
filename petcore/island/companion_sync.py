# -*- coding: utf-8 -*-
"""companion_sync.py — 灵动岛 × 主动留痕 & 陪我听歌双向协调（纯 Python、零 Qt）。"""

from __future__ import annotations

import logging
import time
from typing import Any

LOG = logging.getLogger(__name__)

PROACTIVE_UNREAD_SUMMARY = "大肥鱼 · 刚找过你（点此接话）"
GROWTH_UNREAD_SUMMARY = "大肥鱼 · 成长日志有新复盘"


def sync_island_music_state(
    app: Any,
    *,
    title: str = "",
    artist: str = "",
    playing: bool = False,
) -> dict[str, Any]:
    """将灵动岛当前播歌状态同步到宿主缓存，并在切歌/开播时触发桌宠轻量动作。"""
    norm_title = str(title or "").strip()
    norm_artist = str(artist or "").strip()
    is_playing = bool(playing) and bool(norm_title)
    state: dict[str, Any] = {
        "title": norm_title if is_playing else "",
        "artist": norm_artist if is_playing else "",
        "playing": is_playing,
        "updated_ts": time.time(),
    }
    if app is None:
        return state

    prev = getattr(app, "_island_music_state", None)
    prev_title = str(prev.get("title") or "").strip() if isinstance(prev, dict) else ""
    app._island_music_state = state

    try:
        app.media_title = norm_title if is_playing else ""
    except Exception as exc:
        LOG.debug("[island.companion_sync] 更新 app.media_title 失败: %s", exc)

    if is_playing and norm_title != prev_title:
        try:
            in_dnd = False
            dnd_fn = getattr(app, "_in_dnd", None)
            if callable(dnd_fn):
                in_dnd = bool(dnd_fn())
            from petcore.pet.companion_motion import trigger_companion_motion
            trigger_companion_motion(
                getattr(app, "main_pet", None),
                "music_changed",
                media_kind="music",
                in_dnd=in_dnd,
            )
        except Exception as exc:
            LOG.debug("[island.companion_sync] 触发切歌桌宠动作失败: %s", exc)
        try:
            from petcore.consts import APP_DIR
            from petcore.memory.passive_portrait import record_music_preference
            app_dir = str(getattr(app, "app_dir", "") or APP_DIR)
            record_music_preference(app_dir, norm_title, norm_artist, favorite=False)
        except Exception as exc:
            LOG.debug("[island.companion_sync] 写入听歌画像跳过: %s", exc)

    return state


def compute_island_companion_notice(app: Any) -> dict[str, Any] | None:
    """计算灵动岛折叠顶栏的陪伴未读提示（优先级：主动未读 > 成长日志新复盘）。"""
    if app is None:
        return None
    try:
        pet = getattr(app, "main_pet", None)
        raw_count = getattr(pet, "proactive_unread_count", 0) if pet is not None else 0
        count = int(raw_count or 0)
    except Exception as exc:
        LOG.debug("[island.companion_sync] 读取主动未读计数失败: %s", exc)
        count = 0
    if count > 0:
        return {
            "kind": "proactive_unread",
            "summary": PROACTIVE_UNREAD_SUMMARY,
            "count": count,
        }

    try:
        growth_unread = bool(getattr(app, "_growth_journal_unread", False))
    except Exception as exc:
        LOG.debug("[island.companion_sync] 读取成长日志未读标记失败: %s", exc)
        growth_unread = False
    if growth_unread:
        return {
            "kind": "growth_unread",
            "summary": GROWTH_UNREAD_SUMMARY,
            "count": 1,
        }
    return None


def refresh_island_companion_header(app: Any) -> bool:
    """安全通知灵动岛刷新顶栏摘要；灵动岛未启动或不存在时静默返回 False。"""
    if app is None:
        return False
    island = getattr(app, "_island", None)
    if island is None:
        island = getattr(app, "island", None)
    if island is None:
        return False
    try:
        refresh_fn = getattr(island, "_refresh_header_and_place", None)
        if callable(refresh_fn):
            refresh_fn()
            return True
        win = getattr(island, "window", None)
        set_summary = getattr(win, "set_header_summary", None) if win is not None else None
        if callable(set_summary):
            notice = compute_island_companion_notice(app)
            if notice is not None:
                set_summary(notice["summary"])
                return True
    except Exception as exc:
        LOG.debug("[island.companion_sync] 刷新灵动岛顶栏摘要失败: %s", exc)
    return False


def handle_island_companion_click(app: Any) -> bool:
    """处理折叠顶栏上的陪伴留痕点击：命中则直达聊天窗/成长日志并双端消痕。"""
    notice = compute_island_companion_notice(app)
    if notice is None:
        return False
    kind = notice.get("kind")
    if kind == "proactive_unread":
        try:
            from petcore.proactive.companion_tick import (
                clear_pet_proactive_unread,
                handle_proactive_clicked,
            )
            handled = bool(handle_proactive_clicked(app))
            if not handled:
                clear_pet_proactive_unread(app)
                open_fn = getattr(app, "_open_chat", None) or getattr(app, "open_chat", None)
                if callable(open_fn):
                    open_fn()
        except Exception as exc:
            LOG.debug("[island.companion_sync] 处理主动留痕点击失败: %s", exc)
        refresh_island_companion_header(app)
        return True

    if kind == "growth_unread":
        try:
            app._growth_journal_unread = False
        except Exception as exc:
            LOG.debug("[island.companion_sync] 清零成长日志未读标记失败: %s", exc)
        try:
            open_journal = getattr(app, "open_growth_journal", None)
            if callable(open_journal):
                open_journal()
        except Exception as exc:
            LOG.debug("[island.companion_sync] 打开成长日志失败: %s", exc)
        refresh_island_companion_header(app)
        return True

    return False
