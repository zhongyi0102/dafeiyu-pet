# -*- coding: utf-8 -*-
"""call_empathy_router.py 单元测试（纯逻辑，零 Qt，零外部副作用）。"""
from __future__ import annotations

import os

import pytest

os.environ["DFY_TEST_MODE"] = "1"

from petcore.chat.call_empathy_router import (  # noqa: E402
    MODE_CASUAL,
    MODE_COLLABORATE,
    MODE_EMPATHY,
    build_empathy_directive,
    classify_call_mode,
)


@pytest.mark.parametrize(
    "utterance",
    [
        "今天加班好累啊",
        "真的烦死了，什么事都不顺",
        "心里好难受，有点委屈",
        "我要崩溃了，好想哭",
        "气死了今天被领导骂了一顿",
        "翻来覆去睡不着，又失眠了",
        "最近压力好大，感觉撑不住了",
        "好孤单啊，突然好emo",
        "焦虑得不行，心情不好",
    ],
)
def test_venting_and_distress_classify_as_empathy(utterance: str):
    mode = classify_call_mode(utterance)
    assert mode == MODE_EMPATHY
    directive = build_empathy_directive(mode)
    assert directive
    assert "\n" not in directive
    assert "严禁说教" in directive
    assert "123建议" in directive


@pytest.mark.parametrize(
    "emotion_label",
    ["难过", "伤心", "生气", "愤怒", "疲惫", "低落", "焦虑", "sad", "angry", "fearful", "SAD"],
)
def test_negative_emotion_label_triggers_empathy_without_help_request(emotion_label: str):
    assert classify_call_mode("我刚回到家", emotion_label=emotion_label) == MODE_EMPATHY


def test_pure_crying_venting_with_tech_word_and_no_question_stays_empathy():
    assert classify_call_mode("今天写代码写到崩溃想哭，好累") == MODE_EMPATHY
    assert classify_call_mode("一直报错烦死了，真的撑不住了") == MODE_EMPATHY


@pytest.mark.parametrize(
    "utterance",
    [
        "这个需求卡住了怎么办",
        "这段逻辑怎么改比较干净",
        "这里报错了怎么修",
        "帮我看看这个问题",
        "控制台一直在报错",
        "刚复现了一个奇怪的bug",
        "这段代码帮我理一下",
        "这两个方案我该选哪个",
        "你给个建议吧",
        "好累啊，但这个报错怎么修？",
        "心情不好但还是得加班，帮我想想怎么改",
    ],
)
def test_explicit_debugging_and_howto_classify_as_collaborate(utterance: str):
    mode = classify_call_mode(utterance)
    assert mode == MODE_COLLABORATE
    directive = build_empathy_directive(mode)
    assert directive
    assert "\n" not in directive
    assert "协作" in directive


def test_screen_on_with_code_or_debug_question_classifies_as_collaborate():
    assert classify_call_mode("你看这里为什么跑不通", screen_on=True) == MODE_COLLABORATE
    assert classify_call_mode("屏幕上这段代码哪里不对", screen_on=True) == MODE_COLLABORATE
    assert classify_call_mode("今天好累啊，只想躺着", screen_on=True) == MODE_EMPATHY
    assert classify_call_mode("哈哈你看我新换的壁纸", screen_on=True) == MODE_CASUAL


@pytest.mark.parametrize(
    "utterance",
    [
        "刚吃完晚饭，你在干嘛",
        "今天天气挺不错的",
        "晚上想喝点奶茶",
        "哈哈笑死我了",
        "",
    ],
)
def test_normal_small_talk_classifies_as_casual_with_empty_directive(utterance: str):
    mode = classify_call_mode(utterance)
    assert mode == MODE_CASUAL
    assert build_empathy_directive(mode) == ""
    assert build_empathy_directive("unknown") == ""


def test_comfort_style_and_is_night_reflected_cleanly():
    d_plain = build_empathy_directive(MODE_EMPATHY)
    d_styled = build_empathy_directive(
        MODE_EMPATHY,
        comfort_style="多顺着哄我、少追问细节\n轻声一点",
        is_night=True,
    )
    assert "\n" not in d_styled
    assert "多顺着哄我、少追问细节 轻声一点" in d_styled
    assert "深夜" in d_styled
    assert "深夜" not in d_plain

    d_collab_night = build_empathy_directive(MODE_COLLABORATE, is_night=True)
    assert "\n" not in d_collab_night
    assert "深夜" in d_collab_night

    # 深夜纯闲聊不误触发共情，深夜脆弱倾诉触发共情
    assert classify_call_mode("明天早上吃什么呀", is_night=True) == MODE_CASUAL
    assert classify_call_mode("一个人待着有点心烦", is_night=True) == MODE_EMPATHY
