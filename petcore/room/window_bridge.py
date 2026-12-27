# -*- coding: utf-8 -*-
"""window_bridge.py — 将 CompanionHubWidget 二合一绑定到 ChatWindow 与三轨实时数据流。"""
from __future__ import annotations

import datetime
import os
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor

from petcore.app import entry_sync


def is_dark_theme_dict(theme: Any) -> bool:
    """根据主题字典背景色亮度判断当前是否为深色主题。"""
    if not isinstance(theme, dict):
        return False
    bg = str(theme.get("bg") or theme.get("chat_bg") or "").strip()
    if not bg:
        return False
    c = QColor(bg)
    if not c.isValid():
        return False
    luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return luma < 128.0


def _resolve_app_dir(win) -> str:
    pet = getattr(win, "pet", None)
    for obj in (pet, getattr(win, "app", None)):
        for attr in ("app_dir", "APP_DIR"):
            val = getattr(obj, attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip()
    try:
        from petcore import consts as _C
        return str(getattr(_C, "APP_DIR", "") or "")
    except Exception:
        return ""


def _resolve_weather(win) -> str:
    pet = getattr(win, "pet", None)
    for attr in ("weather_summary", "_weather_summary", "current_weather"):
        val = getattr(pet, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _resolve_avatar(win):
    pet = getattr(win, "pet", None)
    if pet is not None:
        try:
            ft = getattr(pet, "_frame_turn", None)
            if ft is not None and callable(getattr(ft, "frame_anim_active", None)) and ft.frame_anim_active():
                fp = ft.current_frame_pix()
                if fp is not None and not fp.isNull():
                    return fp
        except Exception:
            pass
        try:
            key = pet._sprite_key() if callable(getattr(pet, "_sprite_key", None)) else None
            sprites = getattr(pet, "sprites", None)
            if key and isinstance(sprites, dict):
                sp = sprites.get((key[0], key[1]))
                if sp is not None and not sp.isNull():
                    return sp
        except Exception:
            pass
    pix = getattr(win, "_avatar_pix", None)
    if pix is not None and hasattr(pix, "isNull") and not pix.isNull():
        return pix
    return None


def _resolve_room_bg_dir() -> str:
    try:
        from petcore import consts as _C
        bdir = str(getattr(_C, "BUNDLE_DIR", "") or getattr(_C, "APP_DIR", "") or "")
        return os.path.join(bdir, "assets", "room") if bdir else ""
    except Exception:
        return ""


class CompanionRoomBridge:
    """ChatWindow 二合一伴侣小屋桥接器（组合注入，零 Mixin）。"""

    _IMMERSIVE_ATTRS = (
        "sidebar", "drag_handle", "sidebar_mini",
        "quick_chips_bar", "input_card", "token_label",
    )

    def __init__(self, win, hub) -> None:
        self._win = win
        self._hub = hub
        self._immersive = False
        self._saved_vis: dict[str, bool] = {}
        self._tab_input_saved: dict[str, bool] = {}
        self._mic_level = 0.0
        self._play_level = 0.0
        self._voice_bound_ids: set[int] = set()
        self._polishing_days: set[str] = set()
        self._anim_timer = QTimer(hub)
        self._anim_timer.setInterval(120)
        self._anim_timer.timeout.connect(self._sync_live_pet_frame)
        self._hub.set_embedded_in_chat(True)
        self._hub.stage().set_background_dir(_resolve_room_bg_dir())
        self._restore_saved_season()
        self._wire_hub_signals()

    def _restore_saved_season(self) -> None:
        try:
            cfg = getattr(getattr(self._win, "pet", None), "cfg", None)
            mode = (cfg.get("room") or {}).get("season_mode", "auto") if isinstance(cfg, dict) else "auto"
            self._hub.set_season_mode(str(mode or "auto"), emit=False)
        except Exception:
            pass

    def _wire_hub_signals(self) -> None:
        h = self._hub
        h.back_to_chat_requested.connect(self.close_room)
        h.immersive_toggled.connect(self.set_immersive)
        h.tab_changed.connect(self._sync_tab_input_visibility)
        h.season_changed.connect(self._on_season_changed)
        h.call_toggle_requested.connect(self._on_call_toggle)
        h.collect_toggled.connect(self._on_collect_toggled)
        h.postcard_replied.connect(self._on_postcard_replied)
        h.send_today_postcard_requested.connect(self._on_send_today_postcard)
        h.memory_edited.connect(self._on_memory_edited)
        h.memory_forgotten.connect(self._on_memory_forgotten)
        h.memory_added.connect(self._on_memory_added)
        h.pet_patted.connect(self._on_pet_patted)

    def _sync_live_pet_frame(self) -> None:
        if not self.is_room_open() or self._hub.active_tab() != "room":
            self._anim_timer.stop()
            return
        pix = _resolve_avatar(self._win)
        if pix is not None:
            self._hub.stage().set_pet_pixmap(pix)

    def _sync_tab_input_visibility(self, tab: str) -> None:
        if self._immersive or not self.is_room_open():
            return
        hide_input = tab != "room"
        for name in ("quick_chips_bar", "input_card", "token_label"):
            w = getattr(self._win, name, None)
            if w is None or not hasattr(w, "isHidden"):
                continue
            if hide_input:
                if name not in self._tab_input_saved:
                    self._tab_input_saved[name] = not bool(w.isHidden())
                w.hide()
            elif name in self._tab_input_saved:
                if self._tab_input_saved.pop(name):
                    w.show()
        if tab == "room":
            self._anim_timer.start()
        else:
            self._anim_timer.stop()

    def _restore_tab_input_visibility(self) -> None:
        for name, was_vis in list(self._tab_input_saved.items()):
            w = getattr(self._win, name, None)
            if w is not None and was_vis:
                w.show()
        self._tab_input_saved.clear()

    def is_room_open(self) -> bool:
        stack = getattr(self._win, "body_stack", None)
        return stack is not None and stack.currentWidget() is self._hub

    def open_room(self, tab: str = "room") -> None:
        self.refresh_data(advance_arc=True)
        self._hub.set_active_tab(tab)
        stack = getattr(self._win, "body_stack", None)
        if stack is not None:
            stack.setCurrentWidget(self._hub)
        self._sync_topbar_active(True)
        self._sync_tab_input_visibility(self._hub.active_tab())

    def close_room(self) -> None:
        self._anim_timer.stop()
        if self._immersive:
            self.set_immersive(False)
        self._restore_tab_input_visibility()
        stack = getattr(self._win, "body_stack", None)
        if stack is not None:
            stack.setCurrentIndex(0)
        self._sync_topbar_active(False)

    def toggle_room(self) -> None:
        if self.is_room_open():
            self.close_room()
        else:
            self.open_room("room")

    def set_immersive(self, active: bool) -> None:
        flag = bool(active)
        if flag == self._immersive:
            return
        self._immersive = flag
        if flag:
            self._saved_vis.clear()
            for name in self._IMMERSIVE_ATTRS:
                w = getattr(self._win, name, None)
                if w is not None and hasattr(w, "isHidden"):
                    self._saved_vis[name] = not bool(w.isHidden())
                    w.hide()
        else:
            for name, was_vis in list(self._saved_vis.items()):
                w = getattr(self._win, name, None)
                if w is not None and was_vis:
                    w.show()
            self._saved_vis.clear()
        self._hub.set_immersive(flag)

    def sync_theme(self, theme_dict: Any) -> None:
        self._hub.set_dark_mode(is_dark_theme_dict(theme_dict))

    def bind_voice_engine(self, eng) -> None:
        if eng is None or id(eng) in self._voice_bound_ids:
            return
        self._voice_bound_ids.add(id(eng))
        if hasattr(eng, "state_changed"):
            eng.state_changed.connect(self._hub.set_voice_call_state)
        if hasattr(eng, "level_changed"):
            eng.level_changed.connect(self._on_mic_level)
        if hasattr(eng, "play_level_changed"):
            eng.play_level_changed.connect(self._on_play_level)

    def refresh_data(self, *, advance_arc: bool = False) -> None:
        app_dir = _resolve_app_dir(self._win)
        weather = _resolve_weather(self._win)
        hour = datetime.datetime.now().hour
        arc_summary = self._load_arc_summary(app_dir, weather, advance=advance_arc)
        self._hub.set_room_context(hour, weather, arc_summary, _resolve_avatar(self._win))
        self._hub.set_now_playing(self._resolve_now_playing())
        self._hub.set_companion_days(self._resolve_companion_days())
        self._refresh_postcards(app_dir)
        self._refresh_memories(app_dir)

    def _resolve_now_playing(self) -> str:
        mp = getattr(self._win, "mini_player", None)
        if mp is not None:
            for attr in ("current_title", "_title", "track_title"):
                val = getattr(mp, attr, None)
                if callable(val):
                    try:
                        val = val()
                    except Exception:
                        val = ""
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return ""

    def _resolve_companion_days(self) -> int:
        pet = getattr(self._win, "pet", None)
        care = getattr(pet, "_care", None)
        for attr in ("days_together", "companion_days", "streak_days"):
            val = getattr(care, attr, None)
            if callable(val):
                try:
                    val = val()
                except Exception:
                    val = 0
            if isinstance(val, (int, float)) and val > 0:
                return int(val)
        return 0

    def _load_arc_summary(self, app_dir: str, weather: str, *, advance: bool) -> str:
        if not app_dir:
            return ""
        try:
            from petcore.memory.life_arc import LifeArcStore
            store = LifeArcStore(app_dir)
            entry = store.advance_on_return(weather=weather) if advance else None
            if advance and entry is not None:
                self._maybe_schedule_arc_polish(store, entry, app_dir, weather)
                self._hub.set_postcard_badge(True)
            souvenirs = store.souvenirs() if callable(getattr(store, "souvenirs", None)) else []
            self._hub.set_souvenirs(souvenirs)
            recent = store.recent_entries(limit=1)
            if recent:
                return f"{recent[0].title} · {recent[0].summary}"
            return store.build_arc_prompt_hint(weather=weather)
        except Exception:
            return ""

    def _maybe_schedule_arc_polish(self, store, entry, app_dir: str, weather: str) -> None:
        if os.environ.get("DFY_TEST_MODE") == "1" or store.last_polish_day() == entry.date_str:
            return
        pet = getattr(self._win, "pet", None)
        cfg_fn = getattr(pet, "_chat_cfg", None)
        if not callable(cfg_fn):
            return
        try:
            base_url, api_key, model = cfg_fn()
        except Exception:
            return
        if not api_key or not base_url or not model:
            return
        msgs = list(getattr(self._win, "messages", []) or [])[-12:]

        def _worker() -> None:
            try:
                from petcore.http_client import http_post_json
                from petcore.memory.life_arc_polish import polish_life_arc_entry

                def _call(prompt: str) -> str:
                    url = base_url.rstrip("/") + "/chat/completions"
                    resp = http_post_json(
                        url,
                        {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 120},
                        headers={"Authorization": f"Bearer {api_key}"},
                        timeout=15,
                    )
                    return str(((resp or {}).get("choices") or [{}])[0].get("message", {}).get("content") or "")

                polish_life_arc_entry(
                    store, entry, app_dir=app_dir, recent_messages=msgs, llm_polish=_call, weather=weather,
                )
            except Exception:
                pass
            finally:
                self._polishing_days.discard(entry.date_str)

        if entry.date_str in self._polishing_days:
            return
        self._polishing_days.add(entry.date_str)
        import threading
        threading.Thread(target=_worker, name="dfy-arc-polish", daemon=True).start()

    def _refresh_postcards(self, app_dir: str) -> None:
        if not app_dir:
            self._hub.set_postcards([])
            return
        try:
            from petcore.memory.postcard_store import PostcardStore
            items = PostcardStore(app_dir).list_postcards()
            self._hub.set_postcards(items)
        except Exception:
            self._hub.set_postcards([])

    def _refresh_memories(self, app_dir: str) -> None:
        mem_store = getattr(getattr(self._win, "pet", None), "memory", None)
        if mem_store is None or not app_dir:
            self._hub.set_memories([])
            return
        try:
            from petcore.memory.companion_memory_view import CompanionMemoryView
            entries = CompanionMemoryView(mem_store, app_dir).list_entries(limit=80)
            self._hub.set_memories(entries)
        except Exception:
            self._hub.set_memories([])

    def _sync_topbar_active(self, active: bool) -> None:
        tb = getattr(self._win, "top_bar", None)
        fn = getattr(tb, "set_room_active", None)
        if callable(fn):
            fn(bool(active))

    def _on_mic_level(self, lvl: float) -> None:
        self._mic_level = float(lvl or 0.0)
        self._hub.set_voice_levels(self._mic_level, self._play_level)

    def _on_play_level(self, lvl: float) -> None:
        self._play_level = float(lvl or 0.0)
        self._hub.set_voice_levels(self._mic_level, self._play_level)
        push = getattr(getattr(getattr(self._win, "pet", None), "_voice_coordinator", None), "push_speech_level", None)
        if callable(push):
            try:
                push(self._play_level)
            except Exception:
                pass

    def get_shared_entry_state(self):
        return entry_sync.snapshot_entry_state(getattr(self._win, "pet", None), self._win)

    def _on_call_toggle(self) -> None:
        tb = getattr(self._win, "top_bar", None)
        sig = getattr(tb, "call_toggled", None)
        if sig is not None and hasattr(sig, "emit"):
            sig.emit()

    def _on_collect_toggled(self, card_id: str) -> None:
        app_dir = _resolve_app_dir(self._win)
        if not app_dir or not card_id:
            return
        try:
            from petcore.memory.postcard_store import PostcardStore
            PostcardStore(app_dir).toggle_collect(card_id)
            self._refresh_postcards(app_dir)
        except Exception:
            pass

    def _on_memory_edited(self, mem_id: str, new_text: str) -> None:
        app_dir = _resolve_app_dir(self._win)
        mem_store = getattr(getattr(self._win, "pet", None), "memory", None)
        if not app_dir or mem_store is None:
            return
        try:
            from petcore.memory.companion_memory_view import CompanionMemoryView
            CompanionMemoryView(mem_store, app_dir).edit_entry(mem_id, new_text)
            self._refresh_memories(app_dir)
        except Exception:
            pass

    def _on_memory_forgotten(self, mem_id: str) -> None:
        app_dir = _resolve_app_dir(self._win)
        mem_store = getattr(getattr(self._win, "pet", None), "memory", None)
        if not app_dir or mem_store is None:
            return
        try:
            from petcore.memory.companion_memory_view import CompanionMemoryView
            CompanionMemoryView(mem_store, app_dir).forget_entry(mem_id)
            self._refresh_memories(app_dir)
        except Exception:
            pass

    def _on_season_changed(self, mode: str) -> None:
        pet = getattr(self._win, "pet", None)
        cfg = getattr(pet, "cfg", None)
        if isinstance(cfg, dict):
            room_cfg = cfg.setdefault("room", {})
            if isinstance(room_cfg, dict):
                room_cfg["season_mode"] = str(mode or "auto")
            save_fn = getattr(pet, "save_cfg", None)
            if callable(save_fn):
                try:
                    save_fn()
                except Exception:
                    pass

    def _on_postcard_replied(self, card_id: str, reply_text: str) -> None:
        app_dir = _resolve_app_dir(self._win)
        if app_dir and card_id and reply_text:
            try:
                from petcore.memory.postcard_store import PostcardStore
                PostcardStore(app_dir).record_reply(card_id, reply_text)
                self._refresh_postcards(app_dir)
            except Exception:
                pass
        # 同步温和发一句到聊天流（统一入口：不强行切页，也不打断正忙轮次）
        entry_sync.dispatch_shared_session_message(
            getattr(self._win, "pet", None),
            f"我给你的明信片写了回信：{reply_text}",
            chat_win=self._win, respect_busy=True, skip_if_input_nonempty=True,
        )

    def _on_send_today_postcard(self) -> None:
        app_dir = _resolve_app_dir(self._win)
        if not app_dir:
            return
        try:
            from petcore.memory.postcard_store import PostcardStore
            msgs = list(getattr(self._win, "messages", []) or [])[-12:]
            weather = _resolve_weather(self._win)
            arc_summary = self._load_arc_summary(app_dir, weather, advance=False)
            PostcardStore(app_dir).send_today_postcard(
                recent_messages=msgs, weather=weather, arc_summary=arc_summary,
            )
            self._refresh_postcards(app_dir)
        except Exception:
            pass

    def _on_memory_added(self, sentence: str) -> None:
        app_dir = _resolve_app_dir(self._win)
        pet = getattr(self._win, "pet", None)
        mem_store = getattr(pet, "memory", None)
        if not app_dir or mem_store is None or not sentence.strip():
            return
        try:
            from petcore.memory.companion_memory_view import CompanionMemoryView
            CompanionMemoryView(mem_store, app_dir).add_entry(sentence, cfg=getattr(pet, "cfg", None))
            self._refresh_memories(app_dir)
        except Exception:
            pass

    def _on_pet_patted(self) -> None:
        pet = getattr(self._win, "pet", None)
        care = getattr(pet, "_care", None)
        if care is not None and callable(getattr(care, "note_interaction", None)):
            try:
                care.note_interaction()
            except Exception:
                pass


class _LazyRoomBridgeProxy:
    """小屋未展开时的轻代理：缓存主题/引擎，展开时再交给真实桥接器。"""

    def __init__(self, win, parent) -> None:
        self._win = win
        self._parent = parent
        self._hub = None
        self._theme_dict = None
        self._voice_engine = None

    def _ensure(self):
        if self._hub is not None:
            return self._hub
        from petcore.room import CompanionHubWidget, bind_companion_hub_to_window

        hub = CompanionHubWidget(self._parent)
        self._win.body_stack.addWidget(hub)
        self._win.companion_hub = hub
        bridge = bind_companion_hub_to_window(self._win, hub, connect_topbar=False)
        if bridge is not None:
            # 顶栏 room_toggled 可能已绑定本代理 toggle_room：先断开，避免重复绑定导致双槽抵消
            try:
                sig = getattr(self._win, "top_bar", None)
                sig = getattr(sig, "room_toggled", None) if sig is not None else None
                if sig is not None and hasattr(sig, "disconnect"):
                    sig.disconnect(self.toggle_room)
            except Exception:
                pass
            bridge.sync_theme(self._theme_dict)
            bridge.bind_voice_engine(self._voice_engine)
            # 顶栏 room_toggled 改绑真实桥接器，保证每次点击只触发一次切换
            try:
                tb = getattr(self._win, "top_bar", None)
                sig = getattr(tb, "room_toggled", None) if tb is not None else None
                if sig is not None and hasattr(sig, "connect"):
                    sig.connect(bridge.toggle_room)
            except Exception:
                pass
        self._hub = hub
        return hub

    def open_room(self, tab: str = "room") -> None:
        self._ensure()
        bridge = getattr(self._win, "_companion_room_bridge", None)
        if bridge is not None and hasattr(bridge, "open_room"):
            bridge.open_room(tab)

    def close_room(self) -> None:
        bridge = getattr(self._win, "_companion_room_bridge", None)
        if bridge is not None and hasattr(bridge, "close_room"):
            bridge.close_room()

    def toggle_room(self) -> None:
        if self.is_room_open():
            self.close_room()
        else:
            self.open_room()

    def sync_theme(self, theme_dict: Any) -> None:
        """未展开时只记下主题，展开时刻由真实桥接器应用。"""
        if self._hub is not None:
            bridge = getattr(self._win, "_companion_room_bridge", None)
            if bridge is not None and hasattr(bridge, "sync_theme"):
                bridge.sync_theme(theme_dict)
            return
        self._theme_dict = theme_dict

    def bind_voice_engine(self, eng) -> None:
        """未展开时只记下引擎，展开时刻由真实桥接器绑定。"""
        if self._hub is not None:
            bridge = getattr(self._win, "_companion_room_bridge", None)
            if bridge is not None and hasattr(bridge, "bind_voice_engine"):
                bridge.bind_voice_engine(eng)
            return
        self._voice_engine = eng

    def is_room_open(self) -> bool:
        if self._hub is None:
            return False
        bridge = getattr(self._win, "_companion_room_bridge", None)
        if bridge is not None and hasattr(bridge, "is_room_open"):
            return bridge.is_room_open()
        return False


def bind_lazy_companion_hub_to_window(win, parent) -> _LazyRoomBridgeProxy:
    """懒挂载：聊天窗启动不实例化 CompanionHubWidget，首次打开小屋才创建。"""
    if win is None:
        return None
    proxy = _LazyRoomBridgeProxy(win, parent)
    win._companion_room_bridge = proxy
    win.open_companion_room = proxy.open_room
    win.close_companion_room = proxy.close_room
    win.toggle_companion_room = proxy.toggle_room
    tb = getattr(win, "top_bar", None)
    if tb is not None and hasattr(tb, "room_toggled"):
        tb.room_toggled.connect(proxy.toggle_room)
    return proxy


def bind_companion_hub_to_window(
    win,
    hub,
    *,
    connect_topbar: bool = True,
) -> CompanionRoomBridge | None:
    """将 CompanionHubWidget 绑定到 ChatWindow 并挂载公开快捷方法。"""
    if win is None or hub is None:
        return None
    bridge = CompanionRoomBridge(win, hub)
    win._companion_room_bridge = bridge
    win.open_companion_room = bridge.open_room
    win.close_companion_room = bridge.close_room
    win.toggle_companion_room = bridge.toggle_room
    if connect_topbar:
        tb = getattr(win, "top_bar", None)
        if tb is not None and hasattr(tb, "room_toggled"):
            tb.room_toggled.connect(bridge.toggle_room)
    eng = getattr(win, "call_engine", None)
    if eng is not None:
        bridge.bind_voice_engine(eng)
    return bridge
