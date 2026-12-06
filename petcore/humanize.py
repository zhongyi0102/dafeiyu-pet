# -*- coding: utf-8 -*-
"""humanize.py — 聊天拟人化

三个手法（对比 15 个成熟实现后提炼）：

1. **分条发送**（dsh-huoren / dsh-qq-waifu）
   真人不会一口气发 200 字。长回复拆成 2-4 条，中间有停顿。

2. **去 AI 标记**（Lowkey / Humanizer）
   破折号连环、「好问题」、「希望这对你有帮助」、「首先其次最后」——
   这些都能用正则检测，不靠模型自觉。

3. **填充音规则**（characteristic-voice）
   每条最多 2-4 个（呜/哼/嘿嘿/啊…），放在句首或想法转换处，
   填充音后用「…」表示一拍沉默。

纯逻辑模块：不依赖 Qt、不发网络。
"""

import logging
import re

_log = logging.getLogger(__name__)

# ── 分条发送参数 ────────────────────────────────────────────────
SPLIT_MAX_PARTS = 4          # 最多拆几条
SPLIT_MIN_LEN = 12           # 短于这个字的句子不单独成条（并进相邻条）
SPLIT_LONG_MSG = 30          # 整段超过这个字数才考虑拆分
DELAY_SHORT_MS = 800         # 短句间隔
DELAY_LONG_MS = 1500         # 长句间隔
DELAY_LAST_MS = 2000         # 最后一条前多等一点

# 句子分隔符（保留在句尾）
_SENT_END = "。！？…~～\n"
# 硬断句符：只有这几个才拆条。
# `…` 不算 —— 它常是句中停顿（「才没有偷看你呢…哼，就是有点想你了」），
# 在这里断会拆出「…不过你肯定没问题的」这种突兀开头。
_HARD_SENT_END = "。！？\n"

# ── 去 AI 标记 ──────────────────────────────────────────────────
# 每条：(正则, 替换, 说明)
_AI_TELLS = [
    # 破折号连环：中文破折号换逗号（英文 em dash 前后有空格时换逗号）
    (re.compile(r"——+"), "，", "破折号"),
    (re.compile(r"\s+—\s+"), "，", "em dash"),
    # 万能开场
    (re.compile(r"^(好问题|很好的问题|这个问题问得好)[！!，,。.]?\s*"), "", "万能开场"),
    (re.compile(r"^(当然可以|当然|没问题)[！!，,。]\s*"), "", "客套开场"),
    (re.compile(r"很高兴(为你|为您)(解答|回答|服务)[！!，,。.]?\s*"), "", "客服腔"),
    (re.compile(r"作为(一个)?AI(助手|语言模型)[，,]?\s*"), "", "AI 自述"),
    # 结尾总结
    (re.compile(r"[，,]?\s*希望(这|以上)?\s*(对你|对您|对你有所|对您有所)?\s*(有)?\s*帮助[！!。.\s]*$"), "", "结尾套话"),
    (re.compile(r"[，,]?\s*如有(任何)?(疑问|问题)[，,]?\s*(随时|欢迎)[^。！？]*[。！？]?\s*$"), "", "结尾套话"),
    (re.compile(r"[，,]?\s*(总的来说|综上所述|总而言之)[，,]?\s*"), "，", "总结词"),
    # 过渡词堆砌
    (re.compile(r"值得注意的是[，,]?\s*"), "", "过渡词"),
    (re.compile(r"需要指出的是[，,]?\s*"), "", "过渡词"),
    (re.compile(r"^(首先|第一)[，,、]\s*"), "", "序数词"),
    (re.compile(r"[，,]\s*其次[，,]?\s*"), "，", "序数词"),
    (re.compile(r"[，,]\s*(最后|总之)[，,]?\s*"), "，", "序数词"),
]

