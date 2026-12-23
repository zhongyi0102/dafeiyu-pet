# -*- coding: utf-8 -*-
"""test_dialogue_v2_phase2.py — Deep Dialogue Engine V2 Phase 2 隔离单元测试。"""
from __future__ import annotations

import time
from types import SimpleNamespace

from petcore.dialogue.circuit_breaker import CircuitBreaker
from petcore.dialogue.runner import (
    build_unified_agent,
    is_unified_runner_enabled,
    run_unified_turn,
)
from petcore.dialogue.stream_gate import StreamTTSGate
from petcore.dialogue.tools_registry import (
    TOOL_NAMES,
    DialogueToolDeps,
    format_todos_programmatic,
    get_sorted_tool_schemas,
)
from petcore.dialogue.web_tools import (
    CITY_COORDS,
    clear_weather_cache,
    fetch_weather,
    fetch_web_search,
)


def test_circuit_breaker_trips_after_two_failures_and_recovers():
    now = [100.0]
    br = CircuitBreaker(failure_threshold=2, cooldown_sec=60.0, clock=lambda: now[0])
    assert br.is_open("open_meteo") is False
    assert br.record_failure("open_meteo") is False
    assert br.is_open("open_meteo") is False
    assert br.record_failure("open_meteo") is True
    assert br.is_open("open_meteo") is True
    payload = br.unavailable_payload("open_meteo", reason="timeout")
    assert payload["status"] == "network_unavailable"
    assert payload["retry_after_sec"] == 60.0

    now[0] += 61.0
    assert br.is_open("open_meteo") is False


def test_fetch_weather_open_meteo_cache_and_wttr_fallback():
    clear_weather_cache()
    assert len(CITY_COORDS) >= 50 and "重庆" in CITY_COORDS
    calls = []

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._data

    def fake_get_ok(url, timeout=None):
        calls.append(url)
        return _Resp({
            "current": {"temperature_2m": 18.5, "weather_code": 0, "wind_speed_10m": 6.2},
            "daily": {
                "time": ["2026-12-23", "2026-12-24"],
                "weather_code": [0, 61],
                "temperature_2m_min": [12.0, 11.0],
                "temperature_2m_max": [19.0, 16.0],
                "precipitation_probability_max": [10, 85],
            },
        })

    br = CircuitBreaker(failure_threshold=2, cooldown_sec=60.0)
    res1 = fetch_weather("重庆市", days=2, breaker=br, http_get=fake_get_ok)
    assert res1["status"] == "ok" and res1["source"] == "open_meteo"
    assert res1["daily"][1]["condition"] == "小雨"
    assert res1["daily"][1]["rain_prob"] == 85

    # 第二次命中内存缓存，不再发请求
    res2 = fetch_weather("重庆", days=2, breaker=br, http_get=fake_get_ok)
    assert res2.get("cached") is True and len(calls) == 1

    # Open-Meteo 失败自动降级 wttr.in
    clear_weather_cache()

    def fake_get_fallback(url, timeout=None):
        if "open-meteo" in url:
            raise RuntimeError("open-meteo down")
        return _Resp({
            "current_condition": [{"temp_C": "17", "lang_zh": [{"value": "多云"}], "windspeedKmph": "8"}],
            "weather": [{"date": "2026-12-23", "mintempC": "12", "maxtempC": "18", "hourly": [{"chanceofrain": "20", "lang_zh": [{"value": "多云"}]}]}],
        })

    res3 = fetch_weather("北京", days=1, breaker=br, http_get=fake_get_fallback)
    assert res3["status"] == "ok" and res3["source"] == "wttr"

    # 双源连续失败 -> 熔断返回 network_unavailable
    clear_weather_cache()
    br2 = CircuitBreaker(failure_threshold=2, cooldown_sec=60.0)

    def boom_get(url, timeout=None):
        raise RuntimeError("net down")

    r_fail = fetch_weather("上海", breaker=br2, http_get=boom_get)
    assert r_fail["status"] == "network_unavailable"


