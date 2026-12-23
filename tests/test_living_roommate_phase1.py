# -*- coding: utf-8 -*-
"""Phase 1 隔离单测：真实生活底座 + 实时联网轻浏览 + 天气/记忆因果 + 晨间梦境日记/小信。"""
from __future__ import annotations

import os
import pytest

from petcore.dialogue.runtime_hooks import build_turn_runtime_context, reset_runtime_hooks
from petcore.life.life_ledger import DEFAULT_BOOK_ID, LifeLedger
from petcore.life.life_scheduler import (
    LifeContextInput,
    LivingLifeScheduler,
    build_life_runtime_context,
)


@pytest.fixture
def isolated_app_dir(tmp_path, monkeypatch):
    app_dir = str(tmp_path / "app")
    os.makedirs(app_dir, exist_ok=True)
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    monkeypatch.setenv("DFY_LIVING_LIFE_HOOK", "1")
    yield app_dir
    reset_runtime_hooks(app_dir)


def test_reading_cursor_advances_real_text_and_grounded(isolated_app_dir):
    ledger = LifeLedger(isolated_app_dir)
    try:
        p1 = ledger.advance_reading(DEFAULT_BOOK_ID, now=1000.0)
        assert 500 <= len(p1.last_excerpt) <= 820
        assert p1.char_offset > 0
        assert ledger.is_excerpt_grounded(DEFAULT_BOOK_ID, p1.last_excerpt[:40])
        assert not ledger.is_excerpt_grounded(DEFAULT_BOOK_ID, "这是一段完全编造的假古诗文句子")

        p2 = ledger.advance_reading(DEFAULT_BOOK_ID, now=2000.0)
        assert 500 <= len(p2.last_excerpt) <= 820
        assert p2.char_offset != p1.char_offset
        assert p2.last_excerpt != p1.last_excerpt
        assert ledger.is_excerpt_grounded(DEFAULT_BOOK_ID, p2.last_excerpt[:40])
    finally:
        ledger.close()


def test_web_browse_rate_limit_and_offline_fallback(isolated_app_dir):
    ledger = LifeLedger(isolated_app_dir)
    calls = []

    def ok_fetcher(query, *, max_results=3, timeout=None, breaker=None):
        calls.append((query, timeout))
        return {
            "status": "ok",
            "results": [
                {
                    "title": "今晚有猎户座流星雨极大期",
                    "snippet": "天文台预报午夜后视野较好，适合抬头看看。",
                    "url": "https://example.com/meteor",
                }
            ],
            "summary": "今晚有猎户座流星雨极大期",
        }

    def offline_fetcher(query, *, max_results=3, timeout=None, breaker=None):
        raise ConnectionError("network unreachable")

    try:
        r1 = ledger.browse_web_once("天文 趣闻", now=10_000.0, cooldown_sec=7200.0, search_fetcher=ok_fetcher)
        assert r1["status"] == "ok"
        assert r1["note"] is not None
        assert "流星雨" in r1["note"].title
        assert len(calls) == 1
        assert calls[0][1] is not None and calls[0][1] > 0

        # 1 小时后仍在 2h 冷却内 -> 拒绝发网并提示回落本地
        r2 = ledger.browse_web_once("新番 趣闻", now=13_600.0, cooldown_sec=7200.0, search_fetcher=ok_fetcher)
        assert r2["status"] == "cooldown"
        assert r2["fallback"] == "local"
        assert len(calls) == 1

        # 超过 2h 但断网 -> 优雅降级为 offline_fallback
        r3 = ledger.browse_web_once("新番 趣闻", now=18_000.0, cooldown_sec=7200.0, search_fetcher=offline_fetcher)
        assert r3["status"] == "offline_fallback"
        assert r3["fallback"] == "local"
    finally:
        ledger.close()


