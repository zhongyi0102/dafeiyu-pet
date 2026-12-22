# -*- coding: utf-8 -*-
"""petcore.settings.partner_insights — 「她眼里的你」透明伴侣档案分区。

为伙伴设置页提供第 ⑤ 分区：
  - 共同刻度（相伴天数、累计通话次数、最长通话、专属称呼）
  - 懂你档案（4 维度活画像预览 + 一键回滚）
  - 正在惦记的事（open 惦记清单预览 + 一键已解决/划掉）
  - 导出记忆时光包 / 刷新档案

设计约束：
  - 顶层零 Qt 依赖，`format_insights_snapshot` 可在纯单测环境直接调用。
  - `relationship_milestones` 与 `time_capsule` 延迟导入，缺失时优雅降级。
"""

from __future__ import annotations

import importlib
import logging
import os
from datetime import date, datetime
from typing import Any

from petcore import ui_style
from petcore.memory import care_threads, user_portrait

_log = logging.getLogger(__name__)

INSIGHTS_GROUP_TITLE = "⑤ 她眼里的你（透明档案 · 可随时纠偏）"
INSIGHTS_GROUP_DESC = (
    "透明展示她对你的了解、共同相处刻度与正在惦记的事；"
    "觉得不准随时可回滚或划掉。"
)

_DIM_LABELS: tuple[tuple[str, str], ...] = (
    ("routine", "作息节奏"),
    ("comfort_style", "安抚偏好"),
    ("current_focus", "近期主线"),
    ("likes_dislikes", "喜好与雷区"),
)

_CATEGORY_LABELS: dict[str, str] = {
    "health": "健康",
    "work": "工作",
    "event": "大事",
    "mood": "情绪",
}


def _format_duration(seconds: int) -> str:
    """将秒数格式化为可读中文时长。"""
    sec = max(0, int(seconds))
    if sec < 60:
        return f"{sec} 秒"
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f"{mins} 分 {rem} 秒" if rem else f"{mins} 分钟"
    hours, mins = divmod(mins, 60)
    return f"{hours} 小时 {mins} 分" if mins else f"{hours} 小时"


def _infer_days_together(ms: dict[str, Any]) -> int:
    """优先读 days_together，缺失时按 first_met_date 推算。"""
    raw_days = ms.get("days_together")
    if raw_days is not None:
        try:
            return max(0, int(raw_days))
        except (TypeError, ValueError):
            pass
    first = str(ms.get("first_met_date") or "").strip()
    if not first:
        return 0
    try:
        start = datetime.strptime(first[:10], "%Y-%m-%d").date()
        return max(1, (date.today() - start).days + 1)
    except ValueError:
        return 0


def _load_milestone_text(app_dir: str) -> str:
    """延迟读取共同刻度信息，模块缺失时优雅回退。"""
    try:
        _rm = importlib.import_module("petcore.memory.relationship_milestones")

        ms = _rm.load_milestones(app_dir)
    except Exception as exc:
        _log.debug("[伙伴档案] relationship_milestones 暂不可用: %s", exc)
        return "相伴天数：暂未统计 · 累计通话：0 次 · 专属称呼：未设置"

    if not isinstance(ms, dict):
        return "相伴天数：暂未统计 · 累计通话：0 次 · 专属称呼：未设置"

    days = _infer_days_together(ms)
    try:
        total_calls = max(0, int(ms.get("total_calls") or 0))
    except (TypeError, ValueError):
        total_calls = 0
    try:
        longest_sec = max(0, int(ms.get("longest_call_sec") or 0))
    except (TypeError, ValueError):
        longest_sec = 0
    nickname = str(ms.get("custom_nickname") or "").strip()

    parts = [
        f"相伴 {days} 天" if days > 0 else "相伴天数：暂未统计",
        f"累计通话：{total_calls} 次",
    ]
    if longest_sec > 0:
        parts.append(f"最长通话：{_format_duration(longest_sec)}")
    parts.append(f"专属称呼：{nickname}" if nickname else "专属称呼：未设置")
    return " · ".join(parts)


