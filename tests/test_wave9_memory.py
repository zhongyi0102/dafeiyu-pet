# -*- coding: utf-8 -*-
"""test_wave9_memory.py — Wave 9 阶段 3（记忆与成长系统单点深挖）隔离单测。"""
from __future__ import annotations

import json
import os
import time

import pytest

from petcore.chat.chip_actions import execute_chip_action
from petcore.chat.growth_reply import maybe_handle_local_reply
from petcore.dialogue.runtime_hooks import build_turn_runtime_context, reset_runtime_hooks
from petcore.memory.growth_journal import GROWTH_SESSION_ID, GROWTH_SESSION_TITLE
from petcore.memory.habits_ledger import HabitsLedger
from petcore.memory.natural_memory_ops import (
    detect_natural_memory_op,
    execute_natural_memory_op,
    handle_growth_journal_command,
)
from petcore.memory.persona_evolution import PersonaEvolutionStore
from petcore.memory.user_portrait import load_portrait
from petcore.pet.tactile_feedback import TactileAffinityStore
from petcore.proactive.ritual_prompts import pick_due_capsule


class _FakeChatWindow:
    def __init__(self, app_dir: str, *, session_id: str = "sess_chat", title: str = "日常聊天"):
        self._chat_runtime = {"APP_DIR": str(app_dir)}
        self.app_dir = str(app_dir)
        self._cur = {"id": session_id, "title": title, "messages": []}
        self.replies: list[tuple[str, str, str]] = []
        self.finished = 0

    def _current_session(self):
        return self._cur

    def append_external_to_session(self, sid: str, role: str, text: str):
        self.replies.append((sid, role, text))

    def _finish_busy(self):
        self.finished += 1


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    reset_runtime_hooks()
    yield
    reset_runtime_hooks()


def test_natural_memory_seal_capsule_and_open_roundtrip(tmp_path):
    base_ts = time.time() - 8 * 86400.0
    res = execute_natural_memory_op(
        str(tmp_path),
        "封一个时光胶囊，7天后提醒我看看现在的心态 sk-secret998877",
        now=base_ts,
    )
    assert res["handled"] is True
    assert res["op"] == "seal_capsule"
    rec = res["record"]
    assert rec["opened"] is False
    assert "sk-secret" not in rec["content"]
    assert "***" in rec["content"]
    assert rec["due_at"] == pytest.approx(base_ts + 7 * 86400.0)

    # 未到期时不应被 pick_due_capsule 挑出
    assert pick_due_capsule({}, str(tmp_path), base_ts + 3 * 86400.0) is None

    # 到期后可被 ritual_prompts.pick_due_capsule 检出
    due = pick_due_capsule({}, str(tmp_path), base_ts + 7 * 86400.0 + 10.0)
    assert due is not None
    assert due["id"] == rec["id"]

    # 点击「现在拆开」可被 chip_actions 真正拆封并标记 opened=True
    win = _FakeChatWindow(str(tmp_path))
    chip_res = execute_chip_action(
        win,
        "现在拆开",
        context_kind="time_capsule",
        context_payload={"capsule_id": rec["id"]},
    )
    assert chip_res["handled"] is True
    assert "看看现在的心态" in chip_res["reply"]

    # 拆封后再次检出应为 None
    assert pick_due_capsule({}, str(tmp_path), time.time() + 10.0) is None
    saved = json.loads((tmp_path / "data" / "memory" / "time_capsules.json").read_text(encoding="utf-8"))
    assert saved[0]["opened"] is True


def test_natural_memory_capsule_month_and_preference_and_mute(tmp_path):
    base_ts = 1_750_000_000.0
    res_cap = execute_natural_memory_op(
        str(tmp_path),
        "帮我封个时光胶囊：下个月记得奖励自己一顿火锅",
        now=base_ts,
    )
    assert res_cap["handled"] is True
    assert res_cap["record"]["due_at"] == pytest.approx(base_ts + 30 * 86400.0)

    res_pref = execute_natural_memory_op(
        str(tmp_path),
        "记一下我最近不喝冰美式了",
        now=base_ts,
    )
    assert res_pref["handled"] is True
    assert res_pref["op"] == "save_preference"

    res_mute = execute_natural_memory_op(
        str(tmp_path),
        "以后别再提加班了",
        now=base_ts,
    )
    assert res_mute["handled"] is True
    assert res_mute["op"] == "mute_topic"

    habits = HabitsLedger(os.path.join(str(tmp_path), "data", "memory")).get_active_habits(now=base_ts)
    rules = [h["rule"] for h in habits]
    assert any("不喝冰美式" in r for r in rules)
    assert any("避免主动提起「加班」" in r for r in rules)

    portrait = load_portrait(str(tmp_path))
    likes = portrait["dimensions"]["likes_dislikes"]
    assert any("不喝冰美式" in item for item in likes)


