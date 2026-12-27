# -*- coding: utf-8 -*-
"""chat_format.py — 聊天窗口的纯格式化工具函数。

从 ``petcore.chat`` 抽出（原 12 个顶层函数，约 238 行）。这些函数
只做「时间/大小/文案/HTML」的转换与渲染，不持有窗口状态、不碰配置，
和聊天窗口的交互逻辑无关。

``chat_requests.py`` / ``chat_sessions.py`` 也用到其中 4 个
（build_sing_hint / _wav_duration / _is_proactive_placeholder /
_proactive_label_text），``chat.py`` 保留同名 re-export 供它们继续引用。
"""

import html
import logging
import math
import os
import re
import time

from PySide6.QtGui import QFont, QFontMetrics, QTextDocument

from petcore.consts import (
    CHAT_CODE_FONT,
    _CHAT_CODE_RE,
    _LENGTH_LINE_RE,
    chat_render_html,
    log,
)


def _consts():
    """延迟取 consts 模块，用于读取可变全局（如主题）。"""
    from petcore import consts
    return consts


# Markdown 渲染用的模块级状态（原先在 chat.py 里，跟着函数一起搬来）。
# 两个必须处理的坑：
#   1) Qt 的 Markdown 解析器把「像 HTML 标签的东西」当标记处理，认不出来就整段
#      丢掉 —— `vector<int>` 只剩 `vector`，`<script>x</script>` 里正文直接消失。
#      所以先转义不认识的标签，只放行常见行内标签。
#   2) setMarkdown 对 ``` 代码块只给等宽字体，没有背景色也没有高亮。代码段因此
#      仍走原来 chat_render_html 的 <pre> 拼接（保住现有观感），只有普通段落
#      交给 setMarkdown。
_MD_BODY_RE = re.compile(r"<body[^>]*>(.*?)</body>", re.S | re.I)
_MD_SAFE_TAGS = frozenset((
    "a", "b", "i", "u", "s", "em", "strong", "code", "br", "p",
    "sub", "sup", "del", "ins", "kbd", "mark",
))
_MD_TAG_RE = re.compile(r"</?\s*([a-zA-Z][a-zA-Z0-9]*)\b[^<>]*>")
# 渲染结果缓存：同样文本 + 同样字体/主题不重复建 QTextDocument。
# 纯 dict（3.7+ 保序），超上限丢最早的一条，不用 lru_cache 以免锁在
# 长文本 key 上反复 hash。
_MD_CACHE = {}
_MD_CACHE_MAX = 256


def build_sing_hint(song_name=""):
    """唱歌场景的 system 追加指令。

    song_name: 曲库实际会播放的歌名。给了就明确要求模型唱这首——
    保证屏幕上的歌词和语音条里的音频是同一首。
    """
    base = (
        "\n\n【这一轮是唱歌请求——必须遵守】\n"
        "用户要你唱歌。你已经决定唱一首歌，**必须真的输出歌词**，"
        "不能写「我不好意思唱」这类推脱的话。\n"
        "格式：\n"
        "1. 开头一句很短的铺垫（不超过 15 字，不要括号动作，"
        "语气遵循人设）\n"
        "2. 直接输出歌词，每句一行，4~8 行\n"
        "3. 不写括号舞台动作\n"
        "4. 结尾最多一句短评\n")
    if song_name:
        base += (
            "\n【重要】你已经唱的是《%s》——输出**这首歌的歌词**"
            "（4~8 行），不要唱别的歌。\n" % song_name)
    return base




def _wav_duration(path):
    """从 WAV 头读精确时长（秒）。失败返回 0.0。"""
    try:
        import wave
        with wave.open(path, "rb") as w:
            fr = w.getframerate() or 1
            return w.getnframes() / float(fr)
    except Exception:
        return 0.0




def _fmt_time(ts):
    """时间戳 → 显示文本（三档）。

    今天 → 「14:32」
    昨天 → 「昨天 14:32」
    更早 → 「10月20日 14:32」
    """
    import datetime
    try:
        dt = datetime.datetime.fromtimestamp(float(ts))
    except Exception:
        return ""
    now = datetime.datetime.now()
    hm = dt.strftime("%H:%M")
    d = dt.date()
    today = now.date()
    if d == today:
        return hm
    if d == today - datetime.timedelta(days=1):
        return "昨天 " + hm
    return "%d月%d日 %s" % (dt.month, dt.day, hm)




def _fmt_time_with_day(ts):
    """时间分隔线专用：**总是带日期词**。

    _fmt_time 对今天只返回「14:32」，但作为分隔线单独一行时，
    只显示时间会让人不知道是哪天（截图里那条 `13:54` 就是这个情况）。
    这里改成「今天 14:32」，和 lobehub #22556 的 WeChat-style day divider 一致。
    """
    import datetime
    try:
        dt = datetime.datetime.fromtimestamp(float(ts))
    except Exception:
        return ""
    now = datetime.datetime.now()
    hm = dt.strftime("%H:%M")
    d = dt.date()
    today = now.date()
    if d == today:
        return "今天 " + hm
    if d == today - datetime.timedelta(days=1):
        return "昨天 " + hm
    if d == today - datetime.timedelta(days=2):
        return "前天 " + hm
    return "%d月%d日 %s" % (dt.month, dt.day, hm)


