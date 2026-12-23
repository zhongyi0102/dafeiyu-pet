# -*- coding: utf-8 -*-
"""music_player.py — 独立音乐播放后端与跨会话常驻 MiniPlayerBar（48px，空闲 0px）。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QWidget,
)

from petcore.chat.audio_arbiter import AudioArbiter

MINI_PLAYER_H = 48
PROGRESS_TICK_MS = 300  # 250-500ms，禁止触发全局 QSS 重绘


def is_cover_audio_message(text: str, voice_path: str, voice_sec: float = 0.0) -> bool:
    """判断一条带语音的聊天消息是否为翻唱歌曲（兼容历史 chats.json）。"""
    if not voice_path:
        return False
    raw = str(text or "").strip()
    if raw.startswith("🎵"):
        return True
    base = os.path.basename(str(voice_path))
    if "_翻唱" in base or "翻唱." in base:
        return True
    norm = os.path.normcase(os.path.abspath(str(voice_path)))
    if ("cover_cache" in norm or f"{os.sep}cover{os.sep}" in norm) and float(voice_sec or 0.0) >= 15.0:
        return True
    return False


def fmt_mmss(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    mm, ss = divmod(sec, 60)
    return f"{mm}:{ss:02d}"


class MusicPlaybackBackend:
    """独立于 TTS VoicePlayer 的翻唱音乐播放器，支持实时音量 Ducking。"""

    supports_volume = True

    def __init__(self) -> None:
        self._player = None
        self._audio = None
        self._volume = 0.8
        self._path = ""

    def _ensure(self):
        if self._player is not None:
            return self._player
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._player = QMediaPlayer()
            self._audio = QAudioOutput()
            self._audio.setVolume(self._volume)
            self._player.setAudioOutput(self._audio)
        except Exception:
            self._player = False
        return self._player

    def play_file(self, path: str) -> bool:
        if not path or not os.path.isfile(path):
            return False
        p = self._ensure()
        if not p:
            return False
        try:
            self._path = os.path.abspath(path)
            p.setSource(QUrl.fromLocalFile(self._path))
            if self._audio is not None:
                self._audio.setVolume(self._volume)
            p.play()
            return True
        except Exception:
            return False

    def pause(self) -> bool:
        p = self._ensure()
        if not p:
            return False
        try:
            if p.playbackState().name == "PlayingState":
                p.pause()
                return True
        except Exception:
            pass
        return False

    def resume(self) -> bool:
        p = self._ensure()
        if not p:
            return False
        try:
            if p.playbackState().name == "PausedState":
                p.play()
                return True
        except Exception:
            pass
        return False

    def stop(self) -> None:
        p = self._ensure()
        if not p:
            return
        try:
            p.stop()
        except Exception:
            pass

    def seek_ms(self, ms: int) -> None:
        p = self._ensure()
        if not p:
            return
        try:
            p.setPosition(max(0, int(ms)))
        except Exception:
            pass

    def set_volume(self, vol: float) -> None:
        self._volume = max(0.0, min(1.0, float(vol)))
        if self._audio is not None:
            try:
                self._audio.setVolume(self._volume)
            except Exception:
                pass

    def is_playing(self) -> bool:
        p = self._player
        if not p:
            return False
        try:
            return p.playbackState().name == "PlayingState"
        except Exception:
            return False

    def is_paused(self) -> bool:
        p = self._player
        if not p:
            return False
        try:
            return p.playbackState().name == "PausedState"
        except Exception:
            return False

    def position_ms(self) -> int:
        p = self._player
        if not p:
            return 0
        try:
            return max(0, int(p.position()))
        except Exception:
            return 0

    def duration_ms(self) -> int:
        p = self._player
        if not p:
            return 0
        try:
            return max(0, int(p.duration()))
        except Exception:
            return 0

    def is_end_of_media(self) -> bool:
        p = self._player
        if not p:
            return False
        try:
            return p.mediaStatus().name == "EndOfMedia"
        except Exception:
            return False


class MiniPlayerBar(QFrame):
    """跨会话常驻迷你音乐播放条（48px，无播放时隐藏为 0px）。"""

    # (path, is_playing, pos_ms, dur_ms, looping)
    state_changed = Signal(str, bool, int, int, bool)
    track_ended = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        backend: MusicPlaybackBackend | None = None,
        arbiter: AudioArbiter | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("MiniPlayerBar")
        self.setFixedHeight(MINI_PLAYER_H)
        self.backend = backend or MusicPlaybackBackend()
        self.arbiter = arbiter or AudioArbiter(self.backend)
        self.arbiter.attach_music_backend(self.backend)

        self._track_path = ""
        self._track_title = ""
        self._duration_ms = 0
        self._looping = False
        self._dragging = False
        self._playlist: list[dict] = []
        self._playlist_idx = -1

        self._timer = QTimer(self)
        self._timer.setInterval(PROGRESS_TICK_MS)
        self._timer.timeout.connect(self._on_tick)

        self._build_ui()
        self.hide()

    def _build_ui(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(8)

        self.play_btn = QPushButton("▶", self)
        self.play_btn.setObjectName("MiniPlayBtn")
        self.play_btn.setFixedSize(28, 28)
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.setToolTip("播放 / 暂停")
        self.play_btn.clicked.connect(self.toggle_play_pause)
        lay.addWidget(self.play_btn, 0)

        self.title_label = QLabel("", self)
        self.title_label.setObjectName("MiniPlayerTitle")
        self.title_label.setMinimumWidth(68)
        self.title_label.setMaximumWidth(140)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.title_label, 0)

        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setObjectName("MiniPlayerSlider")
        self.slider.setRange(0, 1000)
        self.slider.setValue(0)
        self.slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        lay.addWidget(self.slider, 1)

        self.time_label = QLabel("0:00/0:00", self)
        self.time_label.setObjectName("MiniPlayerTime")
        self.time_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.time_label, 0)

        self.loop_btn = QPushButton("🔁", self)
        self.loop_btn.setObjectName("MiniLoopBtn")
        self.loop_btn.setProperty("active", "false")
        self.loop_btn.setFixedSize(26, 26)
        self.loop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.loop_btn.setToolTip("单曲循环")
        self.loop_btn.clicked.connect(self.toggle_loop)
        lay.addWidget(self.loop_btn, 0)

        self.close_btn = QPushButton("×", self)
        self.close_btn.setObjectName("MiniCloseBtn")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("停止并收起播放器")
        self.close_btn.clicked.connect(self.stop_and_hide)
        lay.addWidget(self.close_btn, 0)

    def current_path(self) -> str:
        return self._track_path

    def is_looping(self) -> bool:
        return self._looping

    def set_playlist(self, tracks: list[dict], start_index: int = 0) -> None:
        """设置连播歌单并从指定索引开始播放。"""
        self._playlist = list(tracks or [])
        if 0 <= start_index < len(self._playlist):
            self._playlist_idx = start_index
            t = self._playlist[start_index]
            title = str(t.get("title") or "翻唱")
            if t.get("artist"):
                title = f"{title} - {t.get('artist')}"
            self.play_track(
                str(t.get("path") or ""),
                title=title,
                duration_sec=float(t.get("duration") or 0.0),
            )

    def play_track(self, path: str, *, title: str = "", duration_sec: float = 0.0) -> bool:
        """加载并播放指定翻唱曲目（受 AudioArbiter 仲裁）。"""
        if not path:
            return False
        abs_p = os.path.abspath(path)
        if not self.arbiter.on_music_play_requested():
            return False
        ok = self.backend.play_file(abs_p)
        if not ok:
            return False
        self._track_path = abs_p
        self._track_title = (title or os.path.basename(abs_p)).strip()
        self._duration_ms = max(int(float(duration_sec or 0.0) * 1000), self.backend.duration_ms())
        self._apply_title()
        self.slider.setValue(0)
        self._update_time_label(0, self._duration_ms)
        self.play_btn.setText("⏸")
        self.show()
        self._timer.start()
        self._emit_state()
        return True

    def toggle_play_pause(self) -> None:
        if not self._track_path:
            return
        if self.backend.is_playing():
            if self.backend.pause():
                self.arbiter.on_music_user_paused()
                self.play_btn.setText("▶")
                self._emit_state()
            return
        if not self.arbiter.on_music_play_requested():
            return
        if self.backend.is_paused():
            if self.backend.resume():
                self.play_btn.setText("⏸")
                self._timer.start()
                self._emit_state()
            return
        self.play_track(
            self._track_path,
            title=self._track_title,
            duration_sec=self._duration_ms / 1000.0,
        )

    def seek_ms(self, ms: int) -> None:
        if not self._track_path:
            return
        dur = self._effective_duration_ms()
        clamped = max(0, min(int(ms), dur)) if dur > 0 else max(0, int(ms))
        self.backend.seek_ms(clamped)
        if dur > 0 and not self._dragging:
            self.slider.setValue(int(clamped * 1000 / dur))
        self._update_time_label(clamped, dur)
        self._emit_state()

    def toggle_loop(self) -> bool:
        self._looping = not self._looping
        self.loop_btn.setProperty("active", "true" if self._looping else "false")
        self.loop_btn.style().unpolish(self.loop_btn)
        self.loop_btn.style().polish(self.loop_btn)
        self._emit_state()
        return self._looping

    def stop_and_hide(self) -> None:
        self._timer.stop()
        self.backend.stop()
        self.arbiter.on_music_stopped()
        old = self._track_path
        self._track_path = ""
        self._track_title = ""
        self._duration_ms = 0
        self._playlist = []
        self._playlist_idx = -1
        self.play_btn.setText("▶")
        self.slider.setValue(0)
        self.hide()
        self.state_changed.emit(old, False, 0, 0, self._looping)

    def _effective_duration_ms(self) -> int:
        d = self.backend.duration_ms()
        if d > 0:
            self._duration_ms = d
        return self._duration_ms

    def _on_slider_pressed(self) -> None:
        self._dragging = True

    def _on_slider_released(self) -> None:
        self._dragging = False
        dur = self._effective_duration_ms()
        if dur > 0:
            target = int(self.slider.value() / 1000.0 * dur)
            self.seek_ms(target)

    def _on_tick(self) -> None:
        if not self._track_path:
            self._timer.stop()
            return
        playing = self.backend.is_playing()
        pos = self.backend.position_ms()
        dur = self._effective_duration_ms()
        if self.backend.is_end_of_media() or (not playing and not self.backend.is_paused() and dur > 0 and pos >= dur - 350):
            self._handle_track_finished()
            return
        if not self._dragging and dur > 0:
            self.slider.setValue(max(0, min(1000, int(pos * 1000 / dur))))
        self._update_time_label(pos, dur)
        self.play_btn.setText("⏸" if playing else "▶")
        self._emit_state()

    def _handle_track_finished(self) -> None:
        if self._looping and self._track_path:
            self.backend.seek_ms(0)
            self.backend.play_file(self._track_path)
            self.play_btn.setText("⏸")
            self._emit_state()
            return
        if self._playlist and 0 <= self._playlist_idx + 1 < len(self._playlist):
            self.set_playlist(self._playlist, self._playlist_idx + 1)
            return
        self._timer.stop()
        self.play_btn.setText("▶")
        self.slider.setValue(0)
        self._update_time_label(0, self._duration_ms)
        self._emit_state()
        self.track_ended.emit(self._track_path)

    def _update_time_label(self, pos_ms: int, dur_ms: int) -> None:
        self.time_label.setText(f"{fmt_mmss(pos_ms)}/{fmt_mmss(dur_ms)}")

    def _apply_title(self) -> None:
        w = max(68, self.title_label.width() or 120)
        fm = QFontMetrics(self.title_label.font())
        self.title_label.setText(fm.elidedText(self._track_title, Qt.TextElideMode.ElideRight, w))
        self.title_label.setToolTip(self._track_title)

    def _emit_state(self) -> None:
        self.state_changed.emit(
            self._track_path,
            self.backend.is_playing(),
            self.backend.position_ms(),
            self._effective_duration_ms(),
            self._looping,
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._track_title:
            self._apply_title()
