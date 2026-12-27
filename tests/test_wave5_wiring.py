# -*- coding: utf-8 -*-
"""Wave 5 阶段 2 接线测试：动态人设注入、主动搭话质检润色、修复重复写入、成长日志撤回人设。"""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace

from petcore.chat.growth_reply import maybe_handle_local_reply
from petcore.dialogue.runtime_hooks import build_turn_runtime_context, reset_runtime_hooks
from petcore.memory.growth_journal import GROWTH_SESSION_ID, GROWTH_SESSION_TITLE
from petcore.memory.persona_evolution import PersonaEvolutionStore
from petcore.proactive.companion_tick import deliver_companion_item, handle_proactive_clicked


def _isolate_env(monkeypatch, tmp_path) -> str:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    return app_dir


class _DummyChipsBar:
    def __init__(self) -> None:
        self.received: list[list[str]] = []

    def set_chips(self, chips) -> None:
        self.received.append(list(chips))


class _DummyProState:
    def __init__(self) -> None:
        self.clicked = 0
        self.adopted = 0

    def mark_clicked(self) -> None:
        self.clicked += 1

    def mark_adopted(self) -> None:
        self.adopted += 1


class _DummyPet:
    def __init__(self) -> None:
        self.proactive_unread_count = 1
        self.cleared = 0

    def clear_proactive_unread(self) -> None:
        self.proactive_unread_count = 0
        self.cleared += 1


class _DummyBridge:
    def __init__(self) -> None:
        self.reactions: list[bool] = []

    def record_user_reaction(self, engaged: bool) -> float:
        self.reactions.append(bool(engaged))
        return 1.0


class _DummyHost:
    def __init__(self, app_dir: str, *, polish_fn=None) -> None:
        self._app_runtime = {
            "APP_DIR": app_dir,
            "logging": logging,
            "log": lambda *a, **kw: None,
        }
        self.main_pet = _DummyPet()
        self._pro_state = _DummyProState()
        self._companion_bridge = _DummyBridge()
        self._pro_pending = None
        self._last_companion_cap = ""
        self._opened_chat = 0
        self.said: list[tuple[str, bool]] = []
        self.appended: list[tuple[str, str]] = []
        self.chat_window = SimpleNamespace(
            quick_chips_bar=_DummyChipsBar(),
            append_external=lambda role, content: self.appended.append((role, content)),
        )
        if polish_fn is not None:
            self._companion_polish_fn = polish_fn

    def _open_chat(self) -> None:
        self._opened_chat += 1

    def _on_proactive_say(self, line: str, welcome: bool) -> None:
        self.said.append((line, welcome))
        self.appended.append(("user", "[主动打招呼]" if welcome else "[主动搭话]"))
        self.appended.append(("assistant", line))
        self._pro_pending = {
            "line": line,
            "info": {"proc": "code.exe"},
            "ts": time.time(),
            "welcome": welcome,
            "quick_options": [],
        }


class _DummyChatWin:
    def __init__(self, app_dir: str, session: dict) -> None:
        self._chat_runtime = {"APP_DIR": app_dir}
        self._session = session
        self.appended: list[tuple[str, str, str]] = []
        self.busy_finished = 0

    def _current_session(self) -> dict:
        return self._session

    def append_external_to_session(self, sid: str, role: str, content: str) -> None:
        self.appended.append((sid, role, content))

    def _finish_busy(self) -> None:
        self.busy_finished += 1


