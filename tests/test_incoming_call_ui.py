# -*- coding: utf-8 -*-
"""test_incoming_call_ui.py — 手机来电式回拨浮窗与通话浮窗主题/副标题单测。"""
from __future__ import annotations

import os

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtTest import QTest

from petcore.chat.incoming_call_card import IncomingCallCard
from petcore.chat.voice_call_overlay import VoiceCallOverlay
from tests.conftest import get_qapp


def _wait(ms: int) -> None:
    QTest.qWait(ms)


def _avatar() -> QPixmap:
    pix = QPixmap(64, 64)
    pix.fill(QColor("#38bdf8"))
    return pix


def test_incoming_call_card_accept_and_decline():
    app = get_qapp()
    assert os.environ.get("DFY_TEST_MODE") == "1"
    card = IncomingCallCard(avatar=_avatar(), ring=True)
    events: dict[str, list[int]] = {"accepted": [], "declined": [], "missed": []}
    card.accepted.connect(lambda: events["accepted"].append(1))
    card.declined.connect(lambda: events["declined"].append(1))
    card.missed.connect(lambda: events["missed"].append(1))
    try:
        flags = card.windowFlags()
        assert flags & Qt.WindowType.Tool
        assert flags & Qt.WindowType.FramelessWindowHint
        assert flags & Qt.WindowType.WindowStaysOnTopHint
        assert card.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert 280 <= card.width() <= 340
        assert card.height() == 112
        assert card.accept_btn.objectName() == "IncomingAcceptBtn"
        assert card.decline_btn.objectName() == "IncomingDeclineBtn"
        assert card.accept_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert card.decline_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert not card.grab().isNull()

        card.show()
        app.processEvents()
        assert card.isVisible() is True
        scr = app.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            margin_r = g.right() - (card.x() + card.width())
            margin_b = g.bottom() - (card.y() + card.height())
            assert 18 <= margin_r <= 22
            assert 18 <= margin_b <= 22

        card.accept_btn.click()
        assert events["accepted"] == [1]
        assert events["declined"] == [] and events["missed"] == []
        assert card.isVisible() is False
    finally:
        card.close()

    card2 = IncomingCallCard()
    declined: list[int] = []
    card2.declined.connect(lambda: declined.append(1))
    try:
        assert not card2.grab().isNull()  # 缺省 🐟 徽章可正常绘制
        card2.show()
        app.processEvents()
        assert card2.isVisible() is True
        card2.decline_btn.click()
        assert declined == [1]
        assert card2.isVisible() is False
    finally:
        card2.close()


def test_incoming_call_card_timeout_missed():
    app = get_qapp()
    card = IncomingCallCard(timeout_ms=60)
    events: dict[str, list[int]] = {"accepted": [], "declined": [], "missed": []}
    card.accepted.connect(lambda: events["accepted"].append(1))
    card.declined.connect(lambda: events["declined"].append(1))
    card.missed.connect(lambda: events["missed"].append(1))
    try:
        card.show()
        app.processEvents()
        assert card.isVisible() is True
        _wait(180)
        app.processEvents()
        assert events["missed"] == [1]
        assert events["accepted"] == [] and events["declined"] == []
        assert card.isVisible() is False

        # 超时已结束后再点击不再重复发射
        card.accept_btn.click()
        assert events["accepted"] == []
    finally:
        card.close()


def test_voice_call_overlay_custom_header_and_theme():
    get_qapp()
    overlay = VoiceCallOverlay()
    try:
        overlay.set_custom_header("小鱼", "正在陪你写代码…")
        assert overlay._partner == "小鱼"
        assert "正在陪你写代码" in overlay.subtitle_label.text()

        overlay.set_assistant_subtitle("收到啦")
        assert overlay._sub == "小鱼：收到啦"

        # 空参数保持默认配色与原名回退
        default_bg, default_accent = overlay._bg_top, QColor(overlay.halo.color)
        overlay.apply_theme_colors()
        assert overlay._bg_top == default_bg
        assert overlay.halo.color == default_accent
        assert not overlay.grab().isNull()

        overlay.set_compact(True)
        overlay.apply_theme_colors(bg="#1e293b", accent="#f59e0b", text="#fef3c7")
        assert overlay._bg_top == QColor("#1e293b")
        assert overlay._bg_bot == QColor("#1e293b").darker(116)
        assert overlay.halo.color == QColor("#f59e0b")
        assert overlay.mini_wave.color == QColor("#f59e0b")
        assert "#fef3c7" in overlay.state_label.styleSheet()
        assert "#fef3c7" in overlay.capsule_label.styleSheet()
        assert not overlay.grab().isNull()

        overlay.set_compact(False)
        overlay.set_custom_header("", "")
        assert overlay._partner == "大肥鱼"
        overlay.set_assistant_subtitle("在呢")
        assert overlay._sub == "大肥鱼：在呢"
    finally:
        overlay.close()
