# -*- coding: utf-8 -*-
"""test_voice_fallback_stability.py — 阶段 B 单测：Fish 熔断、超时上限与本地 GPT-SoVITS 懒启动兜底。"""
from __future__ import annotations

import logging

import pytest

from petcore.voice import tts, tts_engines, tts_proc


@pytest.fixture(autouse=True)
def _clean_circuit():
    tts_engines.reset_fish_circuit()
    yield
    tts_engines.reset_fish_circuit()


def _fake_wav() -> bytes:
    return b"RIFF" + b"\x00" * 160


def test_fish_fallback_never_lazy_starts_local_gptsovits(monkeypatch, caplog):
    """Fish 降级调用 _fallback_gptsovits 必须传 allow_lazy_start=False：连接失败也不触发懒启动。"""
    calls = {"gpt": 0, "start": 0, "lazy": 0, "allow": []}

    def fake_fish(cfg, text, **kwargs):
        assert kwargs["timeout"] <= tts_engines.FISH_TIMEOUT_MAX
        return None, "HTTP 429 rate limit sk-secret-should-not-log"

    def fake_gpt(url, text, **kwargs):
        calls["gpt"] += 1
        assert kwargs["timeout"] <= tts_engines.GPT_TIMEOUT_MAX
        return None, "ConnectionError: [WinError 10061] refused"

    def fake_lazy(url, cfg=None):
        calls["lazy"] += 1
        return False, 0.0

    def fake_start(url, wait=60):
        calls["start"] += 1
        return True, "GPT-SoVITS 服务已启动（模型已就绪）"

    real_fallback = tts_engines._fallback_gptsovits

    def spy_fallback(*args, **kwargs):
        calls["allow"].append(kwargs.get("allow_lazy_start", True))
        return real_fallback(*args, **kwargs)

    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", fake_fish)
    monkeypatch.setattr(tts_engines, "gptsovits_tts", fake_gpt)
    monkeypatch.setattr(tts_engines, "_fallback_gptsovits", spy_fallback)
    monkeypatch.setattr(tts_engines, "_ensure_gpt_server_lazy", fake_lazy)
    monkeypatch.setattr(tts_proc, "is_server_running", lambda *a, **k: False)
    monkeypatch.setattr(tts_proc, "start_gpt_server", fake_start)

    cfg = {
        "engine": "fish",
        "gpt_url": "http://127.0.0.1:9882",
        "timeout": 120,
        "tts_mastering": False,
        "tts_segmented_prosody": False,
    }
    with caplog.at_level(logging.INFO, logger="dafeiyu"):
        wav, err = tts.synthesize(cfg, "[sigh] 晚安呀", emotion="gentle")

    assert wav is None and err
    assert calls["allow"] == [False]
    assert calls["lazy"] == 0
    assert calls["start"] == 0
    assert calls["gpt"] == 1
    # 日志以 [语音] 开头，包含引擎名和耗时，且绝不泄露上游错误/密钥
    msgs = [r.getMessage() for r in caplog.records if "[语音]" in r.getMessage()]
    assert any("Fish" in m and "GPT-SoVITS" in m and "s)" in m for m in msgs)
    assert all("sk-secret-should-not-log" not in m for m in msgs)


def test_yin1_fallback_still_lazy_starts_local_gptsovits(monkeypatch):
    """yin1 主引擎仍允许懒启动本地 GPT-SoVITS 并重试成功。"""
    calls = {"gpt": 0, "start": 0}

    def fake_gpt(url, text, **kwargs):
        calls["gpt"] += 1
        if calls["gpt"] == 1:
            return None, "ConnectionError: [WinError 10061] refused"
        return _fake_wav(), ""

    def fake_start(url, wait=60):
        calls["start"] += 1
        return True, "GPT-SoVITS 服务已启动（模型已就绪）"

    monkeypatch.setattr(tts_engines, "gptsovits_tts", fake_gpt)
    monkeypatch.setattr(tts_proc, "is_server_running", lambda *a, **k: False)
    monkeypatch.setattr(tts_proc, "start_gpt_server", fake_start)

    cfg = {
        "engine": "yin1",
        "gpt_url": "http://127.0.0.1:9882",
        "tts_mastering": False,
        "tts_segmented_prosody": False,
    }
    wav, err = tts.synthesize(cfg, "晚安呀", emotion="gentle")

    assert err == "" and wav == _fake_wav()
    assert calls["start"] == 1
    assert calls["gpt"] == 2


