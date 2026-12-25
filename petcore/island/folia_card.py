# -*- coding: utf-8 -*-
"""folia_card.py — 灵动岛展开态 Folia 媒体控制卡（Qt UI 层）。"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from petcore.island.capsule_state import format_media_progress
from petcore.island.cover_color import pick_ambient_rgb
from petcore.island.folia_bridge import FoliaNowPlaying, fetch_cover

LOG = logging.getLogger(__name__)

COVER_SIZE = 56
COVER_RADIUS = 10
OFFLINE_HINT = "Folia 未在播放，发「放晴天」或打开 Folia 即可联动"


def _rounded_pixmap(src: QPixmap, size: int = COVER_SIZE, radius: int = COVER_RADIUS) -> QPixmap:
    """将封面裁剪缩放为圆角正方形 QPixmap。"""
    scaled = src.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - size) // 2)
    y = max(0, (scaled.height() - size) // 2)
    cropped = scaled.copy(x, y, size, size)
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return out


def _ambient_color(pix: QPixmap) -> QColor | None:
    """缩放 8x8 采样封面像素，经纯逻辑 pick_ambient_rgb 挑出柔和氛围主色。"""
    img = pix.scaled(8, 8, Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation).toImage()
    samples = []
    for y in range(img.height()):
        for x in range(img.width()):
            color = img.pixelColor(x, y)
            if color.alpha() >= 16:
                samples.append((color.red(), color.green(), color.blue()))
    rgb = pick_ambient_rgb(samples)
    return QColor(*rgb) if rgb is not None else None


class FoliaMediaCard(QWidget):
    """展开态 Folia 媒体控制卡：封面 + 曲目信息 + 进度条 + 播控 + 可选歌词。"""

    ambient_color_changed = Signal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        controller: Any = None,
        app_dir: str = "",
        cover_opener: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._app_dir = app_dir
        self._cover_opener = cover_opener
        self._cover_url = ""
        self._cover_req_id = 0
        self._ambient_callback: Callable[[Any], None] | None = None
        self._snapshot = FoliaNowPlaying()
        from petcore.island.media_ticker import MediaProgressTicker
        self._progress_ticker = MediaProgressTicker(self)
        self._progress_ticker.progressed.connect(self._on_progress_tick)
        self._build_ui()
        self.update_snapshot(None)

    def set_ambient_callback(self, callback: Callable[[Any], None] | None) -> None:
        """封面主色回调（兼容旧入口）：参数为 QColor 或 None。"""
        self._ambient_callback = callback

    def _emit_ambient(self, color: QColor | None) -> None:
        self.ambient_color_changed.emit(color)
        if self._ambient_callback is not None:
            self._ambient_callback(color)

    def apply_theme(self, theme: Any) -> None:
        """按灵动岛主题重设封面占位与进度条配色。"""
        self.cover_label.setStyleSheet(
            "QLabel { background: %s; border: 1px solid %s; border-radius: 10px;"
            " font-size: 22px; color: %s; }" % (theme.card, theme.card_border, theme.muted))
        self.progress_bar.setStyleSheet(
            "QProgressBar { background: %s; border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background: %s; border-radius: 2px; }" % (theme.border, theme.accent))
        if hasattr(self, "extras_panel"):
            self.extras_panel.apply_theme(theme)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 4, 2, 4)
        root.setSpacing(8)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.empty_label = QLabel(OFFLINE_HINT)
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setProperty("islandTone", "muted")
        self.empty_label.setProperty("islandSmall", True)
        self.empty_label.setMinimumHeight(72)
        root.addWidget(self.empty_label)

        self.active_box = QWidget(self)
        self.active_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        box_layout = QVBoxLayout(self.active_box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(10)
        box_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)

        self.cover_label = QLabel("♪")
        self.cover_label.setFixedSize(COVER_SIZE, COVER_SIZE)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setStyleSheet(
            "QLabel { background: #1a1c21; border: 1px solid #3a3d46;"
            " border-radius: 10px; font-size: 22px; color: #aeb3bf; }"
        )
        top_row.addWidget(self.cover_label, 0, Qt.AlignmentFlag.AlignTop)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(4)
        info_col.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.title_label = QLabel("")
        self.title_label.setProperty("islandTone", "primary")
        self.title_label.setProperty("islandEmphasis", True)
        self.title_label.setWordWrap(False)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        info_col.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setProperty("islandTone", "muted")
        self.meta_label.setProperty("islandSmall", True)
        info_col.addWidget(self.meta_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background: #262932; border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background: #5ee0d0; border-radius: 2px; }"
        )
        info_col.addWidget(self.progress_bar)

        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setProperty("islandTone", "muted")
        self.time_label.setProperty("islandSmall", True)
        info_col.addWidget(self.time_label)

        top_row.addLayout(info_col, 1)
        box_layout.addLayout(top_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(8)
        self.prev_btn = self._mk_ctrl_btn("⏮", "上一首", "prev")
        self.play_btn = self._mk_ctrl_btn("▶", "播放或暂停", "pause_toggle")
        self.next_btn = self._mk_ctrl_btn("⏭", "下一首", "next")
        ctrl_row.addWidget(self.prev_btn)
        ctrl_row.addWidget(self.play_btn)
        ctrl_row.addWidget(self.next_btn)
        box_layout.addLayout(ctrl_row)

        self.lyric_label = QLabel("")
        self.lyric_label.setProperty("islandTone", "muted")
        self.lyric_label.setProperty("islandSmall", True)
        self.lyric_label.setWordWrap(True)
        self.lyric_label.hide()
        box_layout.addWidget(self.lyric_label)
        self._build_extras_panel(box_layout)
        box_layout.addStretch(1)

        root.addWidget(self.active_box)
        root.addStretch(1)

    def _build_extras_panel(self, box_layout: QVBoxLayout) -> None:
        from petcore.island.folia_playlist_panel import FoliaExtrasPanel
        self.extras_panel = FoliaExtrasPanel(
            self._app_dir,
            on_volume_change=lambda v: self._trigger_volume(v),
            on_play_playlist=lambda n: self._trigger_playlist(n),
            on_play_track=lambda t: self._trigger_track(t),
            parent=self.active_box,
        )
        self.extras_panel.btn_queue.clicked.connect(self._trigger_queue_refresh)
        box_layout.addWidget(self.extras_panel)

    def _mk_ctrl_btn(self, text: str, tip: str, action: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("IslandFoliaCtrl")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
        btn.setMinimumHeight(28)
        btn.clicked.connect(lambda: self._trigger_control(action))
        return btn

    def _trigger_control(self, action: str) -> None:
        ctrl = self._controller
        if ctrl is None:
            return
        fn = getattr(ctrl, "control_folia", None)
        if callable(fn):
            try:
                fn(action)
            except Exception as exc:
                LOG.debug("[island.folia_card] 触发 Folia 控制失败(%s): %s", action, exc)

    def _trigger_volume(self, value: int) -> None:
        fn = getattr(self._controller, "control_folia", None)
        if callable(fn):
            try:
                fn("volume", value=int(value))
            except Exception as exc:
                LOG.debug("[island.folia_card] 调节音量失败: %s", exc)

    def _trigger_playlist(self, name: str) -> None:
        fn = getattr(self._controller, "play_folia_playlist", None)
        if callable(fn):
            try:
                fn(name)
            except Exception as exc:
                LOG.debug("[island.folia_card] 播放歌单失败: %s", exc)

    def _trigger_track(self, track: dict[str, Any]) -> None:
        fn = getattr(self._controller, "play_folia_track", None)
        if callable(fn):
            try:
                fn(track)
            except Exception as exc:
                LOG.debug("[island.folia_card] 点播单曲失败: %s", exc)

    def _trigger_queue_refresh(self) -> None:
        fn = getattr(self._controller, "refresh_folia_queue", None)
        if callable(fn):
            try:
                fn()
            except Exception as exc:
                LOG.debug("[island.folia_card] 刷新队列失败: %s", exc)

    def _reset_cover_placeholder(self) -> None:
        self.cover_label.setPixmap(QPixmap())
        self.cover_label.setText("♪")

    def _apply_cover_file(self, req_id: int, path: str | None) -> None:
        if req_id != self._cover_req_id or not path:
            return
        pix = QPixmap(path)
        if pix.isNull():
            return
        self.cover_label.setText("")
        self.cover_label.setPixmap(_rounded_pixmap(pix))
        self._emit_ambient(_ambient_color(pix))

    def _load_cover_async(self, url: str) -> None:
        self._cover_req_id += 1
        req_id = self._cover_req_id
        self._reset_cover_placeholder()
        self._emit_ambient(None)
        if not url or not self._app_dir:
            return
        if self._cover_opener is None and os.environ.get("DFY_TEST_MODE") == "1":
            return

        def worker() -> None:
            path = fetch_cover(self._app_dir, url, opener=self._cover_opener)
            if path:
                QTimer.singleShot(0, self, lambda r=req_id, p=path: self._apply_cover_file(r, p))

        threading.Thread(target=worker, daemon=True, name="island-folia-cover").start()

    def _on_progress_tick(self, pos_ms: int, dur_ms: int) -> None:
        cur_s, tot_s, permille = format_media_progress(pos_ms, dur_ms)
        self.progress_bar.setValue(permille)
        self.time_label.setText(f"{cur_s} / {tot_s}")

    def hideEvent(self, event) -> None:
        self._progress_ticker.stop()
        super().hideEvent(event)

    def update_snapshot(self, snap: FoliaNowPlaying | None) -> None:
        """根据 Folia 快照刷新卡片显示；离线或空闲时切回空态提示。"""
        if snap is None or not snap.active or not str(snap.title or "").strip():
            self._progress_ticker.stop()
            self._snapshot = FoliaNowPlaying()
            self._cover_url = ""
            self._cover_req_id += 1
            self._reset_cover_placeholder()
            self.active_box.hide()
            self.empty_label.show()
            self._emit_ambient(None)
            return

        self._snapshot = snap
        self.empty_label.hide()
        self.active_box.show()
        self.title_label.setText(str(snap.title).strip())
        meta_parts = [p for p in (str(snap.artist or "").strip(), str(snap.album or "").strip()) if p]
        self.meta_label.setText(" · ".join(meta_parts) if meta_parts else "Folia 音乐")

        cur_s, tot_s, permille = format_media_progress(snap.position_ms, snap.duration_ms)
        self.progress_bar.setValue(permille)
        self.time_label.setText(f"{cur_s} / {tot_s}")
        self._progress_ticker.sync(snap.position_ms, snap.duration_ms, bool(snap.playing) and self.isVisible())
        self.play_btn.setText("⏸" if snap.playing else "▶")
        self.play_btn.setToolTip("暂停" if snap.playing else "继续播放")

        lyric = str(snap.lyric_line or "").strip()
        if lyric:
            self.lyric_label.setText(lyric)
            self.lyric_label.show()
        else:
            self.lyric_label.setText("")
            self.lyric_label.hide()

        if hasattr(self, "extras_panel"):
            self.extras_panel.sync_snapshot(snap)

        cover_url = str(snap.cover_url or "").strip()
        if cover_url != self._cover_url:
            self._cover_url = cover_url
            self._load_cover_async(cover_url)
