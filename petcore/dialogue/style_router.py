# -*- coding: utf-8 -*-
"""style_router.py — Anti-AI-Slop 静态负约束与 mode 风格路由（零 Qt）。

- `ANTI_AI_SLOP_RULES`: 静态固定负约束（可放 Block A，不破坏前缀缓存）；
- `route_style_hint(mode)`: 按 `mode="voice"|"text"` 输出动态篇幅与口语引导（进 Block C `<runtime_context>`）；
- `detect_ai_slop(text)`: 轻量 AI 味套话检测，便于单测与质量评估。
"""
from __future__ import annotations

from typing import List

ANTI_AI_SLOP_RULES = (
    "【表达风格约束】\n"
    "- 禁用客服套话与机械总结（如「当然可以」「非常乐意」「作为一个AI」「总而言之」「综上所述」「希望这对你有帮助」）。\n"
    "- 不滥用分点罗列、加粗标题和空洞感叹，像身边真实熟人一样直截了当。"
)

_SLOP_PHRASES: tuple[str, ...] = (
    "作为一个AI",
    "作为人工智能",
    "当然可以！",
    "非常乐意为您",
    "总而言之",
    "综上所述",
    "希望这对你有帮助",
    "如果您还有其他问题",
)

_VOICE_HINT = (
    "【当前输出模式：语音通话】"
    "请用 1–2 句自然短口语直接回答，不列清单、不用 Markdown 符号或括号舞台指示，适合直接朗读。"
)

_TEXT_HINT = (
    "【当前输出模式：文字聊天】"
    "回复清晰自然、简明有重点，不堆砌套话。"
)


def route_style_hint(mode: str = "text", *, esm_tag: str = "") -> str:
    """按 `mode='voice'|'text'` 生成动态风格与篇幅引导（注入 `<runtime_context>`）。"""
    base = _VOICE_HINT if str(mode or "").strip().lower() == "voice" else _TEXT_HINT
    tag = (esm_tag or "").strip()
    if tag:
        return f"{base}\n语气参考：{tag}"
    return base


def detect_ai_slop(text: str) -> List[str]:
    """检测回复中命中的典型 AI 套话片段（返回命中列表）。"""
    raw = text or ""
    return [p for p in _SLOP_PHRASES if p in raw]
