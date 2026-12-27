# -*- coding: utf-8 -*-
"""test_voice_last_mile.py — 1B 语音通话最后一公里契约测试。

覆盖：
  1. LiveVoiceBridge 默认启用 ≥8 字首片抢跑分句，首片吐出取消垫词，barge_in 重置分句器；
  2. 默认配置 voice.call_barge_in_sensitivity == "normal"；
  3. VoiceCallPanel 灵敏度循环胶囊切换、信号与 set_sensitivity 归一化。
"""
from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from petcore.voice.live_voice_bridge import LiveVoiceBridge  # noqa: E402
from petcore.voice.speech_chunker import IncrementalSpeechChunker  # noqa: E402


class _FakePool:
    def __init__(self) -> None:
        self.picks = 0

    def pick(self, category="think", avoid_recent=3):
        del category, avoid_recent
        self.picks += 1
        return {"wav_bytes": b"RIFF-fake-filler"}


def test_bridge_default_fast_first_chunk_gate() -> None:
    bridge = LiveVoiceBridge(play_fn=lambda _item: None)
    assert isinstance(bridge._splitter, IncrementalSpeechChunker)
    assert bridge._splitter.first_min_chars == 8
    turn = bridge.begin_turn(False)
    # 不足 8 字不抢跑
    assert bridge.on_stream_chunk(turn, "今天") == []
    # 达到 8 字在逗号处首片抢跑
    assert bridge.on_stream_chunk(turn, "真的好开心，") == ["今天真的好开心，"]
    assert bridge.finish_turn(turn) == []
    bridge.close()


def test_bridge_first_chunk_cancels_filler() -> None:
    played: list = []
    pool = _FakePool()
    bridge = LiveVoiceBridge(
        pool=pool, play_fn=played.append, think_delay_sec=0.35)
    turn = bridge.begin_turn(True, enable_think_filler=True)
    assert bridge.on_stream_chunk(turn, "今天真的好开心，") == ["今天真的好开心，"]
    assert bridge._first_sentence is True
    time.sleep(0.45)
    assert played == []
    assert pool.picks == 0
    bridge.close()


def test_bridge_barge_in_resets_splitter() -> None:
    bridge = LiveVoiceBridge(play_fn=lambda _item: None)
    turn = bridge.begin_turn(False)
    assert bridge.on_stream_chunk(turn, "今天") == []
    gen = bridge.barge_in()
    assert gen != turn
    # barge_in 后残余缓冲必须清空，不串句
    assert bridge.on_stream_chunk(gen, "真的超级开心呀，我们走") == ["真的超级开心呀，"]
    bridge.close()


def test_default_voice_cfg_sensitivity_field() -> None:
    from petcore.config.defaults import _default_voice_cfg

    cfg = _default_voice_cfg()
    assert cfg.get("call_barge_in_sensitivity") == "normal"


def test_panel_sensitivity_cycle_and_signal() -> None:
    from PySide6.QtWidgets import QApplication
    from petcore.chat.voice_call_panel import VoiceCallPanel

    app = QApplication.instance() or QApplication([])
    panel = VoiceCallPanel()
    assert panel._sens_btn.objectName() == "CallSensBtn"
    assert panel._sens_btn.height() == 28 or panel._sens_btn.maximumHeight() == 28
    assert panel._sens_btn.text() == "打断:标准"
    assert panel.sensitivity == "normal"

    seen: list[str] = []
    panel.sensitivity_changed.connect(seen.append)
    panel._sens_btn.click()
    assert panel.sensitivity == "quick"
    assert panel._sens_btn.text() == "打断:快"
    panel._sens_btn.click()
    assert panel.sensitivity == "patient"
    assert panel._sens_btn.text() == "打断:耐心"
    panel._sens_btn.click()
    assert panel.sensitivity == "normal"
    assert panel._sens_btn.text() == "打断:标准"
    assert seen == ["quick", "patient", "normal"]

    assert panel.set_sensitivity("bogus") == "normal"
    assert seen == ["quick", "patient", "normal"]
    assert panel.set_sensitivity("quick", emit=True) == "quick"
    assert seen[-1] == "quick"
    panel.reset_ui()
    assert panel.sensitivity == "quick"
    panel.deleteLater()
    del app
