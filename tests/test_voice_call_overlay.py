# -*- coding: utf-8 -*-
"""test_voice_call_overlay.py — 双形态悬浮语音通话浮窗与引擎绑定单测。"""
from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QPixmap

from petcore.chat.voice_call_overlay import (
    STATE_META,
    VoiceCallOverlay,
    bind_overlay_to_call,
)
from tests.conftest import get_qapp


class _FakeEngine(QObject):
    state_changed = Signal(str, str)
    level_changed = Signal(float)
    barge_in_triggered = Signal()
    utterance_ready = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self.state = "idle"
        self.muted_calls: list[bool] = []
        self.barge_in_calls = 0
        self.stop_calls = 0

    def emit_state(self, state: str, label: str = "") -> None:
        self.state = state
        self.state_changed.emit(state, label)

    def set_muted(self, muted: bool) -> None:
        self.muted_calls.append(bool(muted))

    def trigger_manual_barge_in(self) -> None:
        self.barge_in_calls += 1

    def stop(self) -> None:
        self.stop_calls += 1
        self.emit_state("idle", "")


class _FakePanel(QObject):
    mute_toggled = Signal(bool)
    screen_toggled = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._muted = False
        self._screen_on = False
        self.hidden = False
        self.refresh_count = 0
        self._mute_btn = SimpleNamespace(text="🎙 静音")
        self._mute_btn.setText = lambda t: setattr(self._mute_btn, "text", t)

    def _refresh_screen_btn(self) -> None:
        self.refresh_count += 1

    def hide(self) -> None:
        self.hidden = True


def test_overlay_window_flags_and_mode_toggle():
    get_qapp()
    overlay = VoiceCallOverlay()
    try:
        flags = overlay.windowFlags()
        assert flags & Qt.WindowType.FramelessWindowHint
        assert flags & Qt.WindowType.WindowStaysOnTopHint
        assert flags & Qt.WindowType.Tool
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert overlay.is_compact is False
        assert (overlay.width(), overlay.height()) == (280, 330)

        toggles: list[bool] = []
        overlay.compact_changed.connect(toggles.append)

        # 点击 ⇄ 切换为胶囊态
        overlay.collapse_btn.click()
        assert overlay.is_compact is True
        assert (overlay.width(), overlay.height()) == (230, 46)

        # 点击 ⤢ 展开回沉浸态
        overlay.expand_btn.click()
        assert overlay.is_compact is False
        assert (overlay.width(), overlay.height()) == (280, 330)

        # 双击光环也能切换
        overlay.halo.double_clicked.emit()
        assert overlay.is_compact is True
        overlay.toggle_compact()
        assert overlay.is_compact is False
        assert toggles == [True, False, True, False]
    finally:
        overlay.close()


def test_overlay_states_colors_levels_and_avatar_paint():
    get_qapp()
    overlay = VoiceCallOverlay()
    try:
        for state, (hex_color, default_label) in STATE_META.items():
            overlay.set_call_state(state)
            assert overlay.call_state == state
            assert overlay.halo.color == QColor(hex_color)
            assert overlay.state_label.text() == default_label

        overlay.set_call_state("speaking", "自定义状态文案")
        assert overlay.state_label.text() == "自定义状态文案"

        # 电平推送与限幅 + 动画帧步进
        overlay.set_level(1.8)
        assert 0.0 < overlay.halo.level <= 1.0
        assert overlay.halo.target_level == 1.0
        overlay.halo._tick()
        assert overlay.halo.target_level < 1.0

        overlay.set_level(-0.5)
        assert overlay.halo.target_level == 0.0

        # 无头像与有头像均能正常绘制
        assert not overlay.grab().isNull()
        pix = QPixmap(64, 64)
        pix.fill(QColor("#38bdf8"))
        overlay.set_avatar(pix)
        assert not overlay.grab().isNull()
    finally:
        overlay.close()


def test_overlay_subtitle_elision_and_button_signals():
    get_qapp()
    overlay = VoiceCallOverlay()
    try:
        long_text = "这是一段非常非常长的实时语音通话字幕内容，用来验证沉浸态两行省略与胶囊态单行省略不会撑破窗口"
        overlay.set_subtitle(long_text)
        shown = overlay.subtitle_label.text()
        assert "\n" in shown
        assert shown.endswith("…")
        assert overlay.capsule_label.text().endswith("…")

        mutes: list[bool] = []
        screens: list[bool] = []
        barges: list[int] = []
        hangups: list[int] = []

        overlay.mute_toggled.connect(mutes.append)
        overlay.screen_toggled.connect(screens.append)
        overlay.barge_in_clicked.connect(lambda: barges.append(1))
        overlay.hangup_clicked.connect(lambda: hangups.append(1))

        overlay.mute_btn.click()
        overlay.mute_btn.click()
        overlay.screen_btn.click()
        overlay.barge_in_btn.click()
        overlay.hangup_btn.click()
        overlay.capsule_hangup_btn.click()

        assert mutes == [True, False]
        assert screens == [True]
        assert len(barges) == 1
        assert len(hangups) == 2

        overlay.reset_ui()
        assert overlay.muted is False
        assert overlay.screen_enabled is False
        assert overlay.call_state == "listening"
    finally:
        overlay.close()


