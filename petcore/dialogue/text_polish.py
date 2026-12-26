# -*- coding: utf-8 -*-
"""text_polish.py — 全链路文字质检与轻润色器（纯 Python，零 Qt）。

目标文风：活人微信感 + 细腻留白 + 克制的小别扭/傲娇。
职责：
1. `clean_pet_text`: 清洗拼接标点病句、降噪重复标点与空白、自然断句截断；
2. `has_ai_cliche`: 检测客服套话、营销词、列表腔、标点堆砌、刻板颜文字与脸谱复读；
3. `build_style_guard_prompt`: 生成可动态拼入运行时上下文的极简写作约束（不动静态前缀）；
4. `polish_proactive_line`: 可选轻量 LLM 润色 + 事实保真校验 + 超时/异常安全回退。
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Sequence

LOG = logging.getLogger(__name__)

_SECRET_RE = re.compile(
    r"(?i)(?:sk-[a-z0-9_-]{6,}|AIza[0-9A-Za-z_-]{10,}|ghp_[0-9A-Za-z]{10,}"
    r"|Bearer\s+[A-Za-z0-9._-]{8,}|(?<!\d)1[3-9]\d{9}(?!\d)"
    r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"
)

_CLICHE_PHRASES: tuple[str, ...] = (
    # 1. 客服祝福套话
    "新的一天开始啦",
    "祝你顺顺利利",
    "有什么需要随时告诉我",
    "开启美好的一天",
    "美好的一天",
    "随时为您服务",
    "有什么我可以帮",
    "祝你今天",
    "希望你今天",
    "元气满满",
    "开启元气",
    # 2. 营销词
    "氛围拉满",
    "收点小开心",
    "冲鸭",
    "家人们",
    "宝子",
    "绝绝子",
    "幸福感拉满",
    "仪式感拉满",
    "攒点小幸福",
    "冰凉的小快乐",
    # 5. 脸谱化高频复读
    "笨蛋主人",
)

_CLICHE_REGEXES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("列表腔", re.compile(r"(?:^|\n)\s*(?:1\.|2\.|3\.|①|②|③)\s*\S")),
    ("感叹号堆砌", re.compile(r"[!！]{2,}")),
    ("波浪号堆砌", re.compile(r"[~～]{2,}")),
    (
        "刻板颜文字",
        re.compile(
            r"(?:\(\^[_oO]\^\)|\(\*´∀｀\*\)|\(｡･ω･｡\)|\(≧▽≦\)|ヾ\(≧▽≦\*\)o|o\(\*￣▽￣\*\)ブ|\(ﾉ´ヮ´\)ﾉ)"
        ),
    ),
)

_WS_RE = re.compile(r"[\t\r\n]+")
_MULTI_SPACE_RE = re.compile(r" {2,}")
_ZH_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff，。！？、；：]) (?=[\u4e00-\u9fff，。！？、；：])")

_PUNCT_FIX_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[。\.]+[,，、；;]"), "，"),
    (re.compile(r"[！!]+[,，、；;]"), "，"),
    (re.compile(r"[？?]+[,，、；;]"), "？"),
    (re.compile(r"[,，、；;]+([。！？!?])"), r"\1"),
    (re.compile(r"[；;]+[,，、]"), "，"),
    (re.compile(r"[。]{2,}"), "。"),
    (re.compile(r"[，]{2,}"), "，"),
    (re.compile(r"[,]{2,}"), ","),
    (re.compile(r"[、]{2,}"), "、"),
    (re.compile(r"[！]{2,}"), "！"),
    (re.compile(r"[!]{2,}"), "!"),
    (re.compile(r"[？]{2,}"), "？"),
    (re.compile(r"[?]{2,}"), "?"),
    (re.compile(r"[～]{2,}"), "～"),
    (re.compile(r"[~]{2,}"), "~"),
    (re.compile(r"[！!]~|[！!]～"), "！"),
    (re.compile(r"[~～][！!]"), "！"),
)

_LEADING_PUNCT_RE = re.compile(r"^[,，。、；;：:\s]+")


def redact_sensitive(text: str) -> str:
    """脱敏常见 API Key、Token、手机号与邮箱。"""
    if not text:
        return ""
    return _SECRET_RE.sub("***", str(text))


def _truncate_naturally(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if max_chars == 1:
        return "…"
    window = text[:max_chars]
    min_cut = max(1, max_chars // 2)
    for sep in ("。", "！", "？", "!", "?"):
        pos = window.rfind(sep)
        if pos >= min_cut:
            return window[: pos + 1]
    for sep in ("，", "；", ",", ";", "、"):
        pos = window.rfind(sep)
        if pos >= min_cut:
            return window[:pos].rstrip("，。、；：,!?; ") + "…"
    return text[: max_chars - 1].rstrip("，。、；：,!?; ") + "…"


def clean_pet_text(text: str, *, max_chars: int = 120) -> str:
    """清洗拼接标点病句、降噪过度符号并按自然断句截断。"""
    if not text:
        return ""
    cleaned = redact_sensitive(str(text))
    cleaned = _WS_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    cleaned = _ZH_SPACE_RE.sub("", cleaned)

    for pattern, repl in _PUNCT_FIX_RULES:
        cleaned = pattern.sub(repl, cleaned)

    cleaned = _LEADING_PUNCT_RE.sub("", cleaned).strip()
    try:
        from petcore.dialogue.stage_direction import strip_stage_directions
        cleaned = strip_stage_directions(cleaned)[0].strip()
    except Exception as exc:
        LOG.debug("[text_polish] 舞台动作剥离失败，保留原文: %s", exc)
    if max_chars > 0:
        cleaned = _truncate_naturally(cleaned, max_chars)
    return cleaned


def has_ai_cliche(text: str) -> list[str]:
    """检测文本中命中的 AI 套话/营销词/列表腔/标点堆砌，返回去重命中列表。"""
    if not text:
        return []
    raw = str(text)
    hits: list[str] = []
    seen: set[str] = set()
    for phrase in _CLICHE_PHRASES:
        if phrase in raw and phrase not in seen:
            seen.add(phrase)
            hits.append(phrase)
    for label, pattern in _CLICHE_REGEXES:
        if pattern.search(raw) and label not in seen:
            seen.add(label)
            hits.append(label)
    return hits


def build_style_guard_prompt(*, evolution_ctx: str = "", partner_style: str = "") -> str:
    """生成动态拼入运行时上下文的活人微信感约束（不触碰静态 system 前缀）。"""
    lines = [
        "[表达风格约束]",
        "像真人在微信上发消息：短句自然、有具体画面和克制的小别扭，不要端着。",
        "严禁：客服祝福套话、营销词、连续感叹号/波浪号、1.2.3.分点腔、刻板颜文字及脸谱化称呼复读。",
        "严禁播报腔、客服腔，以及「要不要听我念叨两句」这类模板尾句。",
    ]
    style = redact_sensitive((partner_style or "").strip())[:220]
    if style:
        lines.append(f"角色人设与口癖（润色须严格贴合）：{style}")
    evo = redact_sensitive((evolution_ctx or "").strip())
    if evo:
        lines.append(evo)
    return "\n".join(lines)


def _build_polish_prompt(
    base: str,
    *,
    kind: str,
    context_hints: str,
    evolution_ctx: str,
    preserve_facts: Sequence[str],
    partner_style: str = "",
) -> str:
    parts = [
        build_style_guard_prompt(
            evolution_ctx=evolution_ctx,
            partner_style=partner_style,
        )
    ]
    if kind:
        parts.append(f"场景：{kind}")
    if context_hints:
        parts.append(f"上下文提示：{redact_sensitive(context_hints.strip())}")
    facts = [str(f).strip() for f in (preserve_facts or ()) if str(f).strip()]
    if facts:
        parts.append("必须原样保留的事实：" + "；".join(facts))
    parts.append(f"原句：{base}")
    parts.append("请直接输出润色后的一句中文短消息，不要加引号或解释。")
    return "\n".join(parts)


def polish_proactive_line(
    draft: str,
    *,
    kind: str = "",
    context_hints: str = "",
    evolution_ctx: str = "",
    llm_callable: Callable[[str, float], str] | None = None,
    timeout_sec: float = 3.0,
    preserve_facts: Sequence[str] = (),
    partner_style: str = "",
) -> str:
    """清洗并可选轻润色主动消息；任何异常、超时或失真均回退清洗后的原句。"""
    base = clean_pet_text(draft)
    if not base or llm_callable is None:
        return base

    limit_sec = max(0.2, float(timeout_sec or 3.0))
    prompt = _build_polish_prompt(
        base,
        kind=kind,
        context_hints=context_hints,
        evolution_ctx=evolution_ctx,
        preserve_facts=preserve_facts,
        partner_style=partner_style,
    )
    t0 = time.monotonic()
    try:
        raw_out = llm_callable(prompt, limit_sec)
    except Exception as exc:
        LOG.debug("[text_polish] 润色调用失败，已回退原句: %s: %s", type(exc).__name__, exc)
        return base

    if (time.monotonic() - t0) > limit_sec + 0.5:
        LOG.debug("[text_polish] 润色调用超时，已回退原句")
        return base

    raw_str = str(raw_out or "").strip().strip("「」\"'“”")
    max_allowed = max(120, len(base) + 20)
    candidate = clean_pet_text(raw_str, max_chars=max_allowed)
    if not candidate or len(candidate) > max_allowed:
        LOG.debug("[text_polish] 润色输出为空或超长，已回退原句")
        return base

    for fact in preserve_facts or ():
        f_text = str(fact or "").strip()
        if f_text and f_text not in candidate:
            LOG.debug("[text_polish] 润色丢失必保真事实 %r，已回退原句", f_text)
            return base

    cliches = has_ai_cliche(candidate)
    if cliches:
        LOG.debug("[text_polish] 润色命中 AI 套话 %s，已回退原句", cliches)
        return base

    return candidate


__all__ = [
    "build_style_guard_prompt",
    "clean_pet_text",
    "has_ai_cliche",
    "polish_proactive_line",
    "redact_sensitive",
]
