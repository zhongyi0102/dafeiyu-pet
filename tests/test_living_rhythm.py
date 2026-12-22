"""Stage 16C: Companion Living Rhythm 单元测试。"""

from __future__ import annotations

import os
from datetime import datetime

os.environ["DFY_TEST_MODE"] = "1"

from petcore.proactive.living_rhythm import (
    build_living_rhythm_hint,
    describe_companion_slice,
    time_slot_key,
)


def _ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute, 0).timestamp()


def test_all_seven_time_slots_and_non_empty_chinese():
    cases = [
        (5, 30, "dawn"),
        (8, 15, "morning"),
        (12, 30, "noon"),
        (15, 45, "afternoon"),
        (19, 20, "evening"),
        (23, 10, "late_night"),
        (0, 45, "late_night"),
        (3, 15, "deep_night"),
    ]
    seen_slots = set()
    for hour, minute, expected_slot in cases:
        now = _ts(2026, 12, 22, hour, minute)
        date_str, slot = time_slot_key(now)
        assert date_str == "2026-12-22"
        assert slot == expected_slot
        seen_slots.add(slot)

        desc = describe_companion_slice(now=now)
        assert isinstance(desc, str) and len(desc) >= 8
        assert "\n" not in desc
        assert any("\u4e00" <= ch <= "\u9fff" for ch in desc)
        assert "我在等你呀" not in desc

    assert seen_slots == {
        "dawn",
        "morning",
        "noon",
        "afternoon",
        "evening",
        "late_night",
        "deep_night",
    }


def test_same_two_hour_block_is_deterministic():
    t1 = _ts(2026, 12, 22, 14, 5)
    t2 = _ts(2026, 12, 22, 15, 50)
    assert describe_companion_slice(now=t1) == describe_companion_slice(now=t2)
    assert describe_companion_slice(now=t1, weather="小雨") == describe_companion_slice(
        now=t2, weather="小雨"
    )
    assert describe_companion_slice(now=t1, pet_action="music") == describe_companion_slice(
        now=t2, pet_action="music"
    )


def test_different_dates_and_slots_vary():
    # Across 10 dates in the same slot, we should see multiple distinct slices.
    date_slices = {
        describe_companion_slice(now=_ts(2026, 12, day, 15, 0))
        for day in range(1, 15)
    }
    assert len(date_slices) >= 3

    # Across all 7 slots on the same date, slices should vary.
    slot_hours = [6, 9, 12, 15, 19, 23, 3]
    slot_slices = {
        describe_companion_slice(now=_ts(2026, 12, 22, h, 0))
        for h in slot_hours
    }
    assert len(slot_slices) >= 6


def test_weather_cues_reflected_cleanly():
    now = _ts(2026, 12, 22, 15, 0)
    rain_desc = describe_companion_slice(now=now, weather="中雨")
    cold_desc = describe_companion_slice(now=now, weather="阴冷降温")
    sunny_desc = describe_companion_slice(now=now, weather="晴天")

    assert "雨" in rain_desc
    assert any(k in cold_desc for k in ("冷", "凉", "暖"))
    assert any(k in sunny_desc for k in ("太阳", "晴", "光线"))


def test_pet_action_music_and_sleep_reflected():
    now = _ts(2026, 12, 22, 15, 0)
    music_desc = describe_companion_slice(now=now, pet_action="music")
    sleep_desc = describe_companion_slice(now=now, pet_action="sleep")
    idle_desc = describe_companion_slice(now=now, pet_action="idle")

    assert any(k in music_desc for k in ("听歌", "哼", "曲子"))
    assert any(k in sleep_desc for k in ("打盹", "迷糊", "睡"))
    assert idle_desc == describe_companion_slice(now=now)


def test_build_living_rhythm_hint_format_and_length():
    samples = [
        (_ts(2026, 12, 22, 6, 0), "", ""),
        (_ts(2026, 12, 22, 15, 0), "大雨转冷", "music"),
        (_ts(2026, 12, 22, 23, 30), "晴朗", "sleep"),
        (_ts(2026, 12, 22, 3, 15), "大雪降温", "idle"),
    ]
    for now, weather, action in samples:
        hint = build_living_rhythm_hint(now=now, weather=weather, pet_action=action)
        assert hint.startswith("[你此刻的小日常状态：")
        assert hint.endswith("（仅在对方问你在干嘛或顺口闲聊时自然带出，不要强行播报）]")
        assert "\n" not in hint
        assert len(hint) <= 140