def test_fetch_web_search_tavily_and_bing_fallback(monkeypatch):
    class _Resp:
        def __init__(self, *, data=None, text=""):
            self._data = data
            self.text = text

        def raise_for_status(self):
            pass

        def json(self):
            return self._data

    # 1) 未配置 TAVILY_API_KEY -> 走 Bing RSS 轻检索且摘要 <= 600 字
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    rss_xml = (
        "<rss><channel>"
        "<item><title>重庆新闻</title><description><b>今天</b>有雨</description><link>https://a</link></item>"
        "</channel></rss>"
    )
    br = CircuitBreaker(failure_threshold=2, cooldown_sec=60.0)
    res_bing = fetch_web_search(
        "重庆天气新闻",
        breaker=br,
        http_get=lambda url, timeout=None, headers=None: _Resp(text=rss_xml),
    )
    assert res_bing["status"] == "ok" and res_bing["source"] == "bing_rss"
    assert "今天" in res_bing["summary"] and "<b>" not in res_bing["summary"]
    assert len(res_bing["summary"]) <= 600

    # 2) 配置 TAVILY_API_KEY -> 优先 Tavily
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    res_tav = fetch_web_search(
        "Python 3.13",
        breaker=br,
        http_post=lambda url, json=None, timeout=None: _Resp(data={
            "results": [{"title": "Py313", "content": "Free-threaded mode", "url": "https://py"}]
        }),
    )
    assert res_tav["status"] == "ok" and res_tav["source"] == "tavily"
    assert "Py313" in res_tav["summary"]


def test_tools_registry_sorted_ten_tools_and_programmatic_todos():
    assert len(TOOL_NAMES) == 13
    assert list(TOOL_NAMES) == sorted(TOOL_NAMES)
    schemas = get_sorted_tool_schemas()
    assert [s["name"] for s in schemas] == list(TOOL_NAMES)

    todo_text = format_todos_programmatic([
        {"time": "明天 07:00", "title": "带伞出门", "done": False},
        {"time": "今晚 21:00", "title": "喝水", "done": True},
    ])
    assert "不得修改时间与内容" in todo_text
    assert "明天 07:00 | 带伞出门 (待办)" in todo_text
    assert "今晚 21:00 | 喝水 (已完成)" in todo_text


def test_stream_tts_gate_drops_prebuffer_on_tool_and_triggers_voice_filler():
    emitted = []
    fillers = []
    gate = StreamTTSGate(
        mode="voice",
        on_chunk=emitted.append,
        on_micro_reaction=fillers.append,
        filler_delay_ms=30.0,
    )
    try:
        # 第 1 步：模型先吐了半截话然后调工具 -> 清空预缓冲、禁发 TTS
        gate.begin_model_step()
        gate.feed_text_delta("我先帮你查一下")
        gate.on_tool_call_detected("get_weather")
        assert emitted == []
        assert gate.dropped_prebuffer_count == 1

        # 工具执行超过 30ms -> 触发一次原声垫音
        gate.on_tool_exec_start("get_weather")
        time.sleep(0.06)
        gate.on_tool_exec_end()
        assert fillers == ["think"]

        # 第 2 步：最终回复确认放行
        gate.begin_model_step()
        gate.feed_text_delta("明天重庆有小雨，")
        gate.feed_text_delta("已帮你设好明早7点带伞提醒。")
        gate.commit_final_text()
        assert "".join(emitted) == "明天重庆有小雨，已帮你设好明早7点带伞提醒。"
    finally:
        gate.close()


