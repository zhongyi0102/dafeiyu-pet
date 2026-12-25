# -*- coding: utf-8 -*-
"""tests/test_stage_direction.py — 舞台动作识别/剥离/映射/流式防闪烁单测（严格隔离）。"""
from __future__ import annotations

import os
import shutil
import tempfile
from types import SimpleNamespace

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-stage-direction")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

import petcore.dialogue.stage_direction as m
from petcore.dialogue.stage_direction import (
    LeadingStageBuffer,
    is_stage_direction,
    map_stage_to_pet_motion,
    strip_stage_directions,
    trigger_stage_motion,
)
from petcore.pet.companion_motion import REAL_ACTION_NAMES

assert m and os.path.basename(m.__file__) == "stage_direction.py"


def test_strip_stage_directions_extracts_leading_actions():
    clean, acts = strip_stage_directions("（探过头去）这一长串名字到底是谁呀")
    assert clean == "这一长串名字到底是谁呀"
    assert acts == ["探过头去"]

    clean2, acts2 = strip_stage_directions("（歪头）真的吗？")
    assert clean2 == "真的吗？"
    assert acts2 == ["歪头"]

    clean3, acts3 = strip_stage_directions("*轻笑* 笨蛋")
    assert clean3 == "笨蛋"
    assert acts3 == ["轻笑"]

    assert is_stage_direction("探过头去")
    assert is_stage_direction("翻白眼")
    assert is_stage_direction("哼")


def test_strip_stage_directions_never_removes_normal_notes():
    cases = [
        "《晴天》（周杰伦）",
        "今天（2026年）",
        "免费（限时）",
        "约 5 分钟（含准备）",
        "这首歌（原唱）很好听",
        "比如（已验证）这一项",
        "这个（仅限）送给包括你在内的人",
    ]
    for text in cases:
        clean, acts = strip_stage_directions(text)
        assert clean == text
        assert acts == []


def test_strip_stage_directions_falls_back_when_nothing_left():
    text = "（探过头去）"
    clean, acts = strip_stage_directions(text)
    assert clean == text
    assert acts == []


def test_map_stage_to_pet_motion_uses_real_actions():
    expected = {
        "探过头去": ("idle_look", "star", 1.6),
        "轻笑": ("hop", "heart", 1.5),
        "脸红": ("blush_shy", "heart", 1.8),
        "托腮": ("work_think", "star", 1.6),
        "打哈欠": ("idle_yawn", "zzz", 1.8),
        "哼歌": ("idle_hum", "note", 1.6),
        "摆手": ("idle_look", "", 1.4),
    }
    for action_text, (act, particle, duration) in expected.items():
        motion = map_stage_to_pet_motion([action_text])
        assert motion == {"action": act, "particle": particle, "duration": duration}
        assert motion["action"] in REAL_ACTION_NAMES
        if motion["particle"]:
            assert motion["particle"] in {"heart", "star", "note", "zzz"}
    assert map_stage_to_pet_motion([]) is None


def test_trigger_stage_motion_calls_pet_play_temp_and_particles():
    calls = []

    class FakePet:
        dragging = False

        def _play_temp(self, name, total=1.0, squash=False):
            calls.append(("play", name, total))

        def emit_emotion_particles(self, kind, count=4):
            calls.append(("particle", kind, count))

    app = SimpleNamespace(main_pet=FakePet())
    assert trigger_stage_motion(app, ["探过头去"]) is True
    assert calls[0][0] == "play" and calls[0][1] == "idle_look"
    assert calls[1] == ("particle", "star", 2)
    assert trigger_stage_motion(app, []) is False
    assert trigger_stage_motion(None, ["探过头去"]) is False


def test_leading_stage_buffer_swallows_stage_direction_without_flicker():
    buf = LeadingStageBuffer()
    pieces = "（探过头去）这一长串"
    emitted = []
    acts = []
    for ch in pieces:
        out, got = buf.feed(ch)
        emitted.append(out)
        acts.extend(got)
        # 缓冲期间绝不吐出括号
        assert "（" not in out and "探" not in out
    assert acts == ["探过头去"]
    assert "".join(emitted) == "这一长串"


def test_leading_stage_buffer_passes_through_normal_parentheses():
    buf = LeadingStageBuffer()
    pieces = "（周杰伦）的原唱"
    emitted = []
    acts = []
    for ch in pieces:
        out, got = buf.feed(ch)
        emitted.append(out)
        acts.extend(got)
    assert acts == []
    assert "".join(emitted) == pieces


def test_leading_stage_buffer_flush_releases_pending():
    buf = LeadingStageBuffer()
    out, acts = buf.feed("（探")
    assert out == "" and acts == []
    tail, tail_acts = buf.flush()
    assert tail == "（探" and tail_acts == []


def test_screen_vision_postprocess_reply_strips_stage_direction():
    from petcore.vision.screen_vision import CHAT_LOOK_RULES, postprocess_reply

    assert "不要写括号动作或舞台旁白" in CHAT_LOOK_RULES
    assert "括号舞台提示最多一个" not in CHAT_LOOK_RULES
    out = postprocess_reply("（探过头去）这名字也太长了吧")
    assert out == "这名字也太长了吧"
    assert "（" not in out


def test_false_positive_single_char_stage_words_protected():
    """回归（Gemini 网页审计）：含笑/看/抖/伸/困等单字的歌名/品牌/说明绝不误删。"""
    for inner in ("笑忘书", "看海", "抖音", "伸缩版", "困难模式"):
        assert is_stage_direction(inner) is False, inner
    text = "我最喜欢听（笑忘书）和刷（抖音）"
    cleaned, actions = strip_stage_directions(text)
    assert cleaned == text
    assert actions == []


def test_reduplicated_and_inflected_stage_directions_stripped():
    """回归（Gemini 网页审计）：重叠词与带了/着/过变体动作应被识别剥离。"""
    for inner in ("眨眨眼", "点点头", "撇了撇嘴", "耸了耸肩", "低下头"):
        assert is_stage_direction(inner) is True, inner
    cleaned, actions = strip_stage_directions("（眨眨眼）（点点头）好呀")
    assert cleaned == "好呀"
    assert actions == ["眨眨眼", "点点头"]


def test_leading_buffer_preserves_consecutive_actions_and_skips_whitespace():
    """回归（Gemini 网页审计）：连续句首动作不丢前序回调，前导空白不失效。"""
    buf = LeadingStageBuffer()
    out, actions = buf.feed("（探过头去）（哼了一声）在吗")
    assert out == "在吗"
    assert actions == ["探过头去", "哼了一声"]

    buf2 = LeadingStageBuffer()
    out1, act1 = buf2.feed("  （探过头去）")
    out2, act2 = buf2.feed("你好呀")
    out3, act3 = buf2.flush()
    assert (out1 + out2 + out3) == "你好呀"
    assert (act1 + act2 + act3) == ["探过头去"]
