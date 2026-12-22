# -*- coding: utf-8 -*-
"""test_call_fast_tools.py — 语音通话本地快工具路由单测。"""
import os
from types import SimpleNamespace

import pytest

from petcore.chat import call_fast_tools as cft


class _DummyPet:
    def __init__(self, voice_enabled=True, chat_voice_reply=False, dnd=False, paused=False):
        self._voice_cfg = {
            "enabled": voice_enabled,
            "chat_voice_reply": chat_voice_reply,
        }
        self._dnd = dnd
        self._paused = paused
        self.spoken = []
        self.main_pet = SimpleNamespace(last_line="", bubble_text="")

    def voice_cfg(self):
        return dict(self._voice_cfg)

    def _in_dnd(self):
        return self._dnd

    def _notification_paused(self):
        return self._paused

    def speak_voice(self, text, emotion=""):
        self.spoken.append((text, emotion))
        return True


def _make_win(pet=None, call_active=False, accept_quick=False):
    pet = pet or _DummyPet()
    calls = []

    if accept_quick:
        def _start_cover(query, quick=False):
            calls.append((query, quick))
    else:
        def _start_cover(query):
            calls.append((query, None))

    win = SimpleNamespace(
        pet=pet,
        call_engine=SimpleNamespace(active=call_active),
        _start_cover_task=_start_cover,
        _cover_calls=calls,
    )
    return win


def test_提醒语音确认_通话中播报程序拼接原文(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    pet = _DummyPet(voice_enabled=True, chat_voice_reply=False)
    win = _make_win(pet=pet, call_active=True)

    ok = cft.handle_call_reminder_voice(win, "记下了：10 分钟后提醒你「喝水」")
    assert ok is True
    assert pet.spoken == [("记下了：10 分钟后提醒你「喝水」", "")]


def test_提醒语音确认_语音回复模式下也播报(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    pet = _DummyPet(voice_enabled=True, chat_voice_reply=True)
    win = _make_win(pet=pet, call_active=False)

    assert cft.handle_call_reminder_voice(win, "记下了：5 分钟后提醒你「开会」") is True
    assert pet.spoken == [("记下了：5 分钟后提醒你「开会」", "")]


def test_提醒语音确认_非通话且非语音模式不播报(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    pet = _DummyPet(voice_enabled=True, chat_voice_reply=False)
    win = _make_win(pet=pet, call_active=False)

    assert cft.handle_call_reminder_voice(win, "记下了：10 分钟后提醒你「喝水」") is False
    assert pet.spoken == []


def test_提醒语音确认_遵守测试模式与开关与免打扰(monkeypatch):
    pet = _DummyPet(voice_enabled=True, chat_voice_reply=True)
    win = _make_win(pet=pet, call_active=True)

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    assert cft.handle_call_reminder_voice(win, "记下了：1 分钟后提醒你「测试」") is False
    assert pet.spoken == []

    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    pet_off = _DummyPet(voice_enabled=False, chat_voice_reply=True)
    assert cft.handle_call_reminder_voice(_make_win(pet=pet_off, call_active=True), "记下了") is False

    pet_dnd = _DummyPet(voice_enabled=True, dnd=True)
    assert cft.handle_call_reminder_voice(_make_win(pet=pet_dnd, call_active=True), "记下了") is False

    pet_paused = _DummyPet(voice_enabled=True, paused=True)
    assert cft.handle_call_reminder_voice(_make_win(pet=pet_paused, call_active=True), "记下了") is False


def test_解析提醒回执优先取程序写入的last_line():
    pet = _DummyPet()
    pet.main_pet.last_line = "记下了：15 分钟后提醒你「吃午饭」"
    win = _make_win(pet=pet)
    assert cft.resolve_reminder_reply(win, "15分钟后提醒我吃午饭") == "记下了：15 分钟后提醒你「吃午饭」"


@pytest.mark.parametrize(
    "utterance,expected",
    [
        ("给我清唱两句起风了", "起风了"),
        ("唱一下高潮稻香", "稻香"),
        ("唱两句晴天", "晴天"),
        ("快唱一首勇气", "勇气"),
        ("帮我清唱《起风了》的高潮部分", "起风了"),
        ("给我唱一段夜曲的副歌吧", "夜曲"),
        ("清唱两句听妈妈的话好不好", "听妈妈的话"),
        ("唱两句后来吧", "后来"),
        ("哼几句周杰伦", "周杰伦"),
        ("帮我来一段高潮，晴天", "晴天"),
        ("唱一段副歌听听", ""),
        ("给我清唱两句吧", ""),
        ("帮我翻唱整首晴天", ""),
        ("今天天气真好", ""),
    ],
)
def test_提取快唱歌名(utterance, expected):
    assert cft.extract_quick_sing_query(utterance) == expected


def test_快唱路由_默认签名启动并置位快唱标记(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    pet = _DummyPet(voice_enabled=True)
    win = _make_win(pet=pet, call_active=True, accept_quick=False)

    assert cft.maybe_start_quick_sing(win, "给我清唱两句起风了") is True
    assert win._cover_quick_mode is True
    assert win._cover_calls == [("起风了", None)]
    assert pet.spoken == [("好呀，马上给你清唱《起风了》高潮片段~", "")]


def test_快唱路由_支持quick参数且非通话不播报(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    pet = _DummyPet(voice_enabled=True)
    win = _make_win(pet=pet, call_active=False, accept_quick=True)

    assert cft.maybe_start_quick_sing(win, "唱一下高潮稻香") is True
    assert win._cover_quick_mode is True
    assert win._cover_calls == [("稻香", True)]
    assert pet.spoken == []


def test_快唱路由_未命中或无歌名返回False(monkeypatch):
    monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    win = _make_win(call_active=True)

    assert cft.maybe_start_quick_sing(win, "唱一段副歌听听") is False
    assert cft.maybe_start_quick_sing(win, "你好呀") is False
    assert not hasattr(win, "_cover_quick_mode")
    assert win._cover_calls == []


def test_纯Python无Qt依赖且体积受控():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fast_path = os.path.join(root, "petcore", "chat", "call_fast_tools.py")
    req_path = os.path.join(root, "petcore", "chat", "requests.py")
    src = open(fast_path, encoding="utf-8").read()
    assert "PySide6" not in src and "PyQt" not in src
    assert len(src.encode("utf-8")) <= 12 * 1024
    assert os.path.getsize(req_path) <= 25 * 1024
