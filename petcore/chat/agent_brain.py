# -*- coding: utf-8 -*-
"""agent_brain.py — 基于 pydantic-ai 的统一语义意图理解与工具行动大脑（零 Qt）。

第一阶段内置工具：
  - read_aloud: 识别「原样朗读 / 念出来 / 复述」指令，优先从用户原文保真提取正文，
    直接交本地 TTS 合成语音条，避免模型擅自改写或当作普通聊天评论。

失败与降级策略：
  - 若上游模型/中转站不支持 OpenAI tools、网络异常或当前消息含多模态图片，
    在未向界面输出任何流式片段前返回 used_agent=False，由 ChatWorker 无缝回退原有链路。
"""
import asyncio
from dataclasses import dataclass, field
import logging
import re
from typing import Callable

from petcore.consts import log

_VALID_EMOTIONS = frozenset({
    "", "happy", "sad", "angry", "gentle", "shy", "sleepy", "excited", "neutral",
})

# 用于从「<正文>。读这段话」或「帮我念一下：<正文>」中剥离首尾指令词，保留 100% 原文
_SUFFIX_CMD_RE = re.compile(
    r"[\s，,。\.！!？?；;：:]*("
    r"(?:请|麻烦|帮我|给我|你)?(?:原样|完整|完整地|一字不差地?)?"
    r"(?:用[^\n，。！？]{1,10}(?:语气|声音|语调))?"
    r"(?:读|念|朗读|复述)(?:一下|一遍|出来|给我听|这段话|上面这段话|这句|这句话|这段)?"
    r"(?:吧|呀|啊|哦|呢|好吗|好不好|行吗)?"
    r")[\s。\.！!？?]*$"
)
_PREFIX_CMD_RE = re.compile(
    r"^[\s]*(?:请|麻烦|帮我|给我|你)?(?:原样|完整|完整地|一字不差地?)?"
    r"(?:用[^\n，。！？]{1,10}(?:语气|声音|语调))?"
    r"(?:帮我|给我)?(?:读|念|朗读|复述)(?:一下|一遍|出来|给我听)?"
    r"(?:下面|以下|这段话|这句话|这段|这句)?"
    r"[\s：:，,]+",
)


@dataclass
class AgentAction:
    """本轮由 Agent 工具触发的确定性客户端行动。"""
    kind: str
    text: str = ""
    emotion: str = ""
    reply_prefix: str = ""

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "text": self.text,
            "emotion": self.emotion,
            "reply_prefix": self.reply_prefix,
        }


@dataclass
class AgentTurnResult:
    """一次 Agent 对话轮次的完整结果。"""
    reply_text: str = ""
    actions: list[AgentAction] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    used_agent: bool = False
    fallback_reason: str = ""


@dataclass
class _TurnDeps:
    user_text: str
    history_texts: list[tuple[str, str]]
    actions: list[AgentAction] = field(default_factory=list)


def strip_read_instruction(user_text: str) -> str:
    """尝试从用户当前消息剥离首尾朗读指令词，提取待朗读正文。"""
    raw = (user_text or "").strip()
    if not raw:
        return ""
    body = _SUFFIX_CMD_RE.sub("", raw).strip()
    if body and body != raw:
        return body.strip("「」『』“”\"'")
    body2 = _PREFIX_CMD_RE.sub("", raw).strip()
    if body2 and body2 != raw:
        return body2.strip("「」『』“”\"'")
    return ""


def _pick_previous_text(history_texts: list[tuple[str, str]]) -> str:
    for _role, content in reversed(history_texts):
        s = (content or "").strip()
        if s:
            return s
    return ""


def resolve_read_aloud_text(
    source: str,
    model_text: str,
    user_text: str,
    history_texts: list[tuple[str, str]],
) -> str:
    """解析最终要送进 TTS 的朗读原文，防止模型改字或漏字。"""
    src = (source or "current_user_message").strip().lower()
    mt = (model_text or "").strip()
    if src == "current_user_message":
        stripped = strip_read_instruction(user_text)
        if len(stripped) >= 2:
            # 若模型未指定更短的子句，优先用剥离指令后的用户原文，保证一字不差
            if not mt or mt in stripped or stripped in mt or len(mt) >= len(stripped) * 0.6:
                return stripped
        return mt or stripped or (user_text or "").strip()
    if src == "previous_message":
        return mt or _pick_previous_text(history_texts)
    return mt or strip_read_instruction(user_text) or (user_text or "").strip()


