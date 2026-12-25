# -*- coding: utf-8 -*-
"""folia_sync.py — 灵动岛控制器 × Folia 异步轮询与播控协调（非 Mixin）。"""

from __future__ import annotations

import copy
import os
import threading
import time
from typing import Any

from PySide6.QtCore import QTimer

from petcore.consts import log
from petcore.island.capsule_state import compute_capsule_state
from petcore.island.folia_bridge import FoliaBridge, FoliaNowPlaying
from petcore.life import folia_playlists


def get_folia_bridge(ctrl: Any, app_dir: str) -> FoliaBridge:
    if ctrl._folia_bridge is None:
        ctrl._folia_bridge = FoliaBridge(app_dir, min_interval=ctrl._folia_poll_interval)
    return ctrl._folia_bridge


def _sync_playlist_drawer(ctrl: Any, snap: FoliaNowPlaying) -> None:
    """歌单版本变化时刷新抽屉列表与 ♡/♥ 收藏态。"""
    version = folia_playlists.playlists_version()
    if getattr(ctrl, "_folia_playlists_version", None) == version:
        return
    ctrl._folia_playlists_version = version
    card = getattr(ctrl.window, "folia_card", None)
    panel = getattr(card, "extras_panel", None) if card is not None else None
    if panel is None:
        return
    try:
        if hasattr(panel, "refresh_playlists"):
            panel.refresh_playlists()
        if hasattr(panel, "sync_snapshot"):
            panel.sync_snapshot(snap)
    except Exception as exc:
        log("[灵动岛] 同步歌单抽屉失败: %s" % exc)


def apply_folia_snapshot(ctrl: Any, snap: FoliaNowPlaying | None) -> None:
    if snap is None:
        snap = FoliaNowPlaying()
    ctrl._folia_now_playing = snap
    active = bool(snap.active and str(snap.title or "").strip())
    if active or getattr(ctrl, "_folia_synced_active", False):
        try:
            from petcore.island.companion_sync import sync_island_music_state
            sync_island_music_state(
                getattr(ctrl, "app", None),
                title=snap.title if active else "",
                artist=snap.artist if active else "",
                playing=bool(snap.playing) if active else False,
            )
        except Exception as exc:
            log("[灵动岛] 同步 Folia 播歌状态失败: %s" % exc)
        ctrl._folia_synced_active = active
    if hasattr(ctrl.window, "update_folia_media"):
        ctrl.window.update_folia_media(snap)
    _sync_playlist_drawer(ctrl, snap)
    refresh_header = getattr(ctrl, "_refresh_header_and_place", None)
    if callable(refresh_header):
        refresh_header()


def _poll_interval(ctrl: Any) -> float:
    return 1.0 if getattr(getattr(ctrl, "window", None), "expanded", False) else 3.0


def maybe_poll_folia(ctrl: Any, app_dir: str) -> None:
    now = time.monotonic()
    interval = _poll_interval(ctrl)
    ctrl._folia_poll_interval = interval
    bridge = get_folia_bridge(ctrl, app_dir)
    bridge.min_interval = interval
    if now - ctrl._folia_last_poll_ts < interval:
        return
    if os.environ.get("DFY_TEST_MODE") == "1" and getattr(bridge, "_factory", None) is None:
        return
    if not ctrl._folia_poll_lock.acquire(blocking=False):
        return
    ctrl._folia_last_poll_ts = now

    def worker() -> None:
        try:
            snap = bridge.snapshot()
        except Exception as exc:
            log("[灵动岛] 后台拉取 Folia 状态失败: %s" % exc)
            snap = FoliaNowPlaying()
        finally:
            ctrl._folia_poll_lock.release()
        QTimer.singleShot(0, ctrl.window, lambda s=snap: apply_folia_snapshot(ctrl, s))

    threading.Thread(target=worker, daemon=True, name="island-folia-poll").start()


def _optimistic_play_state(ctrl: Any, playing: bool) -> None:
    """pause/play 发出前先乐观翻转 UI，真实快照回来后再校准。"""
    cur = getattr(ctrl, "_folia_now_playing", None)
    if cur is None:
        return
    try:
        optimistic = copy.copy(cur)
        optimistic.playing = playing
        apply_folia_snapshot(ctrl, optimistic)
    except Exception as exc:
        log("[灵动岛] 乐观更新播控状态失败: %s" % exc)