@pytest.mark.parametrize(
    "casual_text",
    [
        "今天天气真好",
        "我最近不喝冰美式了",
        "时光胶囊什么时候能拆开？",
        "你记得我喜欢喝什么吗？",
        "别提了，今天真累",
        "今天别提多开心了",
        "以后别再提加班了吗？",
    ],
)
def test_natural_memory_does_not_false_trigger_on_casual_chat(tmp_path, casual_text):
    assert detect_natural_memory_op(casual_text) is None
    res = execute_natural_memory_op(str(tmp_path), casual_text)
    assert res == {"handled": False}


def test_growth_journal_commands_and_session_isolation(tmp_path):
    ts = time.time()
    PersonaEvolutionStore(str(tmp_path)).add_trait(
        "深夜陪写代码时会顺手提醒喝口温水",
        category="care_habit",
        now=ts,
    )
    HabitsLedger(os.path.join(str(tmp_path), "data", "memory")).propose_habit(
        "我喜欢靠窗坐",
        source="user_explicit",
        confident=True,
        now=ts,
    )
    TactileAffinityStore(str(tmp_path)).record_pat(delta=20.0, now=ts)
    execute_natural_memory_op(str(tmp_path), "封个时光胶囊：3天后去买束花", now=ts)

    # 1. 普通会话不拦截成长日志速查指令，但会拦截自然语言记忆动作
    normal_win = _FakeChatWindow(str(tmp_path), session_id="s_normal", title="日常聊天")
    assert maybe_handle_local_reply(normal_win, "查看人设") is False
    assert maybe_handle_local_reply(normal_win, "查看画像") is False
    assert maybe_handle_local_reply(normal_win, "立即体检") is False
    assert maybe_handle_local_reply(normal_win, "记住我喜欢听爵士乐") is True
    assert len(normal_win.replies) == 1
    assert "爵士乐" in normal_win.replies[0][2]

    # 2. 成长日志会话正常处理 3 条速查指令
    journal_win = _FakeChatWindow(
        str(tmp_path),
        session_id=GROWTH_SESSION_ID,
        title=GROWTH_SESSION_TITLE,
    )
    assert maybe_handle_local_reply(journal_win, "查看人设") is True
    assert "1. [" in journal_win.replies[-1][2]
    assert "撤回人设 序号" in journal_win.replies[-1][2]

    assert maybe_handle_local_reply(journal_win, "我记住的你") is True
    portrait_reply = journal_win.replies[-1][2]
    assert "warming" in portrait_reply
    assert "未拆时光胶囊：1 个" in portrait_reply
    assert "我喜欢靠窗坐" in portrait_reply

    assert maybe_handle_local_reply(journal_win, "立即体检") is True
    checkup_reply = journal_win.replies[-1][2]
    assert "大肥鱼自我体检报告" in checkup_reply
    assert "改进建议（选择题）" in checkup_reply

    # 紧接着回复「选 1」即可导出开发任务卡
    assert maybe_handle_local_reply(journal_win, "选 1") is True
    assert "导出路径" in journal_win.replies[-1][2]

    # 非命令文本返回 handled=False
    assert handle_growth_journal_command(str(tmp_path), "今天聊点别的") == {"handled": False}


def test_runtime_context_warmth_evolution_and_relevant_clues(tmp_path):
    ts = time.time()
    mem_dir = os.path.join(str(tmp_path), "data", "memory")
    HabitsLedger(mem_dir).propose_habit(
        "我最近不喝冰美式了，改喝热拿铁",
        source="user_explicit",
        confident=True,
        now=ts,
    )
    PersonaEvolutionStore(str(tmp_path)).add_trait(
        "深夜写代码时总爱催我喝口热乌龙茶",
        category="care_habit",
        now=ts,
    )

    # 阶段 1：初始 guarded
    ctx_guarded = build_turn_runtime_context(
        str(tmp_path),
        "sess_warmth",
        "今天下午想点一杯冰美式",
    )
    rt_g = ctx_guarded["runtime_context"]
    assert "guarded" in rt_g
    assert "相关记忆线索" in rt_g
    assert "不喝冰美式" in rt_g

    # 阶段 2：提升触觉亲密值至 close (>=50)
    store = TactileAffinityStore(str(tmp_path))
    store.record_pat(delta=55.0, now=ts)

    ctx_close = build_turn_runtime_context(
        str(tmp_path),
        "sess_warmth",
        "深夜写代码好困啊",
    )
    rt_c = ctx_close["runtime_context"]
    assert "close" in rt_c
    assert "亲近默契期" in rt_c
    assert "热乌龙茶" in rt_c