def test_runtime_context_injects_style_guard_and_respects_revoked_traits(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    reset_runtime_hooks(app_dir)
    try:
        store = PersonaEvolutionStore(app_dir)
        store.add_trait("深夜改代码时习惯小声催对方喝口温水", category="habit")
        store.add_trait("下雨天会忍不住惦记窗户关没关", category="preference")

        ctx1 = build_turn_runtime_context(app_dir, "s1", "今晚又要加班了")
        rt1 = ctx1["runtime_context"]
        assert "[表达风格约束]" in rt1
        assert "大肥鱼近期长出的小习惯与偏爱：" in rt1
        assert "下雨天会忍不住惦记窗户关没关" in rt1
        assert "深夜改代码时习惯小声催对方喝口温水" in rt1

        # 撤回序号 1（最新一条：下雨天...）后，动态上下文不再注入该特质
        revoked = store.revoke_by_ref("1")
        assert revoked is not None
        assert "下雨天" in revoked["trait"]

        ctx2 = build_turn_runtime_context(app_dir, "s1", "外面下雨了")
        rt2 = ctx2["runtime_context"]
        assert "[表达风格约束]" in rt2
        assert "下雨天会忍不住惦记窗户关没关" not in rt2
        assert "深夜改代码时习惯小声催对方喝口温水" in rt2
    finally:
        reset_runtime_hooks(app_dir)


def test_handle_proactive_clicked_does_not_duplicate_messages(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    host = _DummyHost(app_dir, polish_fn=lambda _p, _t: "今晚街上灯肯定很亮，你要不要出去逛逛呀")

    assert deliver_companion_item(
        host,
        {
            "capability": "holiday_care",
            "message": "今晚街上灯肯定亮得很，你打算出去逛逛吗",
            "quick_options": ["出去逛逛", "宅家休息"],
        },
    ) is True
    # 弹出气泡时已写入聊天 1 次（[主动搭话] + assistant）
    before_click = list(host.appended)
    assert len(before_click) == 2

    ok = handle_proactive_clicked(host)
    assert ok is True
    # 严禁重复写入 [宠物主动搭话] 或再次写入 assistant
    assert host.appended == before_click
    assert not any("[宠物主动搭话]" in content for _, content in host.appended)
    # 正确完成开窗、清零未读、带出短选项与遥测记录
    assert host._opened_chat == 1
    assert host.main_pet.proactive_unread_count == 0
    assert host.main_pet.cleared == 1
    assert host._pro_state.clicked == 0
    assert host._pro_state.adopted == 1
    assert host._companion_bridge.reactions == [True]
    assert host.chat_window.quick_chips_bar.received[-1] == ["出去逛逛", "宅家休息"]


def test_deliver_companion_item_cleans_and_supports_optional_polish_fn(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    store = PersonaEvolutionStore(app_dir)
    store.add_trait("爱用很短的句子提醒人歇会儿", category="speech")

    # 1) 定时仪式无自定义回调：本地 clean_pet_text 清洗病句并兜底送达（随缘搭话无模型则静默）
    host_plain = _DummyHost(app_dir)
    assert deliver_companion_item(
        host_plain,
        {"capability": "morning_ritual", "message": "早安呀。，起来伸个懒腰吧！！！"},
    ) is True
    delivered_plain = host_plain.said[0][0]
    assert "。，" not in delivered_plain
    assert "！！！" not in delivered_plain

    assert deliver_companion_item(
        host_plain,
        {"capability": "rest_care", "message": "忙好久了。，起来走两步吧！！！"},
    ) is False

    # 2) 自定义 _companion_polish_fn 成功润色，且收到 evolution_ctx 与 preserve_facts
    captured: list[tuple[str, float]] = []

    def _ok_polish(prompt: str, timeout: float) -> str:
        captured.append((prompt, timeout))
        return "22:30 了，先别盯屏幕了，去喝口水吧"

    host_ok = _DummyHost(app_dir, polish_fn=_ok_polish)
    assert deliver_companion_item(
        host_ok,
        {
            "capability": "late_night",
            "message": "已经 22:30 了。，该休息了",
            "preserve_facts": ["22:30"],
        },
    ) is True
    assert host_ok.said[0][0] == "22:30 了，先别盯屏幕了，去喝口水吧"
    assert len(captured) == 1
    assert "爱用很短的句子提醒人歇会儿" in captured[0][0]
    assert "22:30" in captured[0][0]
    assert captured[0][1] == 10.0

    # 3) 定时仪式润色抛异常时无痛回退本地清洗原句；随缘搭话抛异常则静默放弃
    def _broken_polish(_prompt: str, _timeout: float) -> str:
        raise RuntimeError("llm timeout")

    host_err = _DummyHost(app_dir, polish_fn=_broken_polish)
    assert deliver_companion_item(
        host_err,
        {"capability": "night_ritual", "message": "夜深了。，早点睡吧"},
    ) is True
    assert host_err.said[0][0] == "夜深了，早点睡吧"
    assert deliver_companion_item(
        host_err,
        {"capability": "late_night", "message": "夜深了。，早点睡吧"},
    ) is False


def test_growth_journal_revoke_persona_command_and_normal_session_isolation(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path)
    store = PersonaEvolutionStore(app_dir)
    store.add_trait("喝完冰美式会变话痨", category="habit")
    store.add_trait("下雨天喜欢听老歌", category="preference")

    # 普通聊天会话不误触发撤回指令
    normal_win = _DummyChatWin(app_dir, {"id": "chat_normal", "title": "日常聊天"})
    assert maybe_handle_local_reply(normal_win, "撤回人设 1") is False
    assert normal_win.appended == []
    assert len(store.list_active()) == 2

    # 成长日志会话命中 `撤回人设 1`：本地撤回、回执清晰、拦截 LLM
    growth_win = _DummyChatWin(
        app_dir,
        {"id": GROWTH_SESSION_ID, "title": GROWTH_SESSION_TITLE},
    )
    assert maybe_handle_local_reply(growth_win, "撤回人设 1") is True
    assert growth_win.busy_finished == 1
    assert len(growth_win.appended) == 1
    sid, role, reply = growth_win.appended[0]
    assert sid == GROWTH_SESSION_ID
    assert role == "assistant"
    assert "已撤回 1 条自生长人设" in reply
    assert "下雨天喜欢听老歌" in reply

    remaining = store.list_active()
    assert len(remaining) == 1
    assert remaining[0]["trait"] == "喝完冰美式会变话痨"

    # 不存在的编号给出明确提示且仍拦截 LLM
    assert maybe_handle_local_reply(growth_win, "撤回人设 99") is True
    assert "未找到对应生效人设编号：99" in growth_win.appended[-1][2]
