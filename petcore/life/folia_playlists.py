# -*- coding: utf-8 -*-
"""folia_playlists.py — Folia 持久化歌单存储与聊天自然语言控歌单/队列/音量（纯 Python、零 Qt）。"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from typing import Any, Callable

from petcore.life.folia_client import FoliaStageClient, load_folia_config

LOG = logging.getLogger(__name__)

DEFAULT_PLAYLIST = "我喜欢的"
MAX_QUEUE_PUSH = 20
VOLUME_STEP = 15
_PLAYLISTS_VERSION = 0

_COVER_KEYWORDS = ("你唱", "翻唱", "大肥鱼唱", "唱给我听", "唱首歌", "唱一首", "cover")
_TRAIL_PUNCT_RE = re.compile(r"[\s。！？!?.~～、，,]+$")

_SAVE_CURRENT_RES = (
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:收藏|喜欢)(?:一下|起来)?"
        r"(?:这|当前|现在(?:在放)?(?:的)?)?首歌?(?:吧|了|呗)?$"
    ),
    re.compile(
        r"^(?:请|麻烦|帮我)?把(?:这|当前|现在(?:在放)?(?:的)?)?首歌?"
        r"(?:收藏|喜欢)(?:起来|一下|了|吧)?$"
    ),
)
_SAVE_TO_PLAYLIST_RE = re.compile(
    r"^(?:请|麻烦|帮我)?把(?:这|当前|现在(?:在放)?(?:的)?)?首歌?"
    r"(?:加到|加入|添加到|收藏到|放进|放到)(.+?)(?:歌单)?(?:里|中)?(?:吧|呗)?$"
)
_PLAY_MY_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:播放|放|播)(?:一下)?(?:我的歌单|我喜欢的歌单)(?:吧|呗)?$"
)
_PLAY_NAMED_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:播放|放|播)(?:一下)?(.+?)歌单(?:吧|呗)?$"
)
_LIST_PLAYLISTS_RES = (
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:看看|看下|看一下|查看|查查|列出|显示)"
        r"(?:一下)?(?:我的|所有)?歌单(?:列表)?(?:吧|呗)?$"
    ),
    re.compile(r"^(?:我)?(?:有|都有)(?:哪些|什么)歌单(?:呀|啊|呢|吗)?$"),
)
_QUEUE_RES = (
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:看看|看下|看一下|查看|查查|显示)"
        r"(?:一下)?(?:当前|现在)?(?:播放)?队列(?:里)?(?:有什么|有哪些|呗|吧)?$"
    ),
    re.compile(r"^(?:接下来|下一首|后面)(?:播什么|放什么|是什么|有什么)(?:呀|啊|呢)?$"),
    re.compile(r"^(?:播放)?队列里(?:有什么|有哪些|是啥|有啥)(?:呀|啊|呢)?$"),
)
_VOL_ABS_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:把)?(?:folia\s*)?(?:音乐|歌)?(?:的)?(?:音量|声音)"
    r"(?:调到|调成|设为|设到|放到|开到)\s*(\d{1,3})\s*%?$",
    re.IGNORECASE,
)
_VOL_DOWN_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:把)?(?:folia\s*)?(?:"
    r"(?:音乐|歌)?(?:的)?(?:音量|声音)(?:调|放|开)?(?:小|低)(?:一)?点(?:儿)?|"
    r"(?:音量|声音)?(?:调小|调低|降低|关小)(?:一)?点?(?:儿)?(?:音量|声音)?"
    r")(?:吧)?$",
    re.IGNORECASE,
)
_VOL_UP_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:把)?(?:folia\s*)?(?:"
    r"(?:音乐|歌)?(?:的)?(?:音量|声音)(?:调|放|开)?(?:大|高)(?:一)?点(?:儿)?|"
    r"(?:音量|声音)?(?:调大|调高|提高|开大)(?:一)?点?(?:儿)?(?:音量|声音)?"
    r")(?:吧)?$",
    re.IGNORECASE,
)


def folia_playlists_path(app_dir: str) -> str:
    return os.path.join(os.path.abspath(str(app_dir)), "data", "state", "folia_playlists.json")


def _default_data() -> dict[str, Any]:
    return {"playlists": [{"name": DEFAULT_PLAYLIST, "tracks": []}]}


def _clean_track(item: Any) -> dict[str, Any]:
    src = item if isinstance(item, dict) else {}
    cover = src.get("cover_url") or src.get("coverUrl") or src.get("cover") or ""
    added = src.get("added_at")
    return {
        "id": str(src.get("id") or src.get("song_ref") or "").strip(),
        "title": str(src.get("title") or "").strip(),
        "artist": str(src.get("artist") or "").strip(),
        "album": str(src.get("album") or "").strip(),
        "source": str(src.get("source") or "").strip(),
        "cover_url": str(cover).strip(),
        "added_at": added if added is not None else 0,
    }


def _normalize_data(data: Any) -> dict[str, Any]:
    playlists: list[dict[str, Any]] = []
    raw_list = data.get("playlists") if isinstance(data, dict) else None
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            raw_tracks = item.get("tracks") if isinstance(item.get("tracks"), list) else []
            playlists.append({"name": name, "tracks": [_clean_track(t) for t in raw_tracks]})
    if not any(p["name"] == DEFAULT_PLAYLIST for p in playlists):
        playlists.insert(0, {"name": DEFAULT_PLAYLIST, "tracks": []})
    return {"playlists": playlists}


def playlists_version() -> int:
    """模块级歌单版本号；每次 save_playlists 成功递增，供灵动岛检测歌单变更。"""
    return _PLAYLISTS_VERSION


def load_playlists(app_dir: str) -> dict[str, Any]:
    path = folia_playlists_path(app_dir)
    data: Any = None
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            LOG.warning("[folia_playlists] 读取歌单文件失败，使用默认歌单: %s", exc)
            data = None
    return _normalize_data(data)


def save_playlists(app_dir: str, data: dict[str, Any]) -> bool:
    path = folia_playlists_path(app_dir)
    parent = os.path.dirname(path)
    tmp_path = ""
    try:
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".folia_pl_", suffix=".tmp", dir=parent)
        payload = data if isinstance(data, dict) else _default_data()
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        global _PLAYLISTS_VERSION
        _PLAYLISTS_VERSION += 1
        return True
    except (OSError, TypeError, ValueError) as exc:
        LOG.warning("[folia_playlists] 保存歌单文件失败: %s", exc)
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as rm_exc:
                LOG.debug("[folia_playlists] 清理临时歌单文件失败: %s", rm_exc)
        return False


def list_playlist_names(app_dir: str) -> list[str]:
    data = load_playlists(app_dir)
    return [str(p.get("name") or "") for p in data.get("playlists", []) if p.get("name")]


def get_playlist(app_dir: str, name: str = DEFAULT_PLAYLIST) -> list[dict[str, Any]]:
    target = str(name or DEFAULT_PLAYLIST).strip() or DEFAULT_PLAYLIST
    data = load_playlists(app_dir)
    for playlist in data.get("playlists", []):
        if playlist.get("name") == target:
            return [dict(t) for t in playlist.get("tracks", []) if isinstance(t, dict)]
    return []


def _norm_key(val: Any) -> str:
    return str(val or "").strip().casefold()


def _same_track(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_id = _norm_key(left.get("id"))
    right_id = _norm_key(right.get("id"))
    if left_id and right_id and left_id == right_id:
        return True
    left_title = _norm_key(left.get("title"))
    right_title = _norm_key(right.get("title"))
    left_artist = _norm_key(left.get("artist"))
    right_artist = _norm_key(right.get("artist"))
    return bool(left_title and left_title == right_title and left_artist == right_artist)


def is_track_saved(
    app_dir: str, track: dict[str, Any], playlist_name: str = DEFAULT_PLAYLIST
) -> bool:
    if not isinstance(track, dict):
        return False
    candidate = _clean_track(track)
    return any(_same_track(candidate, saved) for saved in get_playlist(app_dir, playlist_name))


def add_track_to_playlist(
    app_dir: str, track: dict[str, Any], playlist_name: str = DEFAULT_PLAYLIST
) -> tuple[bool, str]:
    name = str(playlist_name or DEFAULT_PLAYLIST).strip() or DEFAULT_PLAYLIST
    if not isinstance(track, dict):
        return False, "这首歌信息不完整，没存进去呢"
    new_track = _clean_track(track)
    if not new_track["id"] and not new_track["title"]:
        return False, "这首歌信息不完整，没存进去呢"
    new_track["added_at"] = int(time.time())
    data = load_playlists(app_dir)
    playlists = data["playlists"]
    target = next((p for p in playlists if p.get("name") == name), None)
    if target is None:
        target = {"name": name, "tracks": []}
        playlists.append(target)
    tracks = target.setdefault("tracks", [])
    if any(_same_track(new_track, existing) for existing in tracks):
        label = new_track["title"] or "这首歌"
        return False, f"《{label}》已经在「{name}」歌单里啦～"
    tracks.append(new_track)
    if not save_playlists(app_dir, data):
        return False, "歌单保存失败了，稍后再试试看？"
    try:
        from petcore.memory.passive_portrait import record_music_preference
        record_music_preference(app_dir, new_track["title"], new_track["artist"], favorite=True)
    except Exception as exc:
        LOG.debug("[folia_playlists] 写入收藏画像跳过: %s", exc)
    label = new_track["title"] or "这首歌"
    return True, f"已把《{label}》加到「{name}」歌单啦～"


def remove_track_from_playlist(
    app_dir: str, track_id_or_title: str, playlist_name: str = DEFAULT_PLAYLIST
) -> bool:
    key = _norm_key(track_id_or_title)
    if not key:
        return False
    name = str(playlist_name or DEFAULT_PLAYLIST).strip() or DEFAULT_PLAYLIST
    data = load_playlists(app_dir)
    for playlist in data.get("playlists", []):
        if playlist.get("name") != name:
            continue
        tracks = playlist.get("tracks") or []
        kept = [
            t
            for t in tracks
            if not (_norm_key(t.get("id")) == key or _norm_key(t.get("title")) == key)
        ]
        if len(kept) == len(tracks):
            return False
        playlist["tracks"] = kept
        return save_playlists(app_dir, data)
    return False


def play_playlist_on_folia(
    app_dir: str, client: Any, playlist_name: str = DEFAULT_PLAYLIST
) -> dict[str, Any]:
    name = str(playlist_name or DEFAULT_PLAYLIST).strip() or DEFAULT_PLAYLIST
    tracks = get_playlist(app_dir, name)
    if not tracks:
        return {
            "ok": False,
            "reply": f"「{name}」里还没有歌呢，听到喜欢的跟我说「收藏这首歌」就能加进去～",
        }
    if client is None:
        return {"ok": False, "reply": "Folia 还没连上，确认一下设置里的 Stage API 开了没？"}
    first = tracks[0]
    try:
        res = client.play(first, append_to_queue=False)
    except Exception as exc:
        LOG.debug("[folia_playlists] 歌单首曲推送异常: %s", exc)
        res = {"ok": False}
    if not isinstance(res, dict) or not res.get("ok"):
        return {"ok": False, "reply": "让 Folia 开始播这个歌单时没成功，等会儿再试试看？"}
    count = 1
    for track in tracks[1:MAX_QUEUE_PUSH]:
        try:
            queued = client.play(track, append_to_queue=True)
        except Exception as exc:
            LOG.debug("[folia_playlists] 歌单队列推送异常: %s", exc)
            continue
        if isinstance(queued, dict) and queued.get("ok"):
            count += 1
    title = str(first.get("title") or "未知曲目").strip()
    return {
        "ok": True,
        "count": count,
        "first": first,
        "reply": f"开始播「{name}」啦（共 {count} 首），第一首是《{title}》～",
    }


def _handled(reply: str) -> dict[str, Any]:
    return {"handled": True, "reply": reply, "quick_options": [], "chip_context": None}


def _build_client(
    app_dir: str,
    cfg: dict[str, Any] | None,
    client_factory: Callable[[dict[str, Any]], Any] | None,
) -> Any | None:
    cfg_arg: dict[str, Any] | None = cfg if isinstance(cfg, dict) else None
    if cfg_arg is not None and "folia_cfg" not in cfg_arg and any(
        k in cfg_arg for k in ("token", "base_url", "enabled", "auto_launch")
    ):
        cfg_arg = {"folia_cfg": cfg_arg}
    loaded = load_folia_config(app_dir, cfg=cfg_arg)
    if not loaded.get("enabled"):
        return None
    if callable(client_factory):
        return client_factory(loaded)
    if not loaded.get("token"):
        return None
    return FoliaStageClient(
        loaded["base_url"],
        loaded["token"],
        exe_path=loaded["exe_path"],
        timeout_sec=3.5,
    )


def _coerce_artist(val: Any) -> str:
    if isinstance(val, list):
        parts: list[str] = []
        for item in val:
            name = item.get("name") if isinstance(item, dict) else item
            text = str(name or "").strip()
            if text:
                parts.append(text)
        return " / ".join(parts)
    if isinstance(val, dict):
        return str(val.get("name") or "").strip()
    return str(val or "").strip()


def _track_from_status(status: dict[str, Any]) -> dict[str, Any]:
    raw = status.get("raw") if isinstance(status.get("raw"), dict) else {}
    cur: dict[str, Any] = raw
    for key in ("currentTrack", "track", "current", "song"):
        if isinstance(raw.get(key), dict):
            cur = raw[key]
            break
    album_val = status.get("album") or cur.get("album") or cur.get("albumName") or ""
    if isinstance(album_val, dict):
        album_val = album_val.get("name") or ""
    cover = (
        status.get("cover_url")
        or status.get("coverUrl")
        or cur.get("cover_url")
        or cur.get("coverUrl")
        or cur.get("cover")
        or cur.get("picUrl")
        or ""
    )
    track_id = (
        status.get("id")
        or cur.get("songRef")
        or cur.get("trackId")
        or cur.get("id")
        or cur.get("songId")
        or ""
    )
    title = status.get("title") or cur.get("title") or cur.get("name") or cur.get("songName") or ""
    artist_raw = cur.get("artist") or cur.get("artists") or cur.get("singer")
    artist = status.get("artist") or _coerce_artist(artist_raw)
    source = status.get("source") or cur.get("source") or cur.get("provider") or cur.get("platform") or ""
    return {
        "id": str(track_id).strip(),
        "title": str(title).strip(),
        "artist": str(artist).strip(),
        "album": str(album_val).strip(),
        "source": str(source).strip(),
        "cover_url": str(cover).strip(),
    }


def _clean_playlist_name(raw: str) -> str:
    name = str(raw or "").strip().strip("《》「」『』\"'` ")
    if name.endswith("歌单") and len(name) > 2:
        name = name[:-2].strip()
    if name in ("", "我的", "我"):
        return DEFAULT_PLAYLIST
    return name


def _reply_playlists(app_dir: str) -> dict[str, Any]:
    data = load_playlists(app_dir)
    lines: list[str] = []
    for playlist in data.get("playlists", []):
        name = str(playlist.get("name") or "").strip()
        if not name:
            continue
        count = len(playlist.get("tracks") or [])
        lines.append(f"- {name}（{count} 首）")
    if not lines:
        return _handled("你还没有歌单呢，听到喜欢的跟我说「收藏这首歌」就能建一个～")
    return _handled("你现在有这些歌单：\n" + "\n".join(lines))


def _reply_queue(client: Any) -> dict[str, Any]:
    try:
        res = client.get_queue()
    except Exception as exc:
        LOG.debug("[folia_playlists] 查询播放队列异常: %s", exc)
        res = {"ok": False}
    if not isinstance(res, dict) or not res.get("ok"):
        return _handled("没拿到 Folia 的播放队列，确认一下它开着没？")
    tracks = res.get("tracks") if isinstance(res.get("tracks"), list) else []
    if not tracks:
        return _handled("播放队列现在是空的，想听什么直接跟我说～")
    lines: list[str] = []
    for idx, track in enumerate(tracks[:8], start=1):
        title = str(track.get("title") or "未知曲目").strip()
        artist = str(track.get("artist") or "").strip()
        lines.append(f"{idx}. {title} — {artist}" if artist else f"{idx}. {title}")
    more = f"\n…还有 {len(tracks) - 8} 首" if len(tracks) > 8 else ""
    return _handled(f"播放队列里现在有 {len(tracks)} 首：\n" + "\n".join(lines) + more)


def _handle_save_current(
    app_dir: str,
    playlist_name: str,
    client_factory: Callable[[dict[str, Any]], Any] | None,
    cfg: dict[str, Any] | None,
) -> dict[str, Any] | None:
    client = _build_client(app_dir, cfg, client_factory)
    if client is None:
        return None
    try:
        status = client.player_status()
    except Exception as exc:
        LOG.debug("[folia_playlists] 查询当前播放曲目异常: %s", exc)
        status = {"ok": False}
    if not isinstance(status, dict) or not status.get("ok"):
        return _handled("没拿到 Folia 的播放状态，确认一下它开着没？")
    track = _track_from_status(status)
    if not track["id"] and not track["title"]:
        return _handled("Folia 现在好像没在放歌呢，先放一首再来收藏吧～")
    _added, msg = add_track_to_playlist(app_dir, track, playlist_name)
    return _handled(msg)


def _handle_play_playlist(
    app_dir: str,
    playlist_name: str,
    client_factory: Callable[[dict[str, Any]], Any] | None,
    cfg: dict[str, Any] | None,
) -> dict[str, Any] | None:
    client = _build_client(app_dir, cfg, client_factory)
    if client is None:
        return None
    res = play_playlist_on_folia(app_dir, client, playlist_name)
    out = _handled(str(res.get("reply") or "歌单播放没成功，等会儿再试试看？"))
    out["ok"] = bool(res.get("ok"))
    if res.get("count") is not None:
        out["count"] = int(res.get("count") or 0)
    return out


def _handle_volume(
    app_dir: str,
    absolute: int | None,
    delta: int,
    client_factory: Callable[[dict[str, Any]], Any] | None,
    cfg: dict[str, Any] | None,
) -> dict[str, Any] | None:
    client = _build_client(app_dir, cfg, client_factory)
    if client is None:
        return None
    cur_vol = 50
    try:
        status = client.player_status()
        if isinstance(status, dict) and status.get("ok") and status.get("volume") is not None:
            cur_vol = int(float(status["volume"]))
    except Exception as exc:
        LOG.debug("[folia_playlists] 查询当前音量异常: %s", exc)
    if absolute is not None:
        target = max(0, min(100, int(absolute)))
    else:
        target = max(0, min(100, cur_vol + int(delta)))
    try:
        res = client.control("volume", value=target)
    except Exception as exc:
        LOG.debug("[folia_playlists] 调音量异常: %s", exc)
        res = {"ok": False}
    if not isinstance(res, dict) or not res.get("ok"):
        return _handled("调音量没成功，看看 Folia 这边有没有连上～")
    return _handled(f"音量调到 {target}% 啦～")


def handle_playlist_chat_command(
    app_dir: str,
    text: str,
    *,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw or len(raw) > 80 or raw.startswith("/"):
        return None
    low = raw.lower()
    if any(kw in low for kw in _COVER_KEYWORDS):
        return None
    cleaned = _TRAIL_PUNCT_RE.sub("", raw)
    if not cleaned:
        return None

    for pat in _SAVE_CURRENT_RES:
        if pat.match(cleaned):
            return _handle_save_current(app_dir, DEFAULT_PLAYLIST, client_factory, cfg)
    m_save = _SAVE_TO_PLAYLIST_RE.match(cleaned)
    if m_save:
        pl_name = _clean_playlist_name(m_save.group(1))
        return _handle_save_current(app_dir, pl_name, client_factory, cfg)

    if _PLAY_MY_RE.match(cleaned):
        return _handle_play_playlist(app_dir, DEFAULT_PLAYLIST, client_factory, cfg)
    m_play = _PLAY_NAMED_RE.match(cleaned)
    if m_play:
        pl_name = _clean_playlist_name(m_play.group(1))
        return _handle_play_playlist(app_dir, pl_name, client_factory, cfg)

    if any(pat.match(cleaned) for pat in _LIST_PLAYLISTS_RES):
        return _reply_playlists(app_dir)

    if any(pat.match(cleaned) for pat in _QUEUE_RES):
        client = _build_client(app_dir, cfg, client_factory)
        if client is None:
            return None
        return _reply_queue(client)

    m_abs = _VOL_ABS_RE.match(cleaned)
    if m_abs:
        val = max(0, min(100, int(m_abs.group(1))))
        return _handle_volume(app_dir, val, 0, client_factory, cfg)
    if _VOL_DOWN_RE.match(cleaned):
        return _handle_volume(app_dir, None, -VOLUME_STEP, client_factory, cfg)
    if _VOL_UP_RE.match(cleaned):
        return _handle_volume(app_dir, None, VOLUME_STEP, client_factory, cfg)
    return None


__all__ = [
    "DEFAULT_PLAYLIST",
    "add_track_to_playlist",
    "folia_playlists_path",
    "get_playlist",
    "handle_playlist_chat_command",
    "is_track_saved",
    "list_playlist_names",
    "load_playlists",
    "play_playlist_on_folia",
    "playlists_version",
    "remove_track_from_playlist",
    "save_playlists",
]