# ── 填充音 ──────────────────────────────────────────────────────
# 已有的填充音（人设里写了「呜/哼/嘿嘿」，这里给规则）
FILLER_WORDS = ("呜", "哼", "嘿嘿", "啊", "唔", "诶", "呀")
FILLER_MAX_PER_MSG = 4       # 每条最多几个
FILLER_MIN_PER_MSG = 0       # 不强制（0 = 允许没有）


def _as_str(v):
    try:
        return str(v or "")
    except Exception:
        return ""


# ── 去 AI 标记 ──────────────────────────────────────────────────

def strip_ai_tells(text):
    """去掉 AI 标记。返回 (新文本, 改动列表)。

    改动列表用于日志，例如 ["破折号", "结尾套话"]。
    """
    s = _as_str(text)
    if not s:
        return "", []
    changed = []
    for pat, repl, name in _AI_TELLS:
        try:
            new = pat.sub(repl, s)
        except Exception:
            continue
        if new != s:
            s = new
            if name not in changed:
                changed.append(name)
    # 清理连续标点 / 首尾空白
    s = re.sub(r"[，,]{2,}", "，", s)
    s = re.sub(r"[。！？]{2,}", lambda m: m.group(0)[0], s)
    s = s.strip(" ，,")
    return s, changed


def count_ai_tells(text):
    """只统计有多少 AI 标记（不修改）。给调试用。"""
    s = _as_str(text)
    hits = []
    for pat, _repl, name in _AI_TELLS:
        if pat.search(s):
            if name not in hits:
                hits.append(name)
    return hits


# ── 填充音 ──────────────────────────────────────────────────────

def count_fillers(text):
    """数一条消息里有几个填充音。"""
    s = _as_str(text)
    n = 0
    for w in FILLER_WORDS:
        n += s.count(w)
    return n


def enforce_fillers(text, max_n=FILLER_MAX_PER_MSG):
    """填充音超量时削掉多余的（保留**开头**的）。

    characteristic-voice 的规则：「每条短消息最多 2-4 个填充音」。
    超了不会崩，只是把超出部分删掉。

    为什么保留开头：characteristic-voice 的写作指南第一条是
    「Start soft —— 用填充音开头，不要直接上内容」，
    所以开头的填充音是刻意放的，该保留；后面重复堆的才删。
    """
    s = _as_str(text)
    if not s:
        return s, 0
    total = count_fillers(s)
    if total <= max_n:
        return s, 0

    need = total - max_n
    removed = 0
    # 按位置从后往前找填充音，删靠后的
    positions = []
    for w in FILLER_WORDS:
        start = 0
        while True:
            idx = s.find(w, start)
            if idx < 0:
                break
            positions.append((idx, len(w)))
            start = idx + len(w)
    positions.sort(reverse=True)      # 从后往前

    for idx, wlen in positions:
        if removed >= need:
            break
        s = s[:idx] + s[idx + wlen:]
        removed += 1

    # 清理因删除产生的连续省略号
    s = re.sub(r"…{2,}", "…", s)
    s = s.strip(" …")
    return s, removed


def normalize_ellipsis(text):
    """把「。。。」「...」「···」统一成「…」（一拍沉默）。

    characteristic-voice：「填充音后用 ... 表示一拍沉默」。

    额外清理：句末标点后的省略号（「哦。 …不过」→「哦。不过」）——
    句号已经断句了，后面再挂省略号会显得突兀。
    """
    s = _as_str(text)
    s = re.sub(r"[。]{2,}", "…", s)
    s = re.sub(r"\.{2,}", "…", s)
    s = re.sub(r"[·]{2,}", "…", s)
    s = re.sub(r"…{2,}", "…", s)
    # 句末标点 + 空白 + 省略号 → 只留句末标点
    s = re.sub(r"([。！？])\s*…\s*", r"\1", s)
    # 开头的省略号（没有前文）也去掉
    s = re.sub(r"^…\s*", "", s)
    return s


# ── 分条发送 ────────────────────────────────────────────────────