def test_fish_circuit_breaker_skips_fish_during_cooldown_and_recovers(monkeypatch):
    """Fish 连续失败达到阈值后进入熔断冷却，冷却期内直走 GPT-SoVITS；冷却后可恢复。"""
    now = [1000.0]
    counts = {"fish": 0, "gpt": 0}
    fish_should_ok = [False]

    monkeypatch.setattr(tts_engines.time, "monotonic", lambda: now[0])
    monkeypatch.setenv("DFY_FISH_CB_THRESHOLD", "2")
    monkeypatch.setenv("DFY_FISH_CB_COOLDOWN", "60")

    def fake_fish(cfg, text, **kwargs):
        counts["fish"] += 1
        if fish_should_ok[0]:
            return _fake_wav(), ""
        return None, "timeout"

    def fake_gpt(url, text, **kwargs):
        counts["gpt"] += 1
        return _fake_wav(), ""

    monkeypatch.setattr("petcore.voice.fish_tts.fish_tts", fake_fish)
    monkeypatch.setattr(tts_engines, "gptsovits_tts", fake_gpt)

    cfg = {
        "engine": "fish",
        "gpt_url": "http://127.0.0.1:9882",
        "timeout": 120,
        "tts_mastering": False,
        "tts_segmented_prosody": False,
    }

    # 第 1、2 次失败触发熔断
    assert tts.synthesize(cfg, "第一句")[1] == ""
    assert not tts_engines.fish_circuit_open(now[0])
    assert tts.synthesize(cfg, "第二句")[1] == ""
    assert tts_engines.fish_circuit_open(now[0])
    assert counts["fish"] == 2 and counts["gpt"] == 2

    # 冷却期内第 3 次不再请求 Fish，直走 GPT-SoVITS
    now[0] += 10.0
    assert tts.synthesize(cfg, "第三句")[1] == ""
    assert counts["fish"] == 2 and counts["gpt"] == 3

    # 超过冷却期后恢复探测 Fish，成功后关闭熔断
    now[0] += 65.0
    fish_should_ok[0] = True
    assert tts.synthesize(cfg, "第四句")[1] == ""
    assert counts["fish"] == 3 and counts["gpt"] == 3
    assert not tts_engines.fish_circuit_open(now[0])


def test_start_gpt_server_respects_wait_deadline(monkeypatch):
    """start_gpt_server 的启动与加载等待受单一 wait 上限约束。"""
    clock = [0.0]

    def fake_sleep(sec):
        clock[0] += sec

    monkeypatch.setattr(tts_proc.time, "time", lambda: clock[0])
    monkeypatch.setattr(tts_proc.time, "sleep", fake_sleep)
    monkeypatch.setattr(tts_proc, "is_server_running", lambda *a, **k: False)
    monkeypatch.setattr(tts_proc, "_port_busy", lambda *a, **k: False)
    monkeypatch.setattr(tts_proc, "_spawn_service_process", lambda *a, **k: (True, ""))
    monkeypatch.setattr(tts_proc.os.path, "exists", lambda _p: True)

    ok, _msg = tts_proc.start_gpt_server("http://127.0.0.1:9882", wait=12)
    assert ok is False
    assert clock[0] <= 15.0


def test_validate_cleans_stale_indextts_tunnel_when_not_using_indextts():
    """非 indextts 主引擎时，自动清理失效的 trycloudflare 隧道与 Colab Drive 路径。"""
    from petcore.config.validate import migrate_and_validate

    cfg, changed, _issues = migrate_and_validate({
        "voice": {
            "enabled": True,
            "engine": "fish",
            "indextts_url": "https://dead-tunnel.trycloudflare.com",
            "indextts_ref_audio": "/content/drive/MyDrive/dafeiyu_indextts25/lisy_ref8s.wav",
        },
    })
    assert changed is True
    assert cfg["voice"]["indextts_url"] == ""
    assert cfg["voice"]["indextts_ref_audio"] == ""
