# -*- coding: utf-8 -*-
"""companion_tick.py — ProactiveDomain 与 CompanionProactiveBridge 的轻量桥接助手。

纯逻辑模块：不导入 Qt 或上层 UI 模块，所有跨层访问均通过宿主 duck-typing 安全取值。
"""

from __future__ import annotations

import importlib
import logging
import os
import time
from typing import Any

from petcore.proactive.companion_bridge import CompanionProactiveBridge

LOG = logging.getLogger(__name__)

_WELCOME_CAPABILITIES = frozenset({
    "morning_ritual",
    "night_ritual",
    "milestone_greeting",
})

def _resolve_app_dir(host: Any) -> str:
    rt = getattr(host, "_app_runtime", None)
    if isinstance(rt, dict) and rt.get("APP_DIR"):
        return str(rt["APP_DIR"])
    app_dir = getattr(host, "app_dir", "")
    if app_dir:
        return str(app_dir)
    from petcore.consts import APP_DIR
    return str(APP_DIR)

def get_companion_bridge(host: Any) -> CompanionProactiveBridge | None:
    """在宿主上懒初始化并返回 CompanionProactiveBridge（异常隔离，永不阻塞主流程）。"""
    existing = getattr(host, "_companion_bridge", None)
    if existing is not None:
        return existing
    try:
        bridge = CompanionProactiveBridge(_resolve_app_dir(host))
        host._companion_bridge = bridge
        return bridge
    except Exception as exc:
        LOG.debug("[companion_tick] 初始化 CompanionProactiveBridge 失败: %s", exc)
        return None

def _safe_idle_sec(host: Any, explicit_idle: float | None) -> float:
    if explicit_idle is not None:
        try:
            return max(0.0, float(explicit_idle))
        except (TypeError, ValueError):
            return 0.0
    try:
        rt = getattr(host, "_app_runtime", None)
        pro = rt.get("PRO") if isinstance(rt, dict) else None
        fn = getattr(pro, "input_idle_seconds", None)
        if callable(fn):
            return max(0.0, float(fn() or 0.0))
    except Exception as exc:
        LOG.debug("[companion_tick] 读取输入空闲时长失败: %s", exc)
    return 0.0

def _safe_recent_messages(host: Any) -> list[dict[str, Any]]:
    try:
        cw = getattr(host, "chat_window", None)
        msgs = getattr(cw, "messages", None) if cw is not None else None
        if isinstance(msgs, list):
            return [m for m in msgs[-10:] if isinstance(m, dict)]
    except Exception as exc:
        LOG.debug("[companion_tick] 读取最近聊天消息失败: %s", exc)
    return []


_FOLIA_POLL_MIN_INTERVAL_SEC = 25.0

def _sync_folia_now_playing_if_due(host: Any) -> dict[str, Any] | None:
    """带 25s 最小节流轻量轮询 Folia 播放态并同步到 host._island_music_state（异常隔离）。"""
    if host is None:
        return None
    try:
        now = time.monotonic()
        last_poll = getattr(host, "_folia_last_poll_mono", None)
        if isinstance(last_poll, (int, float)) and (now - float(last_poll)) < _FOLIA_POLL_MIN_INTERVAL_SEC:
            return None

        injected_factory = getattr(host, "_folia_client_factory", None)
        if os.environ.get("DFY_TEST_MODE") == "1" and not callable(injected_factory):
            return None

        from petcore.island.companion_sync import sync_island_music_state
        from petcore.life.folia_client import FoliaStageClient, load_folia_config

        app_dir = _resolve_app_dir(host)
        host_cfg = getattr(host, "cfg", None)
        cfg = load_folia_config(app_dir, cfg=host_cfg if isinstance(host_cfg, dict) else None)
        if not cfg.get("enabled") or not cfg.get("token"):
            return None

        host._folia_last_poll_mono = now
        if callable(injected_factory):
            client = injected_factory(cfg)
        else:
            client = FoliaStageClient(
                cfg["base_url"],
                cfg["token"],
                exe_path=cfg["exe_path"],
                timeout_sec=1.2,
            )
        if client is None:
            return None

        st = client.player_status()
        if not isinstance(st, dict) or not st.get("ok"):
            return None
        title = str(st.get("title") or "").strip()
        artist = str(st.get("artist") or "").strip()
        playing = bool(st.get("playing")) and bool(title)
        if playing:
            host._folia_synced_music = True
            return sync_island_music_state(host, title=title, artist=artist, playing=True)
        if getattr(host, "_folia_synced_music", False):
            host._folia_synced_music = False
            return sync_island_music_state(host, title="", artist="", playing=False)
    except Exception as exc:
        LOG.debug("[companion_tick] 同步 Folia 播放态失败: %s", exc)
    return None