def test_bind_overlay_to_call_sync_and_auto_hide():
    get_qapp()
    eng = _FakeEngine()
    panel = _FakePanel()
    top_bar_states: list[bool] = []
    win = SimpleNamespace(
        _avatar_pix=None,
        top_bar=SimpleNamespace(set_call_active=lambda active: top_bar_states.append(bool(active))),
    )

    overlay = bind_overlay_to_call(win, eng, panel=panel)
    try:
        assert win.call_overlay is overlay
        assert overlay.isVisible() is False

        # 进入聆听态自动显示
        eng.emit_state("listening", "聆听中 · 直接说话")
        assert overlay.isVisible() is True
        assert overlay.call_state == "listening"

        # 电平、识别字幕、打断字幕同步
        eng.level_changed.emit(0.75)
        assert overlay.halo.target_level == 0.75
        eng.utterance_ready.emit("帮我看一下代码", "")
        assert "帮我看一下代码" in overlay.subtitle_label.text()
        eng.barge_in_triggered.emit()
        assert "已打断" in overlay.subtitle_label.text()

        # 浮窗点击静音 / 看屏 -> 同步到引擎与 panel
        overlay.mute_btn.click()
        assert eng.muted_calls == [True]
        assert panel._muted is True
        assert "已静音" in panel._mute_btn.text

        overlay.screen_btn.click()
        assert panel._screen_on is True
        assert panel.refresh_count == 1

        # panel 反向同步回浮窗，不重复触发引擎
        panel.mute_toggled.emit(False)
        assert overlay.muted is False
        assert eng.muted_calls == [True]

        panel.screen_toggled.emit(False)
        assert overlay.screen_enabled is False

        # 手动打断与挂断
        overlay.barge_in_btn.click()
        assert eng.barge_in_calls == 1

        overlay.hangup_btn.click()
        assert eng.stop_calls == 1
        assert overlay.isVisible() is False
        assert panel.hidden is True
        assert top_bar_states == [False]

        # 再次进入通话态后由引擎切回 idle 自动隐藏
        eng.emit_state("speaking", "")
        assert overlay.isVisible() is True
        eng.emit_state("idle", "")
        assert overlay.isVisible() is False
    finally:
        overlay.close()


def test_overlay_captions_toggle_assistant_subtitle_and_stream_forward():
    get_qapp()
    overlay = VoiceCallOverlay()
    try:
        assert overlay.captions_enabled is True
        assert overlay.subtitle_label.isHidden() is False

        toggles: list[bool] = []
        overlay.captions_toggled.connect(toggles.append)
        overlay.caption_btn.click()
        assert overlay.captions_enabled is False
        assert overlay.subtitle_label.isHidden() is True
        overlay.caption_btn.click()
        assert overlay.captions_enabled is True
        assert overlay.subtitle_label.isHidden() is False
        assert toggles == [False, True]

        # 流式助手字幕截断到末尾约 48 字并带前缀
        long_reply = "一二三四五六七八九十" * 6
        overlay.set_assistant_subtitle(long_reply)
        assert overlay._sub.startswith("大肥鱼：…")
        assert len(overlay._sub) <= len("大肥鱼：") + 48

        # stream_handler._on_chunk 在浮窗可见时转发 current_text
        from petcore.chat import stream_handler
        overlay.show()
        fake_win = SimpleNamespace(
            pet=SimpleNamespace(_work_state="thinking", set_work_state=lambda _s: None),
            busy=True,
            current_text="",
            _n_chunk=0,
            call_overlay=overlay,
            _chat_runtime={"log": lambda *_a: None},
            _is_voice_reply_mode=lambda: True,
            _scroll_bottom_if_follow=lambda: None,
        )
        stream_handler._on_chunk(fake_win, "收到啦，正在帮你看！")
        assert "大肥鱼：收到啦，正在帮你看！" == overlay._sub
    finally:
        overlay.close()


def test_overlay_screen_presence_badge_and_privacy_format():
    from petcore.vision.call_screen import format_screen_presence

    get_qapp()
    overlay = VoiceCallOverlay()
    try:
        assert overlay._screen_badge.isHidden() is True

        normal = format_screen_presence("这是一个超过二十二个字符的超长编辑器窗口标题名称.py", "Code.exe")
        assert normal.startswith("👁 正在看：")
        assert len(normal.removeprefix("👁 正在看：")) <= 22

        priv = format_screen_presence("支付宝 - 确认支付", "chrome.exe")
        assert priv == "🔒 隐私窗口已自动避让"

        overlay.set_screen_enabled(True)
        overlay.set_screen_presence(normal)
        assert overlay._screen_badge.isHidden() is False
        assert overlay._screen_badge.text() == normal

        overlay.set_screen_presence(priv)
        assert overlay._screen_badge.text() == priv

        # 关闭看屏自动隐藏徽标
        overlay.set_screen_enabled(False)
        assert overlay._screen_badge.isHidden() is True
    finally:
        overlay.close()
