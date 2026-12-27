# -*- coding: utf-8 -*-
"""聊天原生交互卡协议（纯逻辑，零 Qt / 零项目内依赖）。

卡片通过 Markdown 围栏块内嵌在回复文本中：

    ```dfy-card
    {"kind": "timer", "title": "专注番茄钟", "minutes": 25}
    ```

支持的 kind：timer / checklist / choices / quiz。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

CARD_KINDS = ("timer", "checklist", "choices", "quiz", "calc", "chart")
MAX_CARD_SOURCE_BYTES = 16 * 1024

_FENCE_RE = re.compile(r"```dfy-card[ \t]*\r?\n(.*?)```", re.DOTALL | re.IGNORECASE)

_DEFAULT_TITLES = {
    "timer": "计时器",
    "checklist": "清单",
    "choices": "选一个",
    "quiz": "小测验",
    "calc": "小计算器",
    "chart": "数据图表",
}


@dataclass
class LiveCardSpec:
    """一张已校验的交互卡规格。raw_json 为围栏块内的 JSON 原文。"""

    kind: str
    title: str
    data: dict = field(default_factory=dict)
    raw_json: str = ""


def _is_pos_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def _is_nonempty_str(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _str_list(v) -> list[str]:
    if not isinstance(v, list):
        return []
    return [x.strip() for x in v if isinstance(x, str) and x.strip()]


def _validate_timer(obj: dict) -> bool:
    return _is_pos_num(obj.get("minutes")) or _is_pos_num(obj.get("seconds"))


def _validate_checklist(obj: dict) -> bool:
    return len(_str_list(obj.get("items"))) > 0


def _validate_choices(obj: dict) -> bool:
    has_options = len(_str_list(obj.get("options"))) > 0
    rating = obj.get("rating_max")
    has_rating = isinstance(rating, int) and not isinstance(rating, bool) and 1 <= rating <= 10
    return has_options or has_rating


def _validate_quiz(obj: dict) -> bool:
    if not _is_nonempty_str(obj.get("question")):
        return False
    options = _str_list(obj.get("options"))
    if len(options) < 2:
        return False
    answer = obj.get("answer")
    if isinstance(answer, int) and not isinstance(answer, bool):
        return 0 <= answer < len(options)
    if isinstance(answer, str):
        if answer.strip() in options:
            return True
        return answer.strip().upper() in {chr(ord("A") + i) for i in range(len(options))}
    return False


def _validate_calc(obj: dict) -> bool:
    return (
        isinstance(obj.get("data"), dict)
        and isinstance(obj.get("metrics"), list)
        and len(obj.get("metrics") or []) > 0
        and isinstance(obj.get("inputs"), list)
        and len(obj.get("inputs") or []) > 0
    )


def _validate_chart(obj: dict) -> bool:
    labels = _str_list(obj.get("labels"))
    vals = obj.get("values")
    if not labels or not isinstance(vals, list) or len(vals) != len(labels):
        return False
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals)


_VALIDATORS = {
    "timer": _validate_timer,
    "checklist": _validate_checklist,
    "choices": _validate_choices,
    "quiz": _validate_quiz,
    "calc": _validate_calc,
    "chart": _validate_chart,
}


def _build_spec(raw: str) -> LiveCardSpec | None:
    """把一块 JSON 原文校验并转为 LiveCardSpec；任何异常返回 None。"""
    src = (raw or "").strip()
    if not src or len(src.encode("utf-8", "ignore")) > MAX_CARD_SOURCE_BYTES:
        return None
    try:
        obj = json.loads(src)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    kind = obj.get("kind")
    if not isinstance(kind, str) or kind not in _VALIDATORS:
        return None
    if not _VALIDATORS[kind](obj):
        return None
    title = obj.get("title")
    if not _is_nonempty_str(title):
        title = _DEFAULT_TITLES[kind]
    data = {k: v for k, v in obj.items() if k not in ("kind", "title")}
    if kind == "checklist":
        data["items"] = _str_list(obj.get("items"))
    if kind in ("choices", "quiz"):
        data["options"] = _str_list(obj.get("options"))
    return LiveCardSpec(kind=kind, title=title.strip(), data=data, raw_json=src)


def parse_live_cards(text: str) -> tuple[str, list[LiveCardSpec]]:
    """从文本中提取全部合法 dfy-card 块并从正文剥离。

    非法块（坏 JSON / kind 未知 / 缺必要字段 / 超长）原样保留在正文里，
    绝不抛异常。
    """
    if not text:
        return "", []
    specs: list[LiveCardSpec] = []
    spans: list[tuple[int, int]] = []
    for m in _FENCE_RE.finditer(text):
        spec = _build_spec(m.group(1))
        if spec is not None:
            specs.append(spec)
            spans.append((m.start(), m.end()))
    if not spans:
        return text, []
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts.append(text[cursor:start])
        cursor = end
    parts.append(text[cursor:])
    remaining = "".join(parts)
    remaining = re.sub(r"\n{3,}", "\n\n", remaining).strip()
    return remaining, specs


_INTENT_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("timer", (
        r"番茄钟", r"计时器", r"倒计时", r"定个?时", r"计时\s*\d+",
        r"提醒我\s*\d+\s*(分钟|分|秒)", r"专注\s*\d+\s*分钟",
        r"(开始|启动|来一个?|开个?)\s*(番茄|计时)",
    )),
    ("checklist", (
        r"清单", r"待办事项", r"checklist", r"列个?(步骤|todo)",
        r"帮我列.*(步骤|清单)", r"拆成.*(步骤|清单)", r"打个?勾",
    )),
    ("quiz", (
        r"考考我", r"出(个|一道)?题", r"小测验", r"quiz", r"考我",
        r"来一道.*题", r"选择题",
    )),
    ("choices", (
        r"(帮我|替我|你来帮?我?)选", r"选哪个", r"给我.*(选项|几个选择)",
        r"让我选", r"[二三两]选一", r"选项卡", r"几个选项",
    )),
    ("calc", (
        r"计算器", r"算一下.*(预算|攒钱|热量|花销|进度)", r"预算卡", r"攒钱计划",
    )),
    ("chart", (
        r"画个?(图表|柱状图|折线图|面积图|趋势图)", r"可视化.*趋势", r"数据图表",
    )),
)

_COMPILED_INTENTS = [
    (kind, [re.compile(p, re.IGNORECASE) for p in pats])
    for kind, pats in _INTENT_PATTERNS
]


def detect_card_intent(user_text: str) -> str:
    """轻规则检测用户是否明确提出要交互卡；无明确意图返回空串。"""
    if not isinstance(user_text, str) or not user_text.strip():
        return ""
    text = user_text.strip()
    for kind, pats in _COMPILED_INTENTS:
        if any(p.search(text) for p in pats):
            return kind
    return ""


_HINTS = {
    "timer": (
        '用户想要计时/番茄钟。可在回复中内嵌一张计时卡（用 ```dfy-card 围栏包住 JSON）：\n'
        '{"kind":"timer","title":"专注番茄钟","minutes":25}\n'
        '分钟数取用户要求的时长；不要求卡片时照常文字回答。'
    ),
    "checklist": (
        '用户想要清单/步骤。可在回复中内嵌一张勾选清单卡（用 ```dfy-card 围栏包住 JSON）：\n'
        '{"kind":"checklist","title":"待办清单","items":["第一项","第二项"]}\n'
        'items 用短句、2-6 项；不要求卡片时照常文字回答。'
    ),
    "choices": (
        '用户想要几个选项/帮他选。可内嵌选项卡（用 ```dfy-card 围栏包住 JSON）：\n'
        '{"kind":"choices","title":"帮我选","options":["选项A","选项B"],"rating_max":0}\n'
        'rating_max 为 0 表示不显示评分星级，需要打分时填 1-10；不要求卡片时照常文字回答。'
    ),
    "quiz": (
        '用户想要小测验/考考他。可内嵌答题卡（用 ```dfy-card 围栏包住 JSON）：\n'
        '{"kind":"quiz","title":"小测验","question":"题干？","options":["A","B","C"],'
        '"answer":0,"explain":"一句话解析"}\n'
        'answer 为正确选项下标（从 0 开始）；不要求卡片时照常文字回答。'
    ),
    "calc": (
        '用户想要实时计算/预算工具。可内嵌公式计算卡（```dfy-card）：\n'
        '{"kind":"calc","title":"攒钱计划","data":{"daily":50,"days":30},'
        '"calc":{"total":"daily*days"},"metrics":[{"label":"累计","key":"total","prefix":"¥"}],'
        '"inputs":[{"kind":"slider","label":"每天存","bind":"daily","min":10,"max":500,"step":10}]}'
    ),
    "chart": (
        '用户想要数据可视化图表。可内嵌图表卡（```dfy-card）：\n'
        '{"kind":"chart","title":"本周趋势","chart_kind":"bar","labels":["周一","周二","周三"],'
        '"values":[30,45,60],"unit":"分钟"}'
    ),
}


def build_card_protocol_hint(intent: str) -> str:
    """按意图返回 ≤260 字的动态协议提示；无意图返回空串。"""
    hint = _HINTS.get(intent or "", "")
    if len(hint) > 260:
        hint = hint[:260]
    return hint


def _fence(obj: dict) -> str:
    body = json.dumps(obj, ensure_ascii=False)
    return f"```dfy-card\n{body}\n```"


def build_local_timer_card(minutes: int = 25, title: str = "专注番茄钟") -> str:
    """生成可直接插入消息的计时卡围栏文本。"""
    try:
        mins = int(minutes)
    except (TypeError, ValueError):
        mins = 25
    mins = max(1, min(mins, 24 * 60))
    return _fence({"kind": "timer", "title": title or "专注番茄钟", "minutes": mins})


def build_local_checklist_card(title: str, items: list[str]) -> str:
    """生成可直接插入消息的清单卡围栏文本。"""
    clean = _str_list(items)
    return _fence({"kind": "checklist", "title": title or "待办清单", "items": clean})


def build_local_calc_card(title: str = "每日小目标计算器") -> str:
    """生成可直接插入消息的滑块计算卡围栏文本。"""
    return _fence({
        "kind": "calc",
        "title": title or "每日小目标计算器",
        "data": {"daily": 50, "days": 30},
        "calc": {"total": "daily * days", "weekly": "daily * 7"},
        "metrics": [
            {"label": "周期累计", "key": "total", "prefix": "¥", "digits": 0, "tone": "good"},
            {"label": "每周累计", "key": "weekly", "prefix": "¥", "digits": 0},
        ],
        "inputs": [
            {"kind": "slider", "label": "每天投入", "bind": "daily", "min": 10, "max": 500, "step": 10, "prefix": "¥"},
            {"kind": "stepper", "label": "坚持天数", "bind": "days", "min": 7, "max": 365, "step": 1, "suffix": "天"},
        ],
    })
