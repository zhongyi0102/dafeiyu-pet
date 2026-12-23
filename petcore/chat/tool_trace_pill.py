# -*- coding: utf-8 -*-
"""tool_trace_pill.py — 单行可折叠内联工具/思考轨迹胶囊（方案 B Phase 1）。

设计要点：
- 默认折叠单行高度 <= 28px，窄窗（420–560px）下超长文本自动 ElideRight 截断；
- 多工具连续调用自动合并为 1 条汇总胶囊（如 `✓ 已执行 2 个工具 · 0.9s ▸`）；
- 点击胶囊头平滑展开/收起每个工具的名称、耗时与紧凑摘要；
- 向后兼容：无 traces 时完全隐藏，不占气泡空间。
"""
from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

PILL_COLLAPSED_MAX_H = 28

_TOOL_LABELS = {
    "web_search": "联网搜索",
    "fetch_url": "读取网页",
    "get_weather": "查询天气",
    "read_aloud": "语音朗读",
    "set_reminder": "设置提醒",
    "save_memory": "写入记忆",
    "recall_memory": "检索记忆",
    "sing_song": "点歌翻唱",
    "look_screen": "看看屏幕",
}


def normalize_tool_traces(traces: Sequence[Any] | None) -> list[dict[str, Any]]:
    """把 Deep Dialogue V2 / 历史记录里的 tool_traces 归一化为统一结构。"""
    out: list[dict[str, Any]] = []
    if not traces:
        return out
    for raw in traces:
        if not isinstance(raw, dict):
            continue
        name = str(
            raw.get("name")
            or raw.get("tool_name")
            or raw.get("tool")
            or "tool"
        ).strip()
        if not name:
            name = "tool"
        elapsed_ms = 0.0
        if raw.get("elapsed_ms") is not None:
            try:
                elapsed_ms = max(0.0, float(raw["elapsed_ms"]))
            except (TypeError, ValueError):
                elapsed_ms = 0.0
        elif raw.get("duration_ms") is not None:
            try:
                elapsed_ms = max(0.0, float(raw["duration_ms"]))
            except (TypeError, ValueError):
                elapsed_ms = 0.0
        elif raw.get("elapsed_s") is not None:
            try:
                elapsed_ms = max(0.0, float(raw["elapsed_s"]) * 1000.0)
            except (TypeError, ValueError):
                elapsed_ms = 0.0
        status = str(raw.get("status") or "").strip().lower()
        ok = raw.get("ok")
        if ok is None:
            ok = status not in ("error", "failed", "timeout", "blocked")
        else:
            ok = bool(ok)
        summary = str(
            raw.get("summary")
            or raw.get("result_preview")
            or raw.get("args_preview")
            or raw.get("detail")
            or ""
        ).strip()
        if len(summary) > 120:
            summary = summary[:117] + "…"
        out.append({
            "name": name,
            "elapsed_ms": round(elapsed_ms, 1),
            "ok": ok,
            "summary": summary,
        })
    return out


def _display_tool_name(name: str) -> str:
    return _TOOL_LABELS.get(name, name)


def _fmt_elapsed(total_ms: float) -> str:
    if total_ms <= 0:
        return ""
    if total_ms < 100:
        return f"{int(round(total_ms))}ms"
    return f"{total_ms / 1000.0:.1f}s"


def format_trace_summary(traces: Sequence[dict[str, Any]], expanded: bool = False) -> str:
    """生成单行胶囊汇总文案。"""
    items = normalize_tool_traces(traces)
    if not items:
        return ""
    all_ok = all(x.get("ok", True) for x in items)
    icon = "✓" if all_ok else "⚠"
    arrow = "▾" if expanded else "▸"
    total_ms = sum(float(x.get("elapsed_ms") or 0.0) for x in items)
    dur = _fmt_elapsed(total_ms)
    if len(items) == 1:
        label = _display_tool_name(items[0]["name"])
        core = f"{icon} 已调用 {label}"
    else:
        core = f"{icon} 已执行 {len(items)} 个工具"
    if dur:
        core = f"{core} · {dur}"
    return f"{core} {arrow}"


