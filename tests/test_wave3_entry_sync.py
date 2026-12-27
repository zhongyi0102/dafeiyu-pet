# -*- coding: utf-8 -*-
"""test_wave3_entry_sync.py — Wave 3 六入口共享会话/音色/安静态隔离单测。"""
from types import SimpleNamespace

import pytest

from petcore.app import attention_controls as ac
from petcore.app import entry_sync
from petcore.proactive.attention_gate import AttentionGate


class FakeInput:
    def __init__(self, text=""):
        self._text = text
        self.set_calls = []

    def setPlainText(self, text):
        self._text = str(text)
        self.set_calls.append(self._text)

    def toPlainText(self):
        return self._text


class FakeChatWindow:
    def __init__(self):
        self.current_id = "sid-1"
        self.cur_sid = "sid-1"
        self.sessions = [{"id": "sid-1", "title": "测试会话"}]
        self.messages = [{"role": "user", "content": "你好"}]
        self.input = FakeInput()
        self.busy = False
        self.sent = 0

    def send_message(self):
        self.sent += 1


def _make_gate(app):
    gate = AttentionGate(
        "",
        cfg_getter=lambda: app.cfg,
        is_dnd_fn=lambda: False,
        is_fullscreen_fn=lambda: False,
    )
    app._attention_gate = gate
    return gate


class FakeApp:
    def __init__(self, tmp_path):
        self.app_dir = str(tmp_path)
        self.cfg = {"voice": {"engine": "fish", "enabled": True}}
        self.chat_window = FakeChatWindow()
        self._app_runtime = {}
        self._voice_coordinator = SimpleNamespace(
            voice_profile=lambda: {
                "enabled": True,
                "engine": "fish",
                "voice_label": "Fish Audio",
                "fallback_engine": "",
                "fallback_notice": "",
            },
            push_speech_level=lambda lvl: self.pushed.append(lvl),
        )
        self.pushed = []
        self.said = []
        self.spoken = []
        self._dnd = False
        _make_gate(self)

    def _in_dnd(self):
        return self._dnd

    def voice_cfg(self):
        return dict(self.cfg.get("voice") or {})

    def say_main(self, text):
        self.said.append(text)

    def speak_voice(self, text):
        self.spoken.append(text)

    def is_quiet_mode(self):
        return ac.is_quiet_mode(self)

    def quiet_mode_label(self):
        return ac.quiet_mode_label(self)

    def allow_proactive_attention(self, source, *, urgent=False):
        return ac.allow_proactive_attention(self, source, urgent=urgent)

    def record_proactive_attention(self, source):
        ac.record_proactive_attention(self, source)


