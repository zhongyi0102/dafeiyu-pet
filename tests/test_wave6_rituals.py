# -*- coding: utf-8 -*-
"""Wave 6 阶段 2（记忆与仪式感闭环：轻重分流，纯 Python 零 Qt）隔离单测。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from petcore.life.life_ledger import LifeLedger
from petcore.memory import curiosity_engine
from petcore.memory.dream_engine import DreamConsolidationEngine
from petcore.memory.growth_journal import GROWTH_SESSION_ID, GrowthJournal
from petcore.memory.idea_catcher import IdeaCatcher
from petcore.memory.ritual_digest import run_ritual_digests_safe, state_path
from petcore.proactive.capability_router import STATUS_EXECUTED
from petcore.proactive.companion_bridge import (
    CAP_CARE_FOLLOWUP,
    CAP_KNOW_ME_QUIZ,
    CAP_MILESTONE_GREETING,
    CAP_MORNING_RITUAL,
    CAP_TIME_CAPSULE,
    CAP_TOPIC_RESCUE,
    CompanionProactiveBridge,
)


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    return tmp_path


def _seed_main_chat(app_dir: Path, current_id: str = "main_chat_01") -> Path:
    chat_dir = app_dir / "data" / "chat"
    chat_dir.mkdir(parents=True, exist_ok=True)
    chats_file = chat_dir / "chats.json"
    payload: dict[str, Any] = {
        "current": current_id,
        "sessions": [
            {
                "id": current_id,
                "title": "日常聊天",
                "created": "2026-12-01 09:00",
                "updated": "2026-12-31 20:00",
                "messages": [
                    {"role": "user", "content": "今天听了一首很好听的歌", "ts": 1_798_700_000.0},
                    {"role": "assistant", "content": "哪一首呀，我也想听听", "ts": 1_798_700_010.0},
                ],
            }
        ],
    }
    chats_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return chats_file


def _load_growth_messages(chats_file: Path) -> tuple[str, list[dict[str, Any]]]:
    data = json.loads(chats_file.read_text(encoding="utf-8"))
    current = str(data.get("current") or "")
    for sess in data.get("sessions") or []:
        if isinstance(sess, dict) and sess.get("id") == GROWTH_SESSION_ID:
            return current, list(sess.get("messages") or [])
    return current, []


def test_time_capsule_trigger_priority_and_hard_guards(tmp_path: Path) -> None:
    """到期时光胶囊触发轻提醒 + ≤10 字选项，受硬门禁拦截，优先级位于里程碑后、早安前。"""
    bridge = CompanionProactiveBridge(str(tmp_path))
    spec = bridge.router.get(CAP_TIME_CAPSULE)
    assert spec is not None
    assert spec.daily_limit == 1
    assert spec.cooldown_sec == 3600.0

    # 1. 硬门禁必须拦截
    blocked = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 9,
            "quiet": True,
            "due_capsule": {"id": "cap_1", "title": "给年底的自己"},
        },
        now=1_700_000_000.0,
    )
    assert blocked == []

    # 2. 优先级低于里程碑
    ms_first = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 8,
            "minute": 30,
            "milestone_hit": {"title": "相识一百天", "days": 100},
            "due_capsule": {"id": "cap_1", "title": "给年底的自己"},
        },
        now=1_700_000_010.0,
    )
    assert len(ms_first) == 1
    assert ms_first[0]["name"] == CAP_MILESTONE_GREETING

    # 3. 优先级高于早安仪式，返回活人短句 + 2–3 条 ≤10 字短选项
    cap_res = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 8,
            "minute": 30,
            "due_capsule": {"id": "cap_1", "title": "给年底的自己"},
        },
        now=1_700_000_020.0,
    )
    assert len(cap_res) == 1
    assert cap_res[0]["status"] == STATUS_EXECUTED
    assert cap_res[0]["name"] == CAP_TIME_CAPSULE
    assert "给年底的自己" in cap_res[0]["message"]
    opts = cap_res[0]["quick_options"]
    assert 2 <= len(opts) <= 3
    assert all(len(opt) <= 10 for opt in opts)

    # 4. 同日达到上限后让位给早安仪式
    morning_res = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 8,
            "minute": 35,
            "due_capsule": {"id": "cap_1", "title": "给年底的自己"},
        },
        now=1_700_004_000.0,
    )
    assert len(morning_res) == 1
    assert morning_res[0]["name"] == CAP_MORNING_RITUAL

    # 5. 支持自动读取本地 LifeLedger 中未拆封 capsule
    disk_dir = tmp_path / "disk_capsule"
    ledger = LifeLedger(str(disk_dir))
    try:
        ledger.create_journal_entry(
            "capsule",
            "冬日小信",
            "记得去吃一顿热乎乎的火锅。",
            ["天气:下雪", "听歌:晴天"],
            now=1_700_000_000.0,
        )
    finally:
        ledger.close()

    bridge_disk = CompanionProactiveBridge(str(disk_dir))
    disk_res = bridge_disk.evaluate_proactive_tick(
        {"today_str": "2026-12-25", "hour": 14},
        now=1_700_001_000.0,
    )
    assert len(disk_res) == 1
    assert disk_res[0]["name"] == CAP_TIME_CAPSULE
    assert "冬日小信" in disk_res[0]["message"]


def test_know_me_quiz_trigger_options_cooldown_and_priority(tmp_path: Path) -> None:
    """了解你小问答触发含 ≤10 字短选项，冷却 14400s，优先级低于情绪关怀、高于冷场救场。"""
    bridge = CompanionProactiveBridge(str(tmp_path))
    spec = bridge.router.get(CAP_KNOW_ME_QUIZ)
    assert spec is not None
    assert spec.daily_limit == curiosity_engine.MAX_DAILY_NUDGES
    assert spec.cooldown_sec == float(curiosity_engine.MIN_NUDGE_GAP_SEC)

    # 1. 情绪关怀优先于小问答
    care_first = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 15,
            "care_items": [{"topic": "有点感冒", "category": "health", "status": "open"}],
            "allow_know_me_quiz": True,
        },
        now=1_700_000_000.0,
    )
    assert len(care_first) == 1
    assert care_first[0]["name"] == CAP_CARE_FOLLOWUP

    # 2. 无关怀时小问答优先于冷场救场，返回 ≤10 字短选项
    quiz_res = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 15,
            "allow_know_me_quiz": True,
            "recent_messages": ["嗯", "好吧"],
        },
        now=1_700_000_100.0,
    )
    assert len(quiz_res) == 1
    assert quiz_res[0]["status"] == STATUS_EXECUTED
    assert quiz_res[0]["name"] == CAP_KNOW_ME_QUIZ
    assert quiz_res[0]["message"]
    opts = quiz_res[0]["quick_options"]
    assert 2 <= len(opts) <= 3
    assert all(len(opt) <= 10 for opt in opts)

    # 3. 冷却期 / 每日上限内不再触发小问答，自动回退给冷场救场
    cooled_res = bridge.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 15,
            "allow_know_me_quiz": True,
            "recent_messages": ["嗯", "哦"],
        },
        now=1_700_000_500.0,
    )
    assert len(cooled_res) == 1
    assert cooled_res[0]["name"] == CAP_TOPIC_RESCUE

    # 4. 仅显式 quiz_prompt 时也可直接触发，并被冷却拦截二次触发
    bridge2 = CompanionProactiveBridge(str(tmp_path / "explicit_quiz"))
    explicit_res = bridge2.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 16,
            "quiz_prompt": {
                "prompt": "顺嘴问一句，你周末更爱窝在家里还是出门逛逛？",
                "quick_options": ["宅家躺平", "出门走走"],
            },
        },
        now=1_700_000_000.0,
    )
    assert len(explicit_res) == 1
    assert explicit_res[0]["name"] == CAP_KNOW_ME_QUIZ
    assert explicit_res[0]["quick_options"] == ["宅家躺平", "出门走走"]

    repeat_blocked = bridge2.evaluate_proactive_tick(
        {
            "today_str": "2026-12-25",
            "hour": 17,
            "quiz_prompt": "顺嘴再问一句？",
        },
        now=1_700_001_000.0,
    )
    assert repeat_blocked == []


def test_pick_quiz_candidate_skips_pending_and_cooling_slots(tmp_path: Path) -> None:
    from petcore.proactive.ritual_prompts import pick_due_capsule, pick_quiz_candidate

    app_dir = str(tmp_path)
    # 首次悬空 taste 后，再挑题应跳过 pending_slot，改问下一维度
    curiosity_engine.record_nudge_triggered(app_dir, slot_id="taste", now=1_700_000_000.0)
    cand = pick_quiz_candidate({"allow_know_me_quiz": True}, app_dir)
    assert cand is not None and cand["id"] == "taboo"

    # taste 与 taboo 都在冷却中，继续顺延到 sleep_routine
    state = curiosity_engine.load_curiosity_state(app_dir)
    state["pending_slot"] = "taboo"
    state["cooldown_until"]["taste"] = time.time() + 3600.0
    state["cooldown_until"]["taboo"] = time.time() + 3600.0
    curiosity_engine.save_curiosity_state(app_dir, state)
    cand2 = pick_quiz_candidate({"allow_know_me_quiz": True}, app_dir)
    assert cand2 is not None and cand2["id"] == "sleep_routine"

    # 全部可冷却维度都在冷却/pending 时返回 None（先跳过不在好奇心维度表里的称呼题）
    from petcore.memory import know_me_quiz

    know_me_quiz.skip_question(app_dir, "nickname")
    all_ids = ["taste", "taboo", "sleep_routine", "music_taste", "media_taste",
               "comfort_mode", "little_ritual"]
    state = curiosity_engine.load_curiosity_state(app_dir)
    state["pending_slot"] = "taste"
    state["cooldown_until"] = {qid: time.time() + 3600.0 for qid in all_ids}
    curiosity_engine.save_curiosity_state(app_dir, state)
    assert pick_quiz_candidate({"allow_know_me_quiz": True}, app_dir) is None

    # 胶囊 skip_ids 跳过今日已提醒过的 id
    caps = [
        {"id": "cap_1", "title": "第一封", "due_at": 1.0},
        {"id": "cap_2", "title": "第二封", "due_at": 1.0},
    ]
    cap_path = tmp_path / "data" / "memory" / "time_capsules.json"
    cap_path.parent.mkdir(parents=True, exist_ok=True)
    cap_path.write_text(json.dumps(caps, ensure_ascii=False), encoding="utf-8")
    due = pick_due_capsule({}, app_dir, 100.0, skip_ids={"cap_1"})
    assert due is not None and due["id"] == "cap_2"
    assert pick_due_capsule({}, app_dir, 100.0, skip_ids={"cap_1", "cap_2"}) is None


def test_evening_idea_digest_silent_delivery_and_same_day_dedup(tmp_path: Path) -> None:
    """晚间碎片汇总静默投递到成长日志，同日不重复，且绝不改 current 会话。"""
    chats_file = _seed_main_chat(tmp_path, current_id="my_active_chat")
    mem_dir = tmp_path / "data" / "memory"
    catcher = IdeaCatcher(str(mem_dir))
    catcher.add_idea("周末买一袋猫粮", category="buy", now=1_798_700_000.0)
    catcher.add_idea("给桌宠加个雨声白噪音", category="idea", now=1_798_700_100.0)

    first = run_ritual_digests_safe(str(tmp_path), date_str="2026-12-15", now_ts=1_797_340_000.0)
    assert first["idea_digest_sent"] is True
    assert first["monthly_report_sent"] is False

    current, msgs = _load_growth_messages(chats_file)
    assert current == "my_active_chat"
    idea_msgs = [m for m in msgs if (m.get("meta") or {}).get("kind") == "idea_digest"]
    assert len(idea_msgs) == 1
    assert "猫粮" in idea_msgs[0]["content"]
    assert "雨声白噪音" in idea_msgs[0]["content"]

    # 同日再次调用不得重复推送
    second = run_ritual_digests_safe(str(tmp_path), date_str="2026-12-15", now_ts=1_797_343_600.0)
    assert second["idea_digest_sent"] is False
    current2, msgs2 = _load_growth_messages(chats_file)
    assert current2 == "my_active_chat"
    assert len([m for m in msgs2 if (m.get("meta") or {}).get("kind") == "idea_digest"]) == 1
    assert os.path.isfile(state_path(tmp_path))


def test_monthly_report_window_delivery_and_dedup(tmp_path: Path) -> None:
    """月末最后 1 天 / 下月前 3 天静默推送月度关系报告，同月不重复，不改 current。"""
    chats_file = _seed_main_chat(tmp_path, current_id="keep_this_session")

    # 月中不触发月报
    mid = run_ritual_digests_safe(str(tmp_path), date_str="2026-12-15", now_ts=1_797_340_000.0)
    assert mid["monthly_report_sent"] is False

    # 月末最后 1 天（2026-12-31）触发 2026-12 月报
    end_of_month = run_ritual_digests_safe(
        str(tmp_path),
        date_str="2026-12-31",
        now_ts=1_798_720_000.0,
    )
    assert end_of_month["monthly_report_sent"] is True
    assert end_of_month["monthly_report_month"] == "2026-12"
    assert end_of_month["monthly_report_path"]
    assert os.path.isfile(end_of_month["monthly_report_path"])

    current, msgs = _load_growth_messages(chats_file)
    assert current == "keep_this_session"
    monthly_msgs = [m for m in msgs if (m.get("meta") or {}).get("kind") == "monthly_report"]
    assert len(monthly_msgs) == 1
    assert "2026-12" in monthly_msgs[0]["content"]

    # 次月月初（2027-01-02）对应的目标月份同样是 2026-12，应被去重跳过
    early_next = run_ritual_digests_safe(
        str(tmp_path),
        date_str="2027-01-02",
        now_ts=1_798_890_000.0,
    )
    assert early_next["monthly_report_sent"] is False
    current2, msgs2 = _load_growth_messages(chats_file)
    assert current2 == "keep_this_session"
    assert len([m for m in msgs2 if (m.get("meta") or {}).get("kind") == "monthly_report"]) == 1

    # 新目录在次月 2 日（未在月末发过）应自动补投上月报告
    fresh_dir = tmp_path / "early_month_fresh"
    fresh_chats = _seed_main_chat(fresh_dir, current_id="fresh_main")
    early_fresh = run_ritual_digests_safe(
        str(fresh_dir),
        date_str="2027-01-02",
        now_ts=1_798_890_000.0,
    )
    assert early_fresh["monthly_report_sent"] is True
    assert early_fresh["monthly_report_month"] == "2026-12"
    cur_f, msgs_f = _load_growth_messages(fresh_chats)
    assert cur_f == "fresh_main"
    assert len([m for m in msgs_f if (m.get("meta") or {}).get("kind") == "monthly_report"]) == 1


def test_dream_engine_growth_review_runs_ritual_digests_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DreamConsolidationEngine 夜间整合隔离调用 ritual_digest，无异常且不破坏主流程。"""
    chats_file = _seed_main_chat(tmp_path, current_id="dream_main_chat")
    mem_dir = tmp_path / "data" / "memory"
    IdeaCatcher(str(mem_dir)).add_idea("明天记得买咖啡豆", category="buy", now=1_798_720_000.0)

    # 确保 GrowthJournal 路径与 DreamConsolidationEngine 的 app_dir 一致
    engine = DreamConsolidationEngine(
        str(tmp_path),
        ledger=None,
    )
    res = engine._run_growth_review_safe(
        [{"text": "今天挺开心，明天记得买咖啡豆"}],
        date_str="2026-12-31",
        now_ts=1_798_720_000.0,
    )
    assert "error" not in res
    ritual = res.get("ritual_digests")
    assert isinstance(ritual, dict)
    assert ritual["idea_digest_sent"] is True
    assert ritual["monthly_report_sent"] is True
    assert ritual["monthly_report_month"] == "2026-12"

    current, msgs = _load_growth_messages(chats_file)
    assert current == "dream_main_chat"
    kinds = {(m.get("meta") or {}).get("kind") for m in msgs}
    assert "idea_digest" in kinds
    assert "monthly_report" in kinds

    # DFY_GROWTH_REVIEW_HOOK=0 时应整体跳过
    monkeypatch.setenv("DFY_GROWTH_REVIEW_HOOK", "0")
    skipped = engine._run_growth_review_safe(
        [{"text": "测试关闭钩子"}],
        date_str="2027-01-31",
        now_ts=1_801_400_000.0,
    )
    assert skipped == {}
    # GrowthJournal 类可用性校验
    assert GrowthJournal(str(tmp_path)).ensure_session()["id"] == GROWTH_SESSION_ID