def _format_portrait_text(portrait_state: dict[str, Any]) -> str:
    """将 4 维度活画像格式化为可读文本。"""
    dims = portrait_state.get("dimensions") if isinstance(portrait_state, dict) else {}
    if not isinstance(dims, dict):
        dims = {}
    lines: list[str] = []
    has_any = False
    for key, label in _DIM_LABELS:
        raw_items = dims.get(key)
        items = [str(x).strip() for x in raw_items if str(x).strip()] if isinstance(raw_items, list) else []
        if items:
            has_any = True
            lines.append(f"• {label}：{'；'.join(items)}")
        else:
            lines.append(f"• {label}：暂未记录")
    if not has_any:
        lines.append("（聊得越多，她会慢慢记住你的节奏与偏好）")
    return "\n".join(lines)


def _format_threads_preview(threads: list[dict[str, str]]) -> str:
    """将 open 惦记清单列表格式化为预览文本。"""
    if not threads:
        return "暂时没有正在惦记的事"
    lines: list[str] = []
    for idx, item in enumerate(threads, 1):
        cat = _CATEGORY_LABELS.get(item.get("category", ""), item.get("category", ""))
        topic = item.get("topic", "")
        prefix = f"[{cat}] " if cat else ""
        lines.append(f"{idx}. {prefix}{topic}")
    return "\n".join(lines)


def format_insights_snapshot(app_dir: str) -> dict[str, Any]:
    """聚合「她眼里的你」只读快照（纯逻辑，零 Qt 依赖）。

    返回：
      {
        "portrait_text": str,
        "threads": [{"id": str, "topic": str, "category": str}, ...],
        "milestone_text": str,
      }
    """
    portrait_state = user_portrait.load_portrait(app_dir)
    portrait_text = _format_portrait_text(portrait_state)

    raw_threads = care_threads.load_threads(app_dir)
    open_threads: list[dict[str, str]] = []
    for item in raw_threads:
        if item.get("status") != "open":
            continue
        open_threads.append({
            "id": str(item.get("id") or ""),
            "topic": str(item.get("topic") or ""),
            "category": str(item.get("category") or ""),
        })

    milestone_text = _load_milestone_text(app_dir)
    return {
        "portrait_text": portrait_text,
        "threads": open_threads,
        "milestone_text": milestone_text,
    }


def _set_page_status(page: Any, text: str, color: str = "#1a9e5c") -> None:
    """安全调用设置页底部状态条。"""
    setter = getattr(page, "_set_status", None)
    if callable(setter):
        try:
            setter(text, color)
        except Exception as exc:
            _log.debug("[伙伴档案] 更新状态条失败: %s", exc)


def _refresh_insights_ui(page: Any, app_dir: str) -> dict[str, Any]:
    """从磁盘重新加载并刷新第 ⑤ 分区全部显示控件。"""
    snap = format_insights_snapshot(app_dir)
    page._pt_ins_snapshot = snap
    page._pt_ins_milestone.setText(snap["milestone_text"])
    page._pt_ins_portrait.setPlainText(snap["portrait_text"])
    page._pt_ins_threads.setPlainText(_format_threads_preview(snap["threads"]))
    return snap


def _on_rollback_portrait(page: Any, app_dir: str) -> None:
    """回滚一条懂你档案并刷新。"""
    ok = user_portrait.rollback_portrait(app_dir)
    _refresh_insights_ui(page, app_dir)
    if ok:
        _set_page_status(page, "已回滚一条懂你档案", "#1a9e5c")
    else:
        _set_page_status(page, "没有可回滚的档案历史", "#8a8f9c")


def _on_resolve_top_thread(page: Any, app_dir: str) -> None:
    """将排在最前的 open 惦记事项标为已解决并刷新。"""
    snap = format_insights_snapshot(app_dir)
    threads = snap.get("threads") or []
    if not threads:
        _refresh_insights_ui(page, app_dir)
        _set_page_status(page, "当前没有正在惦记的事", "#8a8f9c")
        return
    top = threads[0]
    ok = care_threads.resolve_thread(app_dir, top["id"])
    _refresh_insights_ui(page, app_dir)
    if ok:
        _set_page_status(page, f"已划掉：{top['topic'][:20]}", "#1a9e5c")
    else:
        _set_page_status(page, "划掉失败，请刷新重试", "#d9534f")


