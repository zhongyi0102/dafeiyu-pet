# -*- coding: utf-8 -*-
"""Wave 6 阶段 1 隔离单测：主动搭话后台实时轻润色器与主流程接线。"""

from __future__ import annotations

import logging
import threading
import time
from types import SimpleNamespace

from petcore.memory.field_feedback import FieldFeedbackStore
from petcore.proactive.companion_polish import (
    build_runtime_polish_callable,
    dispatch_companion_message,
    extract_preserve_facts,
)
from petcore.proactive.companion_tick import deliver_companion_item


def _isolate_env(monkeypatch, tmp_path, *, test_mode: bool = True) -> str:
    app_dir = str(tmp_path)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    if test_mode:
        monkeypatch.setenv("DFY_TEST_MODE", "1")
    else:
        monkeypatch.delenv("DFY_TEST_MODE", raising=False)
    return app_dir


class _DummyChipsBar:
    def __init__(self) -> None:
        self.received: list[list[str]] = []

    def set_chips(self, chips) -> None:
        self.received.append(list(chips))


class _DummyHost:
    def __init__(
        self,
        app_dir: str,
        *,
        test_mode: bool = True,
        polish_fn=None,
        call_chat_fn=None,
        creds: tuple[str, str, str] = ("", "", ""),
    ) -> None:
        self._creds = creds
        pro = SimpleNamespace(call_chat=call_chat_fn) if call_chat_fn is not None else None
        self._app_runtime = {
            "APP_DIR": app_dir,
            "TEST_MODE": test_mode,
            "PRO": pro,
            "logging": logging,
            "log": lambda *a, **kw: None,
        }
        self.cfg: dict[str, object] = {}
        self._pro_pending = None
        self._last_companion_cap = ""
        self.said: list[tuple[str, bool]] = []
        self.dispatched_to_main = 0
        self.chat_window = SimpleNamespace(quick_chips_bar=_DummyChipsBar())
        if polish_fn is not None:
            self._companion_polish_fn = polish_fn

    def _proactive_chat_ready(self) -> tuple[bool, str, str, str]:
        base, key, model = self._creds
        ok = bool(base and key and model)
        return ok, base, key, model

    def _dispatch_to_main(self, fn) -> None:
        self.dispatched_to_main += 1
        fn()

    def _on_proactive_say(self, line: str, welcome: bool) -> None:
        self.said.append((line, welcome))
        self._pro_pending = {
            "line": line,
            "info": {},
            "ts": time.time(),
            "welcome": welcome,
            "quick_options": [],
        }


def test_extract_preserve_facts_numbers_time_temp_and_todos():
    text = "今天有 3 项待办，18:30 开会，外面只有 14°C，还有 2 条提醒别忘了"
    facts = extract_preserve_facts(text, kind="morning_ritual")
    assert "3 项待办" in facts
    assert "18:30" in facts
    assert "14°C" in facts
    assert "2 条提醒" in facts
    assert extract_preserve_facts("") == ()


def test_build_runtime_polish_callable_guards_and_priority(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)

    # 1) TEST_MODE 下即使有完整凭据也返回 None
    host_test = _DummyHost(
        app_dir,
        test_mode=True,
        creds=("https://api.example.com/v1", "sk-secret123456", "gpt-test"),
        call_chat_fn=lambda *a, **kw: ("润色句", ""),
    )
    assert build_runtime_polish_callable(host_test) is None

    # 2) 显式 _companion_polish_fn 优先返回
    def _custom_fn(prompt: str, timeout: float) -> str:
        return f"custom:{timeout}"

    host_custom = _DummyHost(app_dir, test_mode=True, polish_fn=_custom_fn)
    assert build_runtime_polish_callable(host_custom) is _custom_fn

    # 3) 非 TEST_MODE 但无 key 时返回 None
    _isolate_env(monkeypatch, tmp_path, test_mode=False)
    host_no_key = _DummyHost(
        app_dir,
        test_mode=False,
        creds=("https://api.example.com/v1", "", "gpt-test"),
    )
    assert build_runtime_polish_callable(host_no_key) is None

    # 4) 非 TEST_MODE + 完整凭据 + mock call_chat 返回可用 callable
    calls: list[dict[str, object]] = []

    def _fake_call_chat(base, key, model, system, user, **kw):
        calls.append({"base": base, "model": model, "kw": kw, "user": user})
        return "先歇五分钟吧", ""

    host_live = _DummyHost(
        app_dir,
        test_mode=False,
        creds=("https://api.example.com/v1", "sk-secret123456", "gpt-test"),
        call_chat_fn=_fake_call_chat,
    )
    fn = build_runtime_polish_callable(host_live)
    assert callable(fn)
    assert fn("原句", 5.0) == "先歇五分钟吧"
    assert len(calls) == 1
    assert calls[0]["kw"]["timeout"] == 3.0
    assert calls[0]["kw"]["max_tokens"] == 100
    assert calls[0]["kw"]["temperature"] == 0.7


