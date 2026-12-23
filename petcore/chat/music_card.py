# -*- coding: utf-8 -*-
"""music_card.py — 翻唱歌曲独立 MusicCard（宽 86%、min 280px / max 420px），与短语音气泡分层。"""
from __future__ import annotations

import os
import subprocess

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from petcore.chat.music_player import fmt_mmss

MUSIC_CARD_MIN_W = 280
MUSIC_CARD_MAX_W = 420
MUSIC_CARD_WIDTH_RATIO = 0.86


def parse_song_title_display(text: str, voice_path: str) -> str:
    """从气泡标题或文件名提取干净展示歌名。"""
    raw = str(text or "").strip()
    if raw.startswith("🎵"):
        raw = raw.lstrip("🎵").strip()
    if raw:
        return raw
    base = os.path.splitext(os.path.basename(voice_path or ""))[0]
    return base.replace("_翻唱", "").strip() or "翻唱作品"


class MusicCardWidget(QFrame):
    """翻唱歌曲独立卡片：歌名 + 引擎徽章 + 时长 + 松手 Seek 滑块 + ≤4 底部操作。"""

    play_requested = Signal(str, str, float)    # (path, title, sec)
    seek_requested = Signal(str, int)           # (path, ms)
    loop_toggled = Signal(str)                  # (path,)
    favorite_toggled = Signal(str, bool)        # (path, is_fav)
    recover_requested = Signal(str)             # (song_query,)
    delete_requested = Signal(str)              # (path,)

    def __init__(
        self,
        voice_path: str,
        *,
        title: str = "",
        duration_sec: float = 0.0,
        lyrics: str = "",
        engine: str = "Colab T4",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("MusicCard")
        self.voice_path = os.path.abspath(voice_path) if voice_path else ""
        self.song_title = parse_song_title_display(title, voice_path)
        self.duration_sec = max(0.0, float(duration_sec or 0.0))
        self.lyrics = str(lyrics or "").strip()
        self.engine = engine or "Colab T4"
        self._is_playing = False
        self._is_fav = False
        self._dragging = False
        self._lyrics_visible = False

        self.setMinimumWidth(MUSIC_CARD_MIN_W)
        self.setMaximumWidth(MUSIC_CARD_MAX_W)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        # 顶行：歌名 + 引擎徽章 + 总时长
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        self.title_label = QLabel(self.song_title, self)
        self.title_label.setObjectName("MusicCardTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.title_label.setMinimumWidth(90)
        top.addWidget(self.title_label, 1)

        self.engine_badge = QLabel(self.engine, self)
        self.engine_badge.setObjectName("MusicEngineBadge")
        top.addWidget(self.engine_badge, 0)

        self.dur_label = QLabel(fmt_mmss(int(self.duration_sec * 1000)), self)
        self.dur_label.setObjectName("MusicCardDur")
        top.addWidget(self.dur_label, 0)
        root.addLayout(top)

        # 中行：进度滑块（松手 seek）
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setObjectName("MusicCardSlider")
        self.slider.setRange(0, 1000)
        self.slider.setValue(0)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        root.addWidget(self.slider)

        # 底行：4 个图标操作（播放/暂停、单曲循环、收藏、更多 ⋯）
        bot = QHBoxLayout()
        bot.setContentsMargins(0, 0, 0, 0)
        bot.setSpacing(8)

        self.play_btn = QPushButton("▶", self)
        self.play_btn.setObjectName("MusicPlayBtn")
        self.play_btn.setFixedSize(30, 26)
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.setToolTip("播放 / 暂停")
        self.play_btn.clicked.connect(
            lambda: self.play_requested.emit(self.voice_path, self.song_title, self.duration_sec))
        bot.addWidget(self.play_btn, 0)

        self.loop_btn = QPushButton("🔁", self)
        self.loop_btn.setObjectName("MusicActionBtn")
        self.loop_btn.setProperty("active", "false")
        self.loop_btn.setFixedSize(28, 26)
        self.loop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.loop_btn.setToolTip("单曲循环")
        self.loop_btn.clicked.connect(lambda: self.loop_toggled.emit(self.voice_path))
        bot.addWidget(self.loop_btn, 0)

        self.fav_btn = QPushButton("☆", self)
        self.fav_btn.setObjectName("MusicActionBtn")
        self.fav_btn.setProperty("active", "false")
        self.fav_btn.setFixedSize(28, 26)
        self.fav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fav_btn.setToolTip("收藏到曲库置顶")
        self.fav_btn.clicked.connect(self._toggle_fav)
        bot.addWidget(self.fav_btn, 0)

        bot.addStretch(1)

        self.more_btn = QPushButton("⋯", self)
        self.more_btn.setObjectName("MusicActionBtn")
        self.more_btn.setFixedSize(28, 26)
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setToolTip("更多操作：重唱 / 歌词 / 文件夹 / 删除")
        self.more_btn.clicked.connect(self._show_more_menu)
        bot.addWidget(self.more_btn, 0)
        root.addLayout(bot)

        # 可选歌词展开区（默认隐藏）
        self.lyrics_label = QLabel(self.lyrics, self)
        self.lyrics_label.setObjectName("MusicLyricsLabel")
        self.lyrics_label.setWordWrap(True)
        self.lyrics_label.hide()
        root.addWidget(self.lyrics_label)

        self._apply_elided_title()

    def apply_width_for_viewport(self, viewport_width: int) -> None:
        """按容器宽 86% 夹紧在 [280, 420] 区间。"""
        target = int(max(MUSIC_CARD_MIN_W, min(MUSIC_CARD_MAX_W, viewport_width * MUSIC_CARD_WIDTH_RATIO)))
        self.setFixedWidth(target)
        self._apply_elided_title()

    def sync_playback(self, path: str, is_playing: bool, pos_ms: int, dur_ms: int, looping: bool) -> None:
        """同步 MiniPlayerBar 播放状态。"""
        same = bool(path) and os.path.normcase(os.path.abspath(path)) == os.path.normcase(self.voice_path)
        self._is_playing = same and bool(is_playing)
        self.play_btn.setText("⏸" if self._is_playing else "▶")
        if same:
            eff_dur = dur_ms if dur_ms > 0 else int(self.duration_sec * 1000)
            if not self._dragging and eff_dur > 0:
                self.slider.setValue(max(0, min(1000, int(pos_ms * 1000 / eff_dur))))
            self.dur_label.setText(f"{fmt_mmss(pos_ms)}/{fmt_mmss(eff_dur)}")
            self.loop_btn.setProperty("active", "true" if looping else "false")
            self.loop_btn.style().unpolish(self.loop_btn)
            self.loop_btn.style().polish(self.loop_btn)
        else:
            if not self._dragging:
                self.slider.setValue(0)
            self.dur_label.setText(fmt_mmss(int(self.duration_sec * 1000)))

    def _on_slider_pressed(self) -> None:
        self._dragging = True

    def _on_slider_released(self) -> None:
        self._dragging = False
        dur_ms = int(self.duration_sec * 1000)
        if dur_ms > 0:
            target = int(self.slider.value() / 1000.0 * dur_ms)
            self.seek_requested.emit(self.voice_path, target)

    def _toggle_fav(self) -> None:
        self._is_fav = not self._is_fav
        self.fav_btn.setText("★" if self._is_fav else "☆")
        self.fav_btn.setProperty("active", "true" if self._is_fav else "false")
        self.fav_btn.style().unpolish(self.fav_btn)
        self.fav_btn.style().polish(self.fav_btn)
        self.favorite_toggled.emit(self.voice_path, self._is_fav)

    def _show_more_menu(self) -> None:
        menu = QMenu(self)
        act_recover = menu.addAction("🔄 重新翻唱")
        act_recover.triggered.connect(lambda: self.recover_requested.emit(self.song_title))
        if self.lyrics:
            act_lyr = menu.addAction("隐藏歌词" if self._lyrics_visible else "📜 展开歌词")
            act_lyr.triggered.connect(self._toggle_lyrics)
        act_open = menu.addAction("📂 打开所在文件夹")
        act_open.triggered.connect(self._open_folder)
        menu.addSeparator()
        act_del = menu.addAction("🗑 删除该曲目")
        act_del.triggered.connect(lambda: self.delete_requested.emit(self.voice_path))
        menu.popup(self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft()))
        self._more_menu = menu

    def _toggle_lyrics(self) -> None:
        self._lyrics_visible = not self._lyrics_visible
        self.lyrics_label.setVisible(self._lyrics_visible)

    def _open_folder(self) -> None:
        if not self.voice_path or not os.path.exists(self.voice_path):
            return
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.voice_path)])
        except Exception:
            pass

    def _apply_elided_title(self) -> None:
        avail = max(90, self.title_label.width() or 160)
        fm = QFontMetrics(self.title_label.font())
        self.title_label.setText(fm.elidedText(self.song_title, Qt.TextElideMode.ElideRight, avail))
        self.title_label.setToolTip(self.song_title)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elided_title()


