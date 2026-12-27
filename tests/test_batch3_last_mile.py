# -*- coding: utf-8 -*-
"""test_batch3_last_mile.py — 最后一公里（1A/1B/1C）全链路总装集成验收。"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from petcore.cards.bubble_host import render_bubble_with_live_cards
from petcore.cards.state_store import CardStateStore
from petcore.chat.composer_tools import dispatch_slash_command
from petcore.chat.voice_call import VoiceCallEngine, _wire_call_sensitivity
from petcore.chat.voice_call_panel import VoiceCallPanel
from petcore.chat.widgets import ChatBubble


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _DummyPet:
    def __init__(self) -> None:
        self.cfg = {"voice": {"call_barge_in_sensitivity": "quick"}}
        self.saved = 0

    def voice_cfg(self) -> dict:
        return dict(self.cfg["voice"])

    def save_cfg(self) -> None:
        self.saved += 1


class _DummyWin:
    def __init__(self) -> None:
        self.pet = _DummyPet()
        self.messages: list[dict] = []
        self.bubbles: list[tuple[str, str]] = []
        self.saved = 0

    def _add_bubble(self, role: str, text: str) -> None:
        self.bubbles.append((role, text))

    def save_history(self) -> None:
        self.saved += 1


class TestBatch3LastMile(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.mkdtemp(prefix="dfy-b3-")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_checklist_and_calc_cards_persist_across_rebuilds(self) -> None:
        store = CardStateStore(self.tmp)
        md = (
            "```dfy-card\n"
            '{"kind":"checklist","title":"晚间习惯","items":["喝温水","拉伸"]}\n'
            "```\n```dfy-card\n"
            '{"kind":"calc","title":"攒钱","data":{"daily":50,"days":10},'
            '"calc":{"total":"daily*days"},'
            '"metrics":[{"label":"累计","key":"total","prefix":"¥"}],'
            '"inputs":[{"kind":"slider","label":"每天","bind":"daily","min":10,"max":200,"step":10}]}\n'
            "```\n```dfy-card\n"
            '{"kind":"chart","title":"本周专注","chart_kind":"area","labels":["周一","周二","周三"],"values":[25,40,60],"unit":"分"}\n'
            "```"
        )
        b1 = ChatBubble("assistant", "")
        b1._card_state_store = store
        self.assertTrue(render_bubble_with_live_cards(b1, md, {"bg": "#f7f8fc"}, 420))
        self.assertEqual(len(b1._live_cards), 3)
        b1._live_cards[0].boxes[0].setChecked(True)
        b1._live_cards[1]._on_input({"bind": "daily"}, 120)
        b1.close()

        b2 = ChatBubble("assistant", "")
        b2._card_state_store = store
        self.assertTrue(render_bubble_with_live_cards(b2, md, {"bg": "#181c24"}, 420))
        self.assertTrue(b2._live_cards[0].boxes[0].isChecked())
        self.assertFalse(b2._live_cards[0].boxes[1].isChecked())
        self.assertAlmostEqual(b2._live_cards[1].export_state()["values"]["daily"], 120.0, places=1)
        self.assertAlmostEqual(b2._live_cards[1].export_state()["derived"]["total"], 1200.0, places=1)
        b2.close()

    def test_slash_calc_spawns_local_card(self) -> None:
        win = _DummyWin()
        self.assertTrue(dispatch_slash_command(win, "/calc 买新显卡"))
        self.assertEqual(len(win.bubbles), 1)
        self.assertIn('"kind": "calc"', win.bubbles[0][1])
        self.assertIn("买新显卡", win.bubbles[0][1])

    def test_voice_panel_sensitivity_persists_to_cfg_and_engine(self) -> None:
        win = _DummyWin()
        eng = VoiceCallEngine()
        panel = VoiceCallPanel()
        _wire_call_sensitivity(win, eng, panel)
        self.assertEqual(panel.sensitivity, "quick")
        self.assertEqual(eng._barge_in_need, 3)

        panel._sens_btn.click()
        self.assertEqual(panel.sensitivity, "patient")
        self.assertEqual(eng._barge_in_need, 8)
        self.assertEqual(win.pet.cfg["voice"]["call_barge_in_sensitivity"], "patient")
        self.assertEqual(win.pet.saved, 1)
        panel.close()


if __name__ == "__main__":
    unittest.main()