def test_dispatch_companion_message_async_nonblocking_and_delivers(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    delivered: list[str] = []
    done = threading.Event()

    def _slow_ok(prompt: str, timeout: float) -> str:
        time.sleep(0.08)
        return "18:30 了，手头那 3 项待办先挑个轻的收尾吧"

    host = _DummyHost(app_dir, test_mode=True, polish_fn=_slow_ok)

    def _deliver(msg: str) -> None:
        delivered.append(msg)
        done.set()

    t0 = time.monotonic()
    preview = dispatch_companion_message(
        host,
        "已经 18:30 了，还有 3 项待办没处理",
        cap_name="todo_nudge",
        deliver_fn=_deliver,
        async_mode=True,
        timeout_sec=1.0,
    )
    elapsed_call = time.monotonic() - t0
    assert preview == "已经 18:30 了，还有 3 项待办没处理"
    assert elapsed_call < 0.05  # 不阻塞调用线程

    assert done.wait(timeout=1.0) is True
    assert delivered == ["18:30 了，手头那 3 项待办先挑个轻的收尾吧"]
    assert host.dispatched_to_main == 1


def test_dispatch_companion_message_timeout_falls_back_fast(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    delivered: list[str] = []
    done = threading.Event()

    def _very_slow(_prompt: str, _timeout: float) -> str:
        time.sleep(1.5)
        return "迟到的回复"

    host = _DummyHost(app_dir, test_mode=True, polish_fn=_very_slow)

    def _deliver(msg: str) -> None:
        delivered.append(msg)
        done.set()

    t0 = time.monotonic()
    dispatch_companion_message(
        host,
        "忙半天了。，起来喝口水吧！！！",
        cap_name="rest_care",
        deliver_fn=_deliver,
        async_mode=True,
        timeout_sec=0.15,
    )
    assert done.wait(timeout=0.8) is True
    elapsed = time.monotonic() - t0
    assert elapsed < 0.7  # 秒退，绝不等完 1.5s
    assert delivered == ["忙半天了，起来喝口水吧！"]


def test_dispatch_companion_message_blocks_cliche_and_fact_tampering(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)

    # 1) 命中 AI 模板词：回退清洗后的本地活人短句
    delivered_cliche: list[str] = []
    host_cliche = _DummyHost(
        app_dir,
        test_mode=True,
        polish_fn=lambda _p, _t: "新的一天开始啦，祝你顺顺利利！",
    )
    res_cliche = dispatch_companion_message(
        host_cliche,
        "早呀，窗外刚亮，先喝口温水再开工",
        cap_name="morning_ritual",
        deliver_fn=delivered_cliche.append,
        async_mode=False,
    )
    assert res_cliche == "早呀，窗外刚亮，先喝口温水再开工"
    assert delivered_cliche == ["早呀，窗外刚亮，先喝口温水再开工"]

    # 2) 篡改待办数量：3 项待办 -> 2 项待办，被 preserve_facts 硬拦截回退
    delivered_tamper: list[str] = []
    host_tamper = _DummyHost(
        app_dir,
        test_mode=True,
        polish_fn=lambda _p, _t: "今天还有 2 项待办，先歇会再弄",
    )
    res_tamper = dispatch_companion_message(
        host_tamper,
        "今天还有 3 项待办，挑最急的先清掉吧",
        cap_name="todo_nudge",
        deliver_fn=delivered_tamper.append,
        async_mode=False,
    )
    assert res_tamper == "今天还有 3 项待办，挑最急的先清掉吧"
    assert delivered_tamper == ["今天还有 3 项待办，挑最急的先清掉吧"]


def test_deliver_companion_item_async_live_integration(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=False)
    done = threading.Event()

    def _fake_call_chat(base, key, model, system, user, **kw):
        time.sleep(0.05)
        return "外面 14°C 了，记得披件外套再去清那 3 项待办", ""

    host = _DummyHost(
        app_dir,
        test_mode=False,
        creds=("https://api.example.com/v1", "sk-livekey999999", "gpt-mini"),
        call_chat_fn=_fake_call_chat,
    )
    orig_dispatch = host._dispatch_to_main

    def _tracked_dispatch(fn) -> None:
        orig_dispatch(fn)
        done.set()

    host._dispatch_to_main = _tracked_dispatch

    ok = deliver_companion_item(
        host,
        {
            "capability": "morning_ritual",
            "message": "外面 14°C，今天有 3 项待办别忘了",
            "quick_options": ["看今日待办", "穿暖和啦"],
        },
    )
    assert ok is True
    assert done.wait(timeout=1.5) is True
    assert host.dispatched_to_main == 1
    assert host.said == [("外面 14°C 了，记得披件外套再去清那 3 项待办", True)]
    assert host._last_companion_cap == "morning_ritual"
    assert host.chat_window.quick_chips_bar.received[-1] == ["看今日待办", "穿暖和啦"]
    assert host._pro_pending["quick_options"] == ["看今日待办", "穿暖和啦"]

    events = FieldFeedbackStore(app_dir).load_events()
    assert any(
        ev.get("cap_name") == "morning_ritual" and ev.get("outcome") == "shown"
        for ev in events
    )


def test_dispatch_no_fallback_drops_when_llm_unavailable(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    delivered: list[str] = []
    host = _DummyHost(app_dir, test_mode=True)

    res = dispatch_companion_message(
        host,
        "「早呀」，先喝口水",
        cap_name="bored_check",
        deliver_fn=delivered.append,
        async_mode=False,
        fallback_on_fail=False,
    )
    assert res == ""
    assert delivered == []

    res2 = dispatch_companion_message(
        host,
        "「早呀」，先喝口水",
        cap_name="bored_check",
        deliver_fn=delivered.append,
        async_mode=True,
        fallback_on_fail=False,
    )
    assert res2 == ""
    assert delivered == []


def test_dispatch_fallback_strips_book_quotes(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    delivered: list[str] = []
    host = _DummyHost(app_dir, test_mode=True)

    res = dispatch_companion_message(
        host,
        "「早安呀」，今天也要加油",
        cap_name="morning_ritual",
        deliver_fn=delivered.append,
        async_mode=False,
        fallback_on_fail=True,
    )
    assert "「" not in res and "」" not in res
    assert delivered == [res]


def test_dispatch_context_hints_includes_oral_requirement(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    prompts: list[str] = []

    def _polish(prompt: str, _timeout: float) -> str:
        prompts.append(prompt)
        return "先歇一会儿吧，别硬撑"

    host = _DummyHost(app_dir, test_mode=True, polish_fn=_polish)
    res = dispatch_companion_message(
        host,
        "忙半天了，起来歇会儿",
        cap_name="rest_care",
        deliver_fn=lambda _m: None,
        async_mode=False,
        fallback_on_fail=False,
    )
    assert res == "先歇一会儿吧，别硬撑"
    assert prompts and "自然口语" in prompts[0]


def test_dispatch_async_timeout_no_fallback_silent_drop(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    delivered: list[str] = []

    def _very_slow(_prompt: str, _timeout: float) -> str:
        time.sleep(0.6)
        return "迟到的回复"

    host = _DummyHost(app_dir, test_mode=True, polish_fn=_very_slow)
    dispatch_companion_message(
        host,
        "「忙半天了」，喝口水吧",
        cap_name="rest_care",
        deliver_fn=delivered.append,
        async_mode=True,
        timeout_sec=0.1,
        fallback_on_fail=False,
    )
    time.sleep(0.35)
    assert delivered == []


def test_deliver_companion_item_ritual_vs_casual_boundary(monkeypatch, tmp_path):
    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)
    host = _DummyHost(app_dir, test_mode=True)
    fired: list[str] = []
    host._care = SimpleNamespace(used_today=lambda _k: 0, mark_fired=fired.append)

    # 随缘搭话无 LLM → 静默放弃，不播报也不记冷却
    assert deliver_companion_item(
        host, {"capability": "bored_check", "message": "在忙吗"}
    ) is False
    assert host.said == []
    assert fired == []

    # 定时仪式允许兜底送达，不占随缘冷却
    assert deliver_companion_item(
        host, {"capability": "time_capsule", "message": "去年的今天你在写代码"}
    ) is True
    assert host.said == [("去年的今天你在写代码", False)]
    assert fired == []

    # 随缘搭话 LLM 成功润色 → 播报并同步全局冷却
    host._companion_polish_fn = lambda _p, _t: "刚忙完吗，歇一会儿吧"
    assert deliver_companion_item(
        host, {"capability": "bored_check", "message": "刚忙完吗，要不要歇会儿"}
    ) is True
    assert host.said[-1] == ("刚忙完吗，歇一会儿吧", False)
    assert fired == ["chat"]


def test_tick_core_shared_gate_blocks_casual_but_allows_ritual(monkeypatch, tmp_path):
    from petcore.proactive import companion_tick as ct

    app_dir = _isolate_env(monkeypatch, tmp_path, test_mode=True)

    class _St:
        def __init__(self, awaiting: bool) -> None:
            self.used = 0
            self.ignored_streak = 0
            self._awaiting = awaiting

        def roll_day(self) -> None:
            pass

        def awaiting_reply(self, max_unanswered=None) -> bool:
            return self._awaiting

    class _Bridge:
        def __init__(self, items, accept_kw: bool = True) -> None:
            self.items = items
            self.accept_kw = accept_kw
            self.calls: list[dict] = []

        def evaluate_proactive_tick(self, signals, **kw):
            if kw and not self.accept_kw:
                raise TypeError("unexpected keyword")
            self.calls.append(kw)
            return list(self.items)

    said: list[tuple[str, bool]] = []
    host = _DummyHost(app_dir, test_mode=True)
    host._on_proactive_say = lambda line, welcome: said.append((line, welcome))
    host._in_dnd = lambda: False
    host._app_runtime["time"] = time
    host._pro_state = _St(awaiting=True)

    bridge = _Bridge([{"capability": "morning_ritual", "message": "早呀，新的一天"}])
    host._companion_bridge = bridge
    assert ct._tick_core(host, {}, 30.0, {}) is True
    assert bridge.calls[-1].get("allowed_capabilities") == ct._RITUAL_CAPABILITIES
    assert said[-1][0] == "早呀，新的一天"

    # 旧签名 TypeError 兼容：无参评估后仅保留仪式项
    bridge_old = _Bridge([
        {"capability": "bored_check", "message": "在忙吗"},
        {"capability": "time_capsule", "message": "那年今日"},
    ], accept_kw=False)
    host._companion_bridge = bridge_old
    assert ct._tick_core(host, {}, 30.0, {}) is True
    assert said[-1][0] == "那年今日"

    # 随缘闸门放行时正常评估全部能力（随缘搭话需 LLM 成功才播报）
    host._pro_state = _St(awaiting=False)
    host._companion_polish_fn = lambda _p, _t: "在忙吗，说句话呗"
    bridge_open = _Bridge([{"capability": "bored_check", "message": "在忙吗"}])
    host._companion_bridge = bridge_open
    assert ct._tick_core(host, {}, 30.0, {}) is True
    assert bridge_open.calls[-1] == {}
    assert said[-1][0] == "在忙吗，说句话呗"
