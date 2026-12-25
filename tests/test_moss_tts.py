# -*- coding: utf-8 -*-
"""MOSS TTS 客户端、韵律停顿适配、两级降级（MOSS -> Fish -> GPT-SoVITS）与配置校验单测。"""
from __future__ import annotations

import io
import wave

import pytest
import requests

from petcore.config.defaults import default_config
from petcore.config.validate_pet import _migrate_voice_cfg
from petcore.voice import moss_tts as mt
from petcore.voice import tts_engines as te


def _make_valid_wav(samples: int = 800, sr: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * samples)
    return buf.getvalue()


class _FakeResp:
    def __init__(self, status_code=200, content=b"", json_data=None, text=""):
        self.status_code = status_code
        self.content = content
        self._json = json_data
        self.text = text

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


@pytest.fixture(autouse=True)
def _reset_circuits():
    mt.reset_moss_circuit()
    te.reset_fish_circuit()
    te._set_fallback_state("", 0.0)
    yield
    mt.reset_moss_circuit()
    te.reset_fish_circuit()
    te._set_fallback_state("", 0.0)


def test_prepare_moss_text_strips_fish_tags_and_maps_pauses():
    raw = "[soft tone] (sigh) <whisper>今天有点累……想早点休息——晚安呀...</whisper>"
    out = mt.prepare_moss_text(raw, prosody_prep=True)
    assert "(sigh)" not in out
    assert "[soft tone]" not in out
    assert "whisper" not in out
    assert "[pause 0.5s]" in out
    assert "[pause 0.35s]" in out
    # 首尾不残留孤立 pause
    assert not out.startswith("[pause")
    assert not out.endswith("]")

    # 已有原生 [pause 0.8s] 应被保留
    keep = mt.prepare_moss_text("你好呀[pause 0.8s]很高兴见到你", prosody_prep=True)
    assert "[pause 0.8s]" in keep


def test_prepare_moss_text_disabled_prosody_keeps_clean_text():
    raw = "(laugh) 哈哈……太逗了"
    out = mt.prepare_moss_text(raw, prosody_prep=False)
    assert "(laugh)" not in out
    assert "[pause" not in out
    assert "哈哈……太逗了" == out


def test_moss_tts_validation_errors():
    wav, err = mt.moss_tts({}, "你好")
    assert wav is None and "API Key" in err

    wav, err = mt.moss_tts({"moss_api_key": "sk-dummy"}, "你好")
    assert wav is None and "voice_id" in err

    wav, err = mt.moss_tts({"moss_api_key": "sk-dummy", "moss_voice_id": "v1"}, "   ")
    assert wav is None and "空" in err


