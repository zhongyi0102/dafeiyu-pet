# -*- coding: utf-8 -*-
"""task_hub.py — 翻唱/长任务状态桥接与 Sticky TaskBannerWidget（与聊天消息流解耦）。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

STAGE_NAMES = ("准备/分离", "转换", "混音", "完成")
MAX_QUEUE_SIZE = 3
CANCEL_CONFIRM_SEC = 30.0
COLLAPSED_HEIGHT = 34
EXPANDED_HEIGHT = 84


def parse_cover_stage(msg: str) -> tuple[int, str, str]:
    """从翻唱进度文案解析 (stage_idx 0..3, 简短阶段文案, 引擎标识)。"""
    raw = str(msg or "").strip()
    low = raw.lower()
    engine = ""
    if "colab" in low or "t4" in low or "云端" in raw:
        engine = "Colab T4"
    elif "本地" in raw or "local" in low or "cpu" in low:
        engine = "本地"

    if "完成" in raw and ("翻唱" in raw or raw == "完成！" or raw == "完成"):
        return 3, "已完成", engine
    if "[4/4]" in raw or "混音" in raw:
        return 2, "混音收尾", engine
    if "[3/4]" in raw or "音色" in raw or "转换" in raw or "seed-vc" in low:
        return 1, "音色转换", engine
    if "[2/4]" in raw or "分离" in raw or "人声" in raw or "伴奏" in raw:
        return 0, "人声分离", engine
    if "[1/4]" in raw or "搜索" in raw or "下载" in raw or "准备" in raw:
        return 0, "准备原曲", engine
    return 0, (raw[:16] if raw else "准备中"), engine


def estimate_eta_text(
    stage_idx: int,
    elapsed_sec: int,
    quick: bool = False,
    engine: str = "Colab T4",
) -> str:
    """估算剩余时间短标签（如 `~2m10s` / `~25s`）。"""
    if stage_idx >= 3:
        return "即将完成"
    if quick:
        total = 35 if engine == "Colab T4" else 85
    else:
        total = 180 if engine == "Colab T4" else 300
    rem = max(5, total - max(0, int(elapsed_sec)))
    if rem >= 60:
        mm, ss = divmod(rem, 60)
        return f"~{mm}m{ss:02d}s"
    return f"~{rem}s"


def fmt_elapsed(sec: int) -> str:
    """格式化已耗时（如 `42s` / `1m20s`）。"""
    sec = max(0, int(sec))
    if sec >= 60:
        mm, ss = divmod(sec, 60)
        return f"{mm}m{ss:02d}s"
    return f"{sec}s"


@dataclass
class CoverTaskState:
    """当前进行中与排队中的翻唱任务状态（纯数据，便于单测）。"""

    active: bool = False
    query: str = ""
    session_id: str = ""
    stage_idx: int = 0
    stage_text: str = "准备中"
    started_at: float = 0.0
    convert_started_at: float | None = None
    engine: str = "Colab T4"
    quick: bool = False
    job_gen: int = 0
    failed_err: str = ""
    failed_query: str = ""
    failed_quick: bool = False
    queue: list[dict] = field(default_factory=list)

    def start(
        self,
        query: str,
        session_id: str,
        *,
        quick: bool = False,
        engine: str = "Colab T4",
        now: float | None = None,
    ) -> int:
        ts = time.time() if now is None else float(now)
        self.active = True
        self.query = str(query or "").strip()
        self.session_id = str(session_id or "")
        self.stage_idx = 0
        self.stage_text = "准备原曲"
        self.started_at = ts
        self.convert_started_at = None
        self.engine = engine or "Colab T4"
        self.quick = bool(quick)
        self.failed_err = ""
        self.failed_query = ""
        self.failed_quick = False
        self.job_gen += 1
        return self.job_gen

    def update_progress(self, msg: str, *, now: float | None = None) -> None:
        idx, short_txt, eng = parse_cover_stage(msg)
        if eng:
            self.engine = eng
        if idx == 1 and self.convert_started_at is None:
            self.convert_started_at = time.time() if now is None else float(now)
        self.stage_idx = max(self.stage_idx, idx)
        if short_txt:
            self.stage_text = short_txt

    def elapsed_sec(self, now: float | None = None) -> int:
        if not self.active or not self.started_at:
            return 0
        ts = time.time() if now is None else float(now)
        return max(0, int(ts - self.started_at))

    def convert_elapsed_sec(self, now: float | None = None) -> float:
        if not self.active or self.stage_idx != 1:
            return 0.0
        base = self.convert_started_at if self.convert_started_at is not None else self.started_at
        if not base:
            return 0.0
        ts = time.time() if now is None else float(now)
        return max(0.0, ts - base)

    def needs_cancel_confirm(self, now: float | None = None) -> bool:
        """转换阶段运行超过 30s 时需要轻量气泡二次确认。"""
        return self.active and self.stage_idx == 1 and self.convert_elapsed_sec(now) > CANCEL_CONFIRM_SEC

    def finish(self) -> None:
        self.active = False
        self.query = ""
        self.session_id = ""
        self.stage_idx = 0
        self.stage_text = ""
        self.started_at = 0.0
        self.convert_started_at = None

    def mark_failed(self, query: str, err: str, *, quick: bool = False) -> None:
        self.finish()
        self.failed_query = str(query or "").strip()
        self.failed_err = str(err or "翻唱失败").strip()
        self.failed_quick = bool(quick)

    def clear_failed(self) -> None:
        self.failed_query = ""
        self.failed_err = ""
        self.failed_quick = False

    def enqueue(self, item: dict) -> tuple[bool, int]:
        """FIFO 入队（最多 MAX_QUEUE_SIZE 首），返回 (是否入队成功, 排队位次 1-based)。"""
        if len(self.queue) >= MAX_QUEUE_SIZE:
            return False, len(self.queue)
        self.queue.append(dict(item))
        return True, len(self.queue)

    def pop_next(self) -> dict | None:
        return self.queue.pop(0) if self.queue else None

    def remove_queued(self, idx: int) -> dict | None:
        if 0 <= idx < len(self.queue):
            return self.queue.pop(idx)
        return None


class TaskBannerWidget(QFrame):
    """固定于顶栏下方、消息流之外的 Sticky 任务条（折叠 34px / 展开 84px / 空闲 0px）。"""

    cancel_requested = Signal()
    retry_local_requested = Signal(str, bool)
    queue_remove_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("TaskBanner")
        self._expanded = False
        self._state = CoverTaskState()
        self._raw_title = ""
        self._raw_meta = ""
        self._build_ui()
        self.hide()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 4, 10, 4)
        root.setSpacing(4)
        self._build_compact_row(root)
        self._build_detail_row(root)
        self.setFixedHeight(COLLAPSED_HEIGHT)

    def _build_compact_row(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        self.dot_label = QLabel("●", self)
        self.dot_label.setObjectName("TaskBannerDot")
        self.dot_label.setFixedWidth(12)
        row.addWidget(self.dot_label, 0)

        self.title_label = QLabel("", self)
        self.title_label.setObjectName("TaskBannerTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.title_label.setMinimumWidth(60)
        row.addWidget(self.title_label, 1)

        self.meta_label = QLabel("", self)
        self.meta_label.setObjectName("TaskBannerMeta")
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        row.addWidget(self.meta_label, 0)

        self.retry_btn = QPushButton("切本地重试", self)
        self.retry_btn.setObjectName("TaskRetryBtn")
        self.retry_btn.setFixedHeight(22)
        self.retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_btn.clicked.connect(self._on_retry_clicked)
        self.retry_btn.hide()
        row.addWidget(self.retry_btn, 0)

        self.expand_btn = QPushButton("▾", self)
        self.expand_btn.setObjectName("TaskExpandBtn")
        self.expand_btn.setFixedSize(22, 22)
        self.expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expand_btn.setToolTip("展开任务阶段与队列详情")
        self.expand_btn.clicked.connect(self.toggle_expanded)
        row.addWidget(self.expand_btn, 0)

        self.cancel_btn = QPushButton("×", self)
        self.cancel_btn.setObjectName("TaskCancelBtn")
        self.cancel_btn.setFixedSize(22, 22)
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.setToolTip("取消当前翻唱任务")
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        row.addWidget(self.cancel_btn, 0)
        root.addLayout(row)

    def _build_detail_row(self, root: QVBoxLayout) -> None:
        self.detail_box = QWidget(self)
        self.detail_box.setObjectName("TaskBannerDetail")
        dlay = QVBoxLayout(self.detail_box)
        dlay.setContentsMargins(0, 2, 0, 0)
        dlay.setSpacing(4)

        stages_row = QHBoxLayout()
        stages_row.setContentsMargins(0, 0, 0, 0)
        stages_row.setSpacing(4)
        self._stage_labels: list[QLabel] = []
        for idx, name in enumerate(STAGE_NAMES):
            if idx > 0:
                arr = QLabel("›", self.detail_box)
                arr.setObjectName("TaskStageArrow")
                stages_row.addWidget(arr, 0)
            lb = QLabel(name, self.detail_box)
            lb.setObjectName("TaskStagePill")
            lb.setProperty("state", "pending")
            self._stage_labels.append(lb)
            stages_row.addWidget(lb, 0)
        stages_row.addStretch(1)

        self.engine_badge = QLabel("Colab T4", self.detail_box)
        self.engine_badge.setObjectName("TaskEngineBadge")
        stages_row.addWidget(self.engine_badge, 0)

        self.queue_btn = QPushButton("队列 0", self.detail_box)
        self.queue_btn.setObjectName("TaskQueueBtn")
        self.queue_btn.setFixedHeight(20)
        self.queue_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.queue_btn.clicked.connect(self._show_queue_menu)
        self.queue_btn.hide()
        stages_row.addWidget(self.queue_btn, 0)

        dlay.addLayout(stages_row)
        self.detail_box.hide()
        root.addWidget(self.detail_box)

    def is_expanded(self) -> bool:
        return bool(self._expanded)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.detail_box.setVisible(self._expanded and self._state.active)
        self.expand_btn.setText("▴" if self._expanded else "▾")
        self.setFixedHeight(EXPANDED_HEIGHT if (self._expanded and self._state.active) else COLLAPSED_HEIGHT)

    def toggle_expanded(self) -> None:
        self.set_expanded(not self._expanded)

    def sync_state(self, state: CoverTaskState, *, now: float | None = None) -> None:
        """按 CoverTaskState 刷新条带显示与高度。"""
        self._state = state
        if state.active:
            self._sync_active(state, now=now)
            self.show()
            return
        if state.failed_err and state.failed_query:
            self._sync_failed(state)
            self.show()
            return
        self.set_expanded(False)
        self.hide()

    def _sync_active(self, state: CoverTaskState, *, now: float | None = None) -> None:
        self.setProperty("mode", "running")
        self.dot_label.setText("●")
        self.retry_btn.hide()
        self.expand_btn.show()
        self.cancel_btn.setToolTip("取消当前翻唱任务")
        sec = state.elapsed_sec(now)
        eta = estimate_eta_text(state.stage_idx, sec, quick=state.quick, engine=state.engine)
        tag = "速唱" if state.quick else "翻唱"
        self._raw_title = f"🎵 {tag}《{state.query or '歌曲'}》"
        q_part = f" · 排队{len(state.queue)}" if state.queue else ""
        self._raw_meta = f"{state.stage_text} {eta}{q_part} · 可继续聊"
        self._apply_elided_texts()
        self.engine_badge.setText(state.engine or "Colab T4")
        if state.queue:
            self.queue_btn.setText(f"队列 +{len(state.queue)} ▾")
            self.queue_btn.show()
        else:
            self.queue_btn.hide()
        for i, lb in enumerate(self._stage_labels):
            st = "done" if i < state.stage_idx else ("active" if i == state.stage_idx else "pending")
            lb.setProperty("state", st)
            lb.style().unpolish(lb)
            lb.style().polish(lb)
        self.detail_box.setVisible(self._expanded)
        self.setFixedHeight(EXPANDED_HEIGHT if self._expanded else COLLAPSED_HEIGHT)

    def _sync_failed(self, state: CoverTaskState) -> None:
        self.setProperty("mode", "failed")
        self.dot_label.setText("!")
        self.expand_btn.hide()
        self.detail_box.hide()
        self.retry_btn.show()
        self.cancel_btn.setToolTip("关闭提示")
        self._raw_title = f"翻唱《{state.failed_query}》失败"
        self._raw_meta = (state.failed_err or "云端超时")[:22]
        self._apply_elided_texts()
        self.setFixedHeight(COLLAPSED_HEIGHT)

    def _apply_elided_texts(self) -> None:
        avail = max(72, self.title_label.width() or 140)
        fm = QFontMetrics(self.title_label.font())
        self.title_label.setText(fm.elidedText(self._raw_title, Qt.TextElideMode.ElideRight, avail))
        self.title_label.setToolTip(self._raw_title)
        self.meta_label.setText(self._raw_meta)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._raw_title:
            self._apply_elided_texts()

    def _on_cancel_clicked(self) -> None:
        if not self._state.active:
            self._state.clear_failed()
            self.hide()
            return
        if self._state.needs_cancel_confirm():
            self._show_cancel_confirm_menu()
            return
        self.cancel_requested.emit()

    def _show_cancel_confirm_menu(self) -> None:
        """转换阶段运行 >30s 时用非阻塞 QMenu 气泡二次确认。"""
        menu = QMenu(self)
        menu.setObjectName("TaskConfirmMenu")
        elapsed = fmt_elapsed(self._state.elapsed_sec())
        confirm_act = menu.addAction(f"确认取消翻唱（已耗时 {elapsed}）")
        confirm_act.triggered.connect(self.cancel_requested.emit)
        menu.addAction("继续等待")
        menu.popup(self.cancel_btn.mapToGlobal(self.cancel_btn.rect().bottomLeft()))
        self._confirm_menu = menu

    def _show_queue_menu(self) -> None:
        if not self._state.queue:
            return
        menu = QMenu(self)
        for i, item in enumerate(self._state.queue):
            qname = str(item.get("query") or "未命名")[:18]
            tag = "20s速唱" if item.get("quick") else "全曲"
            act = menu.addAction(f"#{i + 1} {qname}（{tag}）  × 移出")
            act.triggered.connect(lambda _c=False, idx=i: self.queue_remove_requested.emit(idx))
        menu.popup(self.queue_btn.mapToGlobal(self.queue_btn.rect().bottomLeft()))
        self._queue_menu = menu

    def _on_retry_clicked(self) -> None:
        q = self._state.failed_query
        quick = self._state.failed_quick
        self._state.clear_failed()
        self.hide()
        if q:
            self.retry_local_requested.emit(q, quick)


class CoverTaskHub(QObject):
    """翻唱任务状态中枢：解耦后台线程进度与 Sticky TaskBannerWidget。"""

    state_changed = Signal(object)

    def __init__(self, banner: TaskBannerWidget | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.state = CoverTaskState()
        self.banner = banner

    def attach_banner(self, banner: TaskBannerWidget) -> None:
        self.banner = banner
        self.sync()

    def sync(self, *, now: float | None = None) -> None:
        if self.banner is not None:
            self.banner.sync_state(self.state, now=now)
        self.state_changed.emit(self.state)

    def begin_task(
        self,
        query: str,
        session_id: str,
        *,
        quick: bool = False,
        engine: str = "Colab T4",
    ) -> int:
        gen = self.state.start(query, session_id, quick=quick, engine=engine)
        self.sync()
        return gen

    def on_progress(self, msg: str) -> None:
        if not self.state.active:
            return
        self.state.update_progress(msg)
        self.sync()

    def on_tick(self) -> None:
        if self.state.active:
            self.sync()

    def finish_task(self) -> None:
        self.state.finish()
        self.sync()

    def fail_task(self, query: str, err: str, *, quick: bool = False) -> None:
        self.state.mark_failed(query, err, quick=quick)
        self.sync()

    def enqueue(self, query: str, session_id: str, *, quick: bool = False, engine: str = "Colab T4") -> tuple[bool, int]:
        ok, pos = self.state.enqueue({
            "query": str(query or "").strip(),
            "session_id": str(session_id or ""),
            "quick": bool(quick),
            "engine": engine or "Colab T4",
        })
        self.sync()
        return ok, pos

    def pop_next(self) -> dict | None:
        nxt = self.state.pop_next()
        self.sync()
        return nxt

    def remove_queued(self, idx: int) -> dict | None:
        removed = self.state.remove_queued(idx)
        self.sync()
        return removed
