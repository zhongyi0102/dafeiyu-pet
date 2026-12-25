# -*- coding: utf-8 -*-
"""folia_bridge.py — 灵动岛 × Folia 播放状态/控制/封面桥接（纯逻辑、零 Qt）。

歌词：Folia Stage API 的 `/stage/lyrics` 仅支持 POST 写入歌词源，没有读取当前行的接口，
故 `lyric_line` 恒为空串（不编造接口）。
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

LOG = logging.getLogger(__name__)

STATUS_TIMEOUT = 1.2
COVER_MAX_BYTES = 2 * 1024 * 1024
_CONTROL_ACTIONS = ("prev", "next", "pause", "play", "toggle")


@dataclass
class FoliaNowPlaying:
    active: bool = False
    playing: bool = False
    title: str = ""
    artist: str = ""
    album: str = ""
    cover_url: str = ""
    position_ms: int = 0
    duration_ms: int = 0
    lyric_line: str = ""
    updated_ts: float = 0.0


def _to_int(value: Any) -> int:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _artist_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        parts = [(a.get("name") if isinstance(a, dict) else a) for a in raw]
        return " / ".join(str(p).strip() for p in parts if p and str(p).strip())
    if isinstance(raw, dict):
        return str(raw.get("name") or "").strip()
    return ""


def parse_status(raw: Any, now: float | None = None) -> FoliaNowPlaying:
    """解析 `/stage/player/status` 的 data 字段（已解包）。"""
    ts = time.time() if now is None else now
    if not isinstance(raw, dict):
        return FoliaNowPlaying(updated_ts=ts)
    cur = raw.get("current") or raw.get("track") or raw.get("currentTrack") or {}
    if not isinstance(cur, dict):
        cur = {}
    state = str(raw.get("playerState") or raw.get("state") or "").strip().upper()
    title = str(cur.get("title") or cur.get("name") or "").strip()
    playing = state == "PLAYING" if state else bool(raw.get("playing") or raw.get("isPlaying"))
    return FoliaNowPlaying(
        active=bool(title) and state != "IDLE",
        playing=playing and bool(title),
        title=title,
        artist=_artist_text(cur.get("artist") or cur.get("artists")),
        album=str(cur.get("album") or "").strip() if not isinstance(cur.get("album"), dict)
        else str(cur["album"].get("name") or "").strip(),
        cover_url=str(cur.get("coverUrl") or cur.get("cover") or "").strip(),
        position_ms=_to_int(raw.get("positionMs")),
        duration_ms=_to_int(cur.get("durationMs") or raw.get("durationMs")),
        lyric_line="",
        updated_ts=ts,
    )


def cover_cache_path(app_dir: str, url: str) -> str:
    """封面缓存路径；仅允许 http(s) URL，非法返回空串。"""
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    name = hashlib.sha1(url.strip().encode("utf-8")).hexdigest() + ".img"
    return os.path.join(app_dir, "data", "cache", "folia_cover", name)


def fetch_cover(app_dir: str, url: str, timeout: float = 3.0,
                opener: Callable[..., Any] | None = None) -> str | None:
    """同步下载封面到缓存并返回路径；失败/非法/超大返回 None。调用方应在后台线程调用。"""
    path = cover_cache_path(app_dir, url)
    if not path:
        return None
    if os.path.isfile(path):
        return path
    if opener is None and os.environ.get("DFY_TEST_MODE") == "1":
        return None
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(url.strip(), timeout=timeout) as resp:
            data = resp.read(COVER_MAX_BYTES + 1)
        if not data or len(data) > COVER_MAX_BYTES:
            return None
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        return path
    except (OSError, ValueError) as exc:
        LOG.debug("[island.folia_bridge] 封面下载失败: %s", exc)
        return None


class FoliaBridge:
    def __init__(self, app_dir: str, client_factory: Callable[[], Any] | None = None,
                 min_interval: float = 1.0) -> None:
        self.app_dir = app_dir
        self._factory = client_factory
        self.min_interval = max(0.0, float(min_interval))
        self._last_poll = 0.0
        self._last = FoliaNowPlaying()

    def _client(self) -> Any:
        if self._factory is not None:
            return self._factory()
        if os.environ.get("DFY_TEST_MODE") == "1":
            return None
        from petcore.life.folia_client import FoliaStageClient, load_folia_config
        cfg = load_folia_config(self.app_dir)
        if not cfg.get("enabled", True) or not cfg.get("token"):
            return None
        return FoliaStageClient(cfg.get("base_url", ""), cfg.get("token", ""),
                                exe_path=cfg.get("exe_path", ""), timeout_sec=STATUS_TIMEOUT)

    def snapshot(self, force: bool = False) -> FoliaNowPlaying:
        now = time.monotonic()
        if not force and self._last_poll and now - self._last_poll < self.min_interval:
            return self._last
        self._last_poll = now
        self._last = self._poll()
        return self._last

    def _poll(self) -> FoliaNowPlaying:
        try:
            client = self._client()
            if client is None:
                return FoliaNowPlaying(updated_ts=time.time())
            res = client._request("GET", "/stage/player/status", timeout=STATUS_TIMEOUT)
            if not isinstance(res, dict) or not res.get("ok"):
                return FoliaNowPlaying(updated_ts=time.time())
            from petcore.life.folia_client import _unwrap_data
            return parse_status(_unwrap_data(res.get("data")))
        except Exception as exc:  # 离线/配置异常一律降级，不影响灵动岛
            LOG.debug("[island.folia_bridge] 读取 Folia 状态失败: %s", exc)
            return FoliaNowPlaying(updated_ts=time.time())

    def control(self, action: str, host: Any = None, *, value: Any = None) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        if act not in _CONTROL_ACTIONS and act != "volume":
            return {"ok": False, "action": act, "error": f"不支持的指令: {act}"}
        try:
            client = self._client()
            if client is None:
                return {"ok": False, "action": act, "error": "Folia 未配置或不可用"}
            res = client.control(act, value=value) if value is not None else client.control(act)
        except Exception as exc:
            LOG.debug("[island.folia_bridge] 控制 Folia 失败: %s", exc)
            return {"ok": False, "action": act, "error": str(exc)}
        if isinstance(res, dict) and res.get("ok"):
            snap = self.snapshot(force=True)
            if host is not None:
                from petcore.island.companion_sync import sync_island_music_state
                sync_island_music_state(host, title=snap.title, artist=snap.artist,
                                        playing=snap.playing)
        return res if isinstance(res, dict) else {"ok": False, "action": act}

    def get_queue(self) -> list[dict[str, Any]]:
        try:
            client = self._client()
            if client is None or not hasattr(client, "get_queue"):
                return []
            res = client.get_queue()
            if isinstance(res, dict) and res.get("ok"):
                return list(res.get("tracks") or ())
        except Exception as exc:
            LOG.debug("[island.folia_bridge] 读取 Folia 队列失败: %s", exc)
        return []
