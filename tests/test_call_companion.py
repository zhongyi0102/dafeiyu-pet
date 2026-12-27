# -*- coding: utf-8 -*-
"""语音通话记忆沉淀与情绪陪伴闭环单元测试（纯逻辑 + 隔离无副作用）。"""
from __future__ import annotations

import time
from types import SimpleNamespace

from petcore.chat.call_companion import (
    CallMoodTracker,
    extract_emotion_label,
    recent_call_mood_context,
)
from petcore.proactive import engine as PRO
from petcore.proactive.app_proactive import ProactiveDomain


def test_extract_emotion_label_parses_ascii_and_fullwidth_colon():
    assert extract_emotion_label("[用户当前语气: 低落]") == "低落"
    assert extract_emotion_label("前缀 [用户当前语气：开心] 后缀") == "开心"
    assert extract_emotion_label("没有标签") == ""
    assert extract_emotion_label("") == ""


def test_record_utterance_counts_turns_emotion_and_truncates_snippet():
    tracker = CallMoodTracker(allow_extract=False)
    tracker.record_utterance("   ", "[用户当前语气: 低落]")
    assert tracker.turns == 0
    assert tracker.last_emotion == ""
    assert tracker.last_snippet == ""

    tracker.record_utterance("今天加班好累", "[用户当前语气: 低落]")
    assert tracker.turns == 1
    assert tracker.last_emotion == "低落"
    assert tracker.last_snippet == "今天加班好累"

    long_text = "这是一段非常长的语音转写文本，用来测试摘要截断功能，确保长度严格不超过六十个字符，以免挤占后续主动关怀的提示词上下文空间，同时也验证多出来的内容会被正确省略掉。"
    assert len(long_text) > 60
    tracker.record_utterance(long_text, "")
    assert tracker.turns == 2
    assert tracker.last_emotion == "低落"  # 无新情绪标签时保留上一条情绪
    assert len(tracker.last_snippet) == 60
    assert tracker.last_snippet.endswith("…")


def test_on_call_ended_noop_when_zero_turns():
    called = []
    pet = SimpleNamespace(state={})
    win = SimpleNamespace(
        pet=pet,
        _mem_maybe_extract=lambda force=False: called.append(force),
    )
    tracker = CallMoodTracker(allow_extract=True)

    res = tracker.on_call_ended(win)
    assert res is None
    assert "last_call_mood" not in pet.state
    assert not hasattr(pet, "_last_call_mood")
    assert called == []


def test_on_call_ended_persists_mood_triggers_extract_and_resets():
    called = []
    pet = SimpleNamespace(state={})
    win = SimpleNamespace(
        pet=pet,
        _mem_maybe_extract=lambda force=False: called.append(force),
    )
    tracker = CallMoodTracker(allow_extract=True)
    tracker.record_utterance("今天加班好累", "[用户当前语气: 低落]")

    mood = tracker.on_call_ended(win)
    assert mood is not None
    assert mood["emotion"] == "低落"
    assert mood["snippet"] == "今天加班好累"
    assert mood["turns"] == 1
    assert isinstance(mood["ts"], float) and mood["ts"] > 0

    assert pet.state["last_call_mood"] == mood
    assert pet._last_call_mood == mood
    assert called == [True]

    # 重置验证：再次挂断不会重复触发
    assert tracker.turns == 0
    assert tracker.on_call_ended(win) is None
    assert called == [True]


def test_on_call_ended_fallback_attr_and_test_mode_guard(monkeypatch):
    called = []
    pet = SimpleNamespace()  # 无 state 字典，仅回退到 _last_call_mood
    win = SimpleNamespace(
        pet=pet,
        _mem_maybe_extract=lambda force=False: called.append(force),
    )

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    tracker = CallMoodTracker()
    tracker.record_utterance("刚吃过晚饭", "[用户当前语气: 开心]")
    mood = tracker.on_call_ended(win)
    assert mood is not None
    assert pet._last_call_mood["emotion"] == "开心"
    assert called == []  # DFY_TEST_MODE=1 下默认不触发提取

    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    tracker.record_utterance("准备睡觉啦", "")
    tracker.on_call_ended(win)
    assert called == [True]


