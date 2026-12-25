"""Unit tests for petcore.chat.call_diary."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

from petcore.chat.call_diary import (
    CallBackScheduler,
    FastFirstSentenceSplitter,
    build_call_diary_entry,
    save_call_diary_and_portrait,
)


def test_fast_first_sentence_splitter_behavior() -> None:
    splitter = FastFirstSentenceSplitter()

    out1 = splitter.feed("今天好开心，")
    assert out1 == ["今天好开心，"]

    out2 = splitter.feed("刚刚散步吹风，")
    assert out2 == []

    out3 = splitter.feed("感觉特别放松。")
    assert out3 == ["刚刚散步吹风，感觉特别放松。"]

    out4 = splitter.feed("晚点再聊")
    assert out4 == []
    assert splitter.flush() == ["晚点再聊"]
    assert splitter.flush() == []


def test_fast_first_sentence_splitter_no_punct_threshold() -> None:
    splitter = FastFirstSentenceSplitter()
    text = "一二三四五六七八九十甲乙丙丁戊己"
    out = splitter.feed(text)
    assert len(out) == 1
    assert out[0] == "一二三四五六七八九十甲乙丙丁"
    assert splitter.flush() == ["戊己"]


def test_build_and_save_call_diary_and_portrait(tmp_path: Path, monkeypatch) -> None:
    captured: dict[str, object] = {}

    fake_portrait = types.ModuleType("petcore.memory.user_portrait")

    def fake_observe_portrait(app_dir: str, observations: list[dict], force: bool = False) -> None:
        captured["app_dir"] = app_dir
        captured["observations"] = observations
        captured["force"] = force

    fake_portrait.observe_portrait = fake_observe_portrait  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "petcore.memory.user_portrait", fake_portrait)

    turns = [
        {"role": "user", "text": "今晚还在写代码，有点累了"},
        {"role": "assistant", "text": "辛苦啦，休息一下喝口水吧"},
        {"role": "user", "text": "边听歌边准备明天的考试"},
    ]

    entry = build_call_diary_entry(turns, 125.0, emotion="温柔")
    assert "2分5秒" in entry["diary_text"]
    assert "大肥鱼" in entry["diary_text"]
    assert "温柔" in entry["diary_text"]
    assert len(entry["topics"]) == 2

    res = save_call_diary_and_portrait(str(tmp_path), turns, 125.0, emotion="温柔")
    assert res["saved"] is True
    assert "大肥鱼的语音日记" in res["diary_text"]
    assert res["portrait_obs"] >= 3

    diary_file = tmp_path / "data" / "memory" / "call_diaries.jsonl"
    assert diary_file.exists()
    lines = diary_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["emotion"] == "温柔"

    assert captured["app_dir"] == str(tmp_path)
    assert captured["force"] is False
    obs = captured["observations"]
    assert isinstance(obs, list)
    assert {item["dim"] for item in obs}.issubset(
        {"routine", "comfort_style", "current_focus", "likes_dislikes"}
    )


def test_callback_scheduler_limits_and_outcomes(tmp_path: Path) -> None:
    scheduler = CallBackScheduler(str(tmp_path))
    base_ts = 1_760_000_000.0 - 8 * 3600  # 本地上午，避免 +8h 测试跨零点

    assert scheduler.can_callback(base_ts, in_dnd=True) == (False, "dnd")
    assert scheduler.can_callback(base_ts, screen_locked=True) == (False, "screen_locked")
    assert scheduler.can_callback(base_ts, fullscreen=True) == (False, "fullscreen")
    assert scheduler.can_callback(base_ts) == (True, "ok")

    scheduler.record_attempt("morning_check", now_ts=base_ts)
    assert scheduler.can_callback(base_ts + 60) == (False, "min_gap")

    declined = scheduler.record_outcome("declined", now_ts=base_ts + 100)
    assert declined["outcome"] == "declined"
    assert scheduler.can_callback(base_ts + 3 * 3600) == (False, "cooldown")

    second_ts = base_ts + 100 + scheduler.DECLINE_COOLDOWN_SEC + 1
    assert scheduler.can_callback(second_ts) == (True, "ok")
    scheduler.record_attempt("evening_check", now_ts=second_ts)

    assert scheduler.can_callback(second_ts + 4 * 3600) == (False, "daily_limit")

    missed = scheduler.record_outcome("missed", now_ts=second_ts + 10)
    assert missed["outcome"] == "missed"
    assert missed["message"] == "刚刚给你打了通电话没接上，忙完记得找我呀～"
