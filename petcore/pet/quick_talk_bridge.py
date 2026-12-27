# -*- coding: utf-8 -*-
"""quick_talk_bridge.py — 桌宠原地悬浮聊桥接器（共用主会话 + Alt+Q 全局热键）。"""
from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QRect
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from petcore.app import entry_sync
from petcore.pet.quick_talk import PetQuickTalkPopup

_WM_HOTKEY = 0x0312
_MOD_ALT = 0x0001
_VK_Q = 0x51
_HOTKEY_ID = 0xDF71


class _WinAltQHotkeyFilter(QAbstractNativeEventFilter):
    """纯 Win32 RegisterHotKey(Alt+Q) 事件过滤器，零管理员权限依赖。"""

    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback
        self._registered = False

    def register(self) -> bool:
        if sys.platform != "win32" or os.environ.get("DFY_TEST_MODE") == "1":
            return False
        try:
            ok = bool(ctypes.windll.user32.RegisterHotKey(None, _HOTKEY_ID, _MOD_ALT, _VK_Q))
            self._registered = ok
            return ok
        except Exception:
            return False

    def unregister(self) -> None:
        if not self._registered or sys.platform != "win32":
            return
        try:
            ctypes.windll.user32.UnregisterHotKey(None, _HOTKEY_ID)
        except Exception:
            pass
        self._registered = False

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self._callback()
                    return True, 0
            except Exception:
                pass
        return False, 0


def _resolve_is_dark(app) -> bool:
    try:
        from petcore.consts_theme import apply_theme_mode
        mode = getattr(app, "cfg", {}).get("ui_theme", "auto")
        t = apply_theme_mode(mode)
        c = QColor(str(t.get("bg") or ""))
        if c.isValid():
            return (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) < 128.0
    except Exception:
        pass
    return False


def _pet_name(app) -> str:
    try:
        from petcore.consts import pet_name_from_cfg
        return str(pet_name_from_cfg(getattr(app, "cfg", {}) or {}) or "大肥鱼")
    except Exception:
        return "大肥鱼"


class PetQuickTalkBridge:
    """把 PetQuickTalkPopup 接到 PetApp、ChatWindow 当前会话与 Alt+Q 热键。"""

    def __init__(self, app) -> None:
        self._app = app
        self._popup: PetQuickTalkPopup | None = None
        self._hk_filter: _WinAltQHotkeyFilter | None = None
        self._pending_seed = ""
        self._install_hotkey()

    def _install_hotkey(self) -> None:
        qapp = QApplication.instance()
        if qapp is None or os.environ.get("DFY_TEST_MODE") == "1":
            return
        flt = _WinAltQHotkeyFilter(self.toggle_near_main_pet)
        if flt.register():
            qapp.installNativeEventFilter(flt)
            self._hk_filter = flt

    def shutdown(self) -> None:
        if self._hk_filter is not None:
            qapp = QApplication.instance()
            if qapp is not None:
                try:
                    qapp.removeNativeEventFilter(self._hk_filter)
                except Exception:
                    pass
            self._hk_filter.unregister()
            self._hk_filter = None
        if self._popup is not None:
            try:
                self._popup.close()
            except Exception:
                pass

    def _ensure_popup(self) -> PetQuickTalkPopup:
        if self._popup is None:
            pop = PetQuickTalkPopup()
            pop.send_requested.connect(self._on_send_requested)
            pop.open_full_chat_requested.connect(self._on_open_full_chat)
            self._popup = pop
        return self._popup

    def _ensure_chat_window(self):
        return entry_sync.resolve_chat_window(self._app, create=True)

    def get_shared_entry_state(self):
        return entry_sync.snapshot_entry_state(self._app)

    def is_visible(self) -> bool:
        return self._popup is not None and self._popup.isVisible()

    def toggle_near_main_pet(self) -> None:
        if self.is_visible():
            self._popup.hide()
            return
        pet_win = getattr(self._app, "main_pet", None)
        if pet_win is None:
            pets = getattr(self._app, "pets", None) or []
            pet_win = pets[0] if pets else None
        seed = str(getattr(pet_win, "bubble_text", "") or "").strip() if pet_win is not None else ""
        self.open_near_pet(pet_win, seed_bubble=seed)

    def open_near_pet(self, pet_win=None, *, seed_bubble: str = "") -> PetQuickTalkPopup:
        pop = self._ensure_popup()
        pop.set_dark_mode(_resolve_is_dark(self._app))
        cw = entry_sync.resolve_chat_window(self._app)
        snap = entry_sync.snapshot_entry_state(self._app, cw)
        pop.set_header(
            _pet_name(self._app),
            entry_sync.format_entry_status_badge(snap, "原地聊 · 共用主会话"),
        )
        msgs = getattr(cw, "messages", None) if cw is not None else None
        if isinstance(msgs, list):
            pop.set_messages(msgs)
            pop.set_busy(bool(getattr(cw, "busy", False)))
        self._pending_seed = str(seed_bubble or "").strip()
        pet_rect = pet_win.frameGeometry() if (pet_win is not None and hasattr(pet_win, "frameGeometry")) else QRect(400, 300, 160, 160)
        screen_rect = None
        if pet_win is not None and hasattr(pet_win, "screen") and pet_win.screen() is not None:
            screen_rect = pet_win.screen().availableGeometry()
        pop.popup_near(pet_rect, screen_rect, seed_bubble=self._pending_seed)
        return pop

    def _on_send_requested(self, text: str) -> None:
        msg = str(text or "").strip()
        if not msg:
            return
        cw = self._ensure_chat_window()
        if cw is None:
            return
        pop = self._ensure_popup()
        if getattr(cw, "busy", False):
            pop.set_busy(True)
            return
        seed = self._pending_seed
        self._pending_seed = ""
        pop.append_or_update_stream("user", msg)
        pop.set_busy(True)
        ok = entry_sync.dispatch_shared_session_message(
            self._app, msg, chat_win=cw, seed_assistant=seed, respect_busy=True,
        )
        if not ok:
            pop.set_busy(bool(getattr(cw, "busy", False)))

    @staticmethod
    def _inject_seed_if_needed(cw, seed: str) -> None:
        msgs = getattr(cw, "messages", None)
        if not isinstance(msgs, list):
            return
        if msgs and isinstance(msgs[-1], dict) and msgs[-1].get("role") == "assistant" and seed in str(msgs[-1].get("content") or ""):
            return
        msgs.append({"role": "assistant", "content": f"（刚才气泡说）{seed}", "from_screen": True})

    def _on_open_full_chat(self) -> None:
        if self._popup is not None:
            self._popup.hide()
        fn = getattr(self._app, "_open_chat", None)
        if callable(fn):
            fn()

    def on_stream_chunk(self, full_text: str) -> None:
        if self.is_visible() and full_text:
            self._popup.append_or_update_stream("assistant", full_text)

    def on_stream_done(self, full_text: str) -> None:
        if self._popup is not None:
            if full_text and self._popup.isVisible():
                self._popup.append_or_update_stream("assistant", full_text)
            self._popup.set_busy(False)


def attach_quick_talk_bridge(app) -> PetQuickTalkBridge:
    bridge = getattr(app, "_quick_talk_bridge", None)
    if bridge is None:
        bridge = PetQuickTalkBridge(app)
        app._quick_talk_bridge = bridge
        app.open_quick_talk = bridge.open_near_pet
    return bridge
