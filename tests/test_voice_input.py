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
import importlib.util
import math
import os
import struct
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.voice.voice_input import (  # noqa: E402
    DEFAULT_MARKER,
    ChineseEndOfTurnPolicy,
    EchoSuppressor,
    LocalSpeechRecognizer,
    VoiceInputConfig,
    parse_sensevoice_tags,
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

        assert events == [{"text": "你好大肥鱼", "barge_in": False,
                           "emotion": "neutral", "events": [], "prompt_hint": ""}]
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
    """文件体积 <= 24 KB（LF 归一化后按字节计；架构红线为 25 KB）。"""
    raw = open(_MODULE_PATH, "rb").read().replace(b"\r\n", b"\n")
    assert len(raw) <= 24 * 1024, "voice_input.py 体积 %.1f KB 超过 24 KB" % (len(raw) / 1024.0)


# ====================================================================
# parse_sensevoice_tags（SenseVoice 2.0.4 富文本标签）
# ====================================================================

class TestParseSensevoiceTags:
    def test_开心情绪与事件标签(self):
        out = parse_sensevoice_tags("<|HAPPY|><|Laughter|><|zh|><|NEUTRAL|><|Speech|>今天真开心！")
        assert out["text"] == "今天真开心！"
        assert out["emotion"] == "happy"
        assert out["events"] == ["laughter"]
        assert out["prompt_hint"] == "[用户当前语气: 开心]"

    @pytest.mark.parametrize("raw,emo,hint", [
        ("<|SAD|>唉", "sad", "[用户当前语气: 低落]"),
        ("<|ANGRY|>气死了", "angry", "[用户当前语气: 生气]"),
        ("<|NEUTRAL|>好的", "neutral", ""),
        ("<|FEARFUL|>别过来", "fearful", "[用户当前语气: 害怕]"),
        ("<|DISGUSTED|>好恶心", "disgusted", "[用户当前语气: 厌恶]"),
        ("<|SURPRISED|>真的吗", "surprised", "[用户当前语气: 惊讶]"),
    ])
    def test_各情绪标签归一化(self, raw, emo, hint):
        out = parse_sensevoice_tags(raw)
        assert out["emotion"] == emo
        assert out["prompt_hint"] == hint
        assert "<|" not in out["text"]

    def test_事件标签收集并去重(self):
        out = parse_sensevoice_tags("<|Crying|><|Sigh|><|BGM|>声音<|Applause|><|Laughter|><|Crying|>")
        assert out["events"] == ["crying", "sigh", "bgm", "applause", "laughter"]
        assert out["text"] == "声音"
        assert out["emotion"] == "neutral"

    def test_语言与ITN标记被剥离(self):
        out = parse_sensevoice_tags("<|zh|><|NEUTRAL|><|Speech|><|withitn|>2024年<|woitn|>五月")
        assert out["text"] == "2024年 五月"
        assert out["emotion"] == "neutral"
        assert out["prompt_hint"] == ""

    def test_多个情绪标签优先非neutral(self):
        out = parse_sensevoice_tags("<|NEUTRAL|><|HAPPY|>还是开心的")
        assert out["emotion"] == "happy"

    def test_无标签纯文本(self):
        out = parse_sensevoice_tags("  今天天气不错  ")
        assert out == {"text": "今天天气不错", "emotion": "neutral",
                       "events": [], "prompt_hint": ""}

    def test_脏输入不抛异常(self):
        assert parse_sensevoice_tags(None)["text"] == ""
        assert parse_sensevoice_tags(123)["text"] == "123"
        assert parse_sensevoice_tags("<|HAPPY|>")["text"] == ""


# ====================================================================
# ChineseEndOfTurnPolicy（中文自然停顿防抢答）
# ====================================================================

class TestChineseEndOfTurnPolicy:
    def test_默认参数(self):
        p = ChineseEndOfTurnPolicy()
        assert p.base_silence_sec == 0.45
        assert p.thinking_silence_sec == 1.20
        assert p.peek_silence_sec == 0.30

    @pytest.mark.parametrize("text", [
        "我们公司那边的", "我昨天见了", "但是", "然后", "不过那个", "我觉得", "其实", "还有",
        "呃", "嗯", "那个", "就是", "好", "你", "我来了",
    ])
    def test_未完结与极短文本思考放宽(self, text):
        p = ChineseEndOfTurnPolicy()
        # 注意「我来了」含「了」→ 思考放宽；极短（<=2 字）也放宽
        assert p.recommended_silence_sec(text) == 1.20

    @pytest.mark.parametrize("text", [
        "你吃过了吗？", "走吧。", "真的吗", "好的呢", "快来啊", "是的呀", "走哦", "来了啦",
        "好吧哈", "你吃了没", "这样好不好", "这个是不是", "今天天气真好。",
    ])
    def test_明确完结快接(self, text):
        p = ChineseEndOfTurnPolicy()
        assert p.recommended_silence_sec(text) == 0.45

    @pytest.mark.parametrize("text", ["今天天气不错", "我想去超市买东西"])
    def test_其他情况折中值(self, text):
        p = ChineseEndOfTurnPolicy()
        assert p.recommended_silence_sec(text) == 0.75

    def test_标签残留与空白被忽略(self):
        p = ChineseEndOfTurnPolicy()
        assert p.recommended_silence_sec("<|NEUTRAL|>你吃了没 <|Speech|> ") == 0.45
        assert p.recommended_silence_sec("") == 1.20
        assert p.recommended_silence_sec(None) == 1.20

    def test_自定义门限(self):
        p = ChineseEndOfTurnPolicy(base_silence_sec=0.3, thinking_silence_sec=0.9, peek_silence_sec=0.2)
        assert p.recommended_silence_sec("你好吗") == 0.3
        assert p.recommended_silence_sec("这个东西的") == 0.9
        assert p.recommended_silence_sec("今天天气不错") == 0.75


# ====================================================================
# sherpa-onnx 2.0.4 适配（mock API + 真实模型端到端）
# ====================================================================

def test_feed事件自动附带情绪字段():
    """吸入 SenseVoice 富文本 → 事件带 emotion/events/prompt_hint。"""
    rec = LocalSpeechRecognizer(
        _cfg(),
        vad_engine=StubVad(),
        asr_engine=StubAsr("<|HAPPY|><|Laughter|>太好了"),
    )
    evs = rec.feed_pcm16(_speech_plus_silence())
    assert evs == [{"text": "太好了", "barge_in": False, "emotion": "happy",
                    "events": ["laughter"], "prompt_hint": "[用户当前语气: 开心]"}]


class _FakeRes:
    text = "好累啊"
    emotion = "<|SAD|>"
    event = "<|Sigh|>"


class _FakeAsr:
    def recognize(self, samples, sample_rate=16000):
        return _FakeRes()


def test_result对象emotion与event字段并入解析():
    rec = LocalSpeechRecognizer(_cfg(), vad_engine=StubVad(), asr_engine=_FakeAsr())
    evs = rec.feed_pcm16(_speech_plus_silence())
    assert evs[0]["text"] == "好累啊"
    assert evs[0]["emotion"] == "sad" and evs[0]["events"] == ["sigh"]
    assert evs[0]["prompt_hint"] == "[用户当前语气: 低落]"


def test_feed默认解析标签_stub直接给带标签文本():
    rec = LocalSpeechRecognizer(_cfg(), vad_engine=StubVad(),
                                asr_engine=StubAsr("<|ANGRY|><|zh|>别抢我的<|Applause|>"))
    ev = rec.feed_pcm16(_speech_plus_silence())[0]
    assert ev["text"] == "别抢我的" and ev["emotion"] == "angry" and ev["events"] == ["applause"]


def test_关闭parse_tags时只剥离标签():
    rec = LocalSpeechRecognizer(_cfg(parse_tags=False), vad_engine=StubVad(),
                                asr_engine=StubAsr("<|HAPPY|>纯文本"))
    ev = rec.feed_pcm16(_speech_plus_silence())[0]
    assert ev == {"text": "纯文本", "barge_in": False, "emotion": "neutral",
                  "events": [], "prompt_hint": ""}


def test_加载使用204新API_VadModelConfig与VoiceActivityDetector(monkeypatch):
    """验证加载调用签名：VadModelConfig(silero_vad=..., sample_rate=...) + VAD(cfg, buffer_size_in_seconds=...)。"""
    calls = {}

    class _VadModelConfig:
        def __init__(self, **kw):
            calls["cfg"] = kw

    class _Vad:
        def __init__(self, cfg, buffer_size_in_seconds=60):
            calls["vad"] = (cfg, buffer_size_in_seconds)

        def accept_waveform(self, samples):
            calls["accept"] = len(samples)

        def empty(self):
            return True

        def pop(self):
            pass

        def is_speech_detected(self):
            return True

    class _Rec:
        @staticmethod
        def from_sense_voice(**kw):
            calls["asr"] = kw
            return object()

    import types as _t
    mod = _t.ModuleType("sherpa_onnx")
    mod.VadModelConfig = _VadModelConfig
    mod.SileroVadModelConfig = lambda **kw: ("silero", kw)
    mod.VoiceActivityDetector = _Vad
    mod.OfflineRecognizer = _Rec
    monkeypatch.setitem(sys.modules, "sherpa_onnx", mod)

    rec = LocalSpeechRecognizer(_cfg())
    ok, msg = rec.availability()
    assert ok is True, msg
    cfg_kw = calls["cfg"]
    assert cfg_kw["sample_rate"] == 16000
    assert cfg_kw["silero_vad"][1]["model"].endswith("silero_vad.onnx")
    assert calls["vad"][1] == 30.0
    assert calls["asr"]["use_itn"] is True


def test_默认模型路径自动探测到仓库voice_server(monkeypatch):
    """未显式指定时默认指向 <repo>/voice-server/models/asr 下的 silero_vad.onnx 与 sense-voice-int8。"""
    calls = {}

    class _VadModelConfig:
        def __init__(self, **kw):
            calls["cfg"] = kw

    class _Vad:
        def __init__(self, cfg, buffer_size_in_seconds=60):
            pass

        def empty(self):
            return True

        def is_speech_detected(self):
            return False

    class _Rec:
        @staticmethod
        def from_sense_voice(**kw):
            calls["asr"] = kw
            return object()

    import types as _t
    mod = _t.ModuleType("sherpa_onnx")
    mod.VadModelConfig = _VadModelConfig
    mod.SileroVadModelConfig = lambda **kw: ("silero", kw)
    mod.VoiceActivityDetector = _Vad
    mod.OfflineRecognizer = _Rec
    monkeypatch.setitem(sys.modules, "sherpa_onnx", mod)

    # 未显式指定时默认指向 <repo>/voice-server/models/asr
    rec = LocalSpeechRecognizer(VoiceInputConfig())
    ok, msg = rec.availability()
    if not (os.path.exists(_VAD_PATH) and os.path.isdir(_SV_DIR)):
        assert ok is False and "不存在" in msg
        return
    assert ok is True, msg
    model_path = calls["cfg"]["silero_vad"][1]["model"].replace("\\", "/")
    assert model_path.endswith("voice-server/models/asr/silero_vad.onnx")
    asr = calls["asr"]
    assert asr["model"].replace("\\", "/").endswith("sense-voice-int8/model.int8.onnx")
    assert asr["tokens"].replace("\\", "/").endswith("sense-voice-int8/tokens.txt")


def test_SenseVoiceEngine走流式decode接口():
    from petcore.voice.voice_input import _SenseVoiceEngine

    class _Result:
        text = "走流式"

    class _Stream:
        def __init__(self):
            self.result = _Result()
            self.accepted = None

        def accept_waveform(self, sr, samples):
            self.accepted = (sr, len(samples))

    class _Rec:
        def create_stream(self):
            self.stream = _Stream()
            return self.stream

        def decode_stream(self, stream):
            assert stream is self.stream
            self.decoded = True

    rec = _Rec()
    eng = _SenseVoiceEngine(rec)
    assert eng.recognize([0.0] * 100, sample_rate=16000) == "走流式"
    assert rec.stream.accepted == (16000, 100)
    assert rec.decoded is True


_LISY = os.path.join(BASE, "voice-server", "models", "seedvc", "lisy_ref_bright.wav")
_SV_DIR = os.path.join(BASE, "voice-server", "models", "asr", "sense-voice-int8")
_VAD_PATH = os.path.join(BASE, "voice-server", "models", "asr", "silero_vad.onnx")
_HAS_REAL = (os.path.exists(_LISY) and os.path.exists(_VAD_PATH)
             and os.path.exists(os.path.join(_SV_DIR, "model.int8.onnx"))
             and os.path.exists(os.path.join(_SV_DIR, "tokens.txt"))
             and importlib.util.find_spec("sherpa_onnx") is not None
             and importlib.util.find_spec("numpy") is not None)


def _wav_to_pcm16_16k(path):
    import wave
    import numpy as np
    w = wave.open(path)
    sr, ch = w.getframerate(), w.getnchannels()
    d = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if ch > 1:
        d = d.reshape(-1, ch).mean(1).astype(np.int16)
    if sr != 16000:
        x = d.astype(np.float32) / 32768.0
        n = int(len(x) * 16000 / sr)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
        d = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    return d.tobytes()


@pytest.mark.skipif(not _HAS_REAL, reason="本机缺 voice-server 模型或 sherpa_onnx/numpy")
def test_真实模型端到端识别_lisy_ref_bright():
    """sherpa-onnx 2.0.4 真实闭环：Silero VAD 切句 → SenseVoice 识别（默认路径自动探测）。"""
    pcm = _wav_to_pcm16_16k(_LISY)
    assert len(pcm) > 32000
    rec = LocalSpeechRecognizer(VoiceInputConfig())
    ok, msg = rec.availability()
    assert ok is True and msg == "ok", msg
    # 前置 0.5s 静音 + 两秒尾部静音收句
    blob = b"\x00\x00" * 8000 + pcm + b"\x00\x00" * 32000
    events = rec.feed_pcm16(blob)
    assert len(events) >= 1, "真实模型未切出任何语音事件"
    text = "".join(e["text"] for e in events)
    assert "信用分" in text and "进不了群" in text
    for e in events:
        assert set(e) == {"text", "barge_in", "emotion", "events", "prompt_hint"}
        assert e["emotion"] in ("happy", "sad", "angry", "neutral", "fearful", "disgusted", "surprised")
        assert isinstance(e["events"], list)


class TestPreRollBuffer:
    def test_preroll保留起音前静音帧(self):
        vad, asr = StubVad(), StubAsr("起音完整")
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        blob = _pcm(_silence(FRAME * 6) + _tone(FRAME * 10) + _silence(FRAME * 15))
        events = rec.feed_pcm16(blob)
        assert [e["text"] for e in events] == ["起音完整"]
        assert asr.segments[0] == FRAME * (6 + 10 + 11)

    def test_preroll上限12帧约384ms(self):
        vad, asr = StubVad(), StubAsr("上限截断")
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        blob = _pcm(_silence(FRAME * 20) + _tone(FRAME * 10) + _silence(FRAME * 15))
        events = rec.feed_pcm16(blob)
        assert [e["text"] for e in events] == ["上限截断"]
        assert asr.segments[0] == FRAME * (12 + 10 + 11)

    def test_preroll在reset后清空(self):
        vad, asr = StubVad(), StubAsr("清空缓冲")
        rec = LocalSpeechRecognizer(_cfg(), vad_engine=vad, asr_engine=asr)
        rec.feed_pcm16(_pcm(_silence(FRAME * 5)))
        rec.reset()
        events = rec.feed_pcm16(_speech_plus_silence())
        assert [e["text"] for e in events] == ["清空缓冲"]
        assert asr.segments[0] == FRAME * (10 + 11)


class TestPreprocessAsrSamples:
    def test_高通滤除直流偏置(self):
        from petcore.voice.voice_input_rules import preprocess_asr_samples
        out = preprocess_asr_samples([0.25] * 1600, sample_rate=16000)
        assert len(out) == 1600
        rms = math.sqrt(sum(v * v for v in out) / len(out))
        assert rms < 0.002

    def test_AGC抬升轻声信号并限幅(self):
        from petcore.voice.voice_input_rules import preprocess_asr_samples
        quiet = [0.02 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0) for i in range(3200)]
        out = preprocess_asr_samples(quiet, sample_rate=16000)
        rms = math.sqrt(sum(v * v for v in out) / len(out))
        assert 0.09 <= rms <= 0.14
        assert max(abs(v) for v in out) <= 0.92 + 1e-9

    def test_静音不被AGC放大(self):
        from petcore.voice.voice_input_rules import preprocess_asr_samples
        noise = [0.0005 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0) for i in range(1600)]
        out = preprocess_asr_samples(noise, sample_rate=16000)
        rms = math.sqrt(sum(v * v for v in out) / len(out))
        assert rms < 0.002

    def test_空输入安全返回(self):
        from petcore.voice.voice_input_rules import preprocess_asr_samples
        assert preprocess_asr_samples([]) == []


