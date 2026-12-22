# -*- coding: utf-8 -*-
"""Stage 12 单元测试：口头语音/桌宠控制 + 睡前每日复盘上下文。"""
from __future__ import annotations

import datetime
import os
from types import SimpleNamespace

import pytest

from petcore.chat import call_voice_controls as cvc


class _FakePet:
    def __init__(self, *, volume=80, speed=0.96, has_cycle=False, state=None, last_mood=None):
        self._vcfg = {"volume": volume, "speed": speed}
        self.saved_patches: list[dict] = []
        self.outfit_calls: list[str] = []
        self.cycle_calls: int = 0
        self.state = state if state is not None else {}
        if last_mood is not None:
            self._last_call_mood = last_mood
        if has_cycle:
            self.cycle_outfit = self._cycle_outfit

    def voice_cfg(self):
        return dict(self._vcfg)

    def save_voice_cfg(self, patch=None):
        if isinstance(patch, dict):
            self.saved_patches.append(dict(patch))
            self._vcfg.update(patch)
        return dict(self._vcfg)

    def set_outfit(self, outfit_id: str):
        self.outfit_calls.append(outfit_id)
        return True

    def _cycle_outfit(self):
        self.cycle_calls += 1
        return True


def _make_win(pet=None, messages=None):
    return SimpleNamespace(
        pet=pet if pet is not None else _FakePet(),
        messages=messages if messages is not None else [],
        sync_calls=0,
    )


class TestParseVoiceControlCmd:
    @pytest.mark.parametrize("text", ["大声一点", "声音大点", "调大音量", "大肥鱼请大声一点"])
    def test_volume_up(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "volume", "delta": 15}

    @pytest.mark.parametrize("text", ["小声一点", "声音小点", "调小音量", "轻一点", "说话轻一点吧"])
    def test_volume_down(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "volume", "delta": -15}

    @pytest.mark.parametrize("text", ["说快一点", "语速快点", "可以语速快一点吗"])
    def test_speed_up(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "speed", "delta": 0.08}

    @pytest.mark.parametrize("text", ["说慢一点", "语速慢点", "请说慢一点"])
    def test_speed_down(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "speed", "delta": -0.08}

    @pytest.mark.parametrize("text", ["换件衣服", "换装", "换皮肤", "帮我换件衣服"])
    def test_outfit_next(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "outfit", "target": "next"}

    @pytest.mark.parametrize("text", ["穿冬装", "换冬装", "给我换冬装"])
    def test_outfit_winter_priority(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "outfit", "target": "winter"}

    @pytest.mark.parametrize("text", ["穿默认", "换回默认", "穿回默认吧"])
    def test_outfit_default_priority(self, text):
        assert cvc.parse_voice_control_cmd(text) == {"kind": "outfit", "target": "default"}

    @pytest.mark.parametrize("text", [
        "",
        "   ",
        "今天天气真不错呀",
        "你喜欢吃什么水果",
        "帮我查一下明天上海的天气",
        "总结一下今天",
        "我今天买了一件新外套但是还没拆快递，等晚上回家再试穿看看合不合身顺便拍张照",
    ])
    def test_normal_chat_returns_none(self, text):
        assert cvc.parse_voice_control_cmd(text) is None


