# -*- coding: utf-8 -*-
"""media_observer.py — Windows GSMTC 零开销媒体观察器（纯 Python 零 Qt）。

封装 Windows 原生 `winrt.windows.media.control.GlobalSystemMediaTransportControlsSessionManager`：
  - 零录屏、零 OCR，直接读取系统正在播放的音视频标题、作者、播放进度与状态；
  - 缺依赖或 `DFY_TEST_MODE=1`（且未注入 mock provider）时优雅降级返回 `None`；
  - 自动识别平台（`bilibili` / `youtube` / `netease` / `qqmusic` / `spotify` / `potplayer` / `other`）；
  - 切歌/切视频时自动发布 `music.track_changed` 到 `PetEventBus`。
"""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from petcore.events import EVT_MUSIC_TRACK_CHANGED, PetEvent, PetEventBus, get_event_bus

_PLAYBACK_STATUS_MAP: Dict[int, str] = {
    0: "closed",
    1: "opened",
    2: "changing",
    3: "stopped",
    4: "playing",
    5: "paused",
}


@dataclass(frozen=True)
class MediaSnapshot:
    app_id: str
    platform: str
    title: str
    artist: str
    position_sec: float
    duration_sec: float
    status: str
    captured_at: float

    @property
    def track_key(self) -> str:
        return f"{self.platform}|{self.title.strip()}|{self.artist.strip()}"

    @property
    def progress_ratio(self) -> float:
        if self.duration_sec <= 0.0:
            return 0.0
        return max(0.0, min(1.0, self.position_sec / self.duration_sec))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "app_id": self.app_id,
            "platform": self.platform,
            "title": self.title,
            "artist": self.artist,
            "position_sec": round(float(self.position_sec), 2),
            "duration_sec": round(float(self.duration_sec), 2),
            "status": self.status,
            "captured_at": float(self.captured_at),
        }


def detect_media_platform(app_id: str, title: str = "", artist: str = "") -> str:
    """根据 AUMID 与媒体标题/作者自动识别主流音视频平台。"""
    aid = (app_id or "").strip().lower()
    meta = f"{title or ''} {artist or ''}".lower()

    if "bilibili" in aid or "bili" in aid or "哔哩哔哩" in meta or "bilibili" in meta:
        return "bilibili"
    if "youtube" in aid or "youtube" in meta:
        return "youtube"
    if "cloudmusic" in aid or "netease" in aid or "网易云" in meta:
        return "netease"
    if "qqmusic" in aid or "qq音乐" in meta:
        return "qqmusic"
    if "spotify" in aid or "spotify" in meta:
        return "spotify"
    if "potplayer" in aid or "potplayer" in meta:
        return "potplayer"
    return "other"


def _td_to_seconds(val: Any) -> float:
    if val is None:
        return 0.0
    if hasattr(val, "total_seconds"):
        try:
            return max(0.0, float(val.total_seconds()))
        except Exception:
            return 0.0
    if hasattr(val, "duration"):
        # WinRT TimeSpan ticks = 100 nanoseconds
        try:
            return max(0.0, float(val.duration) / 10_000_000.0)
        except Exception:
            return 0.0
    try:
        return max(0.0, float(val))
    except Exception:
        return 0.0


async def _read_gsmtc_async() -> Optional[MediaSnapshot]:
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        )
    except Exception:
        return None

    manager = await SessionManager.request_async()
    session = manager.get_current_session()
    if session is None:
        return None

    app_id = str(getattr(session, "source_app_user_model_id", "") or "")
    props = await session.try_get_media_properties_async()
    title = str(getattr(props, "title", "") or "").strip()
    artist = str(getattr(props, "artist", "") or "").strip()

    timeline = session.get_timeline_properties()
    position_sec = _td_to_seconds(getattr(timeline, "position", None))
    duration_sec = _td_to_seconds(getattr(timeline, "end_time", None))

    pb_info = session.get_playback_info()
    raw_status = getattr(pb_info, "playback_status", None)
    status = _PLAYBACK_STATUS_MAP.get(int(raw_status), "unknown") if raw_status is not None else "unknown"
    platform = detect_media_platform(app_id, title=title, artist=artist)

    return MediaSnapshot(
        app_id=app_id,
        platform=platform,
        title=title,
        artist=artist,
        position_sec=position_sec,
        duration_sec=duration_sec,
        status=status,
        captured_at=time.time(),
    )


def read_windows_gsmtc_snapshot() -> Optional[MediaSnapshot]:
    """同步读取当前 Windows GSMTC 媒体快照；无依赖/无会话/测试模式返回 `None`。"""
    if str(os.environ.get("DFY_TEST_MODE", "")).strip() == "1":
        return None
    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_read_gsmtc_async())
        finally:
            loop.close()
    except Exception:
        return None


class GSMTCMediaObserver:
    """Windows GSMTC 媒体观察器（支持注入 provider 供隔离单测，自动推送切歌事件）。"""

    def __init__(
        self,
        *,
        provider: Optional[Callable[[], Optional[MediaSnapshot]]] = None,
        event_bus: Optional[PetEventBus] = None,
    ) -> None:
        self._provider = provider
        self._event_bus = event_bus
        self._last_snapshot: Optional[MediaSnapshot] = None

    def _bus(self) -> PetEventBus:
        return self._event_bus if self._event_bus is not None else get_event_bus()

    @property
    def last_snapshot(self) -> Optional[MediaSnapshot]:
        return self._last_snapshot

    def poll(self) -> Optional[MediaSnapshot]:
        """轮询一次媒体快照；若曲目/视频变化则向 `PetEventBus` 发布 `music.track_changed`。"""
        try:
            snap = self._provider() if self._provider is not None else read_windows_gsmtc_snapshot()
        except Exception:
            snap = None

        if snap is None:
            return None

        # 规范化 platform（防止外部 provider 未填 platform）
        if not snap.platform:
            snap = MediaSnapshot(
                app_id=snap.app_id,
                platform=detect_media_platform(snap.app_id, snap.title, snap.artist),
                title=snap.title,
                artist=snap.artist,
                position_sec=snap.position_sec,
                duration_sec=snap.duration_sec,
                status=snap.status,
                captured_at=snap.captured_at,
            )

        prev = self._last_snapshot
        self._last_snapshot = snap

        if snap.title and (prev is None or prev.track_key != snap.track_key):
            self._bus().publish(
                PetEvent(
                    type=EVT_MUSIC_TRACK_CHANGED,
                    source="media_observer",
                    payload=snap.to_dict(),
                    priority=55,
                )
            )
        return snap
