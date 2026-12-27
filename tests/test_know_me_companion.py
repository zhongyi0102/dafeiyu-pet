# -*- coding: utf-8 -*-
"""tests/test_know_me_companion.py — 懂你伴侣 4 模块综合单测（零 Qt，完全隔离）。"""
from __future__ import annotations

import os
import time
from datetime import datetime

os.environ["DFY_TEST_MODE"] = "1"

from petcore.memory import (
    care_threads,
    curiosity_engine,
    know_me_bridge,
    know_me_quiz,
    relationship_milestones,
    shared_memories,
    user_portrait,
)
from petcore.memory.fact_ledger import FactLedger


def _ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute).timestamp()


def test_know_me_quiz_flow_persistence_and_ledger_sync(tmp_path):
    app_dir = str(tmp_path)
    questions = know_me_quiz.list_questions()
    assert len(questions) == 8

    # 初始进度
    prog0 = know_me_quiz.quiz_progress(app_dir)
    assert prog0["total"] == 8
    assert prog0["answered"] == 0
    assert prog0["remaining"] == 8
    assert prog0["completed"] is False

    q1 = know_me_quiz.next_question(app_dir)
    assert q1 is not None and q1["id"] == "taste"

    # 跳过第一题
    skip_res = know_me_quiz.skip_question(app_dir, "taste", now=_ts(2026, 6, 1, 14, 0))
    assert skip_res["ok"] is True
    assert skip_res["progress"]["skipped"] == 1
    assert know_me_quiz.next_question(app_dir)["id"] == "taboo"

    # 补答第一题，验证写入 FactLedger 与 user_portrait
    ans_res = know_me_quiz.answer_question(
        app_dir,
        "taste",
        "偏爱微辣和烧烤夜宵",
        now=_ts(2026, 6, 1, 14, 5),
    )
    assert ans_res["ok"] is True
    assert ans_res["fact_id"] > 0
    assert len(ans_res["portrait_adopted"]) == 1
    assert ans_res["progress"]["answered"] == 1
    assert ans_res["progress"]["skipped"] == 0

    # 验证 FactLedger 落盘
    ledger = FactLedger(know_me_quiz.ledger_db_path(app_dir))
    try:
        facts = ledger.query_active_facts(entity="user", attr="taste_preference")
        assert len(facts) == 1
        assert facts[0]["value"] == "偏爱微辣和烧烤夜宵"
        assert facts[0]["source"] == "know_me_quiz"
    finally:
        ledger.close()

    # 验证 user_portrait 落盘
    portrait = user_portrait.load_portrait(app_dir)
    assert any("微辣和烧烤夜宵" in item for item in portrait["dimensions"]["likes_dislikes"])

    # 验证称呼题联动 relationship_milestones
    nick_res = know_me_quiz.answer_question(app_dir, "nickname", "阿鱼", now=_ts(2026, 6, 1, 14, 10))
    assert nick_res["ok"] is True
    ms = relationship_milestones.load_milestones(app_dir)
    assert ms["custom_nickname"] == "阿鱼"
    assert ms["nickname_locked"] is True

    # 验证重启/补答跳过题
    know_me_quiz.skip_question(app_dir, "taboo")
    assert know_me_quiz.next_question(app_dir)["id"] == "sleep_routine"
    for q in know_me_quiz.list_questions():
        know_me_quiz.skip_question(app_dir, q["id"])
    assert know_me_quiz.next_question(app_dir) is None
    assert know_me_quiz.next_question(app_dir, include_skipped=True)["id"] == "taboo"
    prog_unskip = know_me_quiz.reset_quiz(app_dir, clear_skipped_only=True)
    assert prog_unskip["skipped"] == 0
    assert prog_unskip["answered"] == 2

    prog_reset = know_me_quiz.reset_quiz(app_dir, clear_skipped_only=False)
    assert prog_reset["answered"] == 0


def test_curiosity_engine_daily_cap_cooldown_and_guards(tmp_path):
    app_dir = str(tmp_path)
    day1_afternoon = _ts(2026, 6, 1, 15, 0)
    day1_late_night = _ts(2026, 6, 1, 23, 30)

    # 情绪低落 / 深夜 / 查资料均不触发
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="今天好累", mood="neutral", now=day1_afternoon
    ) == ""
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="随便聊聊", mood="sad", now=day1_afternoon
    ) == ""
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="随便聊聊", mood="neutral", now=day1_late_night
    ) == ""
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="帮我查一下 Python 报错怎么解决", mood="neutral", now=day1_afternoon
    ) == ""

    # 气氛轻松时触发第 1 条（taste）
    nudge1 = curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="今天天气真不错呀", mood="happy", now=day1_afternoon
    )
    assert nudge1.startswith("[好奇心轻提示]")
    assert "夜宵" in nudge1 or "口味" in nudge1

    # 45 分钟间隔内再次调用不触发
    nudge1_again = curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="哈哈哈哈", mood="happy", now=_ts(2026, 6, 1, 15, 10)
    )
    assert nudge1_again == ""

    # 同一天达到每日配额后不再触发
    state_full = curiosity_engine.load_curiosity_state(app_dir)
    state_full["daily_date"] = "2026-06-01"
    state_full["daily_count"] = curiosity_engine.MAX_DAILY_NUDGES
    curiosity_engine.save_curiosity_state(app_dir, state_full)
    assert curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="哈哈哈哈", mood="happy", now=_ts(2026, 6, 1, 18, 0)
    ) == ""

    # 跨天配额重置，且不重复追问仍悬空的 taste，改挑下一个空白维度（music_taste）
    day2_afternoon = _ts(2026, 6, 2, 15, 0)
    nudge2 = curiosity_engine.maybe_pick_nudge(
        app_dir, user_query="下午摸会鱼", mood="neutral", now=day2_afternoon
    )
    assert nudge2.startswith("[好奇心轻提示]")
    assert "歌" in nudge2 or "曲风" in nudge2

    state_day2 = curiosity_engine.load_curiosity_state(app_dir)
    assert state_day2["pending_slot"] == "music_taste"

    # 用户显式跳过 music_taste -> 进入 3 天冷却
    assert curiosity_engine.mark_nudge_ignored(app_dir, "music_taste", now=day2_afternoon) is True
    state_after_ignore = curiosity_engine.load_curiosity_state(app_dir)
    assert state_after_ignore["cooldown_until"]["music_taste"] == day2_afternoon + 3 * 86400

    # 若通过 FactLedger 填补了 media_taste，则不再作为空白维度出现
    ledger = FactLedger(know_me_quiz.ledger_db_path(app_dir))
    try:
        ledger.upsert_fact("user", "media_preference", "喜欢宫崎骏电影", now_ts=day2_afternoon)
        blanks = curiosity_engine.find_blank_dimensions(app_dir, ledger=ledger)
        assert all(slot["id"] != "media_taste" for slot in blanks)
    finally:
        ledger.close()