class TestAsrBackends:
    def test_sensevoice锁定中文与4线程(self, monkeypatch, tmp_path):
        sv_dir = tmp_path / "sv"
        sv_dir.mkdir()
        calls = {}

        class _Rec:
            @staticmethod
            def from_sense_voice(**kw):
                calls["sv"] = kw
                return object()

        import types as _t
        mod = _t.ModuleType("sherpa_onnx")
        mod.OfflineRecognizer = _Rec
        monkeypatch.setitem(sys.modules, "sherpa_onnx", mod)

        rec = LocalSpeechRecognizer(
            _cfg(asr_model_dir=str(sv_dir), asr_backend="sensevoice"),
            vad_engine=StubVad(),
        )
        ok, msg = rec.availability()
        assert ok is True, msg
        assert calls["sv"]["language"] == "zh"
        assert calls["sv"]["num_threads"] == 4
        assert calls["sv"]["use_itn"] is True

    def test_paraformer后端加载路径(self, monkeypatch, tmp_path):
        pf_dir = tmp_path / "paraformer-zh"
        pf_dir.mkdir()
        (pf_dir / "model.int8.onnx").write_bytes(b"fake")
        (pf_dir / "tokens.txt").write_text("a\n", encoding="utf-8")
        calls = {}

        class _Rec:
            @staticmethod
            def from_paraformer(**kw):
                calls["pf"] = kw
                return object()

        import types as _t
        mod = _t.ModuleType("sherpa_onnx")
        mod.OfflineRecognizer = _Rec
        monkeypatch.setitem(sys.modules, "sherpa_onnx", mod)

        rec = LocalSpeechRecognizer(
            _cfg(asr_model_dir=str(pf_dir), asr_backend="paraformer"),
            vad_engine=StubVad(),
        )
        ok, msg = rec.availability()
        assert ok is True, msg
        assert calls["pf"]["paraformer"].replace("\\", "/").endswith("paraformer-zh/model.int8.onnx")
        assert calls["pf"]["tokens"].replace("\\", "/").endswith("paraformer-zh/tokens.txt")
        assert calls["pf"]["num_threads"] == 4


