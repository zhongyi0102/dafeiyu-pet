# -*- coding: utf-8 -*-
"""聊天跨会话全文搜索与会话导出（Markdown / TXT）纯逻辑模块（零 Qt 依赖）。"""
import re
import time


def _clean_snippet(text: str, query_low: str, radius: int = 24) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return ""
    idx = raw.lower().find(query_low)
    if idx < 0:
        return raw[: radius * 2]
    start = max(0, idx - radius)
    end = min(len(raw), idx + len(query_low) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(raw) else ""
    return f"{prefix}{raw[start:end]}{suffix}"


def search_sessions(sessions: list[dict], query: str) -> list[tuple[dict, str]]:
    """按关键词跨会话搜索标题、正文与语音原文。

    返回 [(session_dict, hit_snippet), ...]；空关键词返回全部会话且 snippet 为空。
    """
    q = (query or "").strip()
    if not q:
        return [(s, "") for s in sessions]
    ql = q.lower()
    out: list[tuple[dict, str]] = []
    for s in sessions:
        title = str(s.get("title") or "")
        hit = ""
        if ql in title.lower():
            hit = f"标题命中：{title}"
        else:
            for m in reversed(s.get("messages") or []):
                if not isinstance(m, dict):
                    continue
                for field in ("content", "voice_text"):
                    val = str(m.get(field) or "")
                    if val and ql in val.lower():
                        hit = _clean_snippet(val, ql)
                        break
                if hit:
                    break
        if hit:
            out.append((s, hit))
    return out


def safe_export_filename(title: str, ext: str = "md") -> str:
    """把会话标题清洗为合法的 Windows 导出文件名。"""
    clean = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (title or "").strip()).strip(" ._")
    base = (clean or "聊天记录")[:40]
    ext_clean = (ext or "md").lstrip(".").lower()
    return f"{base}.{ext_clean}"


def _fmt_msg_time(ts) -> str:
    try:
        v = float(ts)
        if v > 0:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(v))
    except (TypeError, ValueError):
        pass
    return ""


def export_session_markdown(session: dict, pet_name: str = "大肥鱼") -> str:
    """将单个会话导出为易读的 Markdown 文本。"""
    title = (session.get("title") or "未命名对话").strip()
    updated = (session.get("updated") or "").strip()
    lines = [f"# {title}", ""]
    if updated:
        lines.append(f"> 最近更新：{updated}")
        lines.append("")
    summary = (session.get("summary") or "").strip()
    if summary:
        lines.extend(["## 历史摘要", "", summary, ""])
    lines.extend(["## 对话记录", ""])
    for m in session.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = "我" if m.get("role") == "user" else (pet_name or "大肥鱼")
        ts = _fmt_msg_time(m.get("ts"))
        header = f"### {role}" + (f"（{ts}）" if ts else "")
        body = (m.get("content") or "").strip()
        vt = (m.get("voice_text") or "").strip()
        if m.get("voice") and vt and vt != body:
            body = f"{body}\n\n> 语音原文：{vt}" if body else f"> 语音原文：{vt}"
        if m.get("image"):
            body = f"{body}\n\n`[图片: {m['image']}]`" if body else f"`[图片: {m['image']}]`"
        lines.extend([header, "", body or "（空消息）", ""])
    return "\n".join(lines).rstrip() + "\n"


def export_session_txt(session: dict, pet_name: str = "大肥鱼") -> str:
    """将单个会话导出为纯文本 TXT。"""
    title = (session.get("title") or "未命名对话").strip()
    lines = [f"=== {title} ===", ""]
    for m in session.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = "我" if m.get("role") == "user" else (pet_name or "大肥鱼")
        ts = _fmt_msg_time(m.get("ts"))
        head = f"[{ts}] {role}:" if ts else f"{role}:"
        body = (m.get("content") or "").strip()
        vt = (m.get("voice_text") or "").strip()
        if m.get("voice") and vt and vt != body:
            body = f"{body}（语音原文：{vt}）" if body else f"（语音原文：{vt}）"
        lines.append(head)
        lines.append(body or "（空消息）")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def filter_memories(items: list[dict], query: str = "", kind: str = "all") -> list[dict]:
    """按类型（all / pinned / manual / auto）与关键词过滤长期记忆列表。"""
    q = (query or "").strip().lower()
    k = (kind or "all").strip().lower()
    out = []
    for m in items or []:
        if not isinstance(m, dict):
            continue
        is_pinned = bool(m.get("pinned"))
        is_auto = m.get("source") == "auto"
        if k == "pinned" and not is_pinned:
            continue
        if k == "manual" and (is_auto or is_pinned):
            continue
        if k == "auto" and (not is_auto or is_pinned):
            continue
        if q:
            hay = f"#{m.get('id', '')} {m.get('text', '')}".lower()
            if q not in hay:
                continue
        out.append(m)
    return out