class _ElidedHeaderLabel(QLabel):
    """自动 ElideRight 截断的胶囊头标签，防止窄窗撑破气泡。"""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._full_text = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(60)
        self.setFixedHeight(22)

    def set_full_text(self, text: str):
        self._full_text = text or ""
        self._apply_elide()

    def full_text(self) -> str:
        return self._full_text

    def _apply_elide(self):
        avail = max(48, self.width() - 4)
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        super().setText(elided)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_elide()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ToolTracePill(QFrame):
    """单行可折叠内联工具/思考轨迹胶囊。"""

    toggled = Signal(bool)

    def __init__(self, traces: Sequence[Any] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ToolTracePill")
        self._traces: list[dict[str, Any]] = []
        self._expanded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 2, 8, 2)
        root.setSpacing(4)

        self._head_row = QHBoxLayout()
        self._head_row.setContentsMargins(0, 0, 0, 0)
        self._head_row.setSpacing(4)

        self._header = _ElidedHeaderLabel(self)
        self._header.setObjectName("ToolTracePillHeader")
        self._header.clicked.connect(self.toggle)
        self._head_row.addWidget(self._header, 1)
        root.addLayout(self._head_row)

        self._details = QWidget(self)
        self._details.setObjectName("ToolTracePillDetails")
        self._details_lay = QVBoxLayout(self._details)
        self._details_lay.setContentsMargins(2, 2, 2, 4)
        self._details_lay.setSpacing(3)
        self._details.hide()
        root.addWidget(self._details)

        self._apply_style()
        self.set_traces(traces or [])

    def _apply_style(self):
        self.setStyleSheet(
            "QFrame#ToolTracePill{"
            "background:rgba(120,136,168,0.10);"
            "border:1px solid rgba(120,136,168,0.22);"
            "border-radius:10px;}"
            "QLabel#ToolTracePillHeader{"
            "color:#5a657d;font-size:11px;background:transparent;border:none;}"
            "QLabel#ToolTraceItem{"
            "color:#68738c;font-size:11px;background:transparent;border:none;}"
        )

    def set_traces(self, traces: Sequence[Any] | None):
        """设置并渲染轨迹；空轨迹自动隐藏。"""
        self._traces = normalize_tool_traces(traces)
        self._rebuild_details()
        if not self._traces:
            self._expanded = False
            self._details.hide()
            self.setMaximumHeight(PILL_COLLAPSED_MAX_H)
            self.hide()
            return
        self._sync_header()
        self.set_expanded(False, emit_signal=False)
        self.show()

    def traces(self) -> list[dict[str, Any]]:
        return list(self._traces)

    def is_expanded(self) -> bool:
        return self._expanded

    def summary_text(self) -> str:
        return self._header.full_text()

    def toggle(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool, emit_signal: bool = True):
        self._expanded = bool(expanded) and bool(self._traces)
        self._details.setVisible(self._expanded)
        if self._expanded:
            self.setMaximumHeight(16777215)
        else:
            self.setMaximumHeight(PILL_COLLAPSED_MAX_H)
        self._sync_header()
        self.updateGeometry()
        if emit_signal:
            self.toggled.emit(self._expanded)

    def _sync_header(self):
        txt = format_trace_summary(self._traces, expanded=self._expanded)
        self._header.set_full_text(txt)
        self.setToolTip(txt)

    def _rebuild_details(self):
        while self._details_lay.count():
            item = self._details_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for t in self._traces:
            mark = "✓" if t.get("ok", True) else "⚠"
            name = _display_tool_name(t["name"])
            dur = _fmt_elapsed(float(t.get("elapsed_ms") or 0.0))
            parts = [f"{mark} {name}"]
            if dur:
                parts.append(dur)
            if t.get("summary"):
                parts.append(t["summary"])
            row = QLabel(" · ".join(parts), self._details)
            row.setObjectName("ToolTraceItem")
            row.setWordWrap(True)
            self._details_lay.addWidget(row)


def extract_turn_tool_traces(win, usage: Any = None) -> list[dict[str, Any]]:
    """从本轮 worker 或 usage 中收集 Deep Dialogue V2 工具轨迹。"""
    raw: list[Any] = []
    worker = getattr(win, "worker", None)
    if worker is not None:
        wt = getattr(worker, "last_tool_traces", None)
        if wt:
            raw.extend(wt)
    if isinstance(usage, dict) and usage.get("tool_traces"):
        if not raw:
            raw.extend(usage.get("tool_traces") or [])
    pending = getattr(win, "_turn_tool_traces", None)
    if pending:
        raw.extend(pending)
        win._turn_tool_traces = []
    return normalize_tool_traces(raw)


def attach_traces_to_bubble(bubble, traces: Sequence[Any] | None) -> list[dict[str, Any]]:
    """把工具轨迹挂到 ChatBubble 上，返回归一化后的轨迹列表。"""
    norm = normalize_tool_traces(traces)
    if not norm or bubble is None:
        return norm
    setter = getattr(bubble, "set_tool_traces", None)
    if callable(setter):
        setter(norm)
    return norm