def test_shared_memories_extract_dedup_milestone_sync_and_fast_recall(tmp_path):
    app_dir = str(tmp_path)
    now_ts = _ts(2026, 6, 1, 20, 0)

    extracted = shared_memories.extract_shared_memories(
        "昨晚一起听《晴天》好舒服，还刚看完电影《千与千寻》，以后我们的暗号就是半夜偷吃鱼干，说好了周末一起喝奶茶",
        "拉钩！下次再一起单曲循环《晴天》",
    )
    cats = {item["category"] for item in extracted}
    assert {"song", "media", "joke", "promise"}.issubset(cats)

    saved1 = shared_memories.record_shared_memories(
        app_dir,
        "昨晚一起听《晴天》好舒服，以后我们的暗号就是半夜偷吃鱼干，说好了周末一起喝奶茶",
        now=now_ts,
    )
    assert len(saved1) >= 3

    # 重复写入应去重并增加 mentions
    shared_memories.add_shared_memory(app_dir, "song", "晴天", now=now_ts + 60)
    all_items = shared_memories.load_shared_memories(app_dir)
    songs = [r for r in all_items if r["category"] == "song" and r["title"] == "晴天"]
    assert len(songs) == 1
    assert songs[0]["mentions"] == 2

    # 内部梗应自动同步到 relationship_milestones
    ms = relationship_milestones.load_milestones(app_dir)
    assert any("半夜偷吃鱼干" in j for j in ms["inside_jokes"])

    # 检索相关性与低延迟
    t0 = time.perf_counter()
    recalled = shared_memories.recall_shared_memories(app_dir, "今晚听什么歌呀，晴天吗", limit=3)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert recalled and recalled[0]["title"] == "晴天"
    assert elapsed_ms < 50.0

    hint = shared_memories.format_shared_memories_hint(recalled, max_chars=80)
    assert hint.startswith("[共同回忆]")
    assert "晴天" in hint
    assert len(hint) <= 80


def test_know_me_bridge_end_to_end_and_budget(tmp_path):
    app_dir = str(tmp_path)
    t_base = _ts(2026, 6, 1, 10, 0)

    # 1. 写入画像、里程碑、共同回忆与到期关心事项
    know_me_quiz.answer_question(app_dir, "taste", "最爱吃冰镇西瓜", now=t_base)
    know_me_quiz.answer_question(app_dir, "nickname", "小鱼干", now=t_base)
    record_res = know_me_bridge.record_know_me_turn(
        app_dir,
        "明天要去体检，有点紧张；对了今天单曲循环《稻香》，说好了考完试一起听歌",
        "别紧张，我陪着你",
        now=t_base,
    )
    assert len(record_res["care_threads"]) >= 1
    assert len(record_res["shared_memories"]) >= 2

    # 2. 次日下午汇聚上下文（所有 5 路均有信号）
    t_next_day = _ts(2026, 6, 2, 16, 0)
    t0 = time.perf_counter()
    ctx = know_me_bridge.build_know_me_context(
        app_dir,
        "今天下午想听点歌放松一下",
        mood="neutral",
        allow_curiosity=True,
        max_chars=320,
        now=t_next_day,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert ctx
    assert len(ctx) <= 320
    assert "[主人画像]" in ctx
    assert elapsed_ms < 100.0

    # 3. 严格裁剪验证（极小预算也不会超长）
    ctx_small = know_me_bridge.build_know_me_context(
        app_dir,
        "听歌",
        mood="neutral",
        allow_curiosity=False,
        max_chars=90,
        now=t_next_day,
    )
    assert 0 < len(ctx_small) <= 90

    # 4. 验证 record_know_me_turn 捕获显式跳过语并冷却好奇心维度
    state_before = curiosity_engine.load_curiosity_state(app_dir)
    if state_before["pending_slot"]:
        turn_skip = know_me_bridge.record_know_me_turn(
            app_dir,
            "不想聊这个，换个话题吧",
            now=t_next_day + 30,
        )
        assert turn_skip["curiosity_ignored"] is True
        state_after = curiosity_engine.load_curiosity_state(app_dir)
        assert state_after["pending_slot"] == ""

    # 5. 确保 care_threads 的到期提醒能被正确带出（当画像预算可控时）
    due = care_threads.pick_due_thread(app_dir, now=t_next_day)
    assert due is not None