def split_sentences(text):
    """按句子拆开，保留句尾标点。

    返回句子列表。空串返回 []。

    注意：
    1. `……`（两个省略号）是一个整体，不能拆成两个 `…`。
    2. `…` 常被模型用作「句中停顿」（「才没有偷看你呢…哼，就是有点想你了」），
       **不该在这里断句**，否则会拆出「…不过你肯定没问题的」这种突兀的开头。
       只有句号、问号、感叹号、换行才断句。
    """
    s = _as_str(text).strip()
    if not s:
        return []
    # 先合并连续省略号，避免「……」被拆成两条
    s = re.sub(r"…{2,}", "…", s)
    out = []
    buf = ""
    for ch in s:
        buf += ch
        if ch in _HARD_SENT_END:
            out.append(buf)
            buf = ""
    if buf.strip():
        out.append(buf)
    return [x for x in out if x.strip()]


def split_for_sending(text, max_parts=SPLIT_MAX_PARTS,
                      min_len=SPLIT_MIN_LEN, long_msg=SPLIT_LONG_MSG):
    """把一段回复拆成适合分条发送的若干条。

    规则（dsh-huoren / dsh-qq-waifu）：
      - 整段 ≤ long_msg 字 → 不拆（一条发完）
      - 按句拆，短句并进相邻条（避免「嗯。」单独成条）
      - 总条数 ≤ max_parts
      - 每句 ≤ 20 字才独立成条，否则合并

    返回 [(文本, 建议延迟毫秒), ...]。不拆时返回单元素列表，延迟 0。
    """
    s = _as_str(text).strip()
    if not s:
        return []
    if len(s) <= long_msg:
        return [(s, 0)]

    sents = split_sentences(s)
    if len(sents) <= 1:
        return [(s, 0)]

    # 合并短句：短句并到前一条（没有前一条就并到后一条）
    merged = []
    for sent in sents:
        if merged and len(sent.strip()) < min_len:
            merged[-1] += sent
        elif not merged and len(sent.strip()) < min_len and len(sents) > 1:
            merged.append(sent)
        else:
            merged.append(sent)

    # 条数超限：从尾部合并
    while len(merged) > max_parts:
        merged[-2] += merged[-1]
        merged.pop()

    if len(merged) <= 1:
        return [(s, 0)]

    # 生成延迟：等待时长按**前一条**的长度算（前一条越长，读它花的时间越久）
    out = []
    total = len(merged)
    prev_len = 0
    for i, part in enumerate(merged):
        part = part.strip()
        if not part:
            continue
        if i == 0:
            delay = 0                      # 第一条立即显示
        elif i == total - 1:
            delay = DELAY_LAST_MS          # 最后一条前多等一点
        else:
            delay = DELAY_LONG_MS if prev_len > 20 else DELAY_SHORT_MS
        out.append((part, delay))
        prev_len = len(part)
    return out if len(out) > 1 else [(s, 0)]


# ── TTS 前置净化 ────────────────────────────────────────────────
# 借鉴 Open-LLM-VTuber（15k stars）的 tts_preprocessor 思路：
# 只影响「念出来的音频」，不影响气泡显示、聊天历史、模型记忆。
#
# 为什么要单独一层：`*叹气*`、`（微笑）`、`**粗体**` 这些在文字里
# 是有意义的表演提示，但直接送进 TTS 会被逐字念出来——"星号叹气星号"。
#
# 和 strip_ai_tells 的区别：那个改的是「文风」（去掉客服腔/套话），
# 这个改的是「可朗读性」（去掉念不出来的符号与动作描写）。

