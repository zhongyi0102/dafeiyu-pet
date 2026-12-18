# -*- coding: utf-8 -*-
"""智能情景自动化（会议/游戏自动静默 + 早安/晚安仪式）单元测试。"""


def test_detect_quiet_app_meeting_and_game():
    """验证腾讯会议/Zoom/钉钉/飞书与游戏窗口正确识别静默，普通工作软件不误判。"""
    from petcore.proactive.scene_automation import detect_quiet_app

    assert detect_quiet_app("腾讯会议 - 产品评审")[0] is True
    assert detect_quiet_app("Zoom Meeting")[0] is True
    assert detect_quiet_app("飞书会议 | 周会")[0] is True
    assert detect_quiet_app("原神")[0] is True
    assert detect_quiet_app("chat.py - Visual Studio Code") == (False, "")
    assert detect_quiet_app("") == (False, "")


def test_speak_voice_respects_meeting_pause(tmp_path):
    """会议/全屏静默期间 speak_voice 必须跳过外放朗读防社死。"""
    from types import SimpleNamespace
    from petcore.voice import tts as pet_voice
    from petcore.voice.coordinator import VoiceCoordinator

    spoken = []
    fake_pet = SimpleNamespace(
        cfg={},
        _in_dnd=lambda: False,
        _notification_paused=lambda: True,
        _voice_player=SimpleNamespace(speak=lambda text, emotion="": spoken.append(text)),
        voice_cfg=lambda: {"enabled": True, "engine": "yin1"},
    )
    vc = VoiceCoordinator(fake_pet, lambda: pet_voice, str(tmp_path))
    assert vc.speak_voice("喝水啦") is False
    assert spoken == []


def test_daily_ritual_window_and_deterministic_greeting():
    """验证早安/晚安时间窗口、每日防重复与程序拼接天气/待办条数。"""
    from petcore.proactive.scene_automation import (
        build_morning_greeting,
        build_night_greeting,
        should_trigger_ritual,
    )

    assert should_trigger_ritual("morning", "", "2026-12-09", 8, 30) is True
    assert should_trigger_ritual("morning", "2026-12-09", "2026-12-09", 9, 0) is False
    assert should_trigger_ritual("morning", "", "2026-12-09", 15, 0) is False
    assert should_trigger_ritual("night", "", "2026-12-09", 23, 45) is True
    assert should_trigger_ritual("night", "", "2026-12-09", 22, 0) is False

    m = build_morning_greeting("重庆", {"description": "多云", "temperature": 14}, todo_count=3)
    assert "早安" in m and "重庆今天多云 14°C" in m and "3 项待办" in m
    n = build_night_greeting(todo_undone=2)
    assert "2 项待办" in n and "早点休息" in n
