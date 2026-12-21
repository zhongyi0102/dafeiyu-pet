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


def test_plan_prosody_segments_multi_sentence_and_verbatim_guard():
    passage = (
        "是的，亲爱的先生，我知天高任鸟飞，也知话说三遍淡如水。"
        "从此便是人生南北多歧路，君向潇湘我向秦。"
        "只是这一生冗长，一想到再难与你相逢，难免哽咽。"
        "好吧，我祝你平安，也祝你幸福。"
    )
    segs = expressive.plan_prosody_segments(passage, emotion="gentle")
    assert len(segs) == 4
    assert segs[0]["emotion"] == "gentle"
    assert segs[1]["emotion"] == "sad"
    assert segs[2]["emotion"] == "sad"
    assert segs[3]["emotion"] == "gentle"
    assert all(0.86 <= s["speed"] <= 1.10 for s in segs)
    assert all(s["pause_ms"] >= 200 for s in segs[:-1])
    assert segs[-1]["pause_ms"] == 0

    # LLM 若擅自删改原文，必须自动回退为保真自动切句
    bad_llm_segs = [{"text": "哈哈别难过啦", "emotion": "happy"}, {"text": "晚安", "emotion": "gentle"}]
    safe = expressive.plan_prosody_segments(passage, emotion="gentle", segments=bad_llm_segs)
    assert len(safe) == 4
    assert "亲爱的先生" in safe[0]["text"]

    # 单短句返回空列表，走轻量单句通道
    assert expressive.plan_prosody_segments("今天天气真好。") == []


def test_gptsovits_tts_forwards_segments_payload(monkeypatch):
    import requests
    captured = {}

    class FakeSession:
        trust_env = True

        def post(self, url, json=None, timeout=None):
            captured["url"] = url
            captured["json"] = json
            return SimpleNamespace(status_code=200, content=b"RIFF" + b"\x00" * 120)

    monkeypatch.setattr(requests, "Session", FakeSession)
    segs = [
        {"text": "从此山高路远。", "emotion": "sad", "speed": 0.91, "pause_ms": 480},
        {"text": "我祝你平安。", "emotion": "gentle", "speed": 0.92, "pause_ms": 0},
    ]
    cfg = pet_voice.normalize_voice_cfg({"engine": "yin1", "gpt_url": "http://127.0.0.1:9882"})
    wav, err = pet_voice.synthesize(cfg, "从此山高路远。我祝你平安。", emotion="sad", segments=segs)
    assert err == ""
    assert wav and wav.startswith(b"RIFF")
    assert captured["url"] == "http://127.0.0.1:9882/tts"
    assert captured["json"]["segments"] == segs


def test_minimax_tts_pcm_to_wav_and_config_validate(monkeypatch):
    from petcore.config.validate import migrate_and_validate

    captured = {}
    pcm_hex = (b"\x00\x00" * 160).hex()

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"base_resp": {"status_code": 0, "status_msg": "success"}, "data": {"audio": pcm_hex}},
        )

    monkeypatch.setattr(expressive.requests, "post", fake_post)
    cfg_raw = {
        "voice": {
            "enabled": True,
            "engine": "minimax",
            "minimax_url": "https://api.minimaxi.com/",
            "minimax_api_key": "sk-mm-test",
            "minimax_group_id": "123456",
            "minimax_model": "speech-2.8-hd",
            "minimax_voice_id": "lisy_pet_v1",
        },
    }
    migrated, *_ = migrate_and_validate(cfg_raw)
    v = migrated["voice"]
    assert v["engine"] == "minimax"
    assert v["minimax_url"] == "https://api.minimaxi.com"
    assert v["minimax_voice_id"] == "lisy_pet_v1"

    wav, err = pet_voice.synthesize(v, "祝你平安，也祝你幸福。", emotion="sad", speed=0.90)
    assert err == ""
    assert wav and wav.startswith(b"RIFF")
    assert captured["url"] == "https://api.minimaxi.com/v1/t2a_v2?GroupId=123456"
    assert captured["json"]["model"] == "speech-2.8-hd"
    assert captured["json"]["voice_setting"]["voice_id"] == "lisy_pet_v1"
    assert captured["json"]["voice_setting"]["emotion"] == "sad"
    assert captured["json"]["voice_setting"]["speed"] == 0.90
    assert captured["headers"]["Authorization"] == "Bearer sk-mm-test"