# 相邻两条消息间隔超过这个秒数才插时间分隔线
TIME_GAP_SEC = 300

# 主动搭话占位符（历史里保留，界面不渲染为用户气泡）
PROACTIVE_PLACEHOLDERS = ("[主动搭话]", "[主动打招呼]",
                          "[宠物主动搭话]")




def _is_proactive_placeholder(text):
    """该用户消息是否是主动搭话占位符。"""
    t = (text or "").strip()
    return t in PROACTIVE_PLACEHOLDERS




def _proactive_label_text(text):
    """占位符 → 气泡上的小灰标签文字。"""
    t = (text or "").strip()
    if t == "[主动打招呼]":
        return "主动打招呼"
    return "主动搭话"


def _proactive_notice_text(text):
    """主动占位符 → 居中灰色系统提示条文案（不渲染用户气泡）。"""
    t = (text or "").strip()
    if t == "[主动打招呼]":
        return "大肥鱼主动打了个招呼"
    return "大肥鱼主动找你聊了句"




def _fmt_size(n):
    """字节数 → 人类可读。"""
    try:
        n = float(n or 0)
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.0f %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f GB" % n




def _needs_time_divider(prev_ts, cur_ts):
    """两条消息之间是否要插时间线（间隔 > 5 分钟或跨天）。"""
    try:
        a, b = float(prev_ts), float(cur_ts)
    except Exception:
        return True
    if b - a < 0 or b - a >= TIME_GAP_SEC:
        return True
    import datetime
    try:
        return (datetime.datetime.fromtimestamp(a).date()
                != datetime.datetime.fromtimestamp(b).date())
    except Exception:
        return False




def _md_escape_unsafe_tags(text):
    """把 Markdown 里不认识的 HTML 标签转成字面量，避免正文被解析器吃掉。"""
    def _repl(m):
        if m.group(1).lower() in _MD_SAFE_TAGS:
            return m.group(0)
        return html.escape(m.group(0), quote=False)
    try:
        return _MD_TAG_RE.sub(_repl, text)
    except Exception:
        return html.escape(text or "", quote=False)




def _md_split_segments(text):
    """按 ``` 切成 [("text", "", 正文)] / [("code", 语言, 代码)] 两种段。"""
    out = []
    pos = 0
    for m in _CHAT_CODE_RE.finditer(text):
        if m.start() > pos:
            out.append(("text", "", text[pos:m.start()]))
        out.append(("code", (m.group(1) or "").strip(), m.group(2)))
        pos = m.end()
    if pos < len(text) or not out:
        out.append(("text", "", text[pos:]))
    return out




def _md_doc_body(text, font=None):
    """一段 Markdown → (body 内联 HTML, idealWidth)。

    只取 <body> 里面的部分：外面那层 Qt 生成的样式表会覆盖 QLabel 的
    QSS 字体，导致气泡文字字号/字族跟主题不一致。
    """
    doc = QTextDocument()
    try:
        doc.setDocumentMargin(0)
    except Exception:
        pass
    if font is not None:
        try:
            doc.setDefaultFont(font)
        except Exception:
            pass
    doc.setMarkdown(text)
    h = doc.toHtml()
    m = _MD_BODY_RE.search(h)
    body = m.group(1) if m else h
    try:
        ideal = float(doc.idealWidth())
    except Exception:
        ideal = 0.0
    return body, ideal




def chat_render_markdown(text, font=None, theme=None):
    """Markdown → 气泡 HTML，返回 (html, idealWidth)。

    代码段沿用 <pre> 原样式，普通段走 setMarkdown；任何一步失败都退回
    chat_render_html 的纯文本形态，宁可少渲染也不能白屏。
    """
    text = text or ""
    # _CHAT_THEME 是 consts 里的可变全局（主题切换会整体替换），
    # 不能在模块顶层 from-import（那样只会拿到导入那一刻的快照）。
    t = theme if theme is not None else _consts()._CHAT_THEME
    try:
        code_bg = t.get("code_bg") or "#f1f3f9"
    except Exception:
        code_bg = "#f1f3f9"
    try:
        fk = (font.family(), font.pixelSize(), font.weight())
    except Exception:
        fk = None
    key = (text, fk, code_bg)
    hit = _MD_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        parts = []
        width = 0.0
        for kind, _lang, body in _md_split_segments(text):
            if kind == "code":
                parts.append(
                    "<pre style=\"font-family:%s;background:%s;margin:6px 0;"
                    "padding:8px;border-radius:6px;white-space:pre-wrap;\">%s</pre>"
                    % (CHAT_CODE_FONT, code_bg, html.escape(body, quote=False)))
                continue
            if not body.strip():
                continue
            inner, ideal = _md_doc_body(_md_escape_unsafe_tags(body), font)
            parts.append(inner)
            if ideal > width:
                width = ideal
        if not parts:
            return chat_render_html(text), 0.0
        out = "".join(parts)
        if len(_MD_CACHE) >= _MD_CACHE_MAX:
            try:
                _MD_CACHE.pop(next(iter(_MD_CACHE)))
            except Exception:
                _MD_CACHE.clear()
        _MD_CACHE[key] = (out, width)
        return out, width
    except Exception as ex:
        log("[聊天] Markdown 渲染失败，退回纯文本: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)
        return chat_render_html(text), 0.0


