# -*- coding: utf-8 -*-
"""test_call_summary.py — 语音通话零延迟本地纪要卡单测。"""
from __future__ import annotations

import ast
from pathlib import Path

from petcore.chat.call_summary import CallSummaryRecorder, MAX_SUMMARY_CHARS


def test_不足最小轮数返回空串():
    rec = CallSummaryRecorder()
    rec.start_call(ts=1000.0)
    for i in range(3):
        rec.record_turn(f"今天聊聊话题{i + 1}", "好呀")
    assert rec.turn_count == 3
    assert rec.build_summary_card(min_turns=4, ts=1060.0) == ""
    assert rec.build_summary_card(min_turns=3, ts=1060.0) != ""


def test_完整纪要卡包含时长话题动作看屏与情绪():
    rec = CallSummaryRecorder()
    rec.start_call(ts=1000.0)
    rec.record_turn("帮我规划周末去爬山的路线", "好的", emotion="happy", screen_window="高德地图")
    rec.record_turn("顺便定个明天八点的提醒", "已记下", emotion="neutral")
    rec.record_action("reminder", "明早八点出发")
    rec.record_turn("帮我查一下山顶天气", "我查查", emotion="excited", screen_window="Chrome - 天气预报")
    rec.record_action("web_search", "香山明天气温")
    rec.record_turn("最后给我清唱两句起风了", "马上唱", emotion="happy")
    rec.record_action("quick_sing", "起风了")

    card = rec.build_summary_card(min_turns=4, ts=1125.0)
    lines = card.split("\n")

    assert lines[0] == "📞 通话纪要（4 轮 · 2分5秒）"
    assert lines[1].startswith("聊到：")
    assert "帮我规划周末去爬山的路线" in lines[1]
    assert "顺便定个明天八点的提醒" in lines[1]
    assert "帮我查一下山顶天气" in lines[1]
    assert "最后给我清唱两句起风了" not in lines[1]  # 仅取前 3 个不重复话题

    assert "顺手办了：" in lines[2]
    assert "定提醒（明早八点出发）" in lines[2]
    assert "查资料（香山明天气温）" in lines[2]
    assert "快唱（起风了）" in lines[2]
    assert "看过屏幕：高德地图、Chrome - 天气预报" in lines[2]

    assert lines[3].startswith("语气状态：")
    assert "开心轻快" in lines[3]
    assert "兴奋期待" in lines[3]
    assert len(card) <= MAX_SUMMARY_CHARS


def test_过滤敷衍语气词与话题去重():
    rec = CallSummaryRecorder()
    rec.start_call(ts=100.0)
    rec.record_turn("嗯")
    rec.record_turn("好的！")
    rec.record_turn("哈哈哈~")
    rec.record_turn("聊聊 Python 性能优化")
    rec.record_turn("聊聊 Python 性能优化！")
    rec.record_turn("ok")
    rec.record_turn("晚上吃什么火锅")

    card = rec.build_summary_card(min_turns=4, ts=145.0)
    lines = card.split("\n")

    assert lines[0] == "📞 通话纪要（7 轮 · 0分45秒）"
    assert lines[1] == "聊到：聊聊 Python 性能优化、晚上吃什么火锅"
    assert len(lines) == 2  # 无动作/看屏、无显著情绪时不输出多余行


def test_全是敷衍语时话题兜底日常闲聊():
    rec = CallSummaryRecorder()
    rec.start_call(ts=500.0)
    for txt in ("嗯", "好的", "哦哦", "拜拜"):
        rec.record_turn(txt, emotion="neutral")

    card = rec.build_summary_card(min_turns=4, ts=510.0)
    assert card == "📞 通话纪要（4 轮 · 0分10秒）\n聊到：日常闲聊"


def test_仅看屏或仅动作与语音控制标签():
    rec = CallSummaryRecorder()
    rec.start_call(ts=0.0)
    for i in range(4):
        rec.record_turn(f"调整第{i + 1}个语音参数", screen_window="VS Code")
    rec.record_action("voice_ctrl", "语速调快")
    rec.record_action("voice_ctrl", "语速调快")  # 重复动作应去重

    card = rec.build_summary_card(min_turns=4, ts=65.0)
    assert "顺手办了：调语音（语速调快）" in card
    assert card.count("调语音") == 1
    assert "看过屏幕：VS Code" in card


def test_超长内容严格截断在280字以内():
    rec = CallSummaryRecorder()
    rec.start_call(ts=10.0)
    for i in range(5):
        rec.record_turn(
            f"这是一段特别长的第{i + 1}轮语音输入内容" + "测试文字" * 25,
            emotion="sad" if i % 2 == 0 else "sleepy",
            screen_window=f"超长窗口标题_项目文档编辑与代码审查_{i}_" + "X" * 30,
        )
    rec.record_action("reminder", "非常长非常长的提醒事项详情内容" * 5)
    rec.record_action("web_search", "非常长非常长的检索关键词内容" * 5)
    rec.record_action("quick_sing", "非常长非常长的歌曲名字测试" * 5)

    card = rec.build_summary_card(min_turns=4, ts=370.0)
    assert card.startswith("📞 通话纪要（5 轮 · 6分0秒）\n")
    assert len(card) <= MAX_SUMMARY_CHARS


def test_reset清空状态且时间倒挂不产生负时长():
    rec = CallSummaryRecorder()
    rec.start_call(ts=200.0)
    for i in range(4):
        rec.record_turn(f"话题{i + 1}", emotion="gentle", screen_window="终端")
    rec.record_action("reminder", "喝水")
    assert rec.build_summary_card(min_turns=4, ts=150.0).startswith("📞 通话纪要（4 轮 · 0分0秒）")

    rec.reset()
    assert rec.turn_count == 0
    assert rec.build_summary_card(min_turns=1, ts=300.0) == ""


def test_零Qt依赖与体积约束():
    src_path = Path(__file__).resolve().parent.parent / "petcore" / "chat" / "call_summary.py"
    raw = src_path.read_bytes()
    assert len(raw) <= 10 * 1024, f"call_summary.py 超过 10KB: {len(raw)} bytes"

    tree = ast.parse(raw.decode("utf-8"))
    qt_markers = ("PySide6", "PyQt5", "PyQt6")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(qt_markers), f"禁止导入 Qt: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(qt_markers), f"禁止导入 Qt: {node.module}"