def _on_export_capsule(page: Any, app_dir: str) -> None:
    """延迟调用 time_capsule.export_time_capsule 导出记忆时光包。"""
    if os.environ.get("DFY_TEST_MODE") == "1":
        _set_page_status(page, "测试模式下跳过导出弹窗", "#8a8f9c")
        return
    try:
        _tc = importlib.import_module("petcore.memory.time_capsule")

        export_fn = getattr(_tc, "export_time_capsule", None)
    except Exception as exc:
        _log.debug("[伙伴档案] time_capsule 暂不可用: %s", exc)
        export_fn = None

    if not callable(export_fn):
        _set_page_status(page, "记忆时光包模块尚未就绪", "#8a8f9c")
        return

    R = page._settings_runtime
    qfd = R.get("QFileDialog")
    if qfd is None:
        try:
            from PySide6.QtWidgets import QFileDialog as qfd
        except Exception as exc:
            _log.warning("[伙伴档案] 无法打开文件对话框: %s", exc)
            _set_page_status(page, "无法打开保存对话框", "#d9534f")
            return

    default_name = f"记忆时光包_{date.today().isoformat()}.md"
    out_path, _flt = qfd.getSaveFileName(
        page,
        "导出记忆时光包",
        default_name,
        "Markdown 文件 (*.md);;JSON 文件 (*.json);;所有文件 (*.*)",
    )
    if not out_path:
        return
    try:
        export_fn(app_dir, out_path)
        _set_page_status(page, "记忆时光包已导出", "#1a9e5c")
    except Exception as exc:
        _log.warning("[伙伴档案] 导出记忆时光包失败: %s", exc)
        _set_page_status(page, f"导出失败: {str(exc)[:50]}", "#d9534f")


def _make_readonly_box(R: dict[str, Any], sec: Any, label: str, height: int) -> Any:
    """创建只读多行预览框并加入折叠分组。"""
    wrap = R["QWidget"]()
    v = R["QVBoxLayout"](wrap)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(3)
    lb = R["QLabel"](label)
    lb.setStyleSheet("font-size:12px;")
    v.addWidget(lb)
    ed = R["QTextEdit"]()
    ed.setReadOnly(True)
    ed.setFixedHeight(height)
    v.addWidget(ed)
    sec.body_add(wrap)
    return ed


def _make_button_row(R: dict[str, Any], sec: Any, buttons: list[tuple[str, int, Any]]) -> list[Any]:
    """创建靠右/顺序排列的按钮行并加入折叠分组。"""
    wrap = R["QWidget"]()
    row = R["QHBoxLayout"](wrap)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    row.addStretch(1)
    created: list[Any] = []
    for text, width, slot in buttons:
        btn = R["QPushButton"](text)
        btn.setFixedWidth(width)
        btn.clicked.connect(slot)
        row.addWidget(btn, 0)
        created.append(btn)
    sec.body_add(wrap)
    return created


def build_partner_insights_section(page: Any, ilay: Any) -> None:
    """在伙伴设置页构建第 ⑤ 分区「她眼里的你（透明档案 · 可随时纠偏）」。"""
    R = page._settings_runtime
    app_dir = str(R.get("APP_DIR") or "")
    sec = page._pt_group(ilay, INSIGHTS_GROUP_TITLE, INSIGHTS_GROUP_DESC)

    ms_title = R["QLabel"]("共同刻度")
    ms_title.setStyleSheet("font-size:12px;font-weight:bold;")
    sec.body_add(ms_title)

    page._pt_ins_milestone = R["QLabel"]("")
    page._pt_ins_milestone.setWordWrap(True)
    page._pt_ins_milestone.setStyleSheet(ui_style.HINT)
    sec.body_add(page._pt_ins_milestone)

    page._pt_ins_portrait = _make_readonly_box(R, sec, "懂你档案（4 维度）", 96)
    page._pt_ins_rb_btn = _make_button_row(
        R,
        sec,
        [("回滚一条", 92, lambda: _on_rollback_portrait(page, app_dir))],
    )[0]

    page._pt_ins_threads = _make_readonly_box(R, sec, "正在惦记的事", 72)
    page._pt_ins_resolve_btn = _make_button_row(
        R,
        sec,
        [("已解决/划掉", 104, lambda: _on_resolve_top_thread(page, app_dir))],
    )[0]

    btns = _make_button_row(
        R,
        sec,
        [
            ("导出记忆时光包", 124, lambda: _on_export_capsule(page, app_dir)),
            ("刷新档案", 88, lambda: (_refresh_insights_ui(page, app_dir), _set_page_status(page, "档案已刷新", "#1a9e5c"))),
        ],
    )
    page._pt_ins_export_btn, page._pt_ins_refresh_btn = btns[0], btns[1]

    _refresh_insights_ui(page, app_dir)