def test_causal_schedule_stayed_up_late_and_rainy_night(isolated_app_dir):
    ledger = LifeLedger(isolated_app_dir)
    try:
        sched = LivingLifeScheduler(ledger)
        # 昨日熬夜 + 上午 9 点 -> 切被窝补觉
        s_nap = sched.tick(LifeContextInput(hour=9, stayed_up_late=True, now_ts=1000.0), allow_web_browse=False)
        assert s_nap.activity == "napping"
        assert s_nap.pet_pose == "under_blanket"
        assert "熬夜" in s_nap.causal_reason

        # 雨夜 21 点 -> 听慢歌
        s_rain = sched.tick(LifeContextInput(hour=21, weather="小雨", now_ts=2000.0), allow_web_browse=False)
        assert s_rain.activity in ("listening_music", "reading")
        assert s_rain.pet_pose in ("headphones_sway", "reading_book")
        assert "雨" in s_rain.causal_reason
    finally:
        ledger.close()


def test_idle_web_browse_falls_back_to_local_reading_when_offline(isolated_app_dir):
    ledger = LifeLedger(isolated_app_dir)

    def fail_fetcher(*args, **kwargs):
        return {"status": "offline", "results": []}

    try:
        sched = LivingLifeScheduler(ledger, search_fetcher=fail_fetcher)
        snap = sched.tick(
            LifeContextInput(hour=15, user_idle_sec=300.0, now_ts=50_000.0),
            allow_web_browse=True,
        )
        assert snap.activity == "reading"
        assert snap.pet_pose == "reading_book"
        assert len(snap.excerpt) >= 500
    finally:
        ledger.close()


def test_dream_journal_and_capsule_anchors_and_unread_badge(isolated_app_dir):
    ledger = LifeLedger(isolated_app_dir)
    try:
        # 少于 2 个真实锚点必须拒绝
        with pytest.raises(ValueError):
            ledger.create_journal_entry("dream", "孤立梦", "只有一个锚点", ["天气:晴"])

        # 先造真实阅读与联网锚点
        ledger.advance_reading(DEFAULT_BOOK_ID, now=1000.0)
        ledger.browse_web_once(
            "冷知识",
            now=2000.0,
            search_fetcher=lambda q, **kw: {
                "status": "ok",
                "results": [{"title": "海獭睡觉会手牵手", "snippet": "防止被水流冲散", "url": "https://example.com/otter"}],
            },
        )
        sched = LivingLifeScheduler(ledger)
        dream = sched.maybe_generate_morning_dream(
            LifeContextInput(hour=8, weather="微雨", yesterday_dialogue_anchor="聊起加班好累", now_ts=3000.0)
        )
        assert dream is not None
        assert dream.kind == "dream"
        assert len(dream.trigger_refs) >= 2
        assert ledger.unread_count() == 1

        cap = sched.create_time_capsule("给明天的你", "别忘了早点睡呀", extra_anchors=("约定:早睡",), now=3100.0)
        assert cap.kind == "capsule"
        assert len(cap.trigger_refs) >= 2
        assert ledger.unread_count() == 2

        # 点开即已读消隐
        assert ledger.mark_read(dream.id) is True
        assert ledger.unread_count() == 1
        assert ledger.mark_read(dream.id) is False
        assert ledger.mark_read(cap.id) is True
        assert ledger.unread_count() == 0
    finally:
        ledger.close()


def test_runtime_hooks_injects_life_context_without_polluting_prefix(isolated_app_dir, monkeypatch):
    ledger = LifeLedger(isolated_app_dir)
    try:
        ledger.advance_reading(DEFAULT_BOOK_ID, now=1000.0)
        ctx_str = build_life_runtime_context(isolated_app_dir)
        assert "[生活状态]" in ctx_str
        assert len(ctx_str) <= 220
    finally:
        ledger.close()

    res = build_turn_runtime_context(isolated_app_dir, "s1", "你刚刚在干嘛呀")
    assert "[生活状态]" in res["runtime_context"]

    monkeypatch.setenv("DFY_LIVING_LIFE_HOOK", "0")
    res_off = build_turn_runtime_context(isolated_app_dir, "s1", "你刚刚在干嘛呀")
    assert "[生活状态]" not in res_off["runtime_context"]
