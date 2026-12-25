# -*- coding: utf-8 -*-
"""tests/test_text_polish.py — 文字质检与轻润色器单元测试（严格隔离）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from petcore.dialogue.text_polish import (
    build_style_guard_prompt,
    clean_pet_text,
    has_ai_cliche,
    polish_proactive_line,
)
from petcore.dialogue.topic_rescuer import build_rescue_topic
from petcore.life.daily_living import DailyLivingEngine
from petcore.proactive.scene_automation import build_morning_greeting, build_night_greeting


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")


def test_clean_pet_text_fixes_punctuation_noise_and_secrets() -> None:
    raw = "外面下雨了。，要不要歇会儿！！~~ 密钥是 sk-proj-secret123456 电话 13800138000"
    cleaned = clean_pet_text(raw, max_chars=120)
    assert "。，" not in cleaned
    assert "！！" not in cleaned
    assert "~~" not in cleaned
    assert "sk-proj-secret123456" not in cleaned
    assert "13800138000" not in cleaned
    assert "***" in cleaned

    assert clean_pet_text("今天不错！，先歇会儿？，好不好？？") == "今天不错，先歇会儿？好不好？"
    assert clean_pet_text("，。  开头多余标点") == "开头多余标点"


def test_clean_pet_text_natural_truncation() -> None:
    long_text = "窗外雨下得挺大，刚好躲屋里歇会儿。你要是忙完了就喝口热水，别一直盯着屏幕看太久了。"
    cut = clean_pet_text(long_text, max_chars=24)
    assert len(cut) <= 24
    assert cut.endswith("。") or cut.endswith("…")


def test_has_ai_cliche_catches_five_banned_categories() -> None:
    assert has_ai_cliche("早安呀！新的一天开始啦，祝你顺顺利利！")
    assert has_ai_cliche("圣诞节氛围拉满，今天特别适合收点小开心，冲鸭！！")
    assert has_ai_cliche("1. 先喝水\n2. 再休息")
    assert has_ai_cliche("好开心(≧▽≦)~~")
    assert has_ai_cliche("笨蛋主人怎么又熬夜了")

    natural = "早安，总算醒了。上海今天晴 18°C，手里还有 2 项待办，挑顺手的先清一个就行。"
    assert has_ai_cliche(natural) == []


def test_build_style_guard_prompt_injects_evolution_and_redacts() -> None:
    prompt = build_style_guard_prompt(
        evolution_ctx="最近爱听慢歌，邮箱 test@example.com",
    )
    assert "表达风格约束" in prompt
    assert "最近爱听慢歌" in prompt
    assert "test@example.com" not in prompt
    assert "***" in prompt


def test_polish_proactive_line_accepts_valid_and_falls_back_on_violations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = "早安，总算醒了。重庆今天多云 14°C，手里还有 3 项待办。"

    # 1. 无 llm_callable 直接返回清洗结果
    assert polish_proactive_line(draft) == draft

    # 2. 正常润色且保留所有事实
    polished = polish_proactive_line(
        draft,
        kind="morning",
        preserve_facts=("重庆今天多云 14°C", "3 项待办"),
        llm_callable=lambda _p, _t: "「重庆今天多云 14°C，总算醒啦，手里还有 3 项待办，挑顺手的先清一个。」",
    )
    assert "重庆今天多云 14°C" in polished
    assert "3 项待办" in polished
    assert not polished.startswith("「")

    # 3. 丢失必保真事实 -> 自动回退
    reverted_fact = polish_proactive_line(
        draft,
        preserve_facts=("重庆今天多云 14°C", "3 项待办"),
        llm_callable=lambda _p, _t: "早安，今天天气不错，待会儿慢慢忙就行。",
    )
    assert reverted_fact == draft

    # 4. 润色结果带 AI 套话 -> 自动回退
    reverted_cliche = polish_proactive_line(
        draft,
        preserve_facts=("3 项待办",),
        llm_callable=lambda _p, _t: "新的一天开始啦，手里还有 3 项待办，祝你顺顺利利！",
    )
    assert reverted_cliche == draft

    # 5. LLM 抛异常 -> 安全回退
    def _boom(_p: str, _t: float) -> str:
        raise RuntimeError("network down")

    assert polish_proactive_line(draft, llm_callable=_boom) == draft

    # 6. 超时 -> 安全回退
    ticks = iter([100.0, 105.0])
    monkeypatch.setattr("petcore.dialogue.text_polish.time.monotonic", lambda: next(ticks))
    reverted_timeout = polish_proactive_line(
        draft,
        timeout_sec=1.0,
        llm_callable=lambda _p, _t: "超时返回的句子",
    )
    assert reverted_timeout == draft


def test_rewritten_templates_are_cliche_free_and_well_punctuated(tmp_path: Path) -> None:
    m1 = build_morning_greeting("上海", {"description": "晴", "temperature": 18}, todo_count=2)
    m0 = build_morning_greeting("", None, todo_count=0)
    n1 = build_night_greeting(todo_undone=2)
    n0 = build_night_greeting(todo_undone=0)
    for line in (m1, m0, n1, n0):
        assert has_ai_cliche(line) == []
        assert "。，" not in line
        assert "！，" not in line

    engine = DailyLivingEngine(str(tmp_path))
    xmas = engine.weather_season_mood(weather_text="多云", date_str="2026-12-25", hour=19)
    assert "圣诞" in xmas
    assert has_ai_cliche(xmas) == []
    assert "氛围拉满" not in xmas
    assert "收点小开心" not in xmas

    topic = build_rescue_topic(
        str(tmp_path),
        weather_snap={"description": "小雨", "temperature": 16},
        date_str="2026-12-25",
        hour=15,
    )
    assert "。，" not in topic["prompt_line"]
    assert has_ai_cliche(topic["prompt_line"]) == []
