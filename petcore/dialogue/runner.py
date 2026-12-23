# -*- coding: utf-8 -*-
"""runner.py — Deep Dialogue V2 统一多步真闭环执行器（零 Qt）。

文字与通话同源，基于 `pydantic-ai` `agent.iter()`（默认 `max_steps=3`）：
  - 支持单轮链式工具调用（如查天气 -> 下雨则设明早 7 点提醒 -> 生成最终回复）；
  - 集成 `StreamTTSGate`：工具阶段清空预缓冲、禁发 TTS，语音态工具 >250ms 触发微反应垫音；
  - 支持 `UNIFIED_RUNNER=0` 一键回退旧执行逻辑。
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Sequence

from petcore.dialogue.stream_gate import StreamTTSGate
from petcore.dialogue.tools_registry import (
    TERMINAL_MEDIA_ACTIONS,
    DialogueToolDeps,
    ToolAction,
    register_dialogue_tools,
)
from petcore.timeouts import CHAT_STREAM

_log = logging.getLogger(__name__)


def is_unified_runner_enabled() -> bool:
    """是否启用 V2 统一多步 Runner（默认开启；UNIFIED_RUNNER=0 回退旧逻辑）。"""
    raw = str(os.environ.get("UNIFIED_RUNNER", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


@dataclass
class UnifiedTurnResult:
    """统一多步闭环执行结果。"""
    reply_text: str = ""
    actions: List[ToolAction] = field(default_factory=list)
    usage: Dict[str, int] = field(default_factory=dict)
    used_agent: bool = False
    fallback_reason: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    steps_used: int = 0
    mode: str = "text"
    ttft_ms: float = 0.0


def _extract_prompt_and_history(messages: Sequence[Dict[str, Any]]):
    system_parts: List[str] = []
    convo: List[tuple[str, str]] = []
    for m in messages or ():
        if not isinstance(m, dict):
            continue
        role = m.get("role") or ""
        content = m.get("content")
        if isinstance(content, list):
            return None
        text = str(content or "")
        if role == "system":
            if text.strip():
                system_parts.append(text.strip())
        elif role in ("user", "assistant"):
            convo.append((role, text))
    if not convo or convo[-1][0] != "user":
        return None
    user_text = convo[-1][1]
    if not user_text.strip():
        return None
    return "\n\n".join(system_parts), convo[:-1], user_text


def _build_pydantic_history(prior: Sequence[tuple[str, str]]) -> list:
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    out = []
    for role, text in prior:
        if role == "user":
            out.append(ModelRequest(parts=[UserPromptPart(content=text)]))
        elif role == "assistant":
            out.append(ModelResponse(parts=[TextPart(content=text)]))
    return out


def _usage_to_dict(usage_fn) -> Dict[str, int]:
    try:
        u = usage_fn() if callable(usage_fn) else usage_fn
        if u is None:
            return {}
        inp = int(getattr(u, "input_tokens", 0) or 0)
        out = int(getattr(u, "output_tokens", 0) or 0)
        cached = int(getattr(u, "cache_read_tokens", 0) or 0)
        return {
            "prompt_tokens": inp,
            "completion_tokens": out,
            "total_tokens": inp + out,
            "cached_tokens": cached,
        }
    except Exception:
        return {}


def build_unified_agent(model, system_prompt: str):
    """构建挂载 10 大排序工具的 pydantic-ai Agent。"""
    from pydantic_ai import Agent

    agent = Agent(
        model,
        deps_type=DialogueToolDeps,
        instructions=system_prompt or None,
    )
    register_dialogue_tools(agent)
    return agent


async def _stream_model_step(node, agent_run, gate, should_stop):
    """流式消费单个模型推理节点，区分 ToolCallPart 与最终 TextPart。"""
    from pydantic_ai.messages import (
        PartDeltaEvent,
        PartStartEvent,
        TextPart,
        TextPartDelta,
        ToolCallPart,
    )

    gate.begin_model_step()
    saw_tool_call = False
    async with node.stream(agent_run.ctx) as req_stream:
        async for event in req_stream:
            if should_stop and should_stop():
                return True, saw_tool_call
            if isinstance(event, PartStartEvent) and isinstance(event.part, ToolCallPart):
                saw_tool_call = True
                gate.on_tool_call_detected(getattr(event.part, "tool_name", ""))
                continue
            delta = ""
            if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                delta = event.part.content or ""
            elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                delta = event.delta.content_delta or ""
            if delta:
                gate.feed_text_delta(delta)
    return False, saw_tool_call


async def run_unified_turn_async(
    agent,
    user_text: str,
    prior: Sequence[tuple[str, str]],
    *,
    deps: DialogueToolDeps,
    model_settings: Dict[str, Any] | None = None,
    max_steps: int = 3,
    on_chunk: Callable[[str], None] | None = None,
    on_micro_reaction: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    filler_delay_ms: float = 250.0,
) -> UnifiedTurnResult:
    """在 `agent.iter()` 上执行最多 `max_steps` 步的真闭环对话。"""
    t0 = time.monotonic()
    ttft_ms = 0.0

    def _chunk_hook(delta: str):
        nonlocal ttft_ms
        if ttft_ms <= 0.0 and delta:
            ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
        if on_chunk is not None:
            on_chunk(delta)

    gate = StreamTTSGate(
        mode=deps.mode,
        on_chunk=_chunk_hook,
        on_micro_reaction=on_micro_reaction,
        filler_delay_ms=filler_delay_ms,
    )
    history = _build_pydantic_history(prior)
    steps_used = 0
    final_segments: List[str] = []

    try:
        async with agent.iter(
            user_text,
            deps=deps,
            message_history=history,
            model_settings=model_settings or None,
        ) as agent_run:
            async for node in agent_run:
                if should_stop and should_stop():
                    return UnifiedTurnResult(used_agent=True, mode=deps.mode, steps_used=steps_used)
                if agent.is_model_request_node(node):
                    steps_used += 1
                    stopped, saw_tool = await _stream_model_step(node, agent_run, gate, should_stop)
                    if stopped:
                        return UnifiedTurnResult(used_agent=True, mode=deps.mode, steps_used=steps_used)
                    if not saw_tool:
                        flushed = gate.commit_final_text()
                        if flushed:
                            final_segments.append(flushed)
                elif agent.is_call_tools_node(node):
                    gate.on_tool_exec_start()
                    try:
                        async with node.stream(agent_run.ctx) as tool_stream:
                            async for _ev in tool_stream:
                                pass
                    finally:
                        gate.on_tool_exec_end()
                    if any(a.kind in TERMINAL_MEDIA_ACTIONS for a in deps.actions):
                        return UnifiedTurnResult(
                            reply_text="",
                            actions=list(deps.actions),
                            usage=_usage_to_dict(agent_run.usage),
                            used_agent=True,
                            tool_calls=list(deps.tool_events),
                            steps_used=steps_used,
                            mode=deps.mode,
                            ttft_ms=ttft_ms,
                        )
                    if steps_used >= max(1, int(max_steps)):
                        break

            result = agent_run.result
            final_out = result.output if (result is not None and isinstance(result.output, str)) else ""
            reply_text = "".join(final_segments) if final_segments else final_out
            return UnifiedTurnResult(
                reply_text=reply_text,
                actions=list(deps.actions),
                usage=_usage_to_dict(agent_run.usage),
                used_agent=True,
                tool_calls=list(deps.tool_events),
                steps_used=steps_used,
                mode=deps.mode,
                ttft_ms=ttft_ms,
            )
    finally:
        gate.close()


def run_unified_turn(
    messages: Sequence[Dict[str, Any]],
    *,
    api_key: str = "",
    base_url: str = "",
    model_name: str = "",
    mode: str = "text",
    cfg: Dict[str, Any] | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    timeout: float | None = None,
    max_steps: int = 3,
    on_chunk: Callable[[str], None] | None = None,
    on_micro_reaction: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    model_override=None,
    deps_override: DialogueToolDeps | None = None,
    filler_delay_ms: float = 250.0,
) -> UnifiedTurnResult:
    """同步入口：执行统一多步真闭环对话（支持 model_override 与 deps_override 离线单测）。"""
    extracted = _extract_prompt_and_history(messages)
    if extracted is None:
        return UnifiedTurnResult(used_agent=False, fallback_reason="non_text_or_empty", mode=mode)
    system_prompt, prior, user_text = extracted

    emitted_any = False

    def _wrapped_chunk(delta: str):
        nonlocal emitted_any
        emitted_any = True
        if on_chunk is not None:
            on_chunk(delta)

    t_sec = CHAT_STREAM if timeout is None else float(timeout)
    try:
        if model_override is not None:
            model = model_override
        else:
            from pydantic_ai.models.openai import OpenAIChatModel
            from pydantic_ai.providers.openai import OpenAIProvider

            prov_kw: Dict[str, Any] = {"base_url": base_url, "api_key": api_key}
            try:
                import httpx
                prov_kw["http_client"] = httpx.AsyncClient(timeout=t_sec)
            except ImportError:
                pass
            model = OpenAIChatModel(model_name, provider=OpenAIProvider(**prov_kw))

        agent = build_unified_agent(model, system_prompt)
        deps = deps_override or DialogueToolDeps(
            user_text=user_text,
            history_texts=prior,
            mode=mode,
            cfg=dict(cfg or {}),
        )
        settings: Dict[str, Any] = {}
        if max_tokens:
            settings["max_tokens"] = max(int(max_tokens), 2048)
        if temperature is not None:
            settings["temperature"] = float(temperature)
        if top_p is not None:
            settings["top_p"] = float(top_p)

        return asyncio.run(
            run_unified_turn_async(
                agent,
                user_text,
                prior,
                deps=deps,
                model_settings=settings,
                max_steps=max_steps,
                on_chunk=_wrapped_chunk,
                on_micro_reaction=on_micro_reaction,
                should_stop=should_stop,
                filler_delay_ms=filler_delay_ms,
            )
        )
    except Exception as ex:
        if emitted_any:
            raise
        _log.warning("[DialogueV2] 统一 Runner 不可用，无缝回退: %s: %s", type(ex).__name__, ex)
        return UnifiedTurnResult(
            used_agent=False,
            fallback_reason=f"{type(ex).__name__}: {ex}",
            mode=mode,
        )