# 星号包裹的动作：*叹气* / **粗体** / ***强调***
_ASTERISK_RE = re.compile(r"\*{1,}(?:(?!\*).)*?\*{1,}")
# Markdown 代码块与行内代码（念出来毫无意义）
_CODEBLOCK_RE = re.compile(r"```.*?```", re.S)
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
# Markdown 标题 / 引用 / 列表符号（保留正文）
_MD_HEAD_RE = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_MD_QUOTE_RE = re.compile(r"^\s{0,3}>\s?", re.M)
_MD_LIST_RE = re.compile(r"^\s{0,3}[-*+]\s+", re.M)
# 链接与图片：只留文字
_MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
# emoji / 特殊符号（TTS 会念"笑脸"或直接报错）
_EMOJI_RE = re.compile(
    "[" "\U0001F300-\U0001FAFF" "\U00002600-\U000027BF"
    "\U0001F1E0-\U0001F1FF" "\uFE0F" "\u200D" "]+")

# 需要整段丢弃的括号对（动作描写/旁白）
_BRACKET_PAIRS = (("[", "]"), ("(", ")"), ("<", ">"),
                  ("【", "】"), ("（", "）"), ("《", "》"))


def _drop_nested(text, left, right):
    """去掉 left/right 包裹的内容，支持嵌套。

    用深度计数而不是正则——正则处理不了 `（她笑了（很开心））` 这种嵌套。
    """
    if not text:
        return text
    out = []
    depth = 0
    for ch in text:
        if ch == left:
            depth += 1
        elif ch == right:
            if depth > 0:
                depth -= 1
        else:
            if depth == 0:
                out.append(ch)
    return "".join(out)


def tts_clean(text, drop_brackets=True, drop_asterisks=True,
              drop_markdown=True, drop_emoji=True):
    """把一段回复净化成「适合朗读」的纯文本。

    只给 TTS 用：调用方拿净化结果去合成音频，气泡/历史仍用原文。

    返回净化后的文本。全被清空时返回空串，调用方应回退到原文
    （否则会出现「没声音」的怪现象）。
    """
    s = _as_str(text)
    if not s:
        return ""

    if drop_markdown:
        s = _CODEBLOCK_RE.sub("", s)
        s = _INLINE_CODE_RE.sub(r"\1", s)     # 行内代码留内容
        s = _MD_LINK_RE.sub(r"\1", s)         # 链接留文字
        s = _MD_HEAD_RE.sub("", s)
        s = _MD_QUOTE_RE.sub("", s)
        s = _MD_LIST_RE.sub("", s)

    if drop_asterisks:
        s = _ASTERISK_RE.sub("", s)

    if drop_brackets:
        for left, right in _BRACKET_PAIRS:
            s = _drop_nested(s, left, right)

    if drop_emoji:
        s = _EMOJI_RE.sub("", s)

    # 收尾：合并空白、去掉因删除留下的孤立标点
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    s = re.sub(r"^[\s，,。.、；;：:]+", "", s)
    s = re.sub(r"[\s]+$", "", s)
    # 删除后可能出现「，，」「。。」这类连标点
    s = re.sub(r"([，,。.、；;：:])\1+", r"\1", s)
    return s.strip()


def tts_clean_or_raw(text):
    """净化后如果空了，回退原文（保证一定有东西可念）。"""
    cleaned = tts_clean(text)
    if cleaned:
        return cleaned
    return _as_str(text).strip()


# ── 一站式处理 ──────────────────────────────────────────────────

def polish(text, do_strip_tells=True, do_fillers=True):
    """对一条回复做去 AI 标记 + 填充音规整。

    返回 (新文本, 改动说明 dict)。
    """
    s = _as_str(text)
    info = {"tells": [], "filler_removed": 0, "ellipsis": False}

    if do_strip_tells:
        s, info["tells"] = strip_ai_tells(s)

    if do_fillers:
        s, removed = enforce_fillers(s)
        info["filler_removed"] = removed
        s2 = normalize_ellipsis(s)
        if s2 != s:
            info["ellipsis"] = True
            s = s2

    return s, info


def humanize_reply(text):
    """完整流程：去标记 → 规整 → 分条。

    返回 (条列表, 说明 dict)。
    条列表形如 [(文本, 延迟毫秒), ...]。
    """
    polished, info = polish(text)
    parts = split_for_sending(polished)
    info["parts"] = len(parts)
    return parts, info