def _collect_watch_along_signals(host: Any, info_map: dict[str, Any]) -> dict[str, Any]:
    """轻量读取宿主已缓存的媒体/前台窗口上下文（零阻塞、零额外 Win32 轮询）。"""
    out: dict[str, Any] = {}
    try:
        win_title = str(info_map.get("window_title") or info_map.get("title") or "").strip()
        app_name = str(info_map.get("app_name") or info_map.get("proc") or "").strip()
        if win_title:
            out["window_title"] = win_title
        if app_name:
            out["app_name"] = app_name
        if info_map.get("dwell_sec") is not None:
            out["dwell_sec"] = float(info_map.get("dwell_sec") or 0.0)
        if info_map.get("vision_allowed") is not None:
            out["vision_allowed"] = bool(info_map.get("vision_allowed"))
        if info_map.get("visual_hint"):
            out["visual_hint"] = str(info_map.get("visual_hint") or "").strip()
        if info_map.get("gaming") or info_map.get("is_gaming"):
            out["is_gaming"] = True
    except Exception as exc:
        LOG.debug("[companion_tick] 读取前台窗口上下文失败: %s", exc)

    _sync_folia_now_playing_if_due(host)

    try:
        island_music = getattr(host, "_island_music_state", None)
        if isinstance(island_music, dict):
            if island_music.get("playing"):
                i_title = str(island_music.get("title") or "").strip()
                i_artist = str(island_music.get("artist") or "").strip()
                if i_title:
                    out["music_title"] = i_title
                    if i_artist:
                        out["music_artist"] = i_artist
        if "music_title" not in out:
            direct_title = str(
                getattr(host, "media_title", "") or getattr(host, "music_title", "") or ""
            ).strip()
            if direct_title:
                out["music_title"] = direct_title
        media_snap = (
            getattr(host, "media_info", None)
            or getattr(host, "_last_media_snapshot", None)
            or getattr(getattr(host, "media_observer", None), "last_snapshot", None)
        )
        if media_snap is not None:
            out["media_info"] = media_snap
        player = getattr(host, "music_player", None)
        if player is not None and "music_title" not in out:
            playing: Any = True
            try:
                raw_playing = getattr(player, "is_playing", getattr(player, "playing", True))
                playing = bool(raw_playing()) if callable(raw_playing) else bool(raw_playing)
            except Exception as exc:
                LOG.debug("[companion_tick] 检查播放器播放态失败: %s", exc)
                playing = False
            if playing:
                cur_song = getattr(player, "current_song", None)
                if isinstance(cur_song, dict):
                    p_title = str(cur_song.get("title") or cur_song.get("name") or "").strip()
                    p_artist = str(cur_song.get("artist") or "").strip()
                else:
                    p_title = str(
                        getattr(player, "current_title", "")
                        or getattr(player, "song_title", "")
                        or getattr(player, "track_title", "")
                        or getattr(player, "title", "")
                        or (cur_song if isinstance(cur_song, str) else "")
                        or ""
                    ).strip()
                    p_artist = str(
                        getattr(player, "current_artist", "") or getattr(player, "artist", "") or ""
                    ).strip()
                if p_title:
                    out["music_title"] = p_title
                    if p_artist:
                        out["music_artist"] = p_artist
    except Exception as exc:
        LOG.debug("[companion_tick] 读取宿主媒体上下文失败: %s", exc)

    try:
        host_cfg = getattr(host, "cfg", None)
        if isinstance(host_cfg, dict):
            if host_cfg.get("watch_along_mode"):
                out["watch_along_mode"] = str(host_cfg.get("watch_along_mode"))
            if "watch_along_vision_allowed" in host_cfg and "vision_allowed" not in out:
                out["vision_allowed"] = bool(host_cfg.get("watch_along_vision_allowed"))
            if host_cfg.get("watch_along_enabled") is False:
                out["watch_along_enabled"] = False
        elif getattr(host, "watch_along_mode", None):
            out["watch_along_mode"] = str(getattr(host, "watch_along_mode"))
    except Exception as exc:
        LOG.debug("[companion_tick] 读取共时陪伴配置失败: %s", exc)
    return out

