"""独立「成长日志」会话推送与周报归档模块。"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

GROWTH_SESSION_ID = "growth_journal"
GROWTH_SESSION_TITLE = "大肥鱼成长日志"

_RE_API_KEY = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"
)
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_RE_CN_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_RE_PASSWORD = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|密码)\s*[:=：]\s*['\"]?([^\s,'\";}\]]+)"
)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _current_week_label() -> str:
    iso_year, iso_week, _ = datetime.now().isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def _redact_text(text: str) -> str:
    """脱敏 API key、手机号、邮箱与常见密码键值对。"""
    if not text:
        return ""
    redacted = _RE_API_KEY.sub("[REDACTED_KEY]", text)
    redacted = _RE_EMAIL.sub("[REDACTED_EMAIL]", redacted)
    redacted = _RE_CN_PHONE.sub("[REDACTED_PHONE]", redacted)
    redacted = _RE_PASSWORD.sub(r"\1=[REDACTED]", redacted)
    return redacted


def _atomic_write_text(path: str, content: str) -> None:
    """原子写文本文件（同目录临时文件 + os.replace）。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", dir=parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError as rm_err:
            logger.debug("清理临时文件失败: %s", rm_err)
        raise


def _empty_chat_store() -> dict[str, Any]:
    return {"sessions": [], "current": "", "updated": _now_str()}


def _new_growth_session(now_str: str) -> dict[str, Any]:
    return {
        "id": GROWTH_SESSION_ID,
        "title": GROWTH_SESSION_TITLE,
        "messages": [],
        "summary": "",
        "summarized_upto": 0,
        "mem_extracted_upto": 0,
        "created": now_str,
        "updated": now_str,
    }


def _safe_filename_part(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-]", "_", (raw or "").strip())
    return cleaned or fallback


