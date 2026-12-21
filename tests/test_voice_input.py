# -*- coding: utf-8 -*-
"""voice_input 单元测试 — 全双工语音输入闭环（零 Qt、零真实麦克风/模型依赖）。

覆盖：
  1. EchoSuppressor：静音态 / 播报态自保护 / 用户插话穿透 / 播报电平未知兜底 /
     与播报状态联动复位（set_tts_playing(False) 立刻放行）；
  2. truncate_spoken_history：0.0 / 0.4 / 1.0 / 空串 / 无标点字边界 / 标点边界
     / 已落在边界上不补空格 / 脏比例；
  3. LocalSpeechRecognizer：注入 stub 引擎跑通 VAD→ASR 闭环（切句、字节分片
     喂入、静音不够不切句、噪声不误触发、reset() 丢弃半句），并校验
     availability() 的可用性报告；
  4. 缺依赖 / 缺模型时优雅降级：availability() 明确提示、feed_pcm16() 返回 []
     且不抛异常；全程不得导入 PySide6/Qt。
"""
import os
import struct
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.voice.voice_input import (  # noqa: E402
    DEFAULT_MARKER,
    EchoSuppressor,
    LocalSpeechRecognizer,
    VoiceInputConfig,
    pcm16_rms,
    truncate_spoken_history,
)

FRAME = 512  # 每帧 512 采样
_MODULE_PATH = os.path.join(BASE, "petcore", "voice", "voice_input.py")


def _tone(n_samples, amp=9000, freq=220.0, sr=16000):
    """生成 16-bit 正弦波（int16），用于模拟用户语音。"""
    import math
    return [
        int(amp * math.sin(2.0 * math.pi * freq * i / sr + 0.7))
        for i in range(n_samples)
    ]


def _silence(n_samples):
    return [0] * n_samples


def _pcm(samples):
    """int16 采样列表 -> s16le 字节。"""
    return struct.pack("<%dh" % len(samples), *samples)


def _frames(samples, frame=FRAME):
    """按帧切分采样列表（最后一帧不足则原样返回）。"""
    return [_pcm(samples[i:i + frame]) for i in range(0, len(samples), frame)]


def _cfg(**kw):
    base = dict(sample_rate=16000, vad_threshold=0.5, min_silence_sec=0.35,
                min_speech_sec=0.25, barge_in_rms_boost=2.2)
    base.update(kw)
    return VoiceInputConfig(**base)


# ====================================================================
# EchoSuppressor
# ====================================================================

