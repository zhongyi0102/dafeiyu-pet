# -*- coding: utf-8 -*-
"""song_library_view.py — 窄窗友好轻曲库覆盖层（QStackedWidget 切页，不破坏单栏结构）。"""
from __future__ import annotations

import os
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from petcore.chat.music_player import fmt_mmss


class SongLibraryOverlay(QFrame):
    """聊天区内轻曲库覆盖层：搜索过滤、点播到 Mini-Player、连播、重唱、删除、返回聊天。"""

    back_requested = Signal()
    play_track_requested = Signal(dict)        # 单首播放
    play_all_requested = Signal(list, int)     # (tracks, start_idx) 连播
    recover_requested = Signal(str)            # 重唱歌名
    delete_requested = Signal(str)             # 删除 track_id / path

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        loader: Callable[[], list[dict]] | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("SongLibraryOverlay")
        self._loader = loader
        self._all_tracks: list[dict] = []
        self._filtered: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)

        # 顶行：返回 + 标题 + 全部连播
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)

        self.back_btn = QPushButton("← 返回聊天", self)
        self.back_btn.setObjectName("LibBackBtn")
        self.back_btn.setFixedHeight(26)
        self.back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_btn.clicked.connect(self.back_requested.emit)
        head.addWidget(self.back_btn, 0)

        self.title_label = QLabel("💿 翻唱曲库", self)
        self.title_label.setObjectName("LibTitle")
        head.addWidget(self.title_label, 0)

        self.count_label = QLabel("0 首", self)
        self.count_label.setObjectName("LibCount")
        head.addWidget(self.count_label, 0)
        head.addStretch(1)

        self.play_all_btn = QPushButton("▶ 连播", self)
        self.play_all_btn.setObjectName("LibPlayAllBtn")
        self.play_all_btn.setFixedHeight(26)
        self.play_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_all_btn.clicked.connect(self._on_play_all)
        head.addWidget(self.play_all_btn, 0)
        root.addLayout(head)

        # 搜索框
        self.search_input = QLineEdit(self)
        self.search_input.setObjectName("LibSearchInput")
        self.search_input.setPlaceholderText("搜索已翻唱歌名或歌手…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedHeight(30)
        self.search_input.textChanged.connect(self._apply_filter)
        root.addWidget(self.search_input)

        # 曲目列表
        self.track_list = QListWidget(self)
        self.track_list.setObjectName("LibTrackList")
        self.track_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.track_list.itemDoubleClicked.connect(lambda _it: self._on_play_selected())
        root.addWidget(self.track_list, 1)

        # 空态提示
        self.empty_label = QLabel("还没有翻唱曲目，点下方「🎵 点歌」试试吧。", self)
        self.empty_label.setObjectName("LibEmptyLabel")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        root.addWidget(self.empty_label)

        # 底部操作行（针对当前选中曲目）
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(6)

        self.play_btn = QPushButton("▶ 播放", self)
        self.play_btn.setObjectName("LibActionBtn")
        self.play_btn.setFixedHeight(26)
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.clicked.connect(self._on_play_selected)
        foot.addWidget(self.play_btn, 0)

        self.recover_btn = QPushButton("🔄 重唱", self)
        self.recover_btn.setObjectName("LibActionBtn")
        self.recover_btn.setFixedHeight(26)
        self.recover_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recover_btn.clicked.connect(self._on_recover_selected)
        foot.addWidget(self.recover_btn, 0)

        foot.addStretch(1)

        self.delete_btn = QPushButton("🗑 删除", self)
        self.delete_btn.setObjectName("LibDeleteBtn")
        self.delete_btn.setFixedHeight(26)
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.clicked.connect(self._on_delete_selected)
        foot.addWidget(self.delete_btn, 0)
        root.addLayout(foot)

    def set_tracks(self, tracks: list[dict]) -> None:
        self._all_tracks = [dict(t) for t in (tracks or [])]
        self._apply_filter(self.search_input.text())

    def reload(self) -> None:
        if callable(self._loader):
            try:
                self.set_tracks(self._loader())
                return
            except Exception:
                pass
        try:
            from petcore import consts as _C
            from petcore.voice import cover_library as _cl
            self.set_tracks(_cl.load_library(_C.DATA_VOICE_COVER_DIR))
        except Exception:
            self.set_tracks([])

    def _apply_filter(self, text: str) -> None:
        key = (text or "").strip().lower()
        self.track_list.clear()
        self._filtered = []
        for t in self._all_tracks:
            title = str(t.get("title") or "")
            artist = str(t.get("artist") or "")
            if key and key not in f"{title} {artist}".lower():
                continue
            self._filtered.append(t)
            dur = fmt_mmss(int(float(t.get("duration") or 0.0) * 1000))
            label = f"🎵 {title}" + (f" - {artist}" if artist else "") + f"   ({dur})"
            item = QListWidgetItem(label)
            item.setToolTip(str(t.get("path") or title))
            self.track_list.addItem(item)
        total = len(self._filtered)
        self.count_label.setText(f"{total} 首")
        has_items = total > 0
        self.track_list.setVisible(has_items)
        self.empty_label.setVisible(not has_items)
        self.play_all_btn.setEnabled(has_items)
        self.play_btn.setEnabled(has_items)
        self.recover_btn.setEnabled(has_items)
        self.delete_btn.setEnabled(has_items)
        if has_items:
            self.track_list.setCurrentRow(0)

    def _selected_track(self) -> dict | None:
        row = self.track_list.currentRow()
        if 0 <= row < len(self._filtered):
            return self._filtered[row]
        return None

    def _on_play_selected(self) -> None:
        t = self._selected_track()
        if t is not None:
            self.play_track_requested.emit(t)

    def _on_play_all(self) -> None:
        if not self._filtered:
            return
        row = max(0, self.track_list.currentRow())
        self.play_all_requested.emit(list(self._filtered), row)

    def _on_recover_selected(self) -> None:
        t = self._selected_track()
        if t is None:
            return
        title = str(t.get("title") or "").strip()
        artist = str(t.get("artist") or "").strip()
        q = f"{title} {artist}".strip() if artist else title
        if q:
            self.recover_requested.emit(q)

    def _on_delete_selected(self) -> None:
        t = self._selected_track()
        if t is None:
            return
        tid = str(t.get("id") or t.get("path") or "").strip()
        if tid:
            self.delete_requested.emit(tid)


def bind_song_library_to_window(win, overlay: SongLibraryOverlay) -> None:
    """将曲库覆盖层绑定到 ChatWindow（切页、MiniPlayerBar 点播/连播、重唱、删除）。"""
    if win is None or overlay is None:
        return

    def _close_lib():
        stack = getattr(win, "body_stack", None)
        if stack is not None:
            stack.setCurrentIndex(0)

    def _open_lib():
        overlay.reload()
        stack = getattr(win, "body_stack", None)
        if stack is not None:
            stack.setCurrentWidget(overlay)

    win.open_song_library = _open_lib
    win.close_song_library = _close_lib
    overlay.back_requested.connect(_close_lib)

    def _play_one(track: dict):
        mini = getattr(win, "mini_player", None)
        if mini is None:
            return
        title = str(track.get("title") or "翻唱")
        if track.get("artist"):
            title = f"{title} - {track.get('artist')}"
        mini.play_track(
            str(track.get("path") or ""),
            title=title,
            duration_sec=float(track.get("duration") or 0.0),
        )

    def _play_all(tracks: list[dict], idx: int):
        mini = getattr(win, "mini_player", None)
        if mini is not None:
            mini.set_playlist(tracks, idx)

    def _recover(query: str):
        _close_lib()
        if hasattr(win, "_start_cover_task"):
            win._start_cover_task(query, quick=False)

    def _delete(tid: str):
        try:
            from petcore import consts as _C
            from petcore.voice import cover_library as _cl
            mini = getattr(win, "mini_player", None)
            _cl.delete_track(_C.DATA_VOICE_COVER_DIR, tid)
            if mini is not None and mini.current_path() and not os.path.isfile(mini.current_path()):
                mini.stop_and_hide()
            overlay.reload()
        except Exception:
            pass

    overlay.play_track_requested.connect(_play_one)
    overlay.play_all_requested.connect(_play_all)
    overlay.recover_requested.connect(_recover)
    overlay.delete_requested.connect(_delete)
