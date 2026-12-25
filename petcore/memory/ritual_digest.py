# -*- coding: utf-8 -*-
"""petcore.memory.ritual_digest — 记忆与仪式感静默投递助手（纯 Python 零 Qt）。

将总结类、非紧急的仪式感内容静默写入独立会话「大肥鱼成长日志」（绝不切走 `current`
主聊天会话，零桌面弹窗/气泡打扰）：
  1. 晚间碎片想法汇总：`IdeaCatcher.format_evening_digest()` -> `kind="idea_digest"`
     （状态持久化于 `data/memory/ritual_digest_state.json`，同日不重复推送）；
  2. 月度关系报告自动投递：月末最后 1 天 / 下月前 3 天（或 `force_monthly=True`）
     调用 `build_monthly_relationship_report` -> `kind="monthly_report"`
     （按 `YYYY-MM` 去重，同月不重复刷屏）。
"""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
import tempfile
import time
from datetime import date, datetime
from typing import Any

from petcore.memory.dev_card_export import build_monthly_relationship_report
from petcore.memory.growth_journal import GrowthJournal
from petcore.memory.idea_catcher import IdeaCatcher

_log = logging.getLogger(__name__)

STATE_FILENAME = "ritual_digest_state.json"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_MAX_SENT_MONTHS = 24


def state_path(app_dir: str | os.PathLike[str]) -> str:
    """返回仪式感投递去重状态文件路径：`data/memory/ritual_digest_state.json`。"""
    base = os.path.abspath(os.fspath(app_dir))
    return os.path.join(base, "data", "memory", STATE_FILENAME)


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".ritual_state_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError as cleanup_exc:
            _log.debug("[ritual_digest] 清理临时文件失败: %s", cleanup_exc)
        raise


def _load_state(path: str) -> dict[str, Any]:
    default: dict[str, Any] = {
        "version": 1,
        "last_idea_digest_date": "",
        "sent_monthly_reports": [],
    }
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return default
        last_date = str(raw.get("last_idea_digest_date") or "").strip()
        months_raw = raw.get("sent_monthly_reports")
        months: list[str] = []
        if isinstance(months_raw, list):
            for item in months_raw:
                m = str(item or "").strip()
                if _MONTH_RE.match(m) and m not in months:
                    months.append(m)
        return {
            "version": 1,
            "last_idea_digest_date": last_date if _DATE_RE.match(last_date) else "",
            "sent_monthly_reports": months[-_MAX_SENT_MONTHS:],
        }
    except Exception as exc:
        _log.debug("[ritual_digest] 读取去重状态失败（回退空状态）: %s", exc)
        return default


def _resolve_date(date_str: str, ts: float) -> tuple[str, date]:
    raw = str(date_str or "").strip()
    if _DATE_RE.match(raw):
        try:
            parsed = date.fromisoformat(raw)
            return raw, parsed
        except ValueError as exc:
            _log.debug("[ritual_digest] 非法 date_str=%r，回退时间戳: %s", raw, exc)
    dt = datetime.fromtimestamp(ts).date()
    return dt.isoformat(), dt


def _resolve_monthly_target(day: date, *, force_monthly: bool) -> str:
    """判断当前日期是否命中月报投递窗口，命中返回目标月份 YYYY-MM，否则返回空串。

    规则：
    - 当月最后 1 天：投递当月报告；
    - 下月前 3 天（1–3 日）：补投上月报告；
    - `force_monthly=True`：强制投递当月报告。
    """
    if force_monthly:
        return f"{day.year:04d}-{day.month:02d}"
    last_dom = calendar.monthrange(day.year, day.month)[1]
    if day.day == last_dom:
        return f"{day.year:04d}-{day.month:02d}"
    if day.day <= 3:
        prev_year = day.year - 1 if day.month == 1 else day.year
        prev_month = 12 if day.month == 1 else day.month - 1
        return f"{prev_year:04d}-{prev_month:02d}"
    return ""


def _save_state_safe(path: str, payload: dict[str, Any]) -> None:
    try:
        _atomic_write_json(path, payload)
    except Exception as exc:
        _log.warning("[ritual_digest] 保存去重状态失败（已隔离）: %s: %s", type(exc).__name__, exc)


def run_ritual_digests_safe(
    app_dir: str,
    *,
    date_str: str = "",
    now_ts: float | None = None,
    force_monthly: bool = False,
) -> dict[str, Any]:
    """静默执行晚间碎片汇总与月度关系报告投递，出错仅记 debug 日志，绝不抛异常。"""
    ts = float(now_ts) if now_ts is not None else time.time()
    day_str, day_obj = _resolve_date(date_str, ts)
    result: dict[str, Any] = {
        "date": day_str,
        "idea_digest_sent": False,
        "monthly_report_sent": False,
        "monthly_report_month": "",
        "monthly_report_path": "",
    }
    if not app_dir:
        return result

    base_dir = os.path.abspath(os.fspath(app_dir))
    mem_dir = os.path.join(base_dir, "data", "memory")
    st_path = state_path(base_dir)
    state = _load_state(st_path)
    journal = GrowthJournal(base_dir)

    # 1. 晚间碎片想法汇总（同日仅推送 1 次，推送后立即落盘防重）
    try:
        if state.get("last_idea_digest_date") != day_str:
            digest = IdeaCatcher(mem_dir).format_evening_digest(limit=10).strip()
            if digest:
                journal.post_message(digest, kind="idea_digest", ts=ts)
                state["last_idea_digest_date"] = day_str
                _save_state_safe(st_path, state)
                result["idea_digest_sent"] = True
    except Exception as exc:
        _log.warning("[ritual_digest] 晚间碎片汇总投递异常（已隔离）: %s: %s", type(exc).__name__, exc)

    # 2. 月度关系报告自动投递（月末最后 1 天 / 下月前 3 天 / force_monthly，同月不重复）
    try:
        target_month = _resolve_monthly_target(day_obj, force_monthly=force_monthly)
        sent_months: list[str] = list(state.get("sent_monthly_reports") or [])
        if target_month and target_month not in sent_months:
            report = build_monthly_relationship_report(
                base_dir,
                month_str=target_month,
                now=ts,
            )
            markdown = str(report.get("markdown") or "").strip()
            if markdown:
                journal.post_message(markdown, kind="monthly_report", ts=ts)
                sent_months.append(target_month)
                state["sent_monthly_reports"] = sent_months[-_MAX_SENT_MONTHS:]
                _save_state_safe(st_path, state)
                result["monthly_report_sent"] = True
                result["monthly_report_month"] = target_month
                result["monthly_report_path"] = str(report.get("path") or "")
    except Exception as exc:
        _log.warning("[ritual_digest] 月度关系报告投递异常（已隔离）: %s: %s", type(exc).__name__, exc)

    return result


__all__ = ["STATE_FILENAME", "run_ritual_digests_safe", "state_path"]