def control_folia(ctrl: Any, app_dir: str, action: str, *, value: Any = None) -> bool:
    act = str(action or "").strip().lower()
    if act == "pause_toggle":
        playing = bool(ctrl._folia_now_playing and ctrl._folia_now_playing.playing)
        act = "pause" if playing else "play"
    if act in ("pause", "play"):
        _optimistic_play_state(ctrl, act == "play")
    bridge = get_folia_bridge(ctrl, app_dir)
    if os.environ.get("DFY_TEST_MODE") == "1" and getattr(bridge, "_factory", None) is None:
        return False

    def worker() -> None:
        try:
            res = (bridge.control(act, host=ctrl.app, value=value) if value is not None
                   else bridge.control(act, host=ctrl.app))
            snap = bridge._last if isinstance(res, dict) and res.get("ok") else bridge.snapshot(force=True)
        except Exception as exc:
            log("[灵动岛] 后台控制 Folia 失败(%s): %s" % (act, exc))
            return
        QTimer.singleShot(0, ctrl.window, lambda s=snap: apply_folia_snapshot(ctrl, s))

    threading.Thread(target=worker, daemon=True, name="island-folia-ctrl").start()
    return True


def play_folia_playlist(ctrl: Any, app_dir: str, playlist_name: str) -> bool:
    bridge = get_folia_bridge(ctrl, app_dir)
    if os.environ.get("DFY_TEST_MODE") == "1" and getattr(bridge, "_factory", None) is None:
        return False

    def worker() -> None:
        try:
            client = bridge._client()
            if client is None:
                return
            from petcore.life.folia_playlists import play_playlist_on_folia
            play_playlist_on_folia(app_dir, client, playlist_name)
            snap = bridge.snapshot(force=True)
        except Exception as exc:
            log("[灵动岛] 后台播歌单失败(%s): %s" % (playlist_name, exc))
            return
        QTimer.singleShot(0, ctrl.window, lambda s=snap: apply_folia_snapshot(ctrl, s))

    threading.Thread(target=worker, daemon=True, name="island-folia-pl").start()
    return True


def play_folia_track(ctrl: Any, app_dir: str, track: dict[str, Any]) -> bool:
    bridge = get_folia_bridge(ctrl, app_dir)
    if os.environ.get("DFY_TEST_MODE") == "1" and getattr(bridge, "_factory", None) is None:
        return False

    def worker() -> None:
        try:
            client = bridge._client()
            if client is None:
                return
            client.play(track, append_to_queue=False)
            snap = bridge.snapshot(force=True)
        except Exception as exc:
            log("[灵动岛] 后台点播单曲失败: %s" % exc)
            return
        QTimer.singleShot(0, ctrl.window, lambda s=snap: apply_folia_snapshot(ctrl, s))

    threading.Thread(target=worker, daemon=True, name="island-folia-trk").start()
    return True


def refresh_folia_queue(ctrl: Any, app_dir: str) -> bool:
    bridge = get_folia_bridge(ctrl, app_dir)
    if os.environ.get("DFY_TEST_MODE") == "1" and getattr(bridge, "_factory", None) is None:
        return False

    def worker() -> None:
        items = bridge.get_queue()
        def _apply() -> None:
            card = getattr(ctrl.window, "folia_card", None)
            panel = getattr(card, "extras_panel", None) if card is not None else None
            if panel is not None and hasattr(panel, "set_queue_items"):
                panel.set_queue_items(items)
        QTimer.singleShot(0, ctrl.window, _apply)

    threading.Thread(target=worker, daemon=True, name="island-folia-q").start()
    return True


def resolve_header_capsule(ctrl: Any, fallback_summary: str) -> tuple[str, list[str], bool]:
    """根据当前陪伴未读与 Folia 快照解析顶栏文案与折叠播控按钮状态。"""
    capsule = compute_capsule_state(ctrl.app, ctrl._folia_now_playing)
    mode = capsule.get("mode")
    if mode == "notice":
        return capsule["left_text"], [], False
    if mode == "media":
        return capsule["left_text"], list(capsule.get("controls") or ()), bool(capsule.get("playing"))
    return fallback_summary, [], False
