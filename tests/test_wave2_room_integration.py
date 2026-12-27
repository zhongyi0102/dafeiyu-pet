# -*- coding: utf-8 -*-
"""test_wave2_room_integration.py — Wave 2 二合一总装联调与深/浅主题离屏渲染验收。"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from petcore.chat.topbar import ChatTopBar
from petcore.memory.companion_memory_view import CompanionMemoryView
from petcore.memory.life_arc import LifeArcStore
from petcore.memory.postcard_store import PostcardStore
from petcore.memory.store import MemoryStore
from petcore.room import CompanionHubWidget, bind_companion_hub_to_window
from petcore.room.window_bridge import bind_lazy_companion_hub_to_window, is_dark_theme_dict


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _FakeVoiceEngine(QObject):
    state_changed = Signal(str, str)
    level_changed = Signal(float)
    play_level_changed = Signal(float)


class _DummyCare:
    def __init__(self) -> None:
        self.count = 0

    def note_interaction(self) -> None:
        self.count += 1


class _FakePet:
    def __init__(self, app_dir: str) -> None:
        self.app_dir = app_dir
        self.weather_summary = "小雨 18℃"
        self.memory = MemoryStore(os.path.join(app_dir, "memory", "memories.json"))
        self.memory.add("用户喜欢傍晚喝热可可", source="chat")
        self.memory.add("周末想去看海", source="diary")
        self._care = _DummyCare()


class _FakeChatWindow(QWidget):
    def __init__(self, app_dir: str) -> None:
        super().__init__()
        self.resize(760, 560)
        self.pet = _FakePet(app_dir)
        self.top_bar = ChatTopBar(self)
        self.sidebar = QWidget(self)
        self.drag_handle = QWidget(self)
        self.sidebar_mini = QWidget(self)
        self.quick_chips_bar = QWidget(self)
        self.input_card = QWidget(self)
        self.token_label = QWidget(self)
        for w in (self.sidebar, self.quick_chips_bar, self.input_card):
            w.show()
        self.sidebar_mini.hide()
        self.body_stack = QStackedWidget(self)
        self.chat_page = QWidget(self)
        self.companion_hub = CompanionHubWidget(self)
        self.body_stack.addWidget(self.chat_page)
        self.body_stack.addWidget(self.companion_hub)
        self.call_engine = _FakeVoiceEngine(self)


class TestWave2RoomIntegration(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_app()
        self.tmp = tempfile.mkdtemp(prefix="dfy-wave2-")
        os.makedirs(os.path.join(self.tmp, "memory"), exist_ok=True)
        LifeArcStore(self.tmp).advance_on_return(weather="小雨")
        self.win = _FakeChatWindow(self.tmp)
        self.bridge = bind_companion_hub_to_window(self.win, self.win.companion_hub)

    def tearDown(self) -> None:
        self.win.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_topbar_toggle_and_immersive_roundtrip(self) -> None:
        self.assertFalse(self.bridge.is_room_open())
        # 二合一嵌入态：小屋内重复的返回聊天与右下角语音通话按钮均已隐藏
        self.assertTrue(self.win.companion_hub._back_btn.isHidden())
        self.assertFalse(self.win.companion_hub.stage()._show_call_btn)
        self.win.top_bar.room_toggled.emit()
        self.assertTrue(self.bridge.is_room_open())
        self.assertEqual(self.win.top_bar.room_btn.text(), "返回聊天")
        # 伴侣小屋页保留底部输入框；切到明信片页自动收起输入框
        self.assertFalse(self.win.input_card.isHidden())
        self.win.companion_hub.set_active_tab("postcards")
        self.assertTrue(self.win.input_card.isHidden())
        self.win.companion_hub.set_active_tab("room")
        self.assertFalse(self.win.input_card.isHidden())

        self.win.companion_hub.immersive_toggled.emit(True)
        self.assertTrue(self.win.sidebar.isHidden())
        self.assertTrue(self.win.input_card.isHidden())

        self.win.companion_hub.back_to_chat_requested.emit()
        self.assertFalse(self.bridge.is_room_open())
        self.assertFalse(self.win.sidebar.isHidden())
        self.assertFalse(self.win.input_card.isHidden())
        self.assertEqual(self.win.top_bar.room_btn.text(), "小屋")

    def test_voice_engine_levels_and_call_toggle(self) -> None:
        calls: list[bool] = []
        self.win.top_bar.call_toggled.connect(lambda: calls.append(True))
        self.win.companion_hub.call_toggle_requested.emit()
        self.assertEqual(calls, [True])

        self.win.call_engine.state_changed.emit("speaking", "大肥鱼正在说")
        self.win.call_engine.level_changed.emit(0.25)
        self.win.call_engine.play_level_changed.emit(0.72)
        mic, play = self.win.companion_hub._stage.voice_levels()
        self.assertGreater(mic, 0.15)
        self.assertGreater(play, 0.50)

    def test_postcard_collect_and_memory_edit_forget_persist(self) -> None:
        self.win.open_companion_room("postcards")
        cards = PostcardStore(self.tmp).list_postcards()
        self.assertTrue(cards)
        cid = cards[0].card_id
        self.win.companion_hub.collect_toggled.emit(cid)
        refreshed = PostcardStore(self.tmp).get_card(cid)
        self.assertIsNotNone(refreshed)
        self.assertTrue(refreshed.collected)

        entries = CompanionMemoryView(self.win.pet.memory, self.tmp).list_entries()
        self.assertGreaterEqual(len(entries), 2)
        target_id = entries[0].mem_id
        self.win.companion_hub.memory_edited.emit(target_id, "用户喜欢冬天喝热抹茶")
        after_edit = CompanionMemoryView(self.win.pet.memory, self.tmp).list_entries()
        self.assertTrue(any("热抹茶" in e.sentence for e in after_edit))

        self.win.companion_hub.memory_forgotten.emit(target_id)
        after_forget = CompanionMemoryView(self.win.pet.memory, self.tmp).list_entries()
        self.assertFalse(any(e.mem_id == target_id for e in after_forget))

    def test_theme_sync_and_offscreen_grab_light_dark(self) -> None:
        self.assertTrue(is_dark_theme_dict({"bg": "#1a1d24"}))
        self.assertFalse(is_dark_theme_dict({"bg": "#f7f8fc"}))
        hub = self.win.companion_hub
        hub.resize(680, 500)
        self.win.open_companion_room("room")
        for dark in (False, True):
            self.bridge.sync_theme({"bg": "#181b22" if dark else "#f7f8fc"})
            for tab in ("room", "postcards", "memory"):
                hub.set_active_tab(tab)
                pix = hub.grab()
                self.assertFalse(pix.isNull())
                self.assertGreater(pix.width(), 100)
                self.assertGreater(pix.height(), 100)

    def test_lazy_companion_hub_mounts_only_on_first_open(self) -> None:
        win = _FakeChatWindow(self.tmp)
        win.companion_hub = None
        proxy = bind_lazy_companion_hub_to_window(win, win)
        try:
            self.assertIsNone(win.companion_hub)
            self.assertFalse(proxy.is_room_open())
            proxy.sync_theme({"bg": "#f7f8fc"})
            self.assertIsNone(win.companion_hub)
            win.toggle_companion_room()
            hub = win.companion_hub
            self.assertIsInstance(hub, CompanionHubWidget)
            self.assertIs(win.body_stack.currentWidget(), hub)
            self.assertTrue(proxy.is_room_open())
            win.toggle_companion_room()
            self.assertFalse(proxy.is_room_open())
            self.assertFalse(hub.stage()._timer.isActive())

            # 顶栏信号连续触发：打开 → 关闭 → 再打开，状态严格按 True -> False -> True
            win.top_bar.room_toggled.emit()
            self.assertTrue(proxy.is_room_open())
            win.top_bar.room_toggled.emit()
            self.assertFalse(proxy.is_room_open())
            win.top_bar.room_toggled.emit()
            self.assertTrue(proxy.is_room_open())
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