def test_snapshot_entry_state_and_badge(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = FakeApp(tmp_path)
    snap = entry_sync.snapshot_entry_state(app)
    assert snap.session_id == "sid-1"
    assert snap.session_title == "测试会话"
    assert snap.message_count == 1
    assert snap.voice_enabled is True
    assert snap.voice_engine == "fish"
    assert snap.voice_label == "Fish Audio"
    assert snap.quiet_active is False
    assert snap.to_dict()["session_id"] == "sid-1"

    badge = entry_sync.format_entry_status_badge(snap, "原地聊 · 共用主会话")
    assert badge.startswith("原地聊 · 共用主会话")
    assert "Fish Audio" in badge
    assert "测试会话" in badge
    assert len(badge) <= 48

    app._attention_gate.set_quiet_for(1.0)
    snap2 = entry_sync.snapshot_entry_state(app)
    assert snap2.quiet_active is True
    assert snap2.quiet_label.startswith("安静中")
    badge2 = entry_sync.format_entry_status_badge(snap2, "岛")
    assert "安静模式" in badge2
    assert len(badge2) <= 48


def test_dispatch_shared_session_message_guards(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = FakeApp(tmp_path)
    cw = app.chat_window

    assert entry_sync.dispatch_shared_session_message(app, "   ") is False
    assert cw.sent == 0

    ok = entry_sync.dispatch_shared_session_message(
        app, "第一条", seed_assistant="刚才的提醒",
    )
    assert ok is True
    assert cw.sent == 1
    assert cw.messages[-1]["role"] == "assistant"
    assert "刚才的提醒" in cw.messages[-1]["content"]
    assert cw.input.toPlainText() == "第一条"

    count_before = len(cw.messages)
    ok2 = entry_sync.dispatch_shared_session_message(
        app, "第二条", seed_assistant="刚才的提醒",
    )
    assert ok2 is True
    assert len(cw.messages) == count_before
    assert cw.sent == 2

    cw.busy = True
    assert entry_sync.dispatch_shared_session_message(app, "忙时消息") is False
    assert cw.sent == 2
    cw.busy = False

    cw.input.setPlainText("用户正在输入")
    assert entry_sync.dispatch_shared_session_message(
        app, "别覆盖", skip_if_input_nonempty=True,
    ) is False
    assert cw.sent == 2
    assert cw.input.toPlainText() == "用户正在输入"


def test_should_suppress_proactive_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = FakeApp(tmp_path)
    assert entry_sync.should_suppress_proactive_entry(app) == (False, "ok")

    app._app_runtime = {"TEST_MODE": True}
    assert entry_sync.should_suppress_proactive_entry(app) == (True, "test_mode")
    app._app_runtime = {}

    app._dnd = True
    assert entry_sync.should_suppress_proactive_entry(app) == (True, "dnd")
    app._dnd = False

    app._attention_gate.set_quiet_for(1.0)
    suppressed, reason = entry_sync.should_suppress_proactive_entry(app, "island_notify")
    assert suppressed is True and reason == "manual_quiet"
    urgent = entry_sync.should_suppress_proactive_entry(app, "island_notify", urgent=True)
    assert urgent == (False, "ok")


def test_island_pet_gentle_alert_respects_quiet(tmp_path, monkeypatch):
    from petcore.island.notify import pet_gentle_alert

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = FakeApp(tmp_path)
    window = SimpleNamespace(owner=SimpleNamespace(app=app))
    app._attention_gate.set_quiet_for(1.0)

    pet_gentle_alert(window, "记得喝水哦～")
    assert app.said == []
    assert app.spoken == []
    assert app._attention_gate.snapshot()["recent_fires"] == []

    ac.clear_quiet_mode(app)
    app.said.clear()
    app.spoken.clear()
    pet_gentle_alert(window, "记得喝水哦～")
    assert app.said == ["记得喝水哦～"]
    assert app.spoken == ["记得喝水哦～"]
    assert len(app._attention_gate.snapshot()["recent_fires"]) == 1


def test_quick_talk_bridge_header_and_shared_session(tmp_path, monkeypatch):
    from petcore.pet.quick_talk_bridge import PetQuickTalkBridge
    from tests.conftest import get_qapp

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    get_qapp()
    app = FakeApp(tmp_path)
    app._attention_gate.set_quiet_for(1.0)
    bridge = PetQuickTalkBridge(app)
    try:
        pop = bridge.open_near_pet(None, seed_bubble="")
        status = pop._status_lbl.text()
        assert "原地聊 · 共用主会话" in status
        assert "Fish Audio" in status
        assert "安静模式" in status

        cw = app.chat_window
        cw.busy = True
        bridge._on_send_requested("忙时不发")
        assert cw.sent == 0
        assert pop.is_busy() is True

        cw.busy = False
        bridge._on_send_requested("共用会话你好")
        assert cw.sent == 1
        assert cw.input.toPlainText() == "共用会话你好"
        assert cw.input.set_calls[-1] == "共用会话你好"
    finally:
        bridge.shutdown()


def test_companion_room_bridge_shared_state_and_play_level(tmp_path, monkeypatch):
    from petcore.room.window_bridge import CompanionRoomBridge

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = FakeApp(tmp_path)
    cw = app.chat_window
    cw.pet = app
    hub_calls = []
    hub = SimpleNamespace(set_voice_levels=lambda mic, play: hub_calls.append((mic, play)))
    bridge = CompanionRoomBridge.__new__(CompanionRoomBridge)
    bridge._win = cw
    bridge._hub = hub
    bridge._mic_level = 0.1
    bridge._play_level = 0.0

    snap = bridge.get_shared_entry_state()
    assert snap.session_id == "sid-1"
    assert snap.voice_label == "Fish Audio"

    bridge._on_play_level(0.35)
    assert hub_calls[-1] == (0.1, 0.35)
    assert app.pushed == [0.35]

    bridge._on_postcard_replied("card-1", "收到啦")
    assert cw.sent == 1
    assert cw.input.toPlainText() == "我给你的明信片写了回信：收到啦"

    cw.input.setPlainText("已有草稿")
    bridge._on_postcard_replied("card-2", "再写一封")
    assert cw.sent == 1
    assert cw.input.toPlainText() == "已有草稿"


def test_voice_call_helpers_entry_and_fallback_subtitle(tmp_path, monkeypatch):
    from petcore.chat import voice_call_helpers as vh

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app = FakeApp(tmp_path)
    win = SimpleNamespace(
        pet=app,
        current_id="sid-1",
        sessions=app.chat_window.sessions,
        messages=app.chat_window.messages,
        busy=False,
        _cover_session_id=None,
    )
    state = vh.get_call_entry_state(win)
    assert state.session_id == "sid-1"
    assert state.voice_label == "Fish Audio"

    # Fish -> yin1 兼容旧文案
    app._voice_coordinator.last_fallback_engine = "yin1"
    assert vh.resolve_call_fallback_subtitle(win) == "离线本地李诗雅"

    # 非 yin1 降级走 entry_sync 统一提示
    app._voice_coordinator = SimpleNamespace(last_fallback_engine="")
    app.voice_cfg = lambda: {"engine": "fish", "last_fallback_engine": "yin1"}
    notice = vh.resolve_call_fallback_subtitle(win)
    assert "已自动切到本地李诗雅" in notice

    # 无降级返回空串
    app.voice_cfg = lambda: {"engine": "fish"}
    assert vh.resolve_call_fallback_subtitle(win) == ""


def test_poll_call_state_syncs_level_and_subtitle(tmp_path, monkeypatch):
    from petcore.chat import voice_call_helpers as vh

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    pushed = []
    vc = SimpleNamespace(
        last_fallback_engine="yin1",
        is_live_playing=lambda: True,
        push_speech_level=lambda lvl: pushed.append(lvl),
    )
    pet = SimpleNamespace(
        _voice_coordinator=vc,
        _voice_player=None,
        voice_cfg=lambda: {"engine": "fish"},
    )
    win = SimpleNamespace(pet=pet, busy=False, _cover_session_id=None)
    eng = SimpleNamespace(
        play_level=0.65,
        calls=[],
        sync_playback_state=lambda **kw: eng.calls.append(kw),
    )
    panel = SimpleNamespace(offline=[], set_offline_fallback=lambda fb: panel.offline.append(fb))
    overlay = SimpleNamespace(
        _sub="",
        subs=[],
        set_subtitle=lambda s: (setattr(overlay, "_sub", s), overlay.subs.append(s)),
    )

    vh.poll_call_state(win, eng, panel, overlay)
    assert pushed == [0.65]
    assert eng.calls[-1]["playing"] is True
    assert panel.offline[-1] is True
    assert overlay._sub == "离线本地李诗雅"
    assert overlay._last_fallback_sub == "离线本地李诗雅"
    assert overlay._last_offline_fb is True

    vc.last_fallback_engine = ""
    vh.poll_call_state(win, eng, panel, overlay)
    assert panel.offline[-1] is False
    assert overlay._last_fallback_sub == ""
    assert overlay._last_offline_fb is False
    assert overlay._sub == "随时说话或插嘴打断"

    # 非播放态不推送电平
    vc.is_live_playing = lambda: False
    eng.play_level = 0.9
    before = len(pushed)
    vh.poll_call_state(win, eng, panel, overlay)
    assert len(pushed) == before


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
