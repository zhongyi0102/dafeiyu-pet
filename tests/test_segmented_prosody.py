# -*- coding: utf-8 -*-
"""test_segmented_prosody.py — 多段渐变朗诵切片规划、WAV 拼接与双引擎集成隔离单测。"""
from __future__ import annotations

import io
import os
import shutil
import tempfile
import wave

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-segmented-prosody")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE
os.environ["DFY_TEST_MODE"] = "1"

import petcore.consts as _consts  # noqa: E402

_consts.APP_DIR = TESTDIR
assert _consts.APP_DIR == TESTDIR, "测试隔离失败"

from petcore.voice import tts_engines  # noqa: E402
from petcore.voice.breath_mixer import clear_breath_cache  # noqa: E402
from petcore.voice.segmented_prosody import (  # noqa: E402
    concat_prosody_wavs,
    plan_prosody_segments,
)


def _encode_wav(samples: np.ndarray, sr: int = 32000, channels: int = 1) -> bytes:
    arr = np.clip(samples, -1.0, 1.0)
    pcm = np.rint(arr * 32767.0).astype("<i2")
    if channels == 2:
        pcm = np.repeat(pcm[:, np.newaxis], 2, axis=1).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _decode_wav(wav_bytes: bytes) -> tuple[np.ndarray, int, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    return arr, sr, ch


def _make_tone(dur_sec: float, sr: int = 32000, freq: float = 300.0, amp: float = 0.25) -> np.ndarray:
    t = np.linspace(0.0, dur_sec, int(round(sr * dur_sec)), endpoint=False, dtype=np.float64)
    return (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


# ---------------------------------------------------------------------------
# 1. plan_prosody_segments：普通聊天不拆、诗词引入/收尾精准拆 2-3 段
# ---------------------------------------------------------------------------


def test_plan_short_and_normal_chat_not_split():
    short = "你好呀，今天过得开心吗？"
    p_short = plan_prosody_segments(short, base_emotion="happy", base_speed=1.05)
    assert len(p_short) == 1
    assert p_short[0]["text"] == short
    assert p_short[0]["style"] == "chat"
    assert p_short[0]["speed"] == 1.05
    assert p_short[0]["pause_before_ms"] == 0
    assert p_short[0]["insert_breath"] is False

    # 长普通闲聊（含冒号购物清单或普通对话引号）绝不误拆
    long_chat = "我今天本来想早点睡的，可是突然想到还有一件事没做完，然后就一直忙到了现在，总算全部搞定了。"
    assert len(plan_prosody_segments(long_chat)) == 1

    colon_list = "我今天在楼下超市买了三样东西：苹果、香蕉和橘子，一共花了二十块钱，回家就吃掉了。"
    assert len(plan_prosody_segments(colon_list)) == 1

    # 字数 < 25 即使有诗句也不拆
    too_short = "好呀：床前明月光，疑是地上霜。"
    assert len(plan_prosody_segments(too_short)) == 1


def test_plan_qingyuan_yuanxi_three_segments():
    text = (
        "好呀，我给你念这首《青玉案·元夕》："
        "东风夜放花千树，更吹落，星如雨。宝马雕车香满路。"
        "凤箫声动，玉壶光转，一夜鱼龙舞。"
        "蛾儿雪柳黄金缕，笑语盈盈暗香去。"
        "众里寻他千百度，蓦然回首，那人却在，灯火阑珊处。"
        "这首词写得真美呀，你喜欢吗？"
    )
    plan = plan_prosody_segments(text)
    assert len(plan) == 3

    intro, body, outro = plan
    assert intro["style"] == "chat"
    assert "青玉案·元夕" in intro["text"]
    assert intro["emotion"] == "happy"
    assert intro["speed"] == 1.0
    assert intro["pause_before_ms"] == 0
    assert intro["insert_breath"] is False

    assert body["style"] == "poetry"
    assert body["text"].startswith("东风夜放花千树")
    assert body["text"].endswith("灯火阑珊处。")
    assert body["emotion"] == "gentle"
    assert body["speed"] == 0.88
    assert body["pause_before_ms"] == 480
    assert body["insert_breath"] is True

    assert outro["style"] == "chat"
    assert "你喜欢吗" in outro["text"]
    assert outro["emotion"] == "gentle"
    assert outro["speed"] == 0.98
    assert outro["pause_before_ms"] == 360
    assert outro["insert_breath"] is False


def test_plan_two_segments_and_quoted_recitation():
    # 仅有引入 + 诗词（无收尾）-> 2 段
    text2 = (
        "好呀，我给你念这首《静夜思》："
        "床前明月光，疑是地上霜。举头望明月，低头思故乡。"
    )
    plan2 = plan_prosody_segments(text2)
    assert len(plan2) == 2
    assert plan2[0]["style"] == "chat"
    assert plan2[1]["style"] == "poetry"
    assert plan2[1]["pause_before_ms"] == 480
    assert plan2[1]["insert_breath"] is True

    # 引号内朗诵 + 收尾 -> 3 段
    quoted = (
        "我很喜欢苏轼的这几句：「十年生死两茫茫，不思量，自难忘。"
        "千里孤坟，无处话凄凉。」每次读到都觉得心里酸酸的。"
    )
    plan_q = plan_prosody_segments(quoted)
    assert len(plan_q) == 3
    assert plan_q[1]["style"] == "poetry"
    assert plan_q[1]["insert_breath"] is True
    assert plan_q[2]["pause_before_ms"] == 360


# ---------------------------------------------------------------------------
# 2. concat_prosody_wavs：480ms 过渡停顿、真实换气混音、无爆音无削波
# ---------------------------------------------------------------------------


def test_concat_prosody_wavs_duration_fade_and_breath():
    sr = 32000
    w1 = _encode_wav(_make_tone(0.40, sr=sr, freq=260.0, amp=0.30), sr=sr, channels=1)
    # 第二段故意用 24000Hz 立体声测试统一重采样与转单声道
    w2 = _encode_wav(_make_tone(0.50, sr=24000, freq=340.0, amp=0.30), sr=24000, channels=2)
    w3 = _encode_wav(_make_tone(0.30, sr=sr, freq=220.0, amp=0.30), sr=sr, channels=1)

    breath_dir = os.path.join(TESTDIR, "breaths")
    os.makedirs(breath_dir, exist_ok=True)
    # 构造 180ms 合成换气样本
    rng = np.random.default_rng(42)
    breath_sig = (0.15 * rng.standard_normal(int(round(sr * 0.18)))).astype(np.float32)
    with open(os.path.join(breath_dir, "b01.wav"), "wb") as f:
        f.write(_encode_wav(breath_sig, sr=sr, channels=1))
    clear_breath_cache()

    merged = concat_prosody_wavs(
        [
            (w1, 0, False),
            (w2, 480, True),
            (w3, 360, False),
        ],
        breath_dir=breath_dir,
    )
    audio, out_sr, out_ch = _decode_wav(merged)
    assert out_sr == sr
    assert out_ch == 1

    # 总时长 = 0.40 + 0.48 + 0.50 + 0.36 + 0.30 = 2.04s（允许 ±15ms）
    dur_sec = audio.size / float(out_sr)
    assert abs(dur_sec - 2.04) < 0.015, f"unexpected duration: {dur_sec}"

    # 无削波
    assert float(np.max(np.abs(audio))) <= 0.99

    # 边界余弦淡入淡出防爆音：首尾与段边界处幅值接近 0
    assert abs(float(audio[0])) < 1e-3
    assert abs(float(audio[-1])) < 1e-3
    p1_start = int(round(0.40 * sr))
    p1_end = p1_start + int(round(0.48 * sr))
    # 480ms 过渡段末尾（开口前 70ms 之前）应混入换气声，而最后 60ms 接近静音
    pause1 = audio[p1_start:p1_end]
    breath_region = pause1[int(round(0.15 * sr)) : int(round(0.41 * sr))]
    tail_lead = pause1[int(round(0.42 * sr)) :]
    assert float(np.sqrt(np.mean(breath_region**2))) > 0.005
    assert float(np.max(np.abs(tail_lead))) < 1e-3

    # 360ms 过渡段 insert_breath=False 应保持纯静音
    p2_start = p1_end + int(round(0.50 * sr))
    p2_end = p2_start + int(round(0.36 * sr))
    assert float(np.max(np.abs(audio[p2_start:p2_end]))) < 1e-4


# ---------------------------------------------------------------------------
# 3. synthesize() 端到端 mock：逐段传入不同 speed/emotion、单段零开销、失败回退
# ---------------------------------------------------------------------------


def test_synthesize_segmented_e2e_and_fallback(monkeypatch):
    calls: list[dict] = []
    sr = 32000

    def fake_raw(cfg, text, emotion="", instruct="", speed=None, segments=None):
        calls.append(
            {
                "engine": (cfg or {}).get("engine"),
                "text": text,
                "emotion": emotion,
                "speed": speed,
            }
        )
        return _encode_wav(_make_tone(0.35, sr=sr, amp=0.25), sr=sr), ""

    monkeypatch.setattr(tts_engines, "_synthesize_raw", fake_raw)

    poem_reply = (
        "好呀，我给你念这首《青玉案·元夕》："
        "东风夜放花千树，更吹落，星如雨。宝马雕车香满路。"
        "凤箫声动，玉壶光转，一夜鱼龙舞。"
        "众里寻他千百度，蓦然回首，那人却在，灯火阑珊处。"
        "这首词写得真美呀，你喜欢吗？"
    )

    # Fish Audio 与 GPT-SoVITS 双引擎均支持多段渐变切片
    for eng in ("fish", "yin1"):
        calls.clear()
        cfg = {"engine": eng, "tts_mastering": False, "tts_segmented_prosody": True}
        wav, err = tts_engines.synthesize(cfg, poem_reply)
        assert err == "" and wav and wav[:4] == b"RIFF"
        assert len(calls) == 3
        assert [c["speed"] for c in calls] == [1.0, 0.88, 0.98]
        assert [c["emotion"] for c in calls] == ["happy", "gentle", "gentle"]

    # 普通短聊天只调 1 次（零额外开销）
    calls.clear()
    wav_s, err_s = tts_engines.synthesize(
        {"engine": "fish", "tts_mastering": False},
        "今天天气真不错呀！",
        emotion="happy",
        speed=1.0,
    )
    assert err_s == "" and wav_s
    assert len(calls) == 1

    # 任意单段失败时安全回退原整体合成
    fail_calls: list[str] = []

    def flaky_raw(cfg, text, emotion="", instruct="", speed=None, segments=None):
        fail_calls.append(text)
        if len(fail_calls) == 2:
            return None, "simulated segment error"
        return _encode_wav(_make_tone(0.30, sr=sr, amp=0.25), sr=sr), ""

    monkeypatch.setattr(tts_engines, "_synthesize_raw", flaky_raw)
    wav_fb, err_fb = tts_engines.synthesize(
        {"engine": "fish", "tts_mastering": False},
        poem_reply,
    )
    assert err_fb == "" and wav_fb
    # 第 1 段成功、第 2 段失败 -> 回退整句第 3 次调用
    assert len(fail_calls) == 3
    assert fail_calls[-1] == poem_reply
