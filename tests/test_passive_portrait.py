"""Unit tests for petcore.memory.passive_portrait."""

from __future__ import annotations

from pathlib import Path

import pytest

from petcore.memory import passive_portrait


@pytest.fixture(autouse=True)
def _clean_dedup() -> None:
    passive_portrait.reset_daily_dedup()


def test_favorite_song_promotes_immediately_with_and_without_artist(
    tmp_path: Path,
) -> None:
    app_dir = str(tmp_path)

    promoted_with_artist = passive_portrait.record_music_preference(
        app_dir,
        "晴天",
        "周杰伦",
        favorite=True,
    )
    assert len(promoted_with_artist) == 1
    assert promoted_with_artist[0]["dim"] == "likes_dislikes"
    assert promoted_with_artist[0]["text"] == "喜欢听周杰伦的《晴天》"

    promoted_no_artist = passive_portrait.record_music_preference(
        app_dir,
        "夜曲",
        "未知",
        favorite=True,
    )
    assert len(promoted_no_artist) == 1
    assert promoted_no_artist[0]["dim"] == "likes_dislikes"
    assert promoted_no_artist[0]["text"] == "喜欢听《夜曲》"


def test_regular_playback_promotes_on_second_play_and_filters_placeholders(
    tmp_path: Path,
) -> None:
    app_dir = str(tmp_path)

    assert passive_portrait.record_music_preference(app_dir, "A", "Folia 音乐") == []
    assert passive_portrait.record_music_preference(app_dir, "B", "未知") == []
    assert passive_portrait.record_music_preference(app_dir, "C", "") == []

    first = passive_portrait.record_music_preference(app_dir, "稻香", "周杰伦")
    assert first == []

    second = passive_portrait.record_music_preference(app_dir, "七里香", "周杰伦")
    assert len(second) == 1
    assert second[0]["dim"] == "likes_dislikes"
    assert second[0]["text"] == "常听周杰伦的歌"


def test_screen_focus_ide_dedups_same_day_and_promotes_on_second_day(
    tmp_path: Path,
) -> None:
    app_dir = str(tmp_path)

    first = passive_portrait.record_screen_focus(
        app_dir,
        "Code.exe",
        "secret_project.py - Visual Studio Code",
    )
    assert first == []

    # Same day, same category -> deduplicated, must not advance counter.
    dup = passive_portrait.record_screen_focus(
        app_dir,
        "Cursor.exe",
        "main.py",
    )
    assert dup == []

    # Simulate next day by clearing the in-memory daily dedup set.
    passive_portrait.reset_daily_dedup()

    second_day = passive_portrait.record_screen_focus(
        app_dir,
        "pycharm64.exe",
        "dafeiyu-pet",
    )
    assert len(second_day) == 1
    assert second_day[0]["dim"] == "current_focus"
    assert second_day[0]["text"] == "近期经常在电脑前写代码和调试项目"


def test_late_night_routine_triggers_at_23_and_0_skips_daytime(
    tmp_path: Path,
) -> None:
    app_dir = str(tmp_path)

    # Daytime hour does not trigger.
    assert passive_portrait.record_late_night_routine(app_dir, hour=14) == []

    # 23:00 triggers first observation (not yet promoted).
    first = passive_portrait.record_late_night_routine(app_dir, hour=23)
    assert first == []

    # Same day at 00:00 is deduplicated.
    same_day = passive_portrait.record_late_night_routine(app_dir, hour=0)
    assert same_day == []

    # Next day at 00:00 promotes to formal portrait.
    passive_portrait.reset_daily_dedup()
    second_day = passive_portrait.record_late_night_routine(app_dir, hour=0)
    assert len(second_day) == 1
    assert second_day[0]["dim"] == "routine"
    assert second_day[0]["text"] == "经常熬夜到深夜还在电脑前"
