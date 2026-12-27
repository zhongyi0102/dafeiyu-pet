# -*- coding: utf-8 -*-
"""桌宠原地悬浮聊组件（PetQuickTalkPopup）定位、交互与离屏渲染测试。"""
import os

os.environ["DFY_TEST_MODE"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from petcore.pet.quick_talk import (
    EDGE_MARGIN,
    MAX_MESSAGES,
    SIDE_GAP,
    PetQuickTalkPopup,
    compute_quick_talk_pos,
)


def _qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture()
def popup():
    _qapp()
    w = PetQuickTalkPopup()
    yield w
    w.hide()
    w.deleteLater()
    QApplication.processEvents()


SCREEN = QRect(0, 0, 1920, 1080)
POPUP = QSize(340, 320)


# ---------- 纯函数定位 ----------
def test_pos_right_side_when_room():
    pet = QRect(700, 500, 160, 160)
    pos = compute_quick_talk_pos(pet, POPUP, SCREEN)
    assert pos.x() == pet.x() + pet.width() + SIDE_GAP
    assert pos.y() == pet.y() + pet.height() - POPUP.height()


def test_pos_flips_left_near_right_edge():
    pet = QRect(1800, 500, 100, 100)
    pos = compute_quick_talk_pos(pet, POPUP, SCREEN)
    assert pos.x() == pet.x() - SIDE_GAP - POPUP.width()
    assert pos.x() >= SCREEN.x() + EDGE_MARGIN


def test_pos_clamps_top_and_bottom_edges():
    top_pet = QRect(700, 0, 100, 100)
    pos_top = compute_quick_talk_pos(top_pet, POPUP, SCREEN)
    assert pos_top.y() == SCREEN.y() + EDGE_MARGIN
    assert pos_top.x() == top_pet.x() + top_pet.width() + SIDE_GAP

    bottom_pet = QRect(700, 1000, 100, 80)
    pos_bot = compute_quick_talk_pos(bottom_pet, POPUP, SCREEN)
    assert pos_bot.y() == SCREEN.y() + SCREEN.height() - EDGE_MARGIN - POPUP.height()
    assert pos_bot.y() + POPUP.height() <= SCREEN.y() + SCREEN.height() - EDGE_MARGIN


def test_pos_never_escapes_screen_when_no_side_fits():
    pet = QRect(10, 400, 1900, 200)
    pos = compute_quick_talk_pos(pet, POPUP, SCREEN)
    assert pos.x() >= SCREEN.x() + EDGE_MARGIN
    assert pos.x() + POPUP.width() <= SCREEN.x() + SCREEN.width() - EDGE_MARGIN
    assert pos.y() >= SCREEN.y() + EDGE_MARGIN
    assert pos.y() + POPUP.height() <= SCREEN.y() + SCREEN.height() - EDGE_MARGIN


def test_pos_offscreen_origin_screen():
    screen = QRect(1920, 0, 1280, 720)
    pet = QRect(3000, 400, 100, 100)
    pos = compute_quick_talk_pos(pet, POPUP, screen)
    assert pos == QPoint(3000 - SIDE_GAP - POPUP.width(), 400 + 100 - POPUP.height())


# ---------- 失焦 / 图钉 ----------
def test_deactivate_hides_and_keeps_draft(popup):
    drafts = []
    popup.closed_with_draft.connect(drafts.append)
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN)
    assert popup.isVisible()
    popup.set_draft_text("还没发出去的话")
    QApplication.sendEvent(popup, QEvent(QEvent.Type.WindowDeactivate))
    assert not popup.isVisible()
    assert drafts == ["还没发出去的话"]
    assert popup.draft_text() == "还没发出去的话"


def test_pinned_stays_open_on_deactivate(popup):
    drafts = []
    popup.closed_with_draft.connect(drafts.append)
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN)
    popup.set_pinned(True)
    assert popup.is_pinned()
    QApplication.sendEvent(popup, QEvent(QEvent.Type.WindowDeactivate))
    assert popup.isVisible()
    assert drafts == []


def test_escape_hides_and_keeps_draft(popup):
    drafts = []
    popup.closed_with_draft.connect(drafts.append)
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN)
    popup.set_draft_text("草稿保留")
    QTest.keyClick(popup._input, Qt.Key.Key_Escape)
    assert not popup.isVisible()
    assert drafts == ["草稿保留"]
    assert popup.draft_text() == "草稿保留"


# ---------- 消息区 ----------
def test_set_messages_keeps_latest_five(popup):
    items = [{"role": "user" if i % 2 else "assistant", "text": f"消息{i}"} for i in range(8)]
    popup.set_messages(items)
    vis = popup.visible_messages()
    assert len(vis) == MAX_MESSAGES
    assert [m["text"] for m in vis] == ["消息3", "消息4", "消息5", "消息6", "消息7"]