def build_companion_signals(
    host: Any,
    cfg: dict[str, Any] | None = None,
    *,
    idle_sec: float | None = None,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """安全构造 CompanionProactiveBridge.evaluate_proactive_tick 所需的轻量信号字典。"""
    info_map = info if isinstance(info, dict) else (getattr(host, "_pro_last_info", None) or {})
    if not isinstance(info_map, dict):
        info_map = {}

    in_dnd = False
    try:
        dnd_fn = getattr(host, "_in_dnd", None)
        if callable(dnd_fn):
            in_dnd = bool(dnd_fn())
    except Exception as exc:
        LOG.debug("[companion_tick] 读取免打扰状态失败: %s", exc)

    is_voice_call = False
    try:
        cw = getattr(host, "chat_window", None)
        is_voice_call = bool(getattr(getattr(cw, "call_engine", None), "active", False))
    except Exception as exc:
        LOG.debug("[companion_tick] 读取通话状态失败: %s", exc)

    city = ""
    try:
        host_cfg = getattr(host, "cfg", None)
        if isinstance(host_cfg, dict):
            city = str(host_cfg.get("weather_city") or host_cfg.get("city") or "")
    except Exception as exc:
        LOG.debug("[companion_tick] 读取城市配置失败: %s", exc)

    weather_snap = getattr(host, "_weather_snap", None) or getattr(host, "_last_weather_snap", None)
    if not isinstance(weather_snap, dict):
        weather_snap = None

    proactive_ignored = False
    try:
        st = getattr(host, "_pro_state", None)
        streak = int(getattr(st, "ignored_streak", 0) or 0)
        proactive_ignored = streak >= 2
    except Exception as exc:
        LOG.debug("[companion_tick] 读取忽略连续次数失败: %s", exc)

    rt = getattr(host, "_app_runtime", None)
    time_mod = rt.get("time") if isinstance(rt, dict) and rt.get("time") is not None else time
    try:
        lt = time_mod.localtime()
        hour, minute = int(lt.tm_hour), int(lt.tm_min)
    except Exception:
        lt = time.localtime()
        hour, minute = int(lt.tm_hour), int(lt.tm_min)

    signals = {
        "is_fullscreen": bool(info_map.get("fullscreen", False)),
        "is_voice_call": is_voice_call,
        "is_focus_mode": bool(getattr(host, "chat_paused", False)),
        "user_typing": bool(info_map.get("user_typing", False)),
        "in_dnd": in_dnd,
        "idle_sec": _safe_idle_sec(host, idle_sec),
        "city": city,
        "weather_snap": weather_snap,
        "recent_messages": _safe_recent_messages(host),
        "proactive_ignored": proactive_ignored,
        "hour": hour,
        "minute": minute,
    }
    signals.update(_collect_watch_along_signals(host, info_map))
    return signals

def clear_pet_proactive_unread(host: Any) -> None:
    """清零主桌宠上的主动搭话未读留痕并同步刷新灵动岛摘要。"""
    pet = getattr(host, "main_pet", None)
    clear_fn = getattr(pet, "clear_proactive_unread", None)
    if callable(clear_fn):
        clear_fn()
    try:
        from petcore.island.companion_sync import refresh_island_companion_header
        refresh_island_companion_header(host)
    except Exception as exc:
        LOG.debug("[companion_tick] 清零未读后刷新灵动岛摘要失败: %s", exc)

def _extract_chip_context(item: dict[str, Any], cap: str) -> dict[str, Any]:
    """从主动搭话 item 提取芯片直达动作所需的轻量上下文（kind + payload）。"""
    payload: dict[str, Any] = {}
    sources = [item]
    res = item.get("result")
    if isinstance(res, dict):
        sources.append(res)
    for src in sources:
        for key in ("capsule_id", "question_id", "quiz_id", "id", "title"):
            val = src.get(key)
            if val is not None and str(val).strip() and key not in payload:
                payload[key] = str(val).strip()
    return {"kind": str(cap or "").strip(), "payload": payload}

def apply_proactive_quick_options(
    host: Any,
    options: Any,
    *,
    chip_context: dict[str, Any] | None = None,
) -> bool:
    """将主动搭话附带的短选项填充到聊天窗 quick_chips_bar，并暂存芯片上下文。"""
    opts = [str(x).strip() for x in (options or []) if str(x).strip()]
    if not opts:
        return False
    cw = getattr(host, "chat_window", None)
    bar = getattr(cw, "quick_chips_bar", None) if cw is not None else None
    set_chips = getattr(bar, "set_chips", None)
    if callable(set_chips):
        if isinstance(chip_context, dict):
            cw._last_chip_context = dict(chip_context)
        set_chips(opts)
        return True
    return False

def sync_proactive_unread_on_chat_open(host: Any) -> None:
    """主动打开聊天窗时消痕，并一次性带出未消费的待接话短选项。"""
    clear_pet_proactive_unread(host)
    pend = getattr(host, "_pro_pending", None)
    if isinstance(pend, dict) and pend.get("quick_options"):
        opts = pend.pop("quick_options", None)
        chip_ctx = pend.pop("chip_context", None)
        try:
            apply_proactive_quick_options(host, opts, chip_context=chip_ctx)
        except Exception as exc:
            LOG.debug("[companion_tick] 打开聊天窗同步短选项失败: %s", exc)

def handle_proactive_clicked(host: Any) -> bool:
    """用户点击主动搭话气泡/留痕：消痕、记录采纳、打开聊天窗并填充短选项。"""
    pend = getattr(host, "_pro_pending", None)
    if not pend:
        return False
    clear_pet_proactive_unread(host)
    try:
        host._pro_state.mark_clicked()
        host._pro_state.mark_adopted()
    except Exception as exc:
        LOG.debug("[companion_tick] 记录主动采纳统计失败: %s", exc)
    try:
        notify_companion_reaction(host, True)
    except Exception as exc:
        host._app_runtime["log"](
            "[主动] 透传互动反馈失败: %s" % exc,
            host._app_runtime["logging"].DEBUG,
        )
    quick_options = list(pend.get("quick_options") or [])
    chip_ctx = pend.get("chip_context") if isinstance(pend.get("chip_context"), dict) else None
    host._pro_pending = None
    try:
        open_fn = getattr(host, "_open_chat", None) or getattr(host, "open_chat", None)
        if callable(open_fn):
            open_fn()
        cw = getattr(host, "chat_window", None)
        if cw is not None:
            info = pend.get("info") or {}
            extra = "（刚才在看 %s）" % info.get("proc") if info.get("proc") else ""
            apply_proactive_quick_options(host, quick_options, chip_context=chip_ctx)
            host._app_runtime["log"]("[主动] 已打开聊天并带入短选项%s" % extra)
    except Exception as exc:
        host._app_runtime["log"](
            "[主动] 带入聊天失败: %s: %s" % (type(exc).__name__, exc),
            host._app_runtime["logging"].WARNING,
        )
    return True

def _extract_item_facts(item: dict[str, Any]) -> tuple[str, ...]:
    raw_facts = item.get("preserve_facts")
    if isinstance(raw_facts, (list, tuple)):
        return tuple(str(x).strip() for x in raw_facts if str(x).strip())
    if isinstance(raw_facts, str) and raw_facts.strip():
        return (raw_facts.strip(),)
    return ()

def _should_polish_async(host: Any, item: dict[str, Any]) -> bool:
    if item.get("async_polish") is not None:
        return bool(item.get("async_polish"))
    explicit_flag = getattr(host, "_companion_polish_async", None)
    if explicit_flag is not None:
        return bool(explicit_flag)
    if callable(getattr(host, "_companion_polish_fn", None)):
        return False
    cfg = getattr(host, "cfg", None)
    if isinstance(cfg, dict) and cfg.get("companion_polish_async") is False:
        return False
    return True

def _emit_companion_delivery(
    host: Any,
    final_msg: str,
    cap: str,
    welcome: bool,
    opts: list[str],
    *,
    media_kind: str = "",
    chip_context: dict[str, Any] | None = None,
) -> None:
    if not final_msg:
        return
    host._on_proactive_say(final_msg, welcome)
    host._last_companion_cap = cap or "companion"
    try:
        from petcore.island.companion_sync import refresh_island_companion_header
        refresh_island_companion_header(host)
    except Exception as exc:
        LOG.debug("[companion_tick] 播报后刷新灵动岛摘要失败: %s", exc)

    try:
        in_dnd = False
        dnd_fn = getattr(host, "_in_dnd", None)
        if callable(dnd_fn):
            in_dnd = bool(dnd_fn())
        from petcore.pet.companion_motion import trigger_companion_motion
        trigger_companion_motion(
            getattr(host, "main_pet", None),
            cap or "companion",
            media_kind=media_kind,
            in_dnd=in_dnd,
        )
    except Exception as exc:
        LOG.debug("[companion_tick] 触发桌宠联动动作失败: %s", exc)

    try:
        from petcore.memory.field_feedback import FieldFeedbackStore
        FieldFeedbackStore(_resolve_app_dir(host)).record_proactive_outcome(
            cap or "companion",
            "shown",
            message=final_msg,
        )
    except Exception as exc:
        LOG.debug("[companion_tick] 记录 proactive shown 遥测失败: %s", exc)

    if opts:
        pend = getattr(host, "_pro_pending", None)
        if isinstance(pend, dict):
            pend["quick_options"] = list(opts)
            if isinstance(chip_context, dict):
                pend["chip_context"] = dict(chip_context)
        try:
            cw = getattr(host, "chat_window", None)
            bar = getattr(cw, "quick_chips_bar", None) if cw is not None else None
            if bar is not None and callable(getattr(bar, "set_chips", None)):
                if isinstance(chip_context, dict):
                    cw._last_chip_context = dict(chip_context)
                bar.set_chips(opts)
        except Exception as exc:
            LOG.debug("[companion_tick] 更新 quick_chips_bar 失败: %s", exc)

def deliver_companion_item(host: Any, item: dict[str, Any]) -> bool:
    """通过既有 _on_proactive_say 播报轻消息，并透传 quick_options 到芯片栏。"""
    msg = str(item.get("message") or "").strip()
    if not msg:
        return False
    cap = str(item.get("capability") or item.get("kind") or "")
    welcome = cap in _WELCOME_CAPABILITIES
    quick_options = item.get("quick_options")
    opts = (
        [str(x).strip() for x in quick_options if str(x).strip()]
        if isinstance(quick_options, (list, tuple))
        else []
    )
    preserve_facts = _extract_item_facts(item)
    context_hints = str(item.get("context_hints") or "").strip()
    media_kind = str(item.get("media_kind") or "").strip().lower()
    chip_context = _extract_chip_context(item, cap)
    async_mode = _should_polish_async(host, item)

    from petcore.proactive.companion_polish import dispatch_companion_message

    dispatched = dispatch_companion_message(
        host,
        msg,
        cap_name=cap,
        quick_options=opts or None,
        deliver_fn=lambda final_msg: _emit_companion_delivery(
            host,
            final_msg,
            cap,
            welcome,
            opts,
            media_kind=media_kind,
            chip_context=chip_context,
        ),
        async_mode=async_mode,
        timeout_sec=3.0,
        preserve_facts=preserve_facts,
        context_hints=context_hints,
    )
    return bool(dispatched)

def _callback_outcome(pet: Any, sched: Any, outcome: str, trigger: bool = False) -> None:
    try:
        sched.record_outcome(outcome)
    except Exception as exc:
        LOG.debug("callback outcome err: %s", exc)
    fn = getattr(pet, "start_voice_call", None) or getattr(pet, "_start_voice_call", None)
    if trigger and callable(fn):
        try:
            fn()
        except Exception as exc:
            LOG.debug("callback trigger err: %s", exc)

def _pop_incoming_callback_card(pet: Any, sched: Any) -> None:
    try:
        core = importlib.import_module("PySide6.QtCore")
        widgets = importlib.import_module("PySide6.QtWidgets")
        if widgets.QApplication.instance() is None:
            return
        card_cls = importlib.import_module("petcore.chat.incoming_call_card").IncomingCallCard
    except Exception as exc:
        LOG.debug("load card failed: %s", exc)
        return

    def _show() -> None:
        try:
            card = card_cls()
            card.accepted.connect(lambda: _callback_outcome(pet, sched, "accepted", True))
            card.declined.connect(lambda: _callback_outcome(pet, sched, "declined"))
            card.missed.connect(lambda: _callback_outcome(pet, sched, "timeout"))
            card.show()
        except Exception as exc:
            LOG.debug("show card failed: %s", exc)

    core.QTimer.singleShot(0, _show)

def maybe_trigger_companion_callback(
    pet: Any, now: float | None = None, *, force_allow_test: bool = False
) -> bool:
    if not force_allow_test and os.environ.get("DFY_TEST_MODE") == "1":
        return False
    if getattr(pet, "_voice_call_active", False):
        return False
    dnd_fn = getattr(pet, "_in_dnd", None)
    try:
        in_dnd = bool(dnd_fn()) if callable(dnd_fn) else False
    except Exception as exc:
        LOG.debug("read dnd err: %s", exc)
        in_dnd = False
    try:
        sched_cls = importlib.import_module("petcore.chat.call_diary").CallBackScheduler
        sched = sched_cls(_resolve_app_dir(pet))
        ok, _reason = sched.can_callback(now_ts=now, in_dnd=in_dnd)
        if not ok:
            return False
        sched.record_attempt("companion_callback", now_ts=now)
    except Exception as exc:
        LOG.debug("callback failed: %s", exc)
        return False
    hook = getattr(pet, "show_incoming_callback_card", None)
    if callable(hook):
        try:
            hook()
        except Exception as exc:
            LOG.debug("callback hook err: %s", exc)
        return True
    _pop_incoming_callback_card(pet, sched)
    return True

def run_companion_tick(
    host: Any,
    cfg: dict[str, Any] | None = None,
    *,
    idle_sec: float | None = None,
    info: dict[str, Any] | None = None,
) -> bool:
    """执行一次 CompanionProactiveBridge 评估与播报；命中返回 True。"""
    try:
        hit = _tick_core(host, cfg, idle_sec, info)
    except Exception as exc:
        LOG.debug("run_companion_tick failed: %s", exc)
        hit = False
    try:
        maybe_trigger_companion_callback(host)
    except Exception as exc:
        LOG.debug("callback tick failed: %s", exc)
    return hit

def _tick_core(host, cfg, idle_sec, info) -> bool:
    if isinstance(cfg, dict) and cfg.get("companion_bridge_enabled") is False:
        return False
    bridge = get_companion_bridge(host)
    if bridge is None:
        return False
    try:
        signals = build_companion_signals(host, cfg, idle_sec=idle_sec, info=info)
        items = bridge.evaluate_proactive_tick(signals)
    except Exception as exc:
        LOG.debug("[companion_tick] evaluate_proactive_tick 异常: %s", exc)
        return False
    if not items or not isinstance(items[0], dict):
        return False
    try:
        return deliver_companion_item(host, items[0])
    except Exception as exc:
        LOG.debug("[companion_tick] 播报 companion 消息异常: %s", exc)
        return False

def notify_companion_reaction(host: Any, engaged: bool) -> None:
    """将用户点击主动气泡等互动反馈安全透传给 CompanionProactiveBridge。"""
    bridge = getattr(host, "_companion_bridge", None)
    if bridge is None:
        return
    try:
        bridge.record_user_reaction(bool(engaged))
    except Exception as exc:
        LOG.debug("[companion_tick] record_user_reaction 异常: %s", exc)
    try:
        from petcore.memory.field_feedback import FieldFeedbackStore
        cap = str(getattr(host, "_last_companion_cap", "") or "companion")
        outcome = "clicked" if bool(engaged) else "ignored"
        FieldFeedbackStore(_resolve_app_dir(host)).record_proactive_outcome(cap, outcome)
    except Exception as exc:
        LOG.debug("[companion_tick] 记录 proactive reaction 遥测失败: %s", exc)
