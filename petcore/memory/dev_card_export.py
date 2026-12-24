# -*- coding: utf-8 -*-
"""愿望直通开发卡与月度关系报告（纯 Python 业务逻辑层）。"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from collections import Counter
from datetime import datetime
from typing import Any

from petcore.memory.feature_wishlist import FeatureWishlist

logger = logging.getLogger(__name__)

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "***"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.]{6,}", re.IGNORECASE), "***"),
    (re.compile(r"(?<![0-9])1[3-9]\d{9}(?![0-9])"), "***"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***"),
)

_SONG_REQ_RE = re.compile(
    r"(?:点歌|点一首|唱一首|帮我唱|来一首|给我唱|翻唱一下|想听你唱)"
)
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,4}|[A-Za-z][A-Za-z0-9_]{2,15}")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")

_STOPWORDS: frozenset[str] = frozenset(
    {
        "我们", "你们", "他们", "这个", "那个", "什么", "怎么", "为什么",
        "可以", "不能", "一下", "一点", "一个", "今天", "明天", "昨天",
        "现在", "已经", "还是", "就是", "不是", "没有", "觉得", "知道",
        "真的", "感觉", "有点", "然后", "因为", "所以", "如果", "但是",
        "而且", "或者", "帮我", "大肥鱼", "你好", "好的", "谢谢", "哈哈",
    }
)


def _sanitize_text(text: Any, max_len: int = 300) -> str:
    """脱敏敏感信息并规整空白。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = raw
    for pattern, repl in _REDACT_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def _safe_filename_part(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-]", "_", str(raw or "").strip())
    return cleaned or fallback


