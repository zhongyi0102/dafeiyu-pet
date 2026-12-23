# -*- coding: utf-8 -*-
"""test_fish_tts.py — Fish Audio 云端高拟真语音引擎单测。"""
import io
import os
import struct
import wave

from petcore.voice import tts
from petcore.voice.fish_tts import (
    DEFAULT_FISH_MODEL,
    fish_tts,
    fix_streaming_wav_header,
    inject_fish_emotion_tags,
    strip_fish_tags,
)


def _fake_streaming_wav(n_samples=1600, sr=44100):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x01\x00" * n_samples)
    raw = bytearray(buf.getvalue())
    idx = raw.find(b"data")
    struct.pack_into("<I", raw, 4, 0xFFFFFFFF)
    struct.pack_into("<I", raw, idx + 4, 0xFFFFFFFF)
    return bytes(raw)


def test_修复流式WAV占位长度头():
    broken = _fake_streaming_wav(n_samples=4410, sr=44100)
    fixed = fix_streaming_wav_header(broken)
    with wave.open(io.BytesIO(fixed), "rb") as w:
        assert w.getframerate() == 44100
        assert w.getnframes() == 4410


def test_情绪与指令映射及剥离标签():
    out = inject_fish_emotion_tags("好吧，我祝你平安。", emotion="sad", instruct="低声略带哽咽")
    assert out.startswith("[sigh] ")
    assert "[soft tone]" not in out
    assert strip_fish_tags(out) == "好吧，我祝你平安。"
    # 已有标签不重复叠加
    already = "[chuckle] 哈哈真的呀"
    assert inject_fish_emotion_tags(already, emotion="happy") == already


def test_normalize_voice_cfg识别fish配置():
    cfg = tts.normalize_voice_cfg({
        "engine": "fish",
        "fish_api_key": "sk-test-xxx",
        "fish_model": "s3-pro",
        "fish_reference_id": "abc123",
    })
    assert cfg["engine"] == "fish"
    assert cfg["fish_api_key"] == "sk-test-xxx"
    assert cfg["fish_model"] == "s3-pro"
    assert cfg["fish_reference_id"] == "abc123"

    cfg_default = tts.normalize_voice_cfg({"engine": "fish"})
    assert cfg_default["fish_model"] == DEFAULT_FISH_MODEL


def test_fish_tts无key明确报错(monkeypatch):
    monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)
    wav, err = fish_tts({}, "你好")
    assert wav is None and "API Key" in err


def test_synthesize_fish失败自动剥离标签回退本地(monkeypatch):
    called = {}

    def fake_fish(*a, **k):
        return None, "Fish Audio HTTP 402: credit"

    def fake_gpt(url, text, **k):
        called["text"] = text
        return b"RIFF" + b"\x00" * 120, ""

    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", fake_fish)
    monkeypatch.setattr(tts, "gptsovits_tts", fake_gpt)
    cfg = tts.normalize_voice_cfg({"engine": "fish", "gpt_url": "http://127.0.0.1:9882"})
    wav, err = tts.synthesize(cfg, "[sigh] 晚安呀", emotion="gentle")
    assert err == "" and wav is not None
    assert called["text"] == "晚安呀"


def test_config启动校验保留fish配置():
    from petcore.config.defaults import _default_voice_cfg
    from petcore.config.validate_pet import _migrate_voice_cfg

    out = _migrate_voice_cfg({
        "enabled": True,
        "engine": "fish",
        "fish_url": "https://api.fish.audio/v1/tts/",
        "fish_api_key": "sk-fish-demo",
        "fish_model": "s2.1-pro-free",
        "fish_reference_id": "fcc5270a1f3140ff95ced0fab202d01e",
    }, _default_voice_cfg())
    assert out["engine"] == "fish"
    assert out["fish_url"] == "https://api.fish.audio/v1/tts"
    assert out["fish_api_key"] == "sk-fish-demo"
    assert out["fish_model"] == "s2.1-pro-free"
    assert out["fish_reference_id"] == "b47c9202f6dd46c19554bc1df84384d6"


def test_无Qt依赖且体积受控():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "petcore", "voice", "fish_tts.py",
    )
    src = open(path, encoding="utf-8").read()
    assert "PySide6" not in src and "PyQt" not in src
    assert len(src.encode("utf-8")) <= 15 * 1024
