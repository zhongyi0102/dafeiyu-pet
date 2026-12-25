# -*- coding: utf-8 -*-
"""folia_music.py — Folia 自然控歌与桌宠联动（纯 Python、零 Qt，含翻唱词一律放行）。"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Callable

from petcore.island.companion_sync import sync_island_music_state
from petcore.life.folia_client import FoliaStageClient, load_folia_config

LOG = logging.getLogger(__name__)

_COVER_KEYWORDS = (
    "你唱",
    "翻唱",
    "大肥鱼唱",
    "唱给我听",
    "唱首歌",
    "唱一首",
    "cover",
)

_NEXT_EXACT = frozenset({
    "切歌",
    "下一首",
    "切下一首",
    "换首歌",
    "换一首",
    "换首听听",
    "切下首歌",
    "来下一首",
    "播下一首",
    "跳到下一首",
})
_PREV_EXACT = frozenset({
    "上一首",
    "切上一首",
    "回上一首",
    "播上一首",
})
_PAUSE_EXACT = frozenset({
    "暂停播放",
    "暂停音乐",
    "把歌停一下",
    "先暂停歌",
    "停一下歌",
    "暂停歌",
    "音乐暂停",
    "暂停一下歌",
})
_PLAY_EXACT = frozenset({
    "继续播放",
    "继续放歌",
    "恢复播放",
    "继续听歌",
    "接着放歌",
    "继续音乐",
})
_NOW_PLAYING_EXACT = frozenset({
    "现在放的什么歌",
    "现在在放什么歌",
    "现在播的什么歌",
    "现在在播什么歌",
    "正在放什么歌",
    "folia在放什么",
    "folia在放什么歌",
    "folia在播什么",
    "folia在播什么歌",
    "这是什么歌",
})

_CTRL_PREFIX_RE = re.compile(r"^(?:请|麻烦|帮我|给我)?(?:把\s*)?(?:folia\s*)?", re.IGNORECASE)
_TRAIL_PUNCT_RE = re.compile(r"[\s。！？!?.~～、，,]+$")

_VOL_ABS_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:把)?(?:folia\s*)?(?:音乐|歌)?(?:的)?(?:音量|声音)"
    r"(?:调到|调成|设为|设到|放到|开到)\s*(\d{1,3})\s*%?$",
    re.IGNORECASE,
)
_VOL_DOWN_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:把)?(?:folia\s*)?(?:"
    r"(?:音量|声音)(?:调|放)?(?:小|低)(?:一)?点(?:儿)?|"
    r"(?:调小|调低|降低)(?:一)?点?(?:儿)?(?:音量|声音)"
    r")$",
    re.IGNORECASE,
)
_VOL_UP_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:把)?(?:folia\s*)?(?:"
    r"(?:音量|声音)(?:调|放)?(?:大|高)(?:一)?点(?:儿)?|"
    r"(?:调大|调高|提高)(?:一)?点?(?:儿)?(?:音量|声音)"
    r")$",
    re.IGNORECASE,
)

_APPEND_PATTERNS = (
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*)?把\s*(.+?)\s*(?:加入|加到|放到|塞进)"
        r"(?:下一首|播放队列|队列)(?:播放|播|放)?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*)?(?:下一首|排队|插队)"
        r"(?:放|播|播放|听)(?:一首|首)?\s*(.+)$",
        re.IGNORECASE,
    ),
)

_SEARCH_AND_PLAY_RE = re.compile(
    r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*|用\s*folia\s*)?搜(?:一下|一首|首歌|歌)?\s*(.+?)\s*"
    r"(?:并|然后|并且)?(?:播放|播一下|放一下|播|放)$",
    re.IGNORECASE,
)

_SEARCH_ONLY_PATTERNS = (
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*|用\s*folia\s*)搜(?:一下|一首|首歌|歌)?\s*[:：]?\s*(.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:请|麻烦|帮我)?搜(?:歌|首歌)\s*[:：]?\s*(.+)$",
        re.IGNORECASE,
    ),
)

_DIRECT_PLAY_PATTERNS = (
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*|用\s*folia\s*)?"
        r"(?:放一首|播一首|播放一首|听一首|放首|播首|听首|点一首|来一首)\s*(.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*|用\s*folia\s*)?"
        r"(?:播放|放一下|播一下|听一下)\s*(.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:请|麻烦|帮我)?(?:在\s*folia\s*|用\s*folia\s*)?"
        r"(?:放|播)(?!(?:心|假|下|弃|手|过|学|飞|松|空|置|大|小|宽|慢|轻|开|进|出|到|在|着|了|吧|呀|啊|呢|吗|么|这|那|个|一|点|回|走|生|屁|水|火|电|风|光|映|射|纵|任|肆|荡|牧|逐|逐))\s*(.{1,30})$",
        re.IGNORECASE,
    ),
)

_VAGUE_QUERIES = frozenset({"歌", "音乐", "一首歌", "首歌", "点歌", "什么", "东西"})
_NORM_STRIP_RE = re.compile(r"[\s《》「」『』\"'`·\-—_.,!！?？()（）\[\]【】]+")
_CLEAN_QUERY_EDGE_RE = re.compile(r"^[\s《》「」『』\"':：]+|[\s《》「」『』\"'。！？!?.~～]+$")
_CLEAN_QUERY_TAIL_PARTICLE_RE = re.compile(r"(?:吧|呀|啊|呗|哦|呢|哈|啦)$")


def _clean_query(raw: str) -> str:
    q = _CLEAN_QUERY_EDGE_RE.sub("", str(raw or "").strip())
    q = _CLEAN_QUERY_TAIL_PARTICLE_RE.sub("", q).strip()
    q = _CLEAN_QUERY_EDGE_RE.sub("", q)
    if not q or q in _VAGUE_QUERIES:
        return ""
    return q


def _contains_cover_keyword(text: str) -> bool:
    low = text.lower()
    return any(kw in low for kw in _COVER_KEYWORDS)


def _match_short_control(cleaned: str) -> dict[str, Any] | None:
    if len(cleaned) > 22:
        return None
    compact = re.sub(r"\s+", "", cleaned).lower()
    stripped = _CTRL_PREFIX_RE.sub("", cleaned).strip()
    compact_stripped = re.sub(r"\s+", "", stripped).lower()

    for cand in (compact, compact_stripped):
        if cand in _NEXT_EXACT:
            return {"intent": "control", "action": "next"}
        if cand in _PREV_EXACT:
            return {"intent": "control", "action": "prev"}
        if cand in _PAUSE_EXACT:
            return {"intent": "control", "action": "pause"}
        if cand in _PLAY_EXACT:
            return {"intent": "control", "action": "play"}
        if cand in _NOW_PLAYING_EXACT:
            return {"intent": "now_playing"}

    m_abs = _VOL_ABS_RE.match(cleaned)
    if m_abs:
        val = max(0, min(100, int(m_abs.group(1))))
        return {"intent": "volume", "delta": 0, "absolute": val}
    if _VOL_DOWN_RE.match(cleaned):
        return {"intent": "volume", "delta": -15, "absolute": None}
    if _VOL_UP_RE.match(cleaned):
        return {"intent": "volume", "delta": 15, "absolute": None}
    return None


def detect_folia_music_intent(text: str) -> dict[str, Any] | None:
    """识别 Folia 自然控歌意图；翻唱语句返回 None。"""
    raw = str(text or "").strip()
    if not raw or len(raw) > 80 or raw.startswith("/"):
        return None
    if _contains_cover_keyword(raw):
        return None

    cleaned = _TRAIL_PUNCT_RE.sub("", raw)
    if not cleaned:
        return None

    ctrl = _match_short_control(cleaned)
    if ctrl is not None:
        return ctrl

    for pat in _APPEND_PATTERNS:
        m = pat.match(cleaned)
        if m:
            q = _clean_query(m.group(1))
            if q:
                return {"intent": "search_play", "query": q, "append": True}

    m_sp = _SEARCH_AND_PLAY_RE.match(cleaned)
    if m_sp:
        q = _clean_query(m_sp.group(1))
        if q:
            return {"intent": "search_play", "query": q, "append": False}

    for pat in _SEARCH_ONLY_PATTERNS:
        m = pat.match(cleaned)
        if m:
            q = _clean_query(m.group(1))
            if q:
                return {"intent": "search_only", "query": q}

    for pat in _DIRECT_PLAY_PATTERNS:
        m = pat.match(cleaned)
        if m:
            q = _clean_query(m.group(1))
            if q:
                return {"intent": "search_play", "query": q, "append": False}

    return None


def _norm_compare(val: str) -> str:
    return _NORM_STRIP_RE.sub("", str(val or "").strip().lower())


def _is_exact_track_match(query: str, track: dict[str, Any]) -> bool:
    nq = _norm_compare(query)
    nt = _norm_compare(track.get("title") or "")
    na = _norm_compare(track.get("artist") or "")
    if not nq or not nt:
        return False
    if nq == nt:
        return True
    if na and nt in nq and na in nq:
        return True
    return False


def _format_track_label(track: dict[str, Any]) -> str:
    title = str(track.get("title") or "未知曲目").strip()
    artist = str(track.get("artist") or "").strip()
    return f"{title} — {artist}" if artist else title


def _make_pick_chip(index: int, track: dict[str, Any]) -> str:
    prefix = f"播{index} "
    title = str(track.get("title") or f"第{index}首").strip()
    max_title = 10 - len(prefix)
    if len(title) > max_title:
        title = title[: max(1, max_title - 1)] + "…"
    return f"{prefix}{title}"


def _build_pick_response(
    query: str, tracks: list[dict[str, Any]], *, append: bool = False
) -> dict[str, Any]:
    top = tracks[:3]
    lines = [f"{i}. {_format_track_label(t)}" for i, t in enumerate(top, start=1)]
    chips = [_make_pick_chip(i, t) for i, t in enumerate(top, start=1)]
    if len(chips) < 3:
        chips.append("先不听了")
    reply = f"在 Folia 找到这几首「{query}」，点一下就能播：\n" + "\n".join(lines)
    return {
        "handled": True,
        "reply": reply,
        "quick_options": chips[:3],
        "chip_context": {
            "kind": "folia_pick",
            "payload": {"tracks": top, "append": bool(append)},
        },
    }


def _unhandled() -> dict[str, Any]:
    return {"handled": False, "reply": "", "quick_options": [], "chip_context": None}


def _simple_handled(reply: str) -> dict[str, Any]:
    return {"handled": True, "reply": reply, "quick_options": [], "chip_context": None}


def build_folia_client(
    app_dir: str,
    *,
    cfg: dict[str, Any] | None = None,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
    timeout_sec: float = 3.5,
) -> tuple[dict[str, Any], Any | None]:
    """加载配置并构造 Folia 客户端；未启用或无 Token 返回 (cfg, None)。"""
    loaded = load_folia_config(app_dir, cfg=cfg)
    if not loaded.get("enabled") or not loaded.get("token"):
        return loaded, None
    if callable(client_factory):
        return loaded, client_factory(loaded)
    client = FoliaStageClient(
        loaded["base_url"],
        loaded["token"],
        exe_path=loaded["exe_path"],
        timeout_sec=timeout_sec,
    )
    return loaded, client


def _ensure_client_ready(cfg: dict[str, Any], client: Any) -> bool:
    if cfg.get("auto_launch", True):
        res = client.ensure_running()
        return bool(res.get("ok"))
    res = client.health()
    return bool(res.get("ok"))


def _sync_playing_state(host: Any, title: str, artist: str, *, playing: bool) -> None:
    if host is None:
        return
    try:
        sync_island_music_state(host, title=title, artist=artist, playing=playing)
    except Exception as exc:
        LOG.debug("[folia_music] 同步桌宠播歌状态失败: %s", exc)


_NO_PROVIDER_HINT = (
    "Folia 连上啦，不过里面还没有启用在线音源～"
    "去 Folia「设置 → 模组」把「洛雪聚合音源」打开（再确认「设置 → 音源」已启用），就能立刻搜歌播歌了。"
)


def _is_no_provider_error(res: dict[str, Any]) -> bool:
    if str(res.get("error_code") or "") == "NO_PROVIDER_ENABLED":
        return True
    err = str(res.get("error") or "").lower()
    return "provider is not registered" in err


def _play_single_track(
    client: Any, track: dict[str, Any], *, append: bool = False, host: Any = None
) -> dict[str, Any]:
    res = client.play(track, append_to_queue=append)
    if not res.get("ok"):
        if _is_no_provider_error(res):
            return _simple_handled(_NO_PROVIDER_HINT)
        return _simple_handled("刚刚让 Folia 播这首没成功，等会儿再试试看？")
    if not append and not _verify_playback_started(client):
        return _simple_handled(_PLAY_SINGLE_DEAD_REPLY)
    title = str(track.get("title") or "这首歌").strip()
    artist = str(track.get("artist") or "").strip()
    label = f"《{title}》" + (f"（{artist}）" if artist else "")
    if append:
        return _simple_handled(f"好嘞，把{label}塞进下一首排队啦～")
    _sync_playing_state(host, title, artist, playing=True)
    return _simple_handled(f"放上啦，现在是{label}，我戴上耳机陪你一起听～")


def _make_switch_chip(index: int, track: dict[str, Any]) -> str:
    prefix = f"换{index} "
    hint = str(track.get("artist") or track.get("title") or f"第{index}首").strip()
    max_hint = 10 - len(prefix)
    if len(hint) > max_hint:
        hint = hint[: max(1, max_hint - 1)] + "…"
    return f"{prefix}{hint}"


def _build_post_play_options(
    tracks: list[dict[str, Any]], chosen: dict[str, Any]
) -> tuple[list[str], dict[str, Any]]:
    top = tracks[:3]
    chosen_id = str(chosen.get("id") or "")
    chips: list[str] = []
    for idx, tr in enumerate(top, start=1):
        tr_id = str(tr.get("id") or "")
        if tr is chosen or (chosen_id and tr_id == chosen_id):
            continue
        chips.append(_make_switch_chip(idx, tr))
        if len(chips) >= 2:
            break
    if not chips:
        chips.append("换首听听")
    chips.append("暂停播放")
    return chips[:3], {
        "kind": "folia_pick",
        "payload": {"tracks": top, "append": False},
    }


MIN_VALID_TRACK_MS = 25_000


def _is_short_bogus_clip(st: dict[str, Any]) -> bool:
    """低于 25 秒的非零音频多为 VIP 提示语音。"""
    dur = st.get("duration_ms")
    return isinstance(dur, (int, float)) and 0 < dur < MIN_VALID_TRACK_MS


def _pause_safely(client: Any) -> None:
    try:
        client.control("pause")
    except Exception as exc:
        LOG.debug("[folia_music] 停止异常音源失败: %s", exc)


def _verify_playback_started(
    client: Any, *, sleep_fn: Callable[[float], None] = time.sleep
) -> bool:
    """确认已起播且非 VIP 短语音；失败时暂停。"""
    status_fn = getattr(client, "player_status", None)
    if not callable(status_fn):
        return True
    if os.environ.get("DFY_TEST_MODE") == "1" and sleep_fn is time.sleep:
        sleep_fn = lambda _s: None
    try:
        st = status_fn()
    except Exception as exc:
        LOG.debug("[folia_music] 验播状态查询失败，兼容放行: %s", exc)
        return True
    if not isinstance(st, dict):
        return True
    if _is_short_bogus_clip(st):
        _pause_safely(client)
        return False
    if st.get("playing") and ("duration_ms" not in st or (st.get("duration_ms") or 0) >= MIN_VALID_TRACK_MS):
        return True
    if not st.get("playing"):
        try:
            client.control("play")
        except Exception as exc:
            LOG.debug("[folia_music] 验播补发 resume 失败: %s", exc)
    for _ in range(2):
        sleep_fn(0.8)
        try:
            st = status_fn()
        except Exception as exc:
            LOG.debug("[folia_music] 验播复查失败，兼容放行: %s", exc)
            return True
        if not isinstance(st, dict):
            return True
        if _is_short_bogus_clip(st):
            _pause_safely(client)
            return False
        duration = st.get("duration_ms") or 0
        if isinstance(duration, (int, float)) and duration >= MIN_VALID_TRACK_MS:
            return True
        if st.get("playing") and "duration_ms" not in st:
            return True
    _pause_safely(client)
    LOG.debug("[folia_music] 音源起播失败：无有效时长或为短语音提示")
    return False


_PLAY_DEAD_REPLY = (
    "试了前几版都没能放出声（可能是音源受限），可以换个歌名或在 Folia 里手动切一下"
)
_PLAY_SINGLE_DEAD_REPLY = (
    "这首没能放出声（可能是音源受限），可以换个歌名或在 Folia 里手动切一下"
)


def _play_tracks_with_fallback(
    client: Any,
    tracks: list[dict[str, Any]],
    *,
    query: str = "",
    append: bool = False,
    host: Any = None,
) -> dict[str, Any]:
    """依次验播前 3 个候选，死链顺延下一首。"""
    chosen: dict[str, Any] | None = None
    last_res: dict[str, Any] = {"ok": True}
    for track in tracks[:3]:
        last_res = client.play(track, append_to_queue=append)
        if last_res.get("ok") and (append or _verify_playback_started(client)):
            chosen = track
            break
        if _is_no_provider_error(last_res):
            break

    if chosen is None:
        if _is_no_provider_error(last_res):
            return _simple_handled(_NO_PROVIDER_HINT)
        return _simple_handled(_PLAY_DEAD_REPLY)

    title = str(chosen.get("title") or "这首歌").strip()
    artist = str(chosen.get("artist") or "").strip()
    label = f"《{title}》" + (f"（{artist}）" if artist else "")
    if append:
        return _simple_handled(f"好嘞，把{label}塞进下一首排队啦～")
    _sync_playing_state(host, title, artist, playing=True)
    chips, chip_ctx = _build_post_play_options(tracks, chosen)
    return {
        "handled": True,
        "reply": f"放上啦，现在是{label}，我戴上耳机陪你一起听～",
        "quick_options": chips,
        "chip_context": chip_ctx,
    }


def _exec_search(
    client: Any, intent_dict: dict[str, Any], *, host: Any = None
) -> dict[str, Any]:
    query = str(intent_dict.get("query") or "").strip()
    append = bool(intent_dict.get("append", False))
    search_only = intent_dict.get("intent") == "search_only"
    res = client.search(query, limit=5)
    if not res.get("ok"):
        if _is_no_provider_error(res):
            return _simple_handled(_NO_PROVIDER_HINT)
        return _simple_handled("Folia 搜歌没连上或出错了，要不换个关键词试试？")
    tracks = res.get("tracks") or []
    if not tracks:
        return _simple_handled(f"在 Folia 里没搜到「{query}」，要不要换个歌名或加上歌手名？")
    if search_only:
        out = _build_pick_response(query, tracks, append=False)
    elif len(tracks) == 1 or append or _is_exact_track_match(query, tracks[0]):
        out = _play_tracks_with_fallback(
            client, tracks, query=query, append=append, host=host
        )
    else:
        out = _build_pick_response(query, tracks, append=False)
    if res.get("degraded_from_hub") and out.get("reply"):
        out["reply"] += (
            "\n（小提醒：Folia 左侧最底部「高级 → 模组」页里的「洛雪聚合音源」紫色开关还没开，"
            "目前回退到了旧洛雪单源；打开那个紫色开关就能搜出四平台原唱啦～）"
        )
    return out


def _exec_control(client: Any, action: str, *, host: Any = None) -> dict[str, Any]:
    res = client.control(action)
    if not res.get("ok"):
        return _simple_handled("Folia 没响应这个播控指令，看看播放器是不是卡住啦？")
    if action == "pause":
        _sync_playing_state(host, "", "", playing=False)
        return _simple_handled("好，先帮你暂停啦，想接着听再喊我～")

    title, artist = "", ""
    try:
        st = client.player_status()
        if st.get("ok"):
            title = str(st.get("title") or "").strip()
            artist = str(st.get("artist") or "").strip()
    except Exception as exc:
        LOG.debug("[folia_music] 播控后查询曲目状态失败: %s", exc)

    if title:
        _sync_playing_state(host, title, artist, playing=True)
    if action == "next":
        return _simple_handled(
            f"切好啦，下一首是《{title}》～" if title else "切到下一首啦，听听看合不合耳朵～"
        )
    if action == "prev":
        return _simple_handled(
            f"切回上一首《{title}》啦～" if title else "切回上一首啦～"
        )
    return _simple_handled(
        f"继续放《{title}》啦～" if title else "继续播啦～"
    )


def _exec_volume(client: Any, intent_dict: dict[str, Any]) -> dict[str, Any]:
    absolute = intent_dict.get("absolute")
    delta = int(intent_dict.get("delta") or 0)
    if absolute is not None:
        target = max(0, min(100, int(absolute)))
    else:
        cur_vol = 50
        try:
            st = client.player_status()
            if st.get("ok") and st.get("volume") is not None:
                cur_vol = int(float(st["volume"]))
        except Exception as exc:
            LOG.debug("[folia_music] 查询当前音量失败，按默认 50 调整: %s", exc)
        target = max(0, min(100, cur_vol + delta))
    res = client.control("volume", value=target)
    if not res.get("ok"):
        return _simple_handled("调音量没成功，看看 Folia 这边有没有连上～")
    return _simple_handled(f"音量调到 {target}% 啦～")


def _exec_now_playing(client: Any, *, host: Any = None) -> dict[str, Any]:
    st = client.player_status()
    if not st.get("ok"):
        return _simple_handled("没拿到 Folia 的播放状态，确认一下它开着没？")
    title = str(st.get("title") or "").strip()
    artist = str(st.get("artist") or "").strip()
    playing = bool(st.get("playing"))
    if not title:
        return _simple_handled("Folia 现在好像没在放歌呢，想听什么告诉我～")
    _sync_playing_state(host, title, artist, playing=playing)
    label = f"《{title}》" + (f"（{artist}）" if artist else "")
    if playing:
        return _simple_handled(f"Folia 现在正放着{label}呢～")
    return _simple_handled(f"Folia 当前停在{label}，现在是暂停状态～")


def execute_folia_music_intent(
    app_dir: str,
    intent_dict: dict[str, Any],
    *,
    host: Any = None,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """执行 Folia 音乐指令；未配置时返回 handled=False。"""
    if not isinstance(intent_dict, dict):
        return _unhandled()
    host_cfg = getattr(host, "cfg", None) if host is not None else None
    cfg, client = build_folia_client(
        app_dir,
        cfg=host_cfg if isinstance(host_cfg, dict) else None,
        client_factory=client_factory,
    )
    if client is None:
        return _unhandled()

    try:
        if not _ensure_client_ready(cfg, client):
            return _simple_handled("Folia 还没连上，确认一下设置里的 Stage API 开了没？")

        kind = str(intent_dict.get("intent") or "").strip()
        if kind in ("search_play", "search_only"):
            return _exec_search(client, intent_dict, host=host)
        if kind == "control":
            return _exec_control(client, str(intent_dict.get("action") or ""), host=host)
        if kind == "volume":
            return _exec_volume(client, intent_dict)
        if kind == "now_playing":
            return _exec_now_playing(client, host=host)
    except Exception as exc:
        LOG.debug("[folia_music] 执行 Folia 音乐指令异常: %s", exc)
        return _simple_handled("刚刚连 Folia 出了一点小状况，稍后再试试看？")
    return _unhandled()


def handle_folia_music_request(app_dir, text, *, host=None, client_factory=None):
    from petcore.life.folia_playlists import handle_playlist_chat_command
    cfg = getattr(host, "cfg", None) if host is not None else None
    res = handle_playlist_chat_command(app_dir, text, client_factory=client_factory, cfg=cfg if isinstance(cfg, dict) else None)
    if isinstance(res, dict) and res.get("handled"):
        return res
    intent = detect_folia_music_intent(text)
    return _unhandled() if intent is None else execute_folia_music_intent(app_dir, intent, host=host, client_factory=client_factory)


def play_folia_track_selection(
    app_dir: str,
    track: dict[str, Any],
    *,
    append: bool = False,
    host: Any = None,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """供 QuickChipsBar 选歌芯片直调播放指定候选曲目。"""
    host_cfg = getattr(host, "cfg", None) if host is not None else None
    cfg, client = build_folia_client(
        app_dir,
        cfg=host_cfg if isinstance(host_cfg, dict) else None,
        client_factory=client_factory,
    )
    if client is None:
        return _unhandled()
    try:
        if not _ensure_client_ready(cfg, client):
            return _simple_handled("Folia 还没连上，确认一下设置里的 Stage API 开了没？")
        return _play_single_track(client, track, append=append, host=host)
    except Exception as exc:
        LOG.debug("[folia_music] 选歌芯片播放异常: %s", exc)
        return _simple_handled("点播这首歌时 Folia 没响应，待会儿再试试？")


def control_folia_next_if_available(
    app_dir: str,
    *,
    host: Any = None,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """供芯片「换首听听」在 Folia 已连通时切下一首并同步曲目。"""
    host_cfg = getattr(host, "cfg", None) if host is not None else None
    cfg, client = build_folia_client(
        app_dir,
        cfg=host_cfg if isinstance(host_cfg, dict) else None,
        client_factory=client_factory,
        timeout_sec=1.5,
    )
    if client is None:
        return _unhandled()
    try:
        if not client.health().get("ok"):
            return _unhandled()
        res = _exec_control(client, "next", host=host)
        if res.get("handled"):
            return {"handled": True, "reply": res["reply"], "action": "folia_next_track"}
    except Exception as exc:
        LOG.debug("[folia_music] Folia 切下一首失败: %s", exc)
    return _unhandled()


__all__ = [
    "build_folia_client",
    "control_folia_next_if_available",
    "detect_folia_music_intent",
    "execute_folia_music_intent",
    "handle_folia_music_request",
    "play_folia_track_selection",
]
