# -*- coding: utf-8 -*-
"""test_room_seasonal_upgrade.py — 二十四节气伴侣小屋、门廊明信片与记忆本全面升级验收。"""
from __future__ import annotations

import datetime
import os
import sys
import tempfile

os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.memory.companion_memory_view import (  # noqa: E402
    CompanionMemoryView,
    build_memory_profile,
    classify_memory_category,
)
from petcore.memory.postcard_store import PostcardStore  # noqa: E402
from petcore.memory.solar_terms import (  # noqa: E402
    resolve_solar_term,
    season_for_date,
    solar_term_for_season,
)
from petcore.room import CompanionHubWidget  # noqa: E402


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


class _FakeMemoryStore:
    def __init__(self) -> None:
        self.items: list[dict] = [
            {"id": 1, "text": "我最喜欢晚上喝热可可", "source": "auto", "time": "2026-12-20"},
            {"id": 2, "text": "周五一起去看电影", "source": "manual", "time": "2026-12-25"},
            {"id": 3, "text": "家里小猫叫团子", "source": "auto", "time": "2026-12-26"},
        ]

    def active_items(self):
        return list(self.items)

    def add(self, text: str, cfg=None):
        del cfg
        nid = max((m["id"] for m in self.items), default=0) + 1
        item = {"id": nid, "text": text, "source": "manual", "time": "2026-12-27"}
        self.items.append(item)
        return item

    def update(self, mid: int, text: str) -> bool:
        for m in self.items:
            if m["id"] == mid:
                m["text"] = text
                return True
        return False

    def remove(self, mid: int) -> bool:
        before = len(self.items)
        self.items = [m for m in self.items if m["id"] != mid]
        return len(self.items) < before


def test_solar_terms_24_resolution_and_season_preview():
    assert resolve_solar_term(datetime.date(2026, 3, 21)).name == "春分"
    assert resolve_solar_term(datetime.date(2026, 6, 22)).name == "夏至"
    assert resolve_solar_term(datetime.date(2026, 9, 24)).name == "秋分"
    assert resolve_solar_term(datetime.date(2026, 12, 27)).name == "冬至"
    assert season_for_date("2026-04-05") == "spring"
    assert season_for_date("2026-07-15") == "summer"
    assert season_for_date("2026-10-10") == "autumn"
    assert season_for_date("2026-12-27") == "winter"
    assert solar_term_for_season("spring").name == "春分"
    assert solar_term_for_season("winter").particle_kind == "snow"


def test_postcard_store_send_today_and_reply_persist():
    with tempfile.TemporaryDirectory(prefix="dfy-pc-") as tmp:
        store = PostcardStore(tmp)
        card = store.send_today_postcard(
            recent_messages=[{"role": "user", "content": "今天下雪了，有点想喝热可可"}],
            weather="小雪",
            arc_summary="在窗台烤小饼干",
            date_str="2026-12-27",
        )
        assert card.solar_term == "冬至"
        assert "热可可" in card.back_text
        assert store.record_reply(card.card_id, "晚上一起喝热可可呀") is True
        loaded = PostcardStore(tmp).get_card(card.card_id)
        assert loaded is not None
        assert loaded.note == "晚上一起喝热可可呀"
        assert loaded.solar_term == "冬至"


def test_memory_categories_add_and_profile():
    assert classify_memory_category("周五一起去海边") == "promise"
    assert classify_memory_category("我不吃香菜也不喝苦咖啡") == "preference"
    assert classify_memory_category("我家小猫叫团子") == "about_you"
    with tempfile.TemporaryDirectory(prefix="dfy-mem-") as tmp:
        raw = _FakeMemoryStore()
        view = CompanionMemoryView(raw, tmp)
        added = view.add_entry("我不吃香菜")
        assert added is not None
        assert added.category == "preference"
        entries = view.list_entries()
        assert any(e.sentence == "我不吃香菜" for e in entries)
        prof = build_memory_profile(entries, companion_days=15)
        assert prof["total_count"] == 4
        assert prof["companion_days"] == 15
        assert "15 天" in prof["summary_line"]
        assert prof["keywords"]


def test_hub_40px_header_seasons_shelf_postcards_and_memory_ui():
    app = _qapp()
    hub = CompanionHubWidget()
    hub.resize(760, 560)
    hub.stage().set_background_dir(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "room"))
    hub.set_souvenirs(["一片刚冒头的新芽", "一只歪歪扭扭的小纸船", "一块烤得香香的黄油小饼干"])
    hub.set_now_playing("晴天 · 周杰伦")
    hub.set_companion_days(28)
    hub.set_room_context(21, "小雪", "准备做小点心 · 打算周末烤小饼干", None)
    hub.show()
    app.processEvents()

    assert hub._header.height() == 40
    seasons_seen: list[str] = []
    hub.season_changed.connect(seasons_seen.append)
    hub._season_btn.click()
    assert hub.season_mode() == "spring"
    assert hub.stage().active_season() == "spring"
    assert seasons_seen == ["spring"]

    # 点击故事胶囊展开置物架
    arc_rect = hub.stage()._arc_rect
    assert not arc_rect.isEmpty()
    QTest.mouseClick(hub.stage(), Qt.MouseButton.LeftButton, pos=arc_rect.center().toPoint())
    app.processEvents()
    assert hub.stage().is_shelf_open() is True
    assert not hub.stage().grab().isNull()

    # 明信片回信与今日寄卡信号
    hub.set_postcards([
        {
            "card_id": "c-today",
            "kind": "diary",
            "date_str": "2026-12-27",
            "title": "冬至 · 今日来信",
            "front_caption": "雪落松枝，屋里很暖。",
            "back_text": "冬至夜最长，还好这盏暖灯一直亮着。",
            "mood": "warm",
            "weather": "雪",
            "collected": False,
        },
    ])
    hub.set_active_tab("postcards")
    app.processEvents()
    replied: list[tuple[str, str]] = []
    today_hits: list[int] = []
    hub.postcard_replied.connect(lambda cid, txt: replied.append((cid, txt)))
    hub.send_today_postcard_requested.connect(lambda: today_hits.append(1))
    hub.postcards()._send_today_btn.click()
    assert today_hits == [1]
    card = hub.postcards().cards()[0]
    card.toggle_flip(animated=False)
    app.processEvents()
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=card.reply_rect().center().toPoint())
    app.processEvents()
    assert hub.postcards()._reply_bar.isVisible()
    hub.postcards()._reply_input.setText("晚安大肥鱼")
    hub.postcards()._reply_send_btn.click()
    assert replied == [("c-today", "晚安大肥鱼")]

    # 记忆本分类 + 新增
    hub.set_memories([
        {"mem_id": "m1", "sentence": "我不吃香菜", "updated_at": 1700000000.0, "source": "manual"},
        {"mem_id": "m2", "sentence": "周五一起去看海", "updated_at": 1700000100.0, "source": "chat"},
    ])
    hub.set_active_tab("memory")
    app.processEvents()
    hub.memory_sheet().set_category_filter("promise")
    assert [e["mem_id"] for e in hub.memory_sheet().visible_entries()] == ["m2"]
    added_mem: list[str] = []
    hub.memory_added.connect(added_mem.append)
    hub.memory_sheet()._add_toggle_btn.click()
    hub.memory_sheet()._add_input.setText("最爱听吉他轻音乐")
    hub.memory_sheet()._add_save_btn.click()
    assert added_mem == ["最爱听吉他轻音乐"]
    hub.close()
