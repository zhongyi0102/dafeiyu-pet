# -*- coding: utf-8 -*-
"""test_batch2_integration.py — 聊天交互卡 + 桌宠原地悬浮聊总装集成验收。"""
from __future__ import annotations

import os
import unittest

os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QTextEdit

from petcore.cards.bubble_host import refresh_bubble_cards_theme, render_bubble_with_live_cards
from petcore.cards.schema import build_local_checklist_card, build_local_timer_card
from petcore.chat.composer_tools import dispatch_slash_command
from petcore.chat.widgets import ChatBubble
from petcore.pet.quick_talk_bridge import attach_quick_talk_bridge


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _DummyWin:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.bubbles: list[tuple[str, str]] = []
        self.saved = 0
        self.busy = False
        self.input = QTextEdit()
        self.sent: list[str] = []

    def _add_bubble(self, role: str, text: str) -> None:
        self.bubbles.append((role, text))

    def save_history(self) -> None:
        self.saved += 1

    def send_message(self) -> None:
        self.sent.append(self.input.toPlainText())


class _FakePetWin:
    def __init__(self) -> None:
        self.bubble_text = "刚看你在写代码，要不要歇两分钟？"

    def frameGeometry(self) -> QRect:
        return QRect(420, 300, 150, 160)

    def screen(self):
        return None


class _FakeApp:
    def __init__(self) -> None:
        self.cfg = {"ui_theme": "light"}
        self.chat_window = _DummyWin()
        self.main_pet = _FakePetWin()
        self.opened_full_chat = 0

    def _open_chat(self) -> None:
        self.opened_full_chat += 1


class TestBatch2Integration(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_chat_bubble_renders_live_cards_and_dispatches_reply(self) -> None:
        replies: list[str] = []
        bubble = ChatBubble("assistant", "")
        bubble._card_reply_cb = replies.append
        md = (
            "给你挑两个选项：\n```dfy-card\n"
            '{"kind":"choices","title":"今晚吃什么","options":["红烧牛肉面","日式拉面"]}\n'
            "```"
        )
        ok = render_bubble_with_live_cards(bubble, md, {"bg": "#f7f8fc"}, 400)
        self.assertTrue(ok)
        self.assertEqual(len(bubble._live_cards), 1)
        card = bubble._live_cards[0]
        card.reply_requested.emit("我选了：红烧牛肉面")
        self.assertEqual(replies, ["我选了：红烧牛肉面"])
        refresh_bubble_cards_theme(bubble, {"bg": "#181c24"})
        pix = bubble.grab()
        self.assertFalse(pix.isNull())
        bubble.close()

    def test_slash_timer_and_checklist_spawn_local_cards(self) -> None:
        win = _DummyWin()
        self.assertTrue(dispatch_slash_command(win, "/timer 15 写文档"))
        self.assertTrue(dispatch_slash_command(win, "/checklist 睡前 喝水 拉伸 关灯"))
        self.assertEqual(len(win.bubbles), 2)
        self.assertIn("dfy-card", win.bubbles[0][1])
        self.assertIn('"minutes": 15', win.bubbles[0][1])
        self.assertIn("睡前", win.bubbles[1][1])
        self.assertEqual(win.saved, 2)
        self.assertIn("dfy-card", build_local_timer_card(20))
        self.assertIn("dfy-card", build_local_checklist_card("测试", ["a", "b"]))

    def test_quick_talk_bridge_shares_session_without_opening_chat(self) -> None:
        fake_app = _FakeApp()
        bridge = attach_quick_talk_bridge(fake_app)
        pop = bridge.open_near_pet(fake_app.main_pet, seed_bubble=fake_app.main_pet.bubble_text)
        self.assertTrue(pop.isVisible())
        self.assertEqual(fake_app.opened_full_chat, 0)

        pop.send_requested.emit("再写完这一段就歇！")
        self.assertEqual(fake_app.chat_window.sent, ["再写完这一段就歇！"])
        self.assertTrue(any("刚才气泡说" in m.get("content", "") for m in fake_app.chat_window.messages))
        self.assertEqual(fake_app.opened_full_chat, 0)

        bridge.on_stream_chunk("好呀，写完叫我~")
        bridge.on_stream_done("好呀，写完叫我，我帮你倒计时！")
        pop.open_full_chat_requested.emit()
        self.assertEqual(fake_app.opened_full_chat, 1)
        bridge.shutdown()


if __name__ == "__main__":
    unittest.main()
