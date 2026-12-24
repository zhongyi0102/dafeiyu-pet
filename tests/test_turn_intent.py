# -*- coding: utf-8 -*-
import pytest

from petcore.dialogue.context_builder import build_runtime_context
from petcore.dialogue.turn_intent import (
    build_intent_hint,
    is_self_experience_question,
)


@pytest.mark.parametrize("q", ["中午吃的啥", "中文吃的啥", "你吃了啥", "你在干嘛", "你今天干了什么", "你吃饭了吗"])
def test_hit(q):
    assert is_self_experience_question(q)
    assert "第一人称" in build_intent_hint(q)


@pytest.mark.parametrize("q", ["我中午吃了面", "帮我查下天气", "今天天气怎么样", ""])
def test_miss(q):
    assert not is_self_experience_question(q)
    assert build_intent_hint(q) == ""


def test_asr_fix_hint_only():
    assert "中午" in build_intent_hint("中文吃的啥")
    assert "输入纠错" in build_intent_hint("中文吃饭了吗")
    assert build_intent_hint("中文系的课") == ""


def test_runtime_context_default_empty_and_appended():
    assert build_runtime_context() == ""
    assert build_runtime_context(esm_tag="x") == build_runtime_context(esm_tag="x", intent_hint="")
    assert "HINT" in build_runtime_context(intent_hint="HINT")