class TestEchoSuppressor:
    def test_静音态不触发也不报告插话(self):
        sup = EchoSuppressor(_cfg())
        assert sup.is_tts_playing is False
        assert sup.should_barge_in(99999.0) is False
        # 未播报：只要电平超过 base 门限就触发采样
        assert sup.is_triggered(sup.base_threshold + 1.0) is True
        assert sup.is_triggered(sup.base_threshold - 1.0) is False

    def test_播报期间自保护_回声不外溢成插话(self):
        sup = EchoSuppressor(_cfg())
        sup.set_tts_playing(True, tts_rms=14000.0)
        # 有效门限 = max(base, tts_rms * boost) = 30800
        assert sup.active_threshold == pytest.approx(14000.0 * 2.2)
        # 桌宠自己的回声（≤ tts_rms）绝对够不着门限
        assert sup.should_barge_in(14000.0) is False
        assert sup.should_barge_in(20000.0) is False
        assert sup.should_barge_in(14000.0 * 2.2) is False  # 恰好等于门限不算超越
        assert sup.is_triggered(14000.0 * 2.2) is False

    def test_用户明确插话穿透播报门限(self):
        sup = EchoSuppressor(_cfg())
        sup.set_tts_playing(True, tts_rms=14000.0)
        assert sup.should_barge_in(14000.0 * 2.2 + 1.0) is True
        assert sup.should_barge_in(32767.0) is True

    def test_播报电平未知时退到兜底门限(self):
        sup = EchoSuppressor(_cfg())
        sup.set_tts_playing(True, tts_rms=0.0)
        # base 门限（16384）高于兜底门限（800），取 max
        assert sup.active_threshold == pytest.approx(max(sup.base_threshold, sup.barge_in_rms_floor))
        assert sup.should_barge_in(sup.active_threshold - 1.0) is False
        assert sup.should_barge_in(sup.active_threshold + 1.0) is True

    def test_低声播报时门限不低于基础门限(self):
        sup = EchoSuppressor(_cfg())
        sup.set_tts_playing(True, tts_rms=100.0)  # 100*2.2=220 < base
        assert sup.active_threshold == pytest.approx(sup.base_threshold)

    def test_停播后立即恢复原始门限(self):
        sup = EchoSuppressor(_cfg())
        sup.set_tts_playing(True, tts_rms=4000.0)
        assert sup.should_barge_in(1000.0) is False
        sup.set_tts_playing(False)
        assert sup.active_threshold == pytest.approx(sup.base_threshold)
        assert sup.is_triggered(sup.base_threshold + 1.0) is True

    def test_measure按PCM电平给出插话判定(self):
        sup = EchoSuppressor(_cfg())
        sup.set_tts_playing(True, tts_rms=14000.0)
        # 门限 = 30800；正弦 amp=32767 的 RMS ≈ 23170 → 仍不够 → 不穿透
        barge, rms = sup.measure(_pcm(_tone(FRAME, amp=32767)))
        assert barge is False
        assert 20000.0 < rms < 26000.0
        # 播报电平较低时（4000*2.2=8800），同样语音即可穿透
        sup.set_tts_playing(True, tts_rms=4000.0)
        barge, rms = sup.measure(_pcm(_tone(FRAME, amp=32767)))
        assert barge is True and rms > 8800.0
        # 低声语音不该穿透
        quiet, _ = sup.measure(_pcm(_tone(FRAME, amp=600)))
        assert quiet is False

    def test_脏数据不抛异常(self):
        sup = EchoSuppressor(_cfg())
        assert pcm16_rms(b"") == 0.0
        assert pcm16_rms(b"\x01") == 0.0       # 半个采样
        assert sup.should_barge_in("不是数字") is False
        assert sup.should_barge_in(None) is False


# ====================================================================
# truncate_spoken_history
# ====================================================================

class TestTruncateSpokenHistory:
    def test_空串返回空串(self):
        assert truncate_spoken_history("", 0.0) == ""
        assert truncate_spoken_history("", 0.5) == ""

    def test_比例1_0返回原文不打断(self):
        text = "今天天气不错，我们出去走走吧。"
        assert truncate_spoken_history(text, 1.0) == text
        assert truncate_spoken_history(text, 1.5) == text

    def test_比例0_0返回打断标记(self):
        assert truncate_spoken_history("任何回复内容都不能留", 0.0) == DEFAULT_MARKER
        assert truncate_spoken_history("回复", -0.3) == DEFAULT_MARKER

    def test_比例0_4在标点边界截断并保留标记(self):
        text = "第一句话先说完了。第二句话刚开头就没人听了，后面还有很多很多内容。"
        out = truncate_spoken_history(text, 0.4)
        assert out.endswith(DEFAULT_MARKER)
        body = out[:-len(DEFAULT_MARKER)]
        assert body.startswith("第一句话先说完了。")
        assert len(body) < len(text)
        # 标点边界已保留，不需要再补空格
        assert " " not in body

    def test_无标点时退到字边界(self):
        text = "我还没说完" * 5          # 25 字，无任何标点
        out = truncate_spoken_history(text, 0.4)
        # 没有标点边界 → 字边界（第 10 字）+ 空格 + 标记
        assert out == text[:10] + " " + DEFAULT_MARKER

    def test_截断点已落在逗号边界不补空格(self):
        text = "你好，今天天气不错"
        out = truncate_spoken_history(text, 0.3)
        assert out == "你好，" + DEFAULT_MARKER

    def test_自定义标记(self):
        out = truncate_spoken_history("第一句。第二句", 0.5, marker="...")
        assert out.endswith("...")
        assert out.startswith("第一句。")

    def test_脏比例按0处理(self):
        out = truncate_spoken_history("内容", "不是数字")
        assert out == DEFAULT_MARKER


