# -*- coding: utf-8 -*-
"""CosyVoice 2/3 & IndexTTS 2/2.5 语境/语速可控引擎离线回归测试。"""
from types import SimpleNamespace

from petcore.voice import expressive, tts as pet_voice


def test_normalize_voice_cfg_accepts_cosyvoice_and_indextts():
    c1 = pet_voice.normalize_voice_cfg({
        "engine": "cosyvoice",
        "cosy_url": "https://api.siliconflow.cn/v1/audio/speech/",
        "cosy_api_key": "sk-test",
        "cosy_model": "FunAudioLLM/CosyVoice2-0.5B",
        "cosy_voice": "speech:my-voice:abc",
    })
    assert c1["engine"] == "cosyvoice"
    assert c1["cosy_url"] == "https://api.siliconflow.cn/v1/audio/speech"
    assert c1["cosy_voice"] == "speech:my-voice:abc"

    c2 = pet_voice.normalize_voice_cfg({
        "engine": "indextts",
        "indextts_url": "http://10.0.0.2:9883/",
        "indextts_ref_audio": "refs/my.wav",
        "indextts_emo_alpha": 1.5,
    })
    assert c2["engine"] == "indextts"
    assert c2["indextts_url"] == "http://10.0.0.2:9883"
    assert c2["indextts_emo_alpha"] == 1.2


def test_resolve_prosody_derives_speed_and_instruct_from_emotion():
    inst, sp, emo = expressive.resolve_prosody("从此山高路远", emotion="sad", base_speed=1.0)
    assert emo == "sad"
    assert sp == 0.88
    assert "放慢" in inst

    # 显式 instruct 和 speed 优先级高于默认推导
    inst2, sp2, _ = expressive.resolve_prosody(
        "从此山高路远", emotion="sad", instruct="轻声慢读带哽咽", speed=0.82,
    )
    assert inst2 == "轻声慢读带哽咽"
    assert sp2 == 0.82


def test_cosyvoice_tts_sends_instructions_and_speed(monkeypatch):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return SimpleNamespace(status_code=200, content=b"RIFF" + b"\x00" * 100)

    monkeypatch.setattr(expressive.requests, "post", fake_post)
    cfg = pet_voice.normalize_voice_cfg({
        "engine": "cosyvoice",
        "cosy_api_key": "sk-xxx",
        "cosy_voice": "speech:lisy:123",
    })
    wav, err = pet_voice.synthesize(
        cfg, "祝你平安，也祝你幸福", emotion="sad", instruct="语速放慢，温柔哽咽", speed=0.84,
    )
    assert err == ""
    assert wav and wav.startswith(b"RIFF")
    assert captured["json"]["instructions"] == "语速放慢，温柔哽咽"
    assert captured["json"]["speed"] == 0.84
    assert captured["json"]["voice"] == "speech:lisy:123"
    assert captured["headers"]["Authorization"] == "Bearer sk-xxx"


def test_indextts_tts_sends_emo_text_and_duration_factor(monkeypatch):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return SimpleNamespace(status_code=200, content=b"RIFF" + b"\x00" * 100)

    monkeypatch.setattr(expressive.requests, "post", fake_post)
    cfg = pet_voice.normalize_voice_cfg({
        "engine": "indextts",
        "indextts_url": "http://127.0.0.1:9883",
        "indextts_ref_audio": "lisy.wav",
        "indextts_emo_alpha": 0.9,
    })
    wav, err = pet_voice.synthesize(
        cfg, "人生路漫漫", emotion="sad", instruct="低沉缓慢带不舍", speed=0.86,
    )
    assert err == ""
    assert wav and wav.startswith(b"RIFF")
    assert captured["url"] == "http://127.0.0.1:9883/tts"
    assert captured["json"]["emo_text"] == "低沉缓慢带不舍"
    assert captured["json"]["use_emo_text"] is True
    assert captured["json"]["speed"] == 0.86
    assert captured["json"]["duration_factor"] == round(1.0 / 0.86, 2)
    assert captured["json"]["emo_alpha"] == 0.9
    assert captured["json"]["spk_audio_path"] == "lisy.wav"


def test_validate_config_preserves_indextts_and_cosyvoice_fields():
    """回归：启动时 migrate_and_validate 不得把 engine=indextts/cosyvoice 及其 URL/Key 抹回 edge。"""
    from petcore.config.validate import migrate_and_validate

    cfg, *_ = migrate_and_validate({
        "voice": {
            "enabled": True,
            "engine": "indextts",
            "indextts_url": "https://demo.trycloudflare.com/",
            "indextts_api_key": "dfy-secret",
            "indextts_emo_alpha": 0.9,
            "cosy_api_key": "sk-cosy",
        },
    })
    v = cfg["voice"]
    assert v["engine"] == "indextts"
    assert v["indextts_url"] == "https://demo.trycloudflare.com"
    assert v["indextts_api_key"] == "dfy-secret"
    assert v["indextts_emo_alpha"] == 0.9
    assert v["cosy_api_key"] == "sk-cosy"