def _atomic_write_text(path: str, content: str) -> None:
    """原子写文本文件（同目录临时文件 + os.replace）。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.debug("atomic write text failed (%s): %s", path, exc)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception as cleanup_exc:
            logger.debug("cleanup temp text file failed (%s): %s", tmp_path, cleanup_exc)
        raise


def _load_json_safe(path: str) -> Any:
    """容错读取 JSON 文件，缺失或损坏返回 None。"""
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        logger.debug("load json failed (%s): %s", path, exc)
        return None


def export_wishlist_item_to_card(item: dict[str, Any]) -> str:
    """把 FeatureWishlist 单条记录导出为标准 Markdown 开发任务卡。"""
    item_id = _sanitize_text(item.get("id", "unknown"), max_len=60) or "unknown"
    title = _sanitize_text(item.get("title", "未命名愿望"), max_len=100) or "未命名愿望"
    priority = _sanitize_text(item.get("priority", "P2"), max_len=16) or "P2"
    category = _sanitize_text(item.get("category", "capability"), max_len=40) or "capability"
    status = _sanitize_text(item.get("status", "proposed"), max_len=24) or "proposed"
    votes = int(item.get("votes", 1) or 1)
    reason = _sanitize_text(item.get("reason", ""), max_len=240) or "用户多次表达该需求"

    raw_evidence = item.get("evidence")
    evidence_list: list[str] = []
    if isinstance(raw_evidence, list):
        for ev in raw_evidence:
            cleaned = _sanitize_text(ev, max_len=160)
            if cleaned:
                evidence_list.append(cleaned)
    elif isinstance(raw_evidence, str) and raw_evidence.strip():
        evidence_list.append(_sanitize_text(raw_evidence, max_len=160))

    lines = [
        f"# 开发任务卡：{title}",
        "",
        "## 基本信息",
        f"- **任务 ID**：`{item_id}`",
        f"- **优先级**：`{priority}`（票数：{votes}）",
        f"- **分类 / 状态**：`{category}` / `{status}`",
        "",
        "## 触发原因与证据",
        f"- **触发原因**：{reason}",
    ]
    if evidence_list:
        lines.append("- **原始证据**：")
        for ev in evidence_list:
            lines.append(f"  - {ev}")
    else:
        lines.append("- **原始证据**：暂无")

    lines.extend(
        [
            "",
            "## 项目约束红线",
            "- 不改 UI（除非需求明确要求调整界面）",
            "- 纯逻辑层不依赖 PySide6/Qt，保持单函数 <= 80 行、单文件 <= 20 KB",
            "- 测试隔离：使用 `tmp_path` / `DFY_APP_DIR` 与 `DFY_TEST_MODE=1`，绝不碰真实数据",
            "- 前缀缓存稳定：新增内容不得让 system 提示词前缀变动",
            "- 数据落盘前脱敏 API Key / 手机号 / 邮箱为 `***`",
            "",
            "## 建议验收标准",
            f"- [ ] 完成「{title}」核心逻辑并具备容错降级能力",
            "- [ ] 补充独立 pytest 单元测试覆盖正常路径与异常边界",
            "- [ ] `ruff check` 与架构红线检查全部通过",
            "- [ ] 回归现有测试套件无破坏",
        ]
    )
    return "\n".join(lines) + "\n"


def export_approved_dev_cards(data_dir: str, out_dir: str) -> list[str]:
    """导出 data_dir 下所有 approved 愿望为 dev_card_<id>.md。"""
    try:
        wishlist = FeatureWishlist(data_dir)
        approved = wishlist.list_items(status="approved", limit=100)
    except Exception as exc:
        logger.debug("load approved wishlist failed (%s): %s", data_dir, exc)
        return []
    if not approved:
        return []

    os.makedirs(out_dir, exist_ok=True)
    written: list[str] = []
    for idx, item in enumerate(approved, start=1):
        safe_id = _safe_filename_part(str(item.get("id", "")), f"item_{idx}")
        out_path = os.path.join(out_dir, f"dev_card_{safe_id}.md")
        card_md = export_wishlist_item_to_card(item)
        _atomic_write_text(out_path, card_md)
        written.append(out_path)
    return written


def _extract_month_from_value(val: Any) -> str:
    """从时间戳或日期字符串提取 YYYY-MM，解析失败返回空串。"""
    if isinstance(val, (int, float)) and val > 0:
        ts = float(val) / 1000.0 if val > 1e12 else float(val)
        try:
            return datetime.fromtimestamp(ts).strftime("%Y-%m")
        except Exception as exc:
            logger.debug("parse numeric timestamp failed (%s): %s", val, exc)
            return ""
    if isinstance(val, str):
        text = val.strip()
        if len(text) >= 7 and _MONTH_RE.match(text[:7]):
            return text[:7]
    return ""


def _is_song_message(role: str, content: str, msg: dict[str, Any]) -> bool:
    """判断消息是否属于点歌或翻唱互动。"""
    if role == "user" and _SONG_REQ_RE.search(content):
        return True
    if role == "assistant":
        voice_path = str(msg.get("voice") or msg.get("audio") or "")
        if content.startswith("🎵"):
            return True
        if voice_path and ("翻唱" in voice_path or "cover" in voice_path.lower()):
            return True
    return False


def _collect_chat_stats(app_dir: str, target_month: str) -> dict[str, Any]:
    """只读汇总 chats.json 本月消息数、点歌次数与高频词。"""
    path = os.path.join(app_dir, "data", "chat", "chats.json")
    data = _load_json_safe(path)
    sessions: list[dict[str, Any]] = []
    if isinstance(data, dict) and isinstance(data.get("sessions"), list):
        sessions = [s for s in data["sessions"] if isinstance(s, dict)]
    elif isinstance(data, list):
        sessions = [s for s in data if isinstance(s, dict)]

    total_msgs = 0
    user_msgs = 0
    assistant_msgs = 0
    song_count = 0
    word_counter: Counter[str] = Counter()

    for sess in sessions:
        if sess.get("id") == "growth_journal":
            continue
        sess_month = _extract_month_from_value(
            sess.get("updated") or sess.get("created")
        )
        messages = sess.get("messages")
        if not isinstance(messages, list):
            continue
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            msg_month = (
                _extract_month_from_value(msg.get("ts"))
                or _extract_month_from_value(msg.get("timestamp"))
                or _extract_month_from_value(msg.get("time"))
                or _extract_month_from_value(msg.get("created"))
                or sess_month
            )
            if msg_month != target_month:
                continue
            role = str(msg.get("role", ""))
            content = _sanitize_text(msg.get("content", ""), max_len=500)
            total_msgs += 1
            if role == "user":
                user_msgs += 1
                for tok in _TOKEN_RE.findall(content):
                    low = tok.lower()
                    if low not in _STOPWORDS and not low.isdigit():
                        word_counter[low] += 1
            elif role == "assistant":
                assistant_msgs += 1
            if _is_song_message(role, content, msg):
                song_count += 1

    top_keywords = [
        {"word": w, "count": c} for w, c in word_counter.most_common(6)
    ]
    return {
        "message_count": total_msgs,
        "user_message_count": user_msgs,
        "assistant_message_count": assistant_msgs,
        "song_request_count": song_count,
        "top_keywords": top_keywords,
    }


def _collect_memory_stats(app_dir: str) -> dict[str, Any]:
    """只读汇总习惯账本、愿望清单与碎片想法统计。"""
    mem_dir = os.path.join(app_dir, "data", "memory")

    habits_raw = _load_json_safe(os.path.join(mem_dir, "habits_ledger.json"))
    habits_list = (
        habits_raw.get("habits", [])
        if isinstance(habits_raw, dict)
        else (habits_raw if isinstance(habits_raw, list) else [])
    )
    habits = [h for h in habits_list if isinstance(h, dict)]
    active_habits = [
        _sanitize_text(h.get("rule", ""), max_len=80)
        for h in habits
        if h.get("status") in ("active", "trial") and h.get("rule")
    ]

    wish_raw = _load_json_safe(os.path.join(mem_dir, "feature_wishlist.json"))
    wish_list = (
        wish_raw.get("items", [])
        if isinstance(wish_raw, dict)
        else (wish_raw if isinstance(wish_raw, list) else [])
    )
    wishes = [w for w in wish_list if isinstance(w, dict)]
    wish_by_status = Counter(str(w.get("status", "proposed")) for w in wishes)

    ideas_raw = _load_json_safe(os.path.join(mem_dir, "ideas_inbox.json"))
    ideas_list = (
        ideas_raw.get("items", [])
        if isinstance(ideas_raw, dict)
        else (ideas_raw if isinstance(ideas_raw, list) else [])
    )
    ideas = [i for i in ideas_list if isinstance(i, dict)]
    ideas_by_cat = Counter(str(i.get("category", "memo")) for i in ideas)
    ideas_open = sum(1 for i in ideas if i.get("status") == "open")
    ideas_done = sum(1 for i in ideas if i.get("status") == "done")

    return {
        "habits_total": len(habits),
        "active_habits_count": len(active_habits),
        "active_habits": active_habits[:10],
        "wishlist_total": len(wishes),
        "wishlist_proposed": wish_by_status.get("proposed", 0),
        "wishlist_approved": wish_by_status.get("approved", 0),
        "wishlist_implemented": wish_by_status.get("implemented", 0),
        "ideas_total": len(ideas),
        "ideas_open": ideas_open,
        "ideas_done": ideas_done,
        "ideas_by_category": {
            "buy": ideas_by_cat.get("buy", 0),
            "idea": ideas_by_cat.get("idea", 0),
            "memo": ideas_by_cat.get("memo", 0),
        },
    }


def _render_monthly_markdown(month_label: str, stats: dict[str, Any]) -> str:
    """渲染简洁中文月度关系报告 Markdown。"""
    kw_list = stats.get("top_keywords") or []
    kw_text = (
        "、".join(f"{k['word']}({k['count']})" for k in kw_list)
        if kw_list
        else "暂无明显高频词"
    )
    active_habits = stats.get("active_habits") or []
    cat_map = stats.get("ideas_by_category") or {}

    lines = [
        f"# 大肥鱼月度关系报告（{month_label}）",
        "",
        "## 本月陪伴互动",
        f"- 总消息数：{stats['message_count']} 条"
        f"（你说了 {stats['user_message_count']} 条，大肥鱼回复 {stats['assistant_message_count']} 条）",
        f"- 点歌 / 翻唱互动：{stats['song_request_count']} 次",
        f"- 本月高频词：{kw_text}",
        "",
        "## 默契习惯进展",
        f"- 生效中习惯：{stats['active_habits_count']} 条（累计记录 {stats['habits_total']} 条）",
    ]
    if active_habits:
        for rule in active_habits[:5]:
            lines.append(f"  - {rule}")
    else:
        lines.append("  - 暂无生效中的习惯")

    lines.extend(
        [
            "",
            "## 愿望清单进展",
            f"- 累计愿望：{stats['wishlist_total']} 条"
            f"（待定 {stats['wishlist_proposed']} / 已批准 {stats['wishlist_approved']} / 已实现 {stats['wishlist_implemented']}）",
            "",
            "## 碎片想法统计",
            f"- 累计捕获：{stats['ideas_total']} 条"
            f"（待处理 {stats['ideas_open']} / 已完成 {stats['ideas_done']}）",
            f"- 分类分布：想买 {cat_map.get('buy', 0)} / 灵感 {cat_map.get('idea', 0)} / 备忘 {cat_map.get('memo', 0)}",
        ]
    )
    return "\n".join(lines) + "\n"


def build_monthly_relationship_report(
    app_dir: str,
    month_str: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """汇总本月聊天/习惯/愿望/碎片数据，输出中文月报并归档到 monthly_<YYYY-MM>.md。"""
    base_dir = os.path.abspath(app_dir)
    ts = float(now) if now is not None else time.time()
    raw_month = str(month_str or "").strip()
    if _MONTH_RE.match(raw_month):
        month_label = raw_month
    else:
        month_label = datetime.fromtimestamp(ts).strftime("%Y-%m")

    chat_stats = _collect_chat_stats(base_dir, month_label)
    mem_stats = _collect_memory_stats(base_dir)
    stats: dict[str, Any] = {**chat_stats, **mem_stats}
    markdown = _render_monthly_markdown(month_label, stats)

    out_path = os.path.join(
        base_dir, "data", "memory", "growth", f"monthly_{month_label}.md"
    )
    try:
        _atomic_write_text(out_path, markdown)
    except Exception as exc:
        logger.debug("archive monthly report failed (%s): %s", out_path, exc)
        out_path = ""

    return {
        "month": month_label,
        "markdown": markdown,
        "path": out_path,
        "stats": stats,
    }