def test_recent_call_mood_context_freshness_and_24h_expiry():
    now = 1_700_000_000.0
    app_state = SimpleNamespace(
        state={
            "last_call_mood": {
                "emotion": "低落",
                "snippet": "今天加班好累",
                "turns": 2,
                "ts": now - 3600,
            }
        }
    )
    ctx = recent_call_mood_context(app_state, now=now)
    assert ctx == "最近一次语音通话中，用户语气偏低落，提到：「今天加班好累」"

    # 超过 24 小时后过期返回空串
    assert recent_call_mood_context(app_state, now=now + 24 * 3600) == ""

    # 仅 _last_call_mood、仅有情绪或仅有摘要
    app_emo = SimpleNamespace(
        _last_call_mood={"emotion": "开心", "snippet": "", "turns": 1, "ts": now - 10}
    )
    assert recent_call_mood_context(app_emo, now=now) == "最近一次语音通话中，用户语气偏开心"

    app_snip = SimpleNamespace(
        _last_call_mood={"emotion": "", "snippet": "周末想去爬山", "turns": 1, "ts": now - 10}
    )
    assert recent_call_mood_context(app_snip, now=now) == "最近一次语音通话中，用户提到：「周末想去爬山」"

    assert recent_call_mood_context(None, now=now) == ""


def test_proactive_context_injects_call_mood_into_user_only():
    class _FakeMem:
        def core_items(self):
            return [{"text": "主人喜欢喝乌龙茶"}]

    class _FakeApp(ProactiveDomain):
        def __init__(self, mood):
            self.cfg = {"prompt": "基础系统提示词", "send_title": False}
            self.memory = _FakeMem()
            self.state = {"last_call_mood": mood} if mood else {}
            self._pro_state = SimpleNamespace(recent=[])
            self._app_runtime = {
                "PRO": PRO,
                "persona_from_cfg": lambda _c: "你是大肥鱼",
                "time": time,
                "log": lambda *a, **k: None,
                "logging": SimpleNamespace(DEBUG=10, WARNING=30),
            }

        def _pro_vision_target(self):
            return ("", "", "")

    now = time.time()
    fresh_mood = {
        "emotion": "低落",
        "snippet": "今天加班好累",
        "turns": 1,
        "ts": now - 60,
    }
    app_with = _FakeApp(fresh_mood)
    app_without = _FakeApp(None)

    mems_with = app_with._pro_core_memories()
    assert "主人喜欢喝乌龙茶" in mems_with
    assert any("用户语气偏低落" in m and "今天加班好累" in m for m in mems_with)

    # 过期通话情绪不注入
    expired_mood = dict(fresh_mood, ts=now - 25 * 3600)
    app_expired = _FakeApp(expired_mood)
    assert app_expired._pro_core_memories() == ["主人喜欢喝乌龙茶"]

    # _pro_fire_compose：system 前缀完全一致，动态 user 上下文包含通话情绪
    info = {"proc": "code.exe", "title": "editor"}
    ctx_with = app_with._pro_fire_compose(
        app_with.cfg, info, 300, False, None, "http://x", "k", "m"
    )
    ctx_without = app_without._pro_fire_compose(
        app_without.cfg, info, 300, False, None, "http://x", "k", "m"
    )
    assert ctx_with["system"] == ctx_without["system"]
    assert "用户语气偏低落" in ctx_with["user"]
    assert "用户语气偏低落" not in ctx_without["user"]


def test_awaiting_reply_strict_single_message_brake(tmp_path):
    from petcore.proactive.engine import RuntimeState

    st = RuntimeState(str(tmp_path / "proactive_state.json"))
    st.mark_fire("早呀")
    st.mark_ignored("chat")
    st.mark_ignored("chat")
    st.mark_ignored("chat")
    st.mark_ignored("chat")
    st.mark_ignored("chat")
    # 累计无视再高也保持严格刹车，不再按上限解除静默
    assert st.awaiting_reply() is True
    assert st.awaiting_reply(max_unanswered=None) is True
    assert st.awaiting_reply(max_unanswered=4) is True
    st.mark_clicked()
    assert st.awaiting_reply(max_unanswered=None) is False


def test_mark_fire_rolls_day_before_counting(tmp_path):
    import json

    from petcore.proactive.engine import RuntimeState

    path = tmp_path / "proactive_state.json"
    path.write_text(
        json.dumps({"day": "2000-01-01", "used": 17, "last_fire_ts": 0.0}),
        encoding="utf-8",
    )
    st = RuntimeState(str(path))
    assert st.used == 17
    st.mark_fire("早呀")
    assert st.used == 1


def test_on_user_chat_replied_unlocks_brake(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")

    class _State:
        def __init__(self):
            self.clicked = 0

        def mark_clicked(self):
            self.clicked += 1

    class _Bridge:
        def __init__(self):
            self.reactions = []

        def record_user_reaction(self, engaged):
            self.reactions.append(engaged)

    app = ProactiveDomain()
    app._pro_state = _State()
    app._companion_bridge = _Bridge()
    app._last_companion_cap = "morning_ritual"
    app._on_user_chat_replied()
    assert app._pro_state.clicked == 1
    assert app._companion_bridge.reactions == [True]
