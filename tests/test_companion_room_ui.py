# -*- coding: utf-8 -*-
"""伴侣小屋 UI（Wave 1）离屏渲染与信号测试。"""
import os

os.environ["DFY_TEST_MODE"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from petcore.room import (
    CompanionHubWidget,
    CompanionRoomStage,
    MemorySheetWidget,
    PostcardDeckWidget,
    RoomPalette,
    resolve_room_palette,
)
from petcore.room.memory_sheet import normalize_memory, source_label
from petcore.room.postcard_deck import normalize_postcard

_POSTCARDS = [
    {
        "card_id": "c1",
        "kind": "diary",
        "date_str": "2026-05-01",
        "title": "傍晚散步",
        "front_caption": "风把云吹成了鱼形。",
        "back_text": "今天一起沿着河边走了很久，聊到天黑才回来。",
        "mood": "warm",
        "weather": "晴",
        "collected": False,
    },
    {
        "card_id": "c2",
        "kind": "dream",
        "date_str": "2026-05-02",
        "title": "会飞的屋子",
        "front_caption": "屋顶长出了鳍。",
        "back_text": "梦见小屋浮起来，游过一整片星海。",
        "mood": "sleepy",
        "weather": "夜",
        "collected": True,
    },
]

_MEMORIES = [
    {"mem_id": "m1", "sentence": "你喜欢在傍晚喝一杯温牛奶", "updated_at": 100.0, "source": "chat"},
    {"mem_id": "m2", "sentence": "周五要去看海", "updated_at": 200.0, "source": "diary"},
    {"mem_id": "m3", "sentence": "猫的名字叫团子", "updated_at": 300.0, "source": "manual"},
]


def _qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _grab_ok(widget) -> bool:
    pix = widget.grab()
    img = pix.toImage()
    return (not pix.isNull()) and pix.width() > 0 and pix.height() > 0 and not img.isNull()


def _hub():
    app = _qapp()
    hub = CompanionHubWidget()
    hub.resize(720, 600)
    hub.set_postcards(_POSTCARDS)
    hub.set_memories(_MEMORIES)
    hub.show()
    app.processEvents()
    return app, hub


def test_palette_and_exports():
    light = resolve_room_palette(False, 12, "")
    dark = resolve_room_palette(True, 22, "rain")
    assert isinstance(light, RoomPalette) and isinstance(dark, RoomPalette)
    assert light.dark is False and dark.dark is True
    assert dark.env_key == "rain"
    assert light.accent != dark.accent
    assert CompanionRoomStage and PostcardDeckWidget and MemorySheetWidget


def test_normalizers():
    entry = normalize_memory(_MEMORIES[0])
    assert entry["mem_id"] == "m1" and entry["sentence"].startswith("你喜欢")
    assert source_label("chat") == "聊天"
    assert source_label("diary") == "日记"
    assert source_label("manual") == "手动"
    assert source_label("weird") == "手动"
    card = normalize_postcard(_POSTCARDS[1])
    assert card["card_id"] == "c2" and card["collected"] is True


def test_theme_toggle_and_room_grab():
    app, hub = _hub()
    hub.set_dark_mode(False)
    app.processEvents()
    assert _grab_ok(hub)
    assert _grab_ok(hub.stage())
    hub.set_dark_mode(True)
    app.processEvents()
    assert hub.palette().dark is True
    assert _grab_ok(hub.stage())
    hub.set_room_context(22, "雨", "最近在学画画", None)
    hub.set_voice_call_state("active", "通话中")
    hub.set_assistant_subtitle("晚上好呀")
    app.processEvents()
    assert _grab_ok(hub.stage())
    hub.close()


def test_postcard_front_back_and_collect():
    app, hub = _hub()
    hub.set_active_tab("postcards")
    app.processEvents()
    deck = hub.postcards()
    cards = deck.cards()
    assert len(cards) == 2
    card = cards[0]
    card.show()
    app.processEvents()
    assert _grab_ok(card)
    card.toggle_flip(animated=False)
    app.processEvents()
    assert card.is_back_showing()
    assert _grab_ok(card)
    collected = []
    hub.collect_toggled.connect(collected.append)
    card.toggle_flip(animated=False)
    app.processEvents()
    star_pos = card.star_rect().center().toPoint()
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=star_pos)
    app.processEvents()
    assert collected == ["c1"]
    assert card.data["collected"] is True
    hub.set_dark_mode(True)
    card.toggle_flip(animated=False)
    app.processEvents()
    assert _grab_ok(card)
    hub.close()