def test_unified_runner_multistep_weather_then_reminder_closed_loop(monkeypatch):
    """验证单轮多步真闭环：查重庆明天天气 -> 发现下雨 -> 自动调用 set_reminder -> 最终回复。"""
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    step = [0]

    def fake_model(messages, info: AgentInfo):
        step[0] += 1
        if step[0] == 1:
            return ModelResponse(parts=[
                TextPart(content="我先查一下天气"),
                ToolCallPart(tool_name="get_weather", args={"city": "重庆", "days": 2}, tool_call_id="c1"),
            ])
        if step[0] == 2:
            return ModelResponse(parts=[
                ToolCallPart(tool_name="set_reminder", args={"request": "明早7点带伞"}, tool_call_id="c2"),
            ])
        return ModelResponse(parts=[
            TextPart(content="重庆明天有小雨，已经帮你设好明早7点带伞提醒啦。")
        ])

    async def fake_stream(messages, info: AgentInfo):
        resp = fake_model(messages, info)
        for p in resp.parts:
            if isinstance(p, TextPart):
                yield p.content
            elif isinstance(p, ToolCallPart):
                from pydantic_ai.models.function import DeltaToolCall, DeltaToolCalls
                yield DeltaToolCalls({0: DeltaToolCall(name=p.tool_name, json_args=p.args_as_json_str(), tool_call_id=p.tool_call_id)})

    # 确认 10 大工具均已按字典序挂载到 Agent
    m = FunctionModel(fake_model, stream_function=fake_stream)
    ag = build_unified_agent(m, "STATIC_SYS")
    assert list(ag._function_toolset.tools.keys()) == list(TOOL_NAMES)

    chunks = []
    deps = DialogueToolDeps(
        user_text="查重庆明天天气，下雨就设明早7点带伞提醒",
        mode="text",
        weather_fetcher=lambda city, days=2: {
            "status": "ok",
            "source": "open_meteo",
            "city": city,
            "daily": [{"date": "2026-12-23", "condition": "晴"}, {"date": "2026-12-24", "condition": "小雨", "rain_prob": 85}],
        },
    )
    res = run_unified_turn(
        [
            {"role": "system", "content": "STATIC_SYS"},
            {"role": "user", "content": "查重庆明天天气，下雨就设明早7点带伞提醒"},
        ],
        model_override=m,
        deps_override=deps,
        on_chunk=chunks.append,
        max_steps=3,
    )
    assert res.used_agent is True
    assert res.steps_used == 3
    assert [tc["name"] for tc in res.tool_calls] == ["get_weather", "set_reminder"]
    assert len(res.actions) == 1 and res.actions[0].kind == "set_reminder"
    assert "明早7点带伞" in res.actions[0].text
    # 工具调用前的预缓冲文本“我先查一下天气”绝不泄露到最终输出
    assert "我先查一下天气" not in "".join(chunks)
    assert "重庆明天有小雨" in res.reply_text

    monkeypatch.setenv("UNIFIED_RUNNER", "0")
    assert is_unified_runner_enabled() is False
    monkeypatch.setenv("UNIFIED_RUNNER", "1")
    assert is_unified_runner_enabled() is True


def test_call_mode_keeps_agent_enabled_with_voice_mode():
    """验证通话模式不再粗暴写死 enable_agent=False，而是传递 dialogue_mode='voice'。"""
    from petcore.chat.requests import ChatRequestDomain

    captured = {}

    class _FakeWorker:
        def __init__(self, *a, **kw):
            captured.update(kw)
            self.chunk = SimpleNamespace(connect=lambda fn: None)
            self.done = SimpleNamespace(connect=lambda fn: None)
            self.action_ready = SimpleNamespace(connect=lambda fn: None)
            self.failed = SimpleNamespace(connect=lambda fn: None)

        def start(self):
            pass

    class _DummyReq(ChatRequestDomain):
        def __init__(self):
            self.pet = SimpleNamespace(
                cfg={"agent_brain_enabled": True, "stream_output": True},
                _chat_cfg=lambda: ("http://example", "k", "m"),
                set_work_state=lambda s: None,
                _voice_coordinator=SimpleNamespace(
                    live_bridge=SimpleNamespace(play_micro_reaction=lambda cat="think": None)
                ),
            )
            self.call_engine = SimpleNamespace(active=True)
            self._turn_is_sing = False
            self._chat_runtime = {
                "ChatWorker": _FakeWorker,
                "MAX_TOKENS_DEFAULT": 1024,
            }

        def _pace_begin(self):
            pass

        def _set_usage_label(self, s):
            pass

        def _on_chunk(self, t):
            pass

        def _on_done(self, t, u):
            pass

        def _on_agent_action(self, r, a, u):
            pass

        def _on_failed(self, e):
            pass

    _DummyReq()._launch_chat_stream([{"role": "user", "content": "查重庆天气"}], "k")
    assert captured["enable_agent"] is True
    assert captured["dialogue_mode"] == "voice"
    assert callable(captured["on_micro_reaction"])