class GrowthJournal:
    """管理独立「大肥鱼成长日志」聊天会话与 Markdown 归档。"""

    def __init__(self, app_dir: str) -> None:
        self.app_dir = os.path.abspath(app_dir)
        self.chats_path = os.path.join(self.app_dir, "data", "chat", "chats.json")
        self.archive_dir = os.path.join(self.app_dir, "data", "memory", "growth")

    def _load_chats(self) -> dict[str, Any]:
        if not os.path.exists(self.chats_path):
            return _empty_chat_store()
        try:
            with open(self.chats_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            logger.debug("读取 chats.json 失败，使用空结构容错: %s", exc)
            return _empty_chat_store()
        if not isinstance(data, dict):
            return _empty_chat_store()
        sessions = data.get("sessions")
        if not isinstance(sessions, list):
            data["sessions"] = []
        if "current" not in data or not isinstance(data.get("current"), str):
            data["current"] = ""
        if "updated" not in data or not isinstance(data.get("updated"), str):
            data["updated"] = _now_str()
        return data

    def _save_chats(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        _atomic_write_text(self.chats_path, payload)

    def _find_or_create_session(self, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        for sess in data["sessions"]:
            if isinstance(sess, dict) and sess.get("id") == GROWTH_SESSION_ID:
                if not isinstance(sess.get("messages"), list):
                    sess["messages"] = []
                if sess.get("title") != GROWTH_SESSION_TITLE:
                    sess["title"] = GROWTH_SESSION_TITLE
                    return sess, True
                return sess, False
        sess = _new_growth_session(_now_str())
        data["sessions"].append(sess)
        return sess, True

    def ensure_session(self) -> dict[str, Any]:
        """确保独立成长日志会话存在，且绝不修改 current 字段。"""
        data = self._load_chats()
        original_current = data.get("current", "")
        sess, created_or_changed = self._find_or_create_session(data)
        data["current"] = original_current
        if created_or_changed or not os.path.exists(self.chats_path):
            data["updated"] = _now_str()
            self._save_chats(data)
        return sess

    def post_message(
        self,
        content: str,
        *,
        kind: str = "digest",
        ts: float | None = None,
    ) -> dict[str, Any]:
        """向独立成长日志会话追加一条 assistant 消息，不修改 current。"""
        data = self._load_chats()
        original_current = data.get("current", "")
        sess, _ = self._find_or_create_session(data)
        now_str = _now_str()
        msg_ts = float(time.time() if ts is None else ts)
        msg: dict[str, Any] = {
            "role": "assistant",
            "content": _redact_text(str(content)),
            "ts": msg_ts,
            "meta": {"kind": str(kind)},
        }
        sess["messages"].append(msg)
        sess["updated"] = now_str
        data["current"] = original_current
        data["updated"] = now_str
        self._save_chats(data)
        return msg

    def _write_archive(self, filename: str, content: str) -> str:
        path = os.path.join(self.archive_dir, filename)
        _atomic_write_text(path, content)
        return path

    def post_daily_digest(
        self,
        *,
        new_habits: list[str],
        pending_questions: list[dict[str, Any]],
        wishlist_items: list[dict[str, Any]],
        date_str: str = "",
    ) -> str:
        """生成简洁中文日报，推送到成长日志会话并归档到 daily_{date_str}.md。"""
        day = _safe_filename_part(date_str, _today_str())
        lines = [f"# 大肥鱼成长日报（{day}）", ""]

        lines.append("## 新发现的习惯")
        if new_habits:
            for habit in new_habits:
                lines.append(f"- {_redact_text(str(habit))}")
        else:
            lines.append("- 暂无新增习惯")

        lines.extend(["", "## 待确认问题"])
        if pending_questions:
            for item in pending_questions:
                q_text = (
                    item.get("question")
                    or item.get("confirm_question")
                    or item.get("title")
                    or item.get("rule")
                    or str(item)
                )
                lines.append(f"- {_redact_text(str(q_text))}")
        else:
            lines.append("- 暂无待确认问题")

        lines.extend(["", "## 功能愿望清单"])
        if wishlist_items:
            for item in wishlist_items:
                w_text = item.get("title") or item.get("content") or str(item)
                lines.append(f"- [ ] {_redact_text(str(w_text))}")
        else:
            lines.append("- 暂无新愿望")

        markdown = "\n".join(lines).strip() + "\n"
        self.post_message(markdown, kind="digest")
        try:
            self._write_archive(f"daily_{day}.md", markdown)
        except Exception as exc:
            logger.debug("写入成长日报归档失败: %s", exc)
        return markdown

    def post_weekly_report(
        self,
        *,
        active_habits: list[dict[str, Any]],
        wishlist_items: list[dict[str, Any]],
        pacer_summary: dict[str, Any] | None = None,
        week_label: str = "",
    ) -> str:
        """生成带勾选框的成长周报，推送到成长日志会话并归档到 weekly_{week_label}.md。"""
        label = _safe_filename_part(week_label, _current_week_label())
        lines = [f"# 大肥鱼成长周报（{label}）", ""]

        lines.append("## 活跃习惯复盘")
        if active_habits:
            for habit in active_habits:
                name = habit.get("name") or habit.get("title") or habit.get("rule") or str(habit)
                count = habit.get("count")
                suffix = f"（本周 {count} 次）" if count is not None else ""
                lines.append(f"- [ ] {_redact_text(str(name))}{suffix}")
        else:
            lines.append("- 暂无活跃习惯记录")

        lines.extend(["", "## 本周节奏概览"])
        if pacer_summary:
            for key, val in pacer_summary.items():
                lines.append(f"- {_redact_text(str(key))}：{_redact_text(str(val))}")
        else:
            lines.append("- 暂无节奏统计数据")

        lines.extend(["", "## 下周功能愿望清单"])
        if wishlist_items:
            for item in wishlist_items:
                title = item.get("title") or item.get("content") or str(item)
                checked = "x" if item.get("done") else " "
                lines.append(f"- [{checked}] {_redact_text(str(title))}")
        else:
            lines.append("- [ ] 暂无新增愿望项")

        markdown = "\n".join(lines).strip() + "\n"
        self.post_message(markdown, kind="weekly_report")
        try:
            self._write_archive(f"weekly_{label}.md", markdown)
        except Exception as exc:
            logger.debug("写入成长周报归档失败: %s", exc)
        return markdown

    def post_fault_notice(self, module: str, err_summary: str) -> str:
        """记录异常日志并在成长日志会话发一条简短脱敏提示，绝不抛异常。"""
        safe_module = _redact_text(str(module or "unknown"))
        safe_err = _redact_text(str(err_summary or "未知异常"))
        notice = f"[系统提示] 模块「{safe_module}」本次执行遇到异常，已跳过：{safe_err}"
        logger.debug("成长日志故障提示: %s", notice)
        try:
            self.post_message(notice, kind="fault")
        except Exception as exc:
            logger.debug("推送故障提示到成长日志会话失败: %s", exc)
        return notice