def bind_music_card_to_window(win, card: MusicCardWidget) -> None:
    """将 MusicCardWidget 与 ChatWindow 的 MiniPlayerBar、重唱、曲库删除联动。"""
    if win is None or card is None:
        return
    mini = getattr(win, "mini_player", None)
    if mini is not None:
        def _on_play(path: str, title: str, sec: float) -> None:
            if mini.current_path() and os.path.normcase(mini.current_path()) == os.path.normcase(path):
                mini.toggle_play_pause()
            else:
                mini.play_track(path, title=title, duration_sec=sec)

        card.play_requested.connect(_on_play)
        card.seek_requested.connect(
            lambda p, ms: mini.seek_ms(ms)
            if (mini.current_path() and os.path.normcase(mini.current_path()) == os.path.normcase(p))
            else None
        )
        card.loop_toggled.connect(lambda _p: mini.toggle_loop())
        mini.state_changed.connect(card.sync_playback)
    card.recover_requested.connect(
        lambda q: win._start_cover_task(q, quick=False)
        if hasattr(win, "_start_cover_task") else None
    )

    def _on_delete(path: str) -> None:
        try:
            from petcore import consts as _C
            from petcore.voice import cover_library as _cl
            _cl.delete_track(_C.DATA_VOICE_COVER_DIR, path)
            if mini is not None and mini.current_path() and os.path.normcase(mini.current_path()) == os.path.normcase(path):
                mini.stop_and_hide()
            if hasattr(win, "_add_notice"):
                win._add_notice("🗑 已从曲库删除该翻唱曲目。")
        except Exception:
            pass

    card.delete_requested.connect(_on_delete)
    try:
        vp = win.scroll.viewport().width() if hasattr(win, "scroll") else 460
        if vp > 200:
            card.apply_width_for_viewport(vp)
    except Exception:
        pass