# ====================================================================
# LocalSpeechRecognizer（注入 stub 引擎）
# ====================================================================

class StubVad:
    """把「幅度大 = 语音」当作 VAD 输出（0.0 ~ 1.0）。"""

    def __init__(self):
        self.calls = 0
        self.last_rate = None

    def is_speech(self, frame, sample_rate=16000):
        self.calls += 1
        self.last_rate = sample_rate
        peak = max((abs(v) for v in frame), default=0.0)
        return 0.95 if peak > 0.25 else 0.05


class StubAsr:
    """把所有收到的语音段记下来并回固定文本。"""

    def __init__(self, text="你好大肥鱼"):
        self.text = text
        self.segments = []

    def recognize(self, samples, sample_rate=16000):
        self.segments.append(len(samples))
        return self.text


def _speech_plus_silence(speech_frames=10, silence_frames=25):
    """μ+σ 帧：足够长的语音段 + 足够长的静音尾部（32ms/帧）。"""
    return _pcm(_tone(FRAME * speech_frames) + _silence(FRAME * silence_frames))


class TestLocalSpeechRecognizerStub:
    def test_完整VAD加ASR闭环(self):
        vad, asr = StubVad(), StubAsr()
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        ok, msg = rec.availability()
        assert ok is True and msg == "ok"

        events = []
        for frame in _frames(_tone(FRAME * 10) + _silence(FRAME * 25)):
            events.extend(rec.feed_pcm16(frame))

        assert events == [{"text": "你好大肥鱼", "barge_in": False}]
        assert vad.calls > 0 and vad.last_rate == 16000
        assert len(asr.segments) == 1
        # 送进 ASR 的采样数 = 10 帧语音 + 11 帧收句静音（0.35s / 0.032s 向上取整）
        assert asr.segments[0] == FRAME * (10 + 11)

    def test_字节被任意分片仍能正确切句(self):
        vad, asr = StubVad(), StubAsr("分片也能识别")
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        blob = _speech_plus_silence()
        events = []
        for i in range(0, len(blob), 37):  # 故意用非帧对齐的碎块
            events.extend(rec.feed_pcm16(blob[i:i + 37]))
        assert [e["text"] for e in events] == ["分片也能识别"]

    def test_静音不足不收句(self):
        vad, asr = StubVad(), StubAsr()
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        # 语音够长，但尾部静音只有 3 帧（< 0.35s 所需的 11 帧）
        blob = _pcm(_tone(FRAME * 10) + _silence(FRAME * 3))
        assert rec.feed_pcm16(blob) == []
        assert asr.segments == []

    def test_短于min_speech的噪声不触发识别(self):
        vad, asr = StubVad(), StubAsr()
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        # 只有 2 帧语音（0.064s < 0.25s），随后长时间静音
        blob = _pcm(_tone(FRAME * 2) + _silence(FRAME * 20))
        assert rec.feed_pcm16(blob) == []
        assert asr.segments == []

    def test_纯静音不产生事件(self):
        vad, asr = StubVad(), StubAsr()
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        assert rec.feed_pcm16(_pcm(_silence(FRAME * 30))) == []
        assert asr.segments == []

    def test_reset丢弃半句不产出事件(self):
        vad, asr = StubVad(), StubAsr()
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        rec.feed_pcm16(_pcm(_tone(FRAME * 8)))   # 说了半句，还没收句
        rec.reset()
        rec.feed_pcm16(_pcm(_silence(FRAME * 14)))  # 重置后的静音不该触发收句
        assert asr.segments == []

    def test_空输入与脏输入安全返回空(self):
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=StubVad(), asr_engine=StubAsr())
        assert rec.feed_pcm16(b"") == []
        assert rec.feed_pcm16(None) == []
        assert rec.feed_pcm16(b"\x01") == []  # 不足一帧

    def test_可调用引擎也支持(self):
        rec = LocalSpeechRecognizer(
            _cfg(),
            vad_engine=lambda samples: 0.9,
            asr_engine=lambda samples: "可调用引擎",
        )
        # 可调用引擎没有「静音」概念（VAD 恒为 0.9）→ 收不了句；
        # 这里只验证可调用形式的适配：VAD 被调用、语音段被缓存。
        blob = _pcm(_tone(FRAME * 10) + _silence(FRAME * 25))
        assert rec.feed_pcm16(blob) == []
        assert rec._in_speech is True, "可调用 VAD 应被当作语音"