def normalize_emotion(emotion: str) -> str:
    e = (emotion or "").strip().lower()
    return e if e in _VALID_EMOTIONS else ""


def extract_prompt_and_history(messages: list[dict]):
    """将 OpenAI 格式 messages 拆分为 (system_prompt, history_messages, current_user_text, history_texts)。

    若最后一条消息不是纯文本（例如包含多模态图片列表），返回 None 表示应走原有链路。
    """
    if not messages:
        return None
    sys_parts = []
    conv = []
    for m in messages:
        role = str(m.get("role") or "")
        content = m.get("content")
        if role == "system":
            if isinstance(content, str) and content.strip():
                sys_parts.append(content)
            continue
        if not isinstance(content, str):
            return None
        conv.append((role, content))
    if not conv or conv[-1][0] != "user":
        return None
    user_text = conv[-1][1]
    prior = conv[:-1]
    return "\n\n".join(sys_parts), prior, user_text


def _build_pydantic_history(prior: list[tuple[str, str]]):
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    out = []
    for role, text in prior:
        if role == "user":
            out.append(ModelRequest(parts=[UserPromptPart(content=text)]))
        elif role == "assistant":
            out.append(ModelResponse(parts=[TextPart(content=text)]))
    return out


def _usage_to_dict(run_usage) -> dict:
    if run_usage is None:
        return {}
    inp = getattr(run_usage, "input_tokens", None) or getattr(run_usage, "request_tokens", None) or 0
    out = getattr(run_usage, "output_tokens", None) or getattr(run_usage, "response_tokens", None) or 0
    tot = getattr(run_usage, "total_tokens", None) or (inp + out)
    if not (inp or out or tot):
        return {}
    return {"prompt_tokens": int(inp), "completion_tokens": int(out), "total_tokens": int(tot)}


def build_chat_agent(model, system_prompt: str):
    """构建挂载桌宠工具的 pydantic-ai Agent（保持原有 system prompt 前缀稳定）。"""
    from pydantic_ai import Agent, RunContext

    agent = Agent(
        model,
        deps_type=_TurnDeps,
        instructions=system_prompt or None,
    )

    @agent.tool
    def read_aloud(
        ctx: RunContext[_TurnDeps],
        source: str = "current_user_message",
        text: str = "",
        emotion: str = "",
        reply_prefix: str = "",
    ) -> str:
        """当用户明确要求朗读、念出来、复述或用语音读出某段文字时调用此工具（例如「读这段话」「帮我念一下：xxx」「把刚才那句再读一遍」「用伤感语气读出来」）。
        如果用户只是闲聊提到“我在读一本书”等，绝不要调用此工具。

        Args:
            source: 原文来源："current_user_message"（朗读用户当前消息里的正文）、"previous_message"（朗读上一条对话内容）、"custom"（朗读指定文本）。
            text: 需要朗读的精确文本；当 source="current_user_message" 且朗读整段正文时可留空，程序会自动原样截取以防漏字。
            emotion: 可选情绪标签，仅限 happy/sad/angry/gentle/shy/sleepy/excited/neutral 或空字符串。
            reply_prefix: 仅当用户同时要求先给一句简短回应再朗读时填写，否则保持空字符串。
        """
        final_text = resolve_read_aloud_text(
            source, text, ctx.deps.user_text, ctx.deps.history_texts,
        )
        if not final_text:
            return "未找到可朗读的文本，请直接回复用户。"
        ctx.deps.actions.append(AgentAction(
            kind="read_aloud",
            text=final_text,
            emotion=normalize_emotion(emotion),
            reply_prefix=(reply_prefix or "").strip(),
        ))
        return (
            f"已安排原样朗读（共{len(final_text)}字）。"
            "请直接结束本轮，不要重复朗读正文；除非用户额外要求评论，否则只返回空字符串。"
        )

    return agent


