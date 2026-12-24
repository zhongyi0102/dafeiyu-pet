# -*- coding: utf-8 -*-
"""tests/test_daily_living.py — 大肥鱼每日生活引擎单元测试。"""
from __future__ import annotations

from datetime import datetime
import json

import pytest

from petcore.life.daily_living import DailyLivingEngine, MAX_JOKES, build_living_context


def test_schedule_deterministic_same_day(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    s1 = engine.get_today_schedule("2026-08-15")
    s2 = engine.get_today_schedule("2026-08-15")
    assert s1 == s2
    for key in ("breakfast", "lunch", "dinner", "afternoon_activity", "evening_activity"):
        assert isinstance(s1[key], str) and s1[key]


def test_schedule_rotates_across_days(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    lunches = {engine.get_today_schedule(f"2026-08-{d:02d}")["lunch"] for d in range(1, 15)}
    dinners = {engine.get_today_schedule(f"2026-08-{d:02d}")["dinner"] for d in range(1, 15)}
    assert len(lunches) >= 4
    assert len(dinners) >= 4


def test_arc_same_day_idempotent_and_advances_across_days(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    day1_a = engine.get_or_advance_arc("2026-05-01")
    day1_b = engine.get_or_advance_arc("2026-05-01")
    assert day1_a == day1_b
    assert day1_a["day_index"] == 1
    assert 3 <= day1_a["total_days"] <= 5

    day2 = engine.get_or_advance_arc("2026-05-02")
    assert day2["arc_id"] == day1_a["arc_id"]
    assert day2["day_index"] == 2
    assert day2["today_update"] != day1_a["today_update"]


def test_arc_switches_to_new_arc_after_completion(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    first = engine.get_or_advance_arc("2026-06-01")
    total = first["total_days"]
    for offset in range(1, total):
        step = engine.get_or_advance_arc(f"2026-06-{1 + offset:02d}")
        assert step["arc_id"] == first["arc_id"]
        assert step["day_index"] == offset + 1

    next_arc = engine.get_or_advance_arc(f"2026-06-{1 + total:02d}")
    assert next_arc["arc_id"] != first["arc_id"]
    assert next_arc["day_index"] == 1


def test_weather_festival_and_late_night_mood(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    rain_mood = engine.weather_season_mood(weather_text="小雨 18℃", date_str="2026-04-10", hour=14)
    assert "雨" in rain_mood

    hot_mood = engine.weather_season_mood(weather_text="晴 38℃", date_str="2026-07-20", hour=15)
    assert "热" in hot_mood or "空调" in hot_mood

    snow_mood = engine.weather_season_mood(weather_text="小雪 -2℃", date_str="2026-01-12", hour=10)
    assert "雪" in snow_mood

    xmas_mood = engine.weather_season_mood(weather_text="多云", date_str="2026-12-25", hour=19)
    assert "圣诞" in xmas_mood

    cny_mood = engine.weather_season_mood(weather_text="", date_str="2026-02-17", hour=12)
    assert "春节" in cny_mood

    mid_autumn = engine.weather_season_mood(weather_text="", date_str="2026-09-25", hour=20)
    assert "中秋" in mid_autumn

    late_mood = engine.weather_season_mood(weather_text="", date_str="2026-04-10", hour=1)
    assert "夜深" in late_mood


def test_inside_joke_add_list_match_and_remove(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    engine.add_inside_joke("鱼总加班", "调侃熬夜写代码的暗号", origin="某次通宵")
    engine.add_inside_joke("摸鱼暗号", "提醒去喝水休息一下")

    listed = engine.list_inside_jokes()
    assert len(listed) == 2

    hits = engine.match_inside_jokes("今天又要鱼总加班了，先来个摸鱼暗号", limit=2)
    assert len(hits) == 2
    assert {h["trigger"] for h in hits} == {"鱼总加班", "摸鱼暗号"}

    assert engine.remove_inside_joke("鱼总加班") is True
    assert engine.remove_inside_joke("不存在的梗") is False
    assert [j["trigger"] for j in engine.list_inside_jokes()] == ["摸鱼暗号"]


def test_inside_joke_redacts_sensitive_info(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    saved = engine.add_inside_joke(
        "密钥暗号",
        "key是sk-proj-abcdef123456，电话13812345678，邮箱test.user@example.com",
        origin="发自 admin@demo.org",
    )
    for field in (saved["meaning"], saved["origin"]):
        assert "sk-proj-abcdef123456" not in field
        assert "13812345678" not in field
        assert "test.user@example.com" not in field
        assert "admin@demo.org" not in field
    assert saved["meaning"].count("***") == 3
    assert "***" in saved["origin"]

    raw_text = (tmp_path / "daily_living.json").read_text(encoding="utf-8")
    assert "sk-proj-abcdef123456" not in raw_text
    assert "13812345678" not in raw_text


def test_inside_joke_respects_max_limit(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    for i in range(MAX_JOKES + 5):
        engine.add_inside_joke(f"暗号{i:02d}", f"含义{i:02d}")
    jokes = engine.list_inside_jokes()
    assert len(jokes) == MAX_JOKES
    triggers = [j["trigger"] for j in jokes]
    assert "暗号00" not in triggers
    assert f"暗号{MAX_JOKES + 4:02d}" in triggers


def test_inside_joke_rejects_empty_fields(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    with pytest.raises(ValueError):
        engine.add_inside_joke("   ", "有效含义")
    with pytest.raises(ValueError):
        engine.add_inside_joke("有效触发词", "")


def test_corrupt_state_file_recovers_gracefully(tmp_path):
    (tmp_path / "daily_living.json").write_text("{broken json", encoding="utf-8")
    engine = DailyLivingEngine(str(tmp_path))
    assert engine.list_inside_jokes() == []
    arc = engine.get_or_advance_arc("2026-07-01")
    assert arc["day_index"] == 1
    persisted = json.loads((tmp_path / "daily_living.json").read_text(encoding="utf-8"))
    assert persisted["arc"]["arc_id"] == arc["arc_id"]


def test_build_living_context_prioritizes_meal_arc_and_jokes(tmp_path):
    engine = DailyLivingEngine(str(tmp_path))
    engine.add_inside_joke("红糖小暗号", "一起吃甜点庆祝")
    ts = datetime(2026, 8, 18, 12, 30, 0).timestamp()
    sched = engine.get_today_schedule("2026-08-18")

    ctx = build_living_context(
        str(tmp_path),
        user_query="中午吃什么呀？顺便提一句红糖小暗号",
        weather_text="小雨 22℃",
        now=ts,
        max_chars=360,
    )
    assert len(ctx) <= 360
    assert sched["lunch"] in ctx
    assert "红糖小暗号" in ctx
    assert "一起吃甜点庆祝" in ctx
    assert "小剧场" in ctx


def test_build_living_context_respects_max_chars(tmp_path):
    ts = datetime(2026, 8, 18, 20, 0, 0).timestamp()
    ctx = build_living_context(
        str(tmp_path),
        user_query="晚上在干嘛",
        weather_text="大雨 20℃",
        now=ts,
        max_chars=60,
    )
    assert 0 < len(ctx) <= 60
    assert build_living_context(str(tmp_path), max_chars=0) == ""