class TestExecuteVoiceControlCmd:
    def test_volume_down_and_confirmation(self):
        pet = _FakePet(volume=80)
        win = _make_win(pet=pet)
        reply = cvc.execute_voice_control_cmd(win, {"kind": "volume", "delta": -15})
        assert pet.saved_patches == [{"volume": 65}]
        assert "65%" in reply
        assert "小声" in reply

    def test_volume_clamping_upper_and_lower(self):
        pet_hi = _FakePet(volume=95)
        win_hi = _make_win(pet=pet_hi)
        reply_hi = cvc.execute_voice_control_cmd(win_hi, {"kind": "volume", "delta": 15})
        assert pet_hi.saved_patches == [{"volume": 100}]
        assert "100%" in reply_hi

        pet_lo = _FakePet(volume=20)
        win_lo = _make_win(pet=pet_lo)
        reply_lo = cvc.execute_voice_control_cmd(win_lo, {"kind": "volume", "delta": -15})
        assert pet_lo.saved_patches == [{"volume": 15}]
        assert "15%" in reply_lo

    def test_speed_rounding_and_clamping(self):
        pet = _FakePet(speed=0.96)
        win = _make_win(pet=pet)
        reply = cvc.execute_voice_control_cmd(win, {"kind": "speed", "delta": 0.08})
        assert pet.saved_patches == [{"speed": 1.04}]
        assert "1.04" in reply

        pet_max = _FakePet(speed=1.08)
        win_max = _make_win(pet=pet_max)
        reply_max = cvc.execute_voice_control_cmd(win_max, {"kind": "speed", "delta": 0.08})
        assert pet_max.saved_patches == [{"speed": 1.10}]
        assert "1.10" in reply_max

        pet_min = _FakePet(speed=0.88)
        win_min = _make_win(pet=pet_min)
        reply_min = cvc.execute_voice_control_cmd(win_min, {"kind": "speed", "delta": -0.08})
        assert pet_min.saved_patches == [{"speed": 0.85}]
        assert "0.85" in reply_min

    def test_outfit_winter_and_default(self):
        pet = _FakePet()
        win = _make_win(pet=pet)
        r1 = cvc.execute_voice_control_cmd(win, {"kind": "outfit", "target": "winter"})
        r2 = cvc.execute_voice_control_cmd(win, {"kind": "outfit", "target": "default"})
        assert pet.outfit_calls == ["chibi_winter", "default"]
        assert "冬装" in r1
        assert "默认" in r2

    def test_outfit_next_prefers_cycle_outfit_and_falls_back_to_set_outfit(self):
        pet_cycle = _FakePet(has_cycle=True)
        win_cycle = _make_win(pet=pet_cycle)
        r1 = cvc.execute_voice_control_cmd(win_cycle, {"kind": "outfit", "target": "next"})
        assert pet_cycle.cycle_calls == 1
        assert "新衣服" in r1

        pet_set = _FakePet(has_cycle=False)
        win_set = _make_win(pet=pet_set)
        r2 = cvc.execute_voice_control_cmd(win_set, {"kind": "outfit", "target": "next"})
        assert len(pet_set.outfit_calls) == 1
        assert "新衣服" in r2


class TestDailyRecap:
    @pytest.mark.parametrize("text", [
        "总结一下今天",
        "今天复盘",
        "回顾一下今天",
        "晚安复盘",
        "聊聊今天",
        "大肥鱼，帮我总结一下今天吧",
    ])
    def test_recap_detection_positive(self, text):
        assert cvc.is_daily_recap_request(text) is True

    @pytest.mark.parametrize("text", ["", "今天吃什么", "晚安", "明天见", "调小音量"])
    def test_recap_detection_negative(self, text):
        assert cvc.is_daily_recap_request(text) is False

    def test_build_daily_recap_context_filters_today_caps_6_and_450_chars(self):
        now_dt = datetime.datetime(2026, 12, 22, 22, 30, 0)
        now_ts = now_dt.timestamp()
        yesterday_ts = (now_dt - datetime.timedelta(days=1)).timestamp()

        msgs = [
            {"role": "user", "content": "昨天的旧消息不应出现", "ts": yesterday_ts},
            {"role": "system", "content": "系统消息忽略", "ts": now_ts - 500},
        ]
        for idx in range(8):
            msgs.append({
                "role": "user" if idx % 2 == 0 else "assistant",
                "content": f"今日第{idx}条非常长非常长的对话内容用来测试四十字符截断与总长度上限控制效果是否稳定可靠",
                "ts": now_ts - 400 + idx * 10,
            })
        msgs.append({"role": "user", "content": "总结一下今天", "ts": now_ts})

        pet = _FakePet(state={"last_call_mood": {"emotion": "有点累", "snippet": "加班刚到家"}})
        win = _make_win(pet=pet, messages=msgs)

        ctx = cvc.build_daily_recap_context(win, now=now_ts)
        assert len(ctx) <= 450
        assert "昨天的旧消息" not in ctx
        assert "系统消息忽略" not in ctx
        assert "今日第0条" not in ctx
        assert "今日第1条" not in ctx
        assert "今日第7条" in ctx
        assert "有点累" in ctx
        assert "20秒" in ctx

    def test_build_daily_recap_context_uses_private_mood_fallback_and_empty_messages(self):
        pet = _FakePet(state={}, last_mood={"emotion": "开心", "snippet": "项目上线了"})
        win = _make_win(pet=pet, messages=[])
        ctx = cvc.build_daily_recap_context(win)
        assert len(ctx) <= 450
        assert "开心" in ctx
        assert "项目上线了" in ctx

    def test_module_has_zero_qt_and_within_12kb(self):
        src_path = os.path.abspath(cvc.__file__)
        size = os.path.getsize(src_path)
        assert size <= 12 * 1024
        with open(src_path, encoding="utf-8") as f:
            src = f.read()
        for qt_mod in ("PySide6", "PyQt5", "PyQt6"):
            assert qt_mod not in src
