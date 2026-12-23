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
_VALID_VISION_ACTIONS = frozenset({
    "ground", "detect", "colors", "diff", "long_ocr", "foreground",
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
    target: str = ""
    instruct: str = ""
    speed: float = 0.0
    segments: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "text": self.text,
            "emotion": self.emotion,
            "reply_prefix": self.reply_prefix,
            "target": self.target,
            "instruct": self.instruct,
            "speed": self.speed,
            "segments": list(self.segments),
        }


@dataclass
class AgentTurnResult:
    """一次 Agent 对话轮次的完整结果。"""
    reply_text: str = ""
    actions: list[AgentAction] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    used_agent: bool = False
    fallback_reason: str = ""
    tool_traces: list[dict] = field(default_factory=list)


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


def try_direct_read_aloud(user_text: str) -> AgentAction | None:
    """对明确无歧义的「正文+读这段话 / 帮我念一下：正文」做零延迟确定性拦截。

    彻底杜绝上游思考模型 OutputTokenLimitExceeded / HTTP 503 或模型抽风忽略工具时，
    误把原样朗读当成普通聊天回复。普通闲聊（如“我在读一本书”）不会命中。
    """
    body = strip_read_instruction(user_text)
    if len(body) < 4:
        return None
    emo = ""
    try:
        from petcore.voice.expressive import _infer_sentence_emotion
        inferred = _infer_sentence_emotion(body, default_emo="neutral")
        emo = normalize_emotion(inferred)
    except Exception:
        emo = ""
    return AgentAction(kind="read_aloud", text=body, emotion=emo)


def _pick_previous_text(history_texts: list[tuple[str, str]]) -> str:
    for _role, content in reversed(history_texts):
        s = (content or "").strip()
        if s:
            return s
    return ""


_PREV_REF_HINTS = (
    "刚才", "刚刚", "上面", "上一段", "上一句", "上一条", "前一句", "前面",
    "那段", "那句", "再读", "重读", "再念", "重念", "再来一遍", "读一遍", "念一遍",
)


def _refers_to_previous(user_text: str) -> bool:
    s = (user_text or "").strip()
    return any(k in s for k in _PREV_REF_HINTS)


def resolve_read_aloud_text(
    source: str,
    model_text: str,
    user_text: str,
    history_texts: list[tuple[str, str]],
) -> str:
    """解析最终要送进 TTS 的朗读原文，防止模型改字、漏字或误复读上一条。"""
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
        if mt:
            return mt
        if not _refers_to_previous(user_text):
            return ""
        return _pick_previous_text(history_texts)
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


def _register_media_tools(agent):
    """注册语音朗读与点歌翻唱工具。"""
    from pydantic_ai import RunContext

    @agent.tool
    def read_aloud(
        ctx: RunContext[_TurnDeps],
        source: str = "current_user_message",
        text: str = "",
        emotion: str = "",
        instruct: str = "",
        speed: float = 0.0,
        reply_prefix: str = "",
    ) -> str:
        """当用户明确要求朗读、念出来、复述或用语音读出某段文字时调用（如「读这段话」「帮我念一下：xxx」「把刚才那句再读一遍」「读一篇散文」）。
        普通闲聊提到“我在读一本书”绝不要调用。
        注意：若用户要求你新挑选/创作内容来读（如「读一篇散文」「念首诗」「讲段情话」），必须设 source="custom" 并把你新写的正文完整填进 text，严禁用 previous_message 复读上一条消息！

        Args:
            source: "current_user_message"（朗读用户当前消息里自带的正文）/"previous_message"（仅当用户明确说“刚才/上面/再读一遍”时）/"custom"（由你新创作或挑选的正文）。
            text: 待朗读文本；source="custom" 时必填完整正文；source="current_user_message" 朗读整段时可留空。
            emotion: 可选情绪标签，仅限 happy/sad/angry/gentle/shy/sleepy/excited/neutral 或空。
            instruct: 中文自然语言语气与节奏指令，按文本语境自动生成（如「语速放慢，温柔略带哽咽」「轻快活泼一点」）。
            speed: 推荐语速倍率（0.70~1.40，如伤感 0.94、轻快 1.04；0 表示按情绪自动）。
            reply_prefix: 仅当用户同时要求先给一句简短回应再朗读时填写，否则留空。
        """
        final_text = resolve_read_aloud_text(
            source, text, ctx.deps.user_text, ctx.deps.history_texts,
        )
        if not final_text:
            return "未找到可朗读的文本：若用户要求你新写或挑选一段内容（如读一篇散文/诗），请设 source='custom' 并把新正文填进 text 再调用，不要复读上一条。"
        sp = 0.0
        try:
            v = float(speed or 0.0)
            if v > 0:
                sp = round(max(0.70, min(1.40, v)), 2)
        except Exception:
            sp = 0.0
        emo = normalize_emotion(emotion)
        inst = (instruct or "").strip()
        ctx.deps.actions.append(AgentAction(
            kind="read_aloud",
            text=final_text,
            emotion=emo,
            reply_prefix=(reply_prefix or "").strip(),
            instruct=inst,
            speed=sp,
        ))
        return "已安排原样朗读。"

    @agent.tool
    def sing_song(
        ctx: RunContext[_TurnDeps],
        song_name: str,
        reply_prefix: str = "",
    ) -> str:
        """当用户明确要求唱某首歌或点歌翻唱时调用（如「唱首晴天」「帮我来一首起风了」）。
        仅讨论音乐或歌名时不要调用。

        Args:
            song_name: 歌曲名（可带歌手名，不含“唱一首”等动词）。
            reply_prefix: 可选简短回应（一般留空）。
        """
        song = (song_name or "").strip("《》「」『』\"' ")
        if not song:
            return "未提供歌名，请直接回复用户。"
        ctx.deps.actions.append(AgentAction(
            kind="sing_song",
            text=song,
            reply_prefix=(reply_prefix or "").strip(),
        ))
        return "已安排点歌翻唱。"


def _register_utility_tools(agent):
    """注册提醒、长期记忆与屏幕视觉工具。"""
    from pydantic_ai import RunContext

    @agent.tool
    def set_reminder(
        ctx: RunContext[_TurnDeps],
        reminder_text: str,
        reply_prefix: str = "",
    ) -> str:
        """当用户明确要求设定定时提醒、闹钟或待办事项时调用（如「半小时后叫我喝水」「明天早上8点提醒我开会」）。

        Args:
            reminder_text: 规范后的中文提醒短句，必须包含时间与事项（如「提醒我30分钟后喝水」「提醒我明天8点开会」）。
            reply_prefix: 可选一句简短确认（如「好哒，到点叫你～」）。
        """
        expr = (reminder_text or "").strip()
        if not expr:
            return "缺少提醒内容，请直接回复用户。"
        ctx.deps.actions.append(AgentAction(
            kind="set_reminder",
            text=expr,
            reply_prefix=(reply_prefix or "").strip(),
        ))
        return "已安排创建提醒。"

    @agent.tool
    def save_memory(
        ctx: RunContext[_TurnDeps],
        fact: str,
        reply_prefix: str = "",
    ) -> str:
        """当用户明确要求记住某条个人偏好、习惯、约定或重要信息时调用（如「别忘了我对芒果过敏」「记住我住重庆」）。

        Args:
            fact: 提炼后的简短事实陈述（不含“记住”等指令词，如「用户对芒果过敏」）。
            reply_prefix: 可选一句简短确认（如「记住啦，以后不会忘～」）。
        """
        clean = (fact or "").strip()
        if not clean:
            return "缺少记忆内容，请直接回复用户。"
        ctx.deps.actions.append(AgentAction(
            kind="save_memory",
            text=clean,
            reply_prefix=(reply_prefix or "").strip(),
        ))
        return "已写入长期记忆。"

    @agent.tool
    def vision_tool(
        ctx: RunContext[_TurnDeps],
        action: str,
        target: str = "",
    ) -> str:
        """当用户要求对当前屏幕/截图执行本地视觉工具时调用：
        - ground: 找某个按钮/图标/元素的位置（target 填元素名）
        - detect: 列出页面有哪些按钮/控件（target 填控件类型，可空）
        - colors: 提取画面主色/配色
        - diff: 对比两张截图哪里不一样
        - long_ocr: 识别长截图里的文字
        - foreground: 抠图/去背景提取前景主体
        """
        act = (action or "").strip().lower()
        if act not in _VALID_VISION_ACTIONS:
            return "未知视觉工具，请直接回复用户。"
        ctx.deps.actions.append(AgentAction(
            kind="vision_tool",
            text=act,
            target=(target or "").strip(),
        ))
        return "已触发视觉工具。"


def build_chat_agent(model, system_prompt: str):
    """构建挂载桌宠全套工具的 pydantic-ai Agent（保持原有 system prompt 前缀稳定）。"""
    from pydantic_ai import Agent

    agent = Agent(
        model,
        deps_type=_TurnDeps,
        instructions=system_prompt or None,
    )
    _register_media_tools(agent)
    _register_utility_tools(agent)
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
                        usage=_usage_to_dict(agent_run.usage),
                        used_agent=True,
                    )

        result = agent_run.result
        final_out = ""
        if result is not None and isinstance(result.output, str):
            final_out = result.output
        reply_text = "".join(streamed) if streamed else final_out
        usage = _usage_to_dict(agent_run.usage)
        return AgentTurnResult(
            reply_text=reply_text,
            actions=list(deps.actions),
            usage=usage,
            used_agent=True,
        )