def test_append_or_update_stream_accumulates(popup):
    popup.set_messages([{"role": "user", "text": "在吗"}])
    popup.append_or_update_stream("assistant", "在")
    popup.append_or_update_stream("assistant", "在的")
    popup.append_or_update_stream("assistant", "呀")
    vis = popup.visible_messages()
    assert len(vis) == 2
    assert vis[-1]["role"] == "assistant"
    assert vis[-1]["text"] == "在的呀"
    popup.append_or_update_stream("user", "好")
    vis = popup.visible_messages()
    assert len(vis) == 3
    assert vis[-1]["role"] == "user"


def test_stream_truncates_to_five(popup):
    popup.set_messages([{"role": "assistant", "text": f"旧{i}"} for i in range(5)])
    popup.append_or_update_stream("user", "新的")
    vis = popup.visible_messages()
    assert len(vis) == MAX_MESSAGES
    assert vis[0]["text"] == "旧1"
    assert vis[-1]["text"] == "新的"


def test_seed_bubble_injected(popup):
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN, seed_bubble="刚才看你在写代码")
    assert popup.seed_context() == "刚才看你在写代码"
    seed_labels = [
        lbl.text() for lbl in popup.findChildren(QLabel) if lbl.objectName() == "qtSeedText"
    ]
    assert "刚才看你在写代码" in seed_labels
    tag_labels = [
        lbl.text() for lbl in popup.findChildren(QLabel) if lbl.objectName() == "qtSeedTag"
    ]
    assert any("看屏" in t for t in tag_labels)


def test_set_messages_supports_screen_tag(popup):
    popup.set_messages([
        {"role": "assistant", "text": "又在摸鱼？", "from_screen": True},
        {"role": "user", "text": "才没有"},
    ])
    vis = popup.visible_messages()
    assert vis[0]["tag"] == "来自刚才的看屏"


def test_busy_state_renders_indicator(popup):
    popup.set_busy(True)
    assert popup.is_busy()
    texts = [lbl.text() for lbl in popup.findChildren(QLabel) if lbl.objectName() == "qtBusy"]
    assert any("正在想" in t for t in texts)
    popup.set_busy(False)
    texts = [lbl.text() for lbl in popup.findChildren(QLabel) if lbl.objectName() == "qtBusy"]
    assert texts == []


# ---------- 信号 ----------
def test_enter_sends_non_empty_text(popup):
    sent = []
    popup.send_requested.connect(sent.append)
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN)
    QTest.keyClick(popup._input, Qt.Key.Key_Return)
    assert sent == []
    popup.set_draft_text("  你好呀  ")
    QTest.keyClick(popup._input, Qt.Key.Key_Return)
    assert sent == ["你好呀"]
    assert popup.draft_text() == ""


def test_shift_enter_does_not_send(popup):
    sent = []
    popup.send_requested.connect(sent.append)
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN)
    popup.set_draft_text("第一行")
    QTest.keyClick(popup._input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert sent == []
    assert "\n" in popup.draft_text()


def test_send_button_emits_signal(popup):
    sent = []
    popup.send_requested.connect(sent.append)
    popup.set_draft_text("点按钮发送")
    popup._send_btn.click()
    assert sent == ["点按钮发送"]


def test_expand_button_emits_open_full_chat(popup):
    calls = []
    popup.open_full_chat_requested.connect(lambda: calls.append(1))
    popup._expand_btn.click()
    assert calls == [1]


def test_header_updates(popup):
    popup.set_header("大肥鱼", "陪你摸鱼中")
    assert popup._name_lbl.text() == "大肥鱼"
    assert popup._status_lbl.text() == "陪你摸鱼中"


# ---------- 离屏渲染 ----------
@pytest.mark.parametrize("dark", [False, True])
def test_grab_renders_non_empty(popup, dark):
    popup.set_dark_mode(dark)
    assert popup.is_dark_mode() is dark
    popup.set_messages([
        {"role": "user", "text": "在干嘛"},
        {"role": "assistant", "text": "在窗边晒太阳呢"},
    ])
    popup.set_busy(True)
    popup.popup_near(QRect(700, 500, 160, 160), SCREEN, seed_bubble="看你刚打开了编辑器")
    pix = popup.grab()
    assert not pix.isNull()
    assert pix.width() > 100 and pix.height() > 100
    img = pix.toImage()
    opaque = 0
    for x in range(0, img.width(), 8):
        for y in range(0, img.height(), 8):
            if img.pixelColor(x, y).alpha() > 0:
                opaque += 1
    assert opaque > 0
