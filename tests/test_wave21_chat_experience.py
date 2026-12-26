# -*- coding: utf-8 -*-
"""Wave 21 全链路聊天体验升级单测（本地混合记忆召回/429熔断/天气零阻塞/情景芯片/共情与跨会话余温）。"""
from __future__ import annotations

import io
import time
import urllib.error
from types import SimpleNamespace

from petcore.chat.im_rhythm import DELAY_MAX_SEC, DELAY_MIN_SEC, split_im_bubbles
from petcore.chat.prompt_builder import (
    _append_persona_drift_anchor,
    _prepare_system_and_weather,
)
from petcore.chat.quick_chips_bar import generate_followup_chips
from petcore.dialogue.empathy_bridge import (
    build_cross_session_warmth,
    build_empathy_guidance,
)
from petcore.memory import vector as MV
from petcore.memory.local_recall import local_hybrid_relevant
from petcore.memory.store import MemoryStore


def test_embed_circuit_trips_on_429_and_skips_http(monkeypatch):
    MV.reset_embed_circuit()
    calls = []

    def fake_post(base, key, model, texts):
        calls.append(texts)
        raise urllib.error.HTTPError(
            "https://example.com/embeddings", 429, "Too Many Requests", {}, io.BytesIO(b""),
        )

    monkeypatch.setattr(MV, "_post", fake_post)
    cfg = {"memory_embed_base": "https://example.com", "memory_embed_key": "sk-test"}

    out1 = MV.embed_texts(cfg, ["测试一"], use_cache=False)
    assert out1 == [None]
    assert len(calls) == 1
    assert MV.is_embed_circuit_open() is True

    # 熔断期内 0ms 跳过，不再调用 _post
    out2 = MV.embed_texts(cfg, ["测试二"], use_cache=False)
    assert out2 == [None]
    assert len(calls) == 1

    MV.reset_embed_circuit()
    assert MV.is_embed_circuit_open() is False


def test_local_hybrid_recall_matches_synonyms_and_bigrams(tmp_path):
    MV.reset_embed_circuit()
    items = [
        {"id": "m1", "text": "最近项目赶工特别疲惫，经常很晚才睡", "importance": 0.8},
        {"id": "m2", "text": "周末喜欢听林千钰的轻音乐", "importance": 0.6},
        {"id": "m3", "text": "已经作废的旧记录", "importance": 0.9, "superseded_by": "m1"},
    ]
    hits = local_hybrid_relevant(items, "今天加班好累啊", limit=3)
    assert hits and hits[0]["id"] == "m1"
    assert all(h["id"] != "m3" for h in hits)

    # MemoryStore.semantic_relevant 在远端熔断时仍靠本地混合召回命中
    store = MemoryStore(str(tmp_path / "mem.json"))
    store.items = list(items)
    MV.record_embed_failure(is_rate_limit=True)
    try:
        res = store.semantic_relevant("想听首好听的歌", {"memory_embed_base": "https://x", "memory_embed_key": "k"}, limit=3)
        assert any(m["id"] == "m2" for m in res)
    finally:
        MV.reset_embed_circuit()


def test_prepare_system_and_weather_does_not_block_on_slow_weather():
    class _SlowWeather:
        def refresh_blocking(self, city, timeout=5.0):
            time.sleep(2.0)
            return {"temp": "20", "fetched_at": time.time()}

    class _FakeMem:
        def system_content(self, sys_text, **kw):
            return sys_text + "\n[mem]"

    pet = SimpleNamespace(
        cfg={"context_inject": {"dynamic_env": True}, "city": "重庆"},
        _weather_service=_SlowWeather(),
        memory=_FakeMem(),
    )
    win = SimpleNamespace(
        pet=pet,
        _chat_runtime={"log": lambda *a, **k: None, "logging": SimpleNamespace(WARNING=30)},
        _current_user_query=lambda: "你好",
        _cfg_with_semantic=lambda: None,
        _digest_text=lambda: "",
    )
    t0 = time.monotonic()
    sys_c, weather = _prepare_system_and_weather(win, "STATIC_SYS", timeout_sec=1.5)
    dt = time.monotonic() - t0
    assert "STATIC_SYS" in sys_c
    assert dt < 0.6  # 绝不等待 2s 的慢天气刷新


def test_quick_chips_contextual_and_no_robotic_defaults():
    for sample in (
        "今天天气挺舒服的，你出门没",
        "哼，才没有一直等你呢",
        "刚忙完手头的活，你还在写代码呀？",
        "晚饭想吃点啥，要不要喝杯奶茶",
        "抱抱你，别太累啦早点歇会儿",
        "嗯，我也这么觉得。",
    ):
        chips = generate_followup_chips(sample)
        assert 1 <= len(chips) <= 3
        for bad in ("继续说说", "举个例子", "换个角度"):
            assert bad not in chips


def test_im_rhythm_compact_delays():
    text = "哼，才没有一直盯着屏幕等你呢！就是刚好路过顺便看看你在干嘛嘛，你今天忙完没呀？"
    parts = split_im_bubbles(text)
    assert len(parts) >= 2
    assert parts[0][1] == 0.0
    for _, delay in parts[1:]:
        assert DELAY_MIN_SEC <= delay <= DELAY_MAX_SEC


def test_empathy_and_cross_session_warmth_keep_system_prefix_intact():
    assert "哄" in build_empathy_guidance("今天好烦啊，项目又崩溃了")
    assert "累" in build_empathy_guidance("加班到现在好困")
    assert "高兴" in build_empathy_guidance("今天终于拿下了，太棒了！")
    assert build_empathy_guidance("明天周几") == ""

    sessions = [
        {"id": "growth_journal", "updated": "2026-12-26 12:00", "messages": [{"role": "assistant", "content": "日志"}]},
        {
            "id": "s_old",
            "updated": "2026-12-26 11:30",
            "messages": [
                {"role": "user", "content": "昨天在调大肥鱼的语音"},
                {"role": "assistant", "content": "调完听起来稳多啦"},
            ],
        },
        {"id": "s_new", "updated": "2026-12-26 12:10", "messages": [{"role": "user", "content": "早呀"}]},
    ]
    warmth = build_cross_session_warmth(sessions, "s_new", current_msg_count=1)
    assert "调完听起来稳多啦" in warmth
    # 已聊多轮不再重复注入新会话余温
    assert build_cross_session_warmth(sessions, "s_new", current_msg_count=4) == ""

    win = SimpleNamespace(sessions=sessions, current_id="s_new", pet=None, _chat_runtime={})
    msgs = [
        {"role": "system", "content": "STATIC_PREFIX_DO_NOT_TOUCH"},
        {"role": "user", "content": "今天加班好累呀"},
    ]
    _append_persona_drift_anchor(win, msgs)
    assert msgs[0]["content"] == "STATIC_PREFIX_DO_NOT_TOUCH"
    assert "情绪接住" in msgs[1]["content"]
    assert "近期余温" in msgs[1]["content"]