def _convert_unified_result(ures) -> AgentTurnResult:
    """将 V2 UnifiedTurnResult 无损转换为 AgentTurnResult（向后兼容）。"""
    acts = [
        AgentAction(
            kind=a.kind,
            text=a.text,
            emotion=a.emotion,
            reply_prefix=a.reply_prefix,
            target=a.target,
            instruct=a.instruct,
            speed=a.speed,
            segments=list(a.segments),
        )
        for a in (ures.actions or ())
    ]
    return AgentTurnResult(
        reply_text=ures.reply_text or "",
        actions=acts,
        usage=dict(ures.usage or {}),
        used_agent=bool(ures.used_agent),
        fallback_reason=ures.fallback_reason or "",
        tool_traces=list(getattr(ures, "tool_calls", None) or []),
    )


def _build_legacy_openai_model(base_url: str, api_key: str, model_name: str, timeout_sec: float):
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    prov_kw = {"base_url": base_url, "api_key": api_key}
    try:
        import httpx
        prov_kw["http_client"] = httpx.AsyncClient(timeout=timeout_sec)
    except ImportError:
        pass
    return OpenAIChatModel(model_name, provider=OpenAIProvider(**prov_kw))


def run_agent_turn(
    messages: list[dict],
    *,
    api_key: str,
    base_url: str,
    model_name: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    timeout: float | None = None,
    on_chunk: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    model_override=None,
    mode: str = "text",
    cfg: dict | None = None,
    on_micro_reaction: Callable[[str], None] | None = None,
) -> AgentTurnResult:
    """同步入口：默认路由至 V2 统一多步 Runner（支持 `UNIFIED_RUNNER=0` 回退旧逻辑）。"""
    from petcore.timeouts import CHAT_STREAM

    t_sec = CHAT_STREAM if timeout is None else float(timeout)
    extracted = extract_prompt_and_history(messages)
    if extracted is None:
        return AgentTurnResult(used_agent=False, fallback_reason="non_text_or_empty")
    system_prompt, prior, user_text = extracted

    if model_override is None:
        direct_act = try_direct_read_aloud(user_text)
        if direct_act is not None:
            log("[Agent] 确定性直通原样朗读: len=%d emotion=%r"
                % (len(direct_act.text), direct_act.emotion))
            return AgentTurnResult(reply_text="", actions=[direct_act], usage={}, used_agent=True)

        from petcore.dialogue.runner import is_unified_runner_enabled, run_unified_turn

        if is_unified_runner_enabled():
            ures = run_unified_turn(
                messages, api_key=api_key, base_url=base_url, model_name=model_name,
                mode=mode, cfg=cfg, max_tokens=max_tokens, temperature=temperature,
                top_p=top_p, timeout=t_sec, on_chunk=on_chunk,
                on_micro_reaction=on_micro_reaction, should_stop=should_stop,
            )
            return _convert_unified_result(ures)

    emitted_any = False

    def _wrapped_chunk(delta: str):
        nonlocal emitted_any
        emitted_any = True
        if on_chunk is not None:
            on_chunk(delta)

    try:
        model = (
            model_override if model_override is not None
            else _build_legacy_openai_model(base_url, api_key, model_name, t_sec)
        )
        agent = build_chat_agent(model, system_prompt)
        settings = {}
        if max_tokens:
            settings["max_tokens"] = max(int(max_tokens), 2048)
        if temperature is not None:
            settings["temperature"] = float(temperature)
        if top_p is not None:
            settings["top_p"] = float(top_p)
        return asyncio.run(
            _run_agent_turn_async(agent, user_text, prior, settings, _wrapped_chunk, should_stop)
        )
    except Exception as ex:
        if emitted_any:
            raise
        log("[Agent] 意图大脑不可用，无缝回退原有流式聊天: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)
        return AgentTurnResult(used_agent=False, fallback_reason=f"{type(ex).__name__}: {ex}")