def test_memory_sheet_edit_forget_and_search():
    app, hub = _hub()
    hub.set_active_tab("memory")
    app.processEvents()
    sheet = hub.memory_sheet()
    assert _grab_ok(sheet)
    edited = []
    forgotten = []
    hub.memory_edited.connect(lambda i, t: edited.append((i, t)))
    hub.memory_forgotten.connect(forgotten.append)
    rows = sheet.rows()
    assert len(rows) == 3
    row = rows[0]
    row._edit_btn.click()
    assert row.is_editing()
    row._editor.setText("你喜欢在睡前喝温牛奶")
    row._confirm_btn.click()
    app.processEvents()
    assert edited == [("m1", "你喜欢在睡前喝温牛奶")]
    sheet.set_search_query("团子")
    app.processEvents()
    assert [e["mem_id"] for e in sheet.visible_entries()] == ["m3"]
    assert len(sheet.rows()) == 1
    sheet.set_search_query("")
    app.processEvents()
    rows = sheet.rows()
    rows[0]._forget_btn.click()
    app.processEvents()
    assert forgotten == ["m1"]
    assert all(e["mem_id"] != "m1" for e in sheet.entries())
    hub.set_dark_mode(True)
    app.processEvents()
    assert _grab_ok(sheet)
    sheet.set_memories([])
    app.processEvents()
    assert sheet.visible_entries() == []
    assert _grab_ok(sheet)
    hub.close()


def test_voice_levels_animation():
    app = _qapp()
    stage = CompanionRoomStage()
    stage.resize(480, 420)
    stage.show()
    app.processEvents()
    stage.set_voice_levels(0.9, 0.5)
    mic, play = stage.voice_levels()
    assert mic > 0.3 and play > 0.2
    before = mic
    stage._tick()
    stage._tick()
    after, _ = stage.voice_levels()
    assert after >= before
    assert _grab_ok(stage)
    hub = CompanionHubWidget()
    hub.set_voice_levels(0.6, 0.2)
    assert hub.stage().voice_levels()[0] > 0.0
    stage.close()
    hub.close()


def test_immersive_and_back_to_chat_signals():
    app, hub = _hub()
    immersive = []
    back = []
    hub.immersive_toggled.connect(immersive.append)
    hub.back_to_chat_requested.connect(lambda: back.append(True))
    hub.set_immersive(True)
    app.processEvents()
    assert immersive == [True]
    assert hub.is_immersive() is True
    assert hub._header.isHidden()
    assert _grab_ok(hub)
    hub.set_immersive(False)
    app.processEvents()
    assert immersive == [True, False]
    assert not hub._header.isHidden()
    hub._back_btn.click()
    assert back == [True]
    hub.close()


def test_stage_call_and_pat_signals():
    app, hub = _hub()
    calls = []
    pats = []
    hub.call_toggle_requested.connect(lambda: calls.append(True))
    hub.pet_patted.connect(lambda: pats.append(True))
    stage = hub.stage()
    stage.show()
    app.processEvents()
    call_pos = stage.call_button_rect().center().toPoint()
    QTest.mouseClick(stage, Qt.MouseButton.LeftButton, pos=call_pos)
    assert calls == [True]
    pet_pos = stage.pet_rect().center().toPoint()
    QTest.mouseClick(stage, Qt.MouseButton.LeftButton, pos=pet_pos)
    assert pats == [True]
    hub.close()


def test_empty_states_render():
    app = _qapp()
    deck = PostcardDeckWidget()
    deck.resize(480, 360)
    deck.show()
    app.processEvents()
    assert _grab_ok(deck)
    sheet = MemorySheetWidget()
    sheet.resize(480, 360)
    sheet.show()
    app.processEvents()
    assert _grab_ok(sheet)
    deck.close()
    sheet.close()