def test_moss_tts_direct_wav_success(monkeypatch):
    valid_wav = _make_valid_wav()
    captured = {}

    def fake_post(url, *, headers, json_body, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = json_body
        captured["timeout"] = timeout
        return _FakeResp(200, content=valid_wav)

    monkeypatch.setattr(mt, "_http_post", fake_post)
    cfg = {
        "moss_api_key": "sk-secret-xyz",
        "moss_voice_id": "vid-123",
        "moss_model": "moss-tts-1.5-flash",
    }
    wav, err = mt.moss_tts(cfg, "(gentle) 你好……世界")
    assert err == ""
    assert wav == valid_wav
    assert captured["url"] == mt.DEFAULT_MOSS_URL
    assert captured["headers"]["Authorization"] == "Bearer sk-secret-xyz"
    assert captured["payload"]["response_format"] == "wav"
    assert captured["payload"]["delivery_method"] == "audio"
    assert captured["payload"]["voice_id"] == "vid-123"
    assert "(gentle)" not in captured["payload"]["input"]
    assert "[pause 0.5s]" in captured["payload"]["input"]


def test_moss_tts_url_fallback_download(monkeypatch):
    valid_wav = _make_valid_wav()
    monkeypatch.setattr(
        mt, "_http_post",
        lambda *a, **kw: _FakeResp(200, content=b"{}", json_data={"url": "https://cdn.moss.cn/a.wav"}),
    )
    monkeypatch.setattr(
        mt, "_http_get",
        lambda url, *, timeout: _FakeResp(200, content=valid_wav),
    )
    cfg = {"moss_api_key": "sk-dummy", "moss_voice_id": "vid-123"}
    wav, err = mt.moss_tts(cfg, "测试链接下载")
    assert err == ""
    assert wav == valid_wav


def test_moss_tts_http_error_and_timeout_hide_key(monkeypatch):
    secret = "sk-never-leak-this-key"
    monkeypatch.setattr(
        mt, "_http_post",
        lambda *a, **kw: _FakeResp(401, json_data={"error": {"message": "invalid api key"}}),
    )
    cfg = {"moss_api_key": secret, "moss_voice_id": "vid-123"}
    wav, err = mt.moss_tts(cfg, "你好")
    assert wav is None
    assert "401" in err
    assert secret not in err

    def raise_timeout(*a, **kw):
        raise requests.Timeout("timed out")

    monkeypatch.setattr(mt, "_http_post", raise_timeout)
    wav2, err2 = mt.moss_tts(cfg, "你好", timeout=12)
    assert wav2 is None
    assert "超时" in err2
    assert secret not in err2


def test_tts_engines_moss_two_tier_fallback(monkeypatch):
    fish_wav = _make_valid_wav(400)
    gpt_wav = _make_valid_wav(600)
    calls = []

    def fail_moss(cfg, text, **kw):
        calls.append("moss")
        return None, "MOSS HTTP 503"

    def ok_fish(cfg, text, **kw):
        calls.append("fish")
        return fish_wav, ""

    def fail_fish(cfg, text, **kw):
        calls.append("fish_fail")
        return None, "Fish HTTP 500"

    def ok_gpt(cfg, text, **kw):
        calls.append("gpt")
        return gpt_wav, ""

    monkeypatch.setattr(mt, "moss_tts", fail_moss)
    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", ok_fish)
    monkeypatch.setattr(te, "_fallback_gptsovits", ok_gpt)

    cfg = {
        "engine": "moss",
        "moss_api_key": "sk-m",
        "moss_voice_id": "v-m",
        "fish_api_key": "sk-f",
        "gpt_url": "http://127.0.0.1:9880",
        "tts_mastering": False,
        "tts_segmented_prosody": False,
    }
    # 第一轮：MOSS 失败 -> 一级降级 Fish 成功
    wav, err = te._synthesize_raw(cfg, "测试一级降级")
    assert err == "" and wav == fish_wav
    assert calls == ["moss", "fish"]
    assert te.last_fallback_engine == "fish"

    # 第二轮：MOSS 失败 + Fish 失败 -> 二级降级 GPT-SoVITS 成功，同时 MOSS 达到阈值触发熔断
    calls.clear()
    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", fail_fish)
    wav2, err2 = te._synthesize_raw(cfg, "测试二级降级")
    assert err2 == "" and wav2 == gpt_wav
    assert calls == ["moss", "fish_fail", "gpt"]
    assert te.last_fallback_engine == "yin1"
    assert mt.moss_circuit_open() is True

    # 第三轮：MOSS 已熔断 -> 直接跳过 MOSS，一级降级 Fish
    calls.clear()
    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", ok_fish)
    wav3, err3 = te._synthesize_raw(cfg, "测试熔断直走降级")
    assert err3 == "" and wav3 == fish_wav
    assert calls == ["fish"]


def test_config_migration_preserves_moss_fields():
    vd = default_config()["voice"]
    migrated = _migrate_voice_cfg(
        {
            "engine": "moss",
            "moss_url": "https://api.moss.cn/v1/audio/speech/",
            "moss_api_key": "  sk-test  ",
            "moss_model": "moss-tts-2.0-flash-preview",
            "moss_voice_id": "  vid-abc  ",
            "moss_prosody_prep": False,
        },
        vd,
    )
    assert migrated["engine"] == "moss"
    assert migrated["moss_url"] == "https://api.moss.cn/v1/audio/speech"
    assert migrated["moss_api_key"] == "sk-test"
    assert migrated["moss_model"] == "moss-tts-2.0-flash-preview"
    assert migrated["moss_voice_id"] == "vid-abc"
    assert migrated["moss_prosody_prep"] is False