async def _run_agent_turn_async(
    agent,
    user_text: str,
    prior: list[tuple[str, str]],
    model_settings: dict,
    on_chunk: Callable[[str], None] | None,
    should_stop: Callable[[], bool] | None,
) -> AgentTurnResult:
    from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

    deps = _TurnDeps(user_text=user_text, history_texts=prior)
    history = _build_pydantic_history(prior)
    streamed = []

    async with agent.iter(
        user_text,
        deps=deps,
        message_history=history,
        model_settings=model_settings or None,
    ) as agent_run:
        async for node in agent_run:
            if should_stop and should_stop():
                return AgentTurnResult(used_agent=True)
            if agent.is_model_request_node(node):
                async with node.stream(agent_run.ctx) as req_stream:
                    async for event in req_stream:
                        if should_stop and should_stop():
                            return AgentTurnResult(used_agent=True)
                        if deps.actions:
                            continue
                        delta = ""
                        if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                            delta = event.part.content or ""
                        elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                            delta = event.delta.content_delta or ""
                        if delta:
                            streamed.append(delta)
                            if on_chunk is not None:
                                on_chunk(delta)
            elif agent.is_call_tools_node(node):
                # 执行工具调用；若已产生客户端确定性行动（如 read_aloud），
                # 立刻短路结束，无需再发第二次 LLM 请求，省时省 token 且避免空回复校验报错。
                async with node.stream(agent_run.ctx) as tool_stream:
                    async for _ev in tool_stream:
                        pass
                if deps.actions:
                    return AgentTurnResult(
                        reply_text="",
                        actions=list(deps.actions),
                        usage=_usage_to_dict(agent_run.usage()),
                        used_agent=True,
                    )

        result = agent_run.result
        final_out = ""
        if result is not None and isinstance(result.output, str):
            final_out = result.output
        reply_text = "".join(streamed) if streamed else final_out
        usage = _usage_to_dict(agent_run.usage())
        return AgentTurnResult(
            reply_text=reply_text,
            actions=list(deps.actions),
            usage=usage,
            used_agent=True,
        )


def run_agent_turn(
    messages: list[dict],
    *,
    api_key: str,
    base_url: str,
    model_name: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    timeout: float = 60.0,
    on_chunk: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    model_override=None,
) -> AgentTurnResult:
    """同步入口：在后台线程执行一次 pydantic-ai 意图理解与流式生成。

    若环境缺少 pydantic-ai、消息含多模态图片、或上游不支持 tools（且未吐出任何 chunk），
    返回 used_agent=False 交由调用方无缝回退原有链路。
    """
    extracted = extract_prompt_and_history(messages)
    if extracted is None:
        return AgentTurnResult(used_agent=False, fallback_reason="non_text_or_empty")
    system_prompt, prior, user_text = extracted

    emitted_any = False

    def _wrapped_chunk(delta: str):
        nonlocal emitted_any
        emitted_any = True
        if on_chunk is not None:
            on_chunk(delta)

    try:
        if model_override is not None:
            model = model_override
        else:
            import httpx
            from pydantic_ai.models.openai import OpenAIChatModel
            from pydantic_ai.providers.openai import OpenAIProvider

            http_cli = httpx.AsyncClient(timeout=timeout)
            provider = OpenAIProvider(
                base_url=base_url,
                api_key=api_key,
                http_client=http_cli,
            )
            model = OpenAIChatModel(model_name, provider=provider)

        agent = build_chat_agent(model, system_prompt)
        settings = {}
        if max_tokens:
            settings["max_tokens"] = int(max_tokens)
        if temperature is not None:
            settings["temperature"] = float(temperature)
        if top_p is not None:
            settings["top_p"] = float(top_p)

        return asyncio.run(
            _run_agent_turn_async(
                agent, user_text, prior, settings, _wrapped_chunk, should_stop,
            )
        )
    except Exception as ex:
        if emitted_any:
            raise
        log("[Agent] 意图大脑不可用，无缝回退原有流式聊天: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)
        return AgentTurnResult(used_agent=False, fallback_reason=f"{type(ex).__name__}: {ex}")
