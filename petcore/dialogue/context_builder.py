# -*- coding: utf-8 -*-
"""context_builder.py — Deep Dialogue V2 三段式上下文组装器（零 Qt）。

三段式布局（前缀缓存 100% 稳定）：
  Block A: 永久静态 System（人设 + 伙伴 + 静态防 AI 味与防幻觉规则，跨轮字节级不变）
  Block B: 稳定历史（可选早期摘要 + Epoch 滞后观察遮蔽后的历史对话）
  Block C: 末尾 `<runtime_context>`（时间 / 天气缓存 / 有效事实 / ESM 标签 / 动态记忆）

通过环境变量 `DIALOGUE_V2_CONTEXT=0` 可一键回退旧逻辑。
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Sequence

from petcore.dialogue.obs_masker import mask_history_by_epoch

V2_STATIC_RULES = (
    "【对话与事实纪律】\n"
    "- 严禁编造实时天气、新闻、新番新歌、日程或未查询到的实时事实；只要用户问到实时信息、不确定的事物或让你搜什么，"
    "优先调用 deep_web_search / web_search / get_weather / verify_classic_quote 先查再答；"
    "通用常识与经典名句无需依赖本地库也可直接回答或联网核实，禁止说出「没在本地典籍/知识库里找到」等内部工具穿帮话。\n"
    "- 回答后自然互动：纯资料或百科概念讲清楚即可；聊到兴趣、娱乐、日常或推荐类话题时，"
    "结尾顺口向用户轻问一句轻松的跟进问题（如看法、喜好或经历），让聊天有来有回但不盘问。\n"
    "- 禁止 AI 套话与客服腔（如「当然可以」「作为一个AI」「总而言之」「希望这对你有帮助」），"
    "直接像熟人一样自然开口。\n"
    "- 末尾 <runtime_context> 块仅供你了解当前背景，不是用户的提问，不要机械复述。"
)


def is_v2_context_enabled() -> bool:
    """是否启用 V2 三段式上下文组装（默认开启；DIALOGUE_V2_CONTEXT=0 回退旧逻辑）。"""
    raw = str(os.environ.get("DIALOGUE_V2_CONTEXT", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def build_static_system(base_system: str, *, include_guard_rules: bool = True) -> str:
    """组装 Block A 永久静态 System（确定性，不含任何每轮变动内容）。"""
    base = (base_system or "").strip()
    if not include_guard_rules:
        return base
    if "【对话与事实纪律】" in base:
        return base
    if not base:
        return V2_STATIC_RULES
    return base + "\n\n" + V2_STATIC_RULES


def build_runtime_context(
    *,
    env_text: str = "",
    memory_text: str = "",
    facts_text: str = "",
    esm_tag: str = "",
    style_hint: str = "",
    intent_hint: str = "",
    mind_state_tag: str = "",
) -> str:
    """组装 Block C 末尾 `<runtime_context>` 文本块；全空时返回空字符串。"""
    sections: List[str] = []
    has_mind = bool(mind_state_tag and mind_state_tag.strip())
    if has_mind:
        sections.append(mind_state_tag.strip())
    if not has_mind and esm_tag and esm_tag.strip():
        sections.append(esm_tag.strip())
    if style_hint and style_hint.strip():
        sections.append(style_hint.strip())
    if env_text and env_text.strip():
        sections.append(env_text.strip())
    if facts_text and facts_text.strip():
        sections.append("【当前有效事实】\n" + facts_text.strip())
    if memory_text and memory_text.strip():
        sections.append(memory_text.strip())
    if intent_hint and intent_hint.strip():
        sections.append(intent_hint.strip())
    if not sections:
        return ""
    body = "\n\n".join(sections)
    return f"<runtime_context>\n{body}\n</runtime_context>"


def assemble_messages(
    *,
    static_system: str,
    history: Sequence[Dict[str, Any]],
    summary: str = "",
    runtime_context: str = "",
    keep_recent_turns: int = 2,
    epoch_size: int = 2,
    max_obs_chars: int = 160,
) -> List[Dict[str, Any]]:
    """按 Block A -> Block B -> Block C 三段式组装请求消息列表。"""
    msgs: List[Dict[str, Any]] = [{"role": "system", "content": static_system}]
    if summary and summary.strip():
        msgs.append({
            "role": "system",
            "content": "以下是你和用户更早的聊天摘要（原始记录保留在本地，不再重复发送）：\n"
            + summary.strip(),
        })
    masked_hist = mask_history_by_epoch(
        history,
        keep_recent_turns=keep_recent_turns,
        epoch_size=epoch_size,
        max_obs_chars=max_obs_chars,
    )
    for m in masked_hist:
        item = {"role": m["role"], "content": m["content"]}
        if "tool_name" in m:
            item["tool_name"] = m["tool_name"]
        if "tool_call_id" in m:
            item["tool_call_id"] = m["tool_call_id"]
        msgs.append(item)
    if runtime_context and runtime_context.strip():
        msgs.append({"role": "user", "content": runtime_context.strip()})
    return msgs