# ====================================================================
# 优雅降级：缺 sherpa_onnx / 缺模型
# ====================================================================

class TestGracefulDegradation:
    def test_缺sherpa_onnx时给出明确提示且不抛异常(self, monkeypatch):
        # 模拟没装 sherpa_onnx（本机环境确实没装，这里显式兜底）
        monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
        rec = LocalSpeechRecognizer(_cfg(vad_model_path="", asr_model_dir=""))
        ok, msg = rec.availability()
        assert ok is False
        assert msg and ("VAD" in msg or "sherpa" in msg or "模型" in msg)
        assert rec.feed_pcm16(_pcm(_tone(FRAME * 4))) == []
        rec.reset()  # 不可用状态下 reset 也必须安全

    def test_缺VAD模型路径明确提示(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
        rec = LocalSpeechRecognizer(_cfg())
        ok, msg = rec.availability()
        assert ok is False
        assert "VAD" in msg or "sherpa" in msg

    def test_模型文件不存在时明确提示(self, monkeypatch, tmp_path):
        monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
        missing = str(tmp_path / "nope.onnx")
        rec = LocalSpeechRecognizer(_cfg(vad_model_path=missing))
        ok, msg = rec.availability()
        assert ok is False
        assert "不存在" in msg or "sherpa" in msg

    def test_ASR模型目录缺失时明确提示(self, monkeypatch, tmp_path):
        monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
        rec = LocalSpeechRecognizer(_cfg(asr_model_dir=str(tmp_path / "nodir")))
        ok, msg = rec.availability()
        assert ok is False
        assert "不存在" in msg or "sherpa" in msg

    def test_注入引擎时不受sherpa缺失影响(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=StubVad(), asr_engine=StubAsr())
        ok, msg = rec.availability()
        assert ok is True and msg == "ok"

    def test_只注入VAD时提示缺少ASR(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=StubVad())
        ok, _msg = rec.availability()
        assert ok is False
        assert rec.feed_pcm16(_speech_plus_silence()) == []


def test_模块不导入Qt():
    """红线：voice_input 自身不得依赖 PySide6/PyQt（纯 Python 模块）。"""
    import ast
    src = open(_MODULE_PATH, encoding="utf-8").read()
    tree = ast.parse(src)
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    bad = [n for n in names if n.split(".")[0] in ("PySide6", "PyQt5", "PyQt6", "PySide2")]
    assert bad == []
    # 也不允许导入上层 UI/编排模块（底层领域子包依赖方向红线）
    forbidden = ("petcore.settings", "petcore.app", "petcore.pet.window",
                 "petcore.chat", "petcore.island")
    assert [n for n in names if n.startswith(forbidden)] == []


def test_模块可被独立加载且体积受限():
    """文件体积 <= 18 KB（LF 归一化后按字节计）。"""
    raw = open(_MODULE_PATH, "rb").read().replace(b"\r\n", b"\n")
    assert len(raw) <= 18 * 1024, "voice_input.py 体积 %.1f KB 超过 18 KB" % (len(raw) / 1024.0)
