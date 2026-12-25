# -*- coding: utf-8 -*-
"""灵动岛「歌单」播控页：展示已翻唱曲库，支持播放/暂停、切歌、循环、进度条、删歌与一键整理去重。"""
import os

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSlider, QVBoxLayout, QWidget,
)

from petcore import consts as C
from petcore.voice import cover_library as CL


def _fmt_sec(sec: float) -> str:
    s = max(0, int(round(sec or 0)))
    return "%02d:%02d" % (s // 60, s % 60)


class IslandMusicPage(QWidget):
    """灵动岛内置翻唱歌单播放器（复用 cover_library.json）。"""

    playback_changed = Signal(str)  # 正在播放的标题（空串表示已暂停/停止）

    def __init__(self, parent=None, cover_dir: str = "", chats_path: str = ""):
        super().__init__(parent)
        self._cover_dir = cover_dir or C.DATA_VOICE_COVER_DIR
        self._chats_path = chats_path or C.CHAT_PATH
        self._tracks: list[dict] = []
        self._cur_index = -1
        self._playing = False
        self._loop_single = False
        self._player = None
        self._audio_out = None
        self._seeking = False
        self._build_ui()
        self.refresh()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(6)

        self.now_lab = QLabel("她的歌单 · 暂无曲目")
        self.now_lab.setProperty("islandTone", "primary")
        self.now_lab.setProperty("islandEmphasis", True)
        lay.addWidget(self.now_lab)

        # 进度条 + 时间
        prow = QHBoxLayout()
        prow.setSpacing(6)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.slider.sliderReleased.connect(self._on_slider_released)
        prow.addWidget(self.slider, 1)
        self.time_lab = QLabel("00:00 / 00:00")
        self.time_lab.setProperty("islandSmall", True)
        prow.addWidget(self.time_lab)
        lay.addLayout(prow)

        # 播控行
        ctrl = QHBoxLayout()
        ctrl.setSpacing(4)
        self.prev_btn = self._mk_btn("⏮", "上一首", self.play_prev, ctrl)
        self.play_btn = self._mk_btn("▶ 播放", "播放或暂停", self.toggle_play, ctrl)
        self.next_btn = self._mk_btn("⏭", "下一首", self.play_next, ctrl)
        self.loop_btn = self._mk_btn("🔁 列表", "切换列表循环 / 单曲循环", self.toggle_loop, ctrl)
        lay.addLayout(ctrl)

        # 曲目列表
        self.list_w = QListWidget()
        self.list_w.setMinimumHeight(96)
        self.list_w.setMaximumHeight(160)
        self.list_w.itemDoubleClicked.connect(self._on_item_activated)
        self.list_w.currentRowChanged.connect(self._on_row_changed)
        lay.addWidget(self.list_w, 1)

        # 管理行
        foot = QHBoxLayout()
        foot.setSpacing(4)
        self.refresh_btn = self._mk_btn("刷新", "重新扫描翻唱曲库", self.refresh, foot)
        self.clean_btn = self._mk_btn("整理去重", "清理重复旧版与中间音轨，释放空间", self.cleanup_library, foot)
        self.del_btn = self._mk_btn("删当前", "删除选中的这首翻唱", self.delete_selected, foot)
        lay.addLayout(foot)

        self.status_lab = QLabel("")
        self.status_lab.setProperty("islandSmall", True)
        self.status_lab.setWordWrap(True)
        lay.addWidget(self.status_lab)

    def _mk_btn(self, text, tip, slot, layout):
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(slot)
        layout.addWidget(b)
        return b

    def _ensure_player(self):
        if self._player is not None or os.environ.get("DFY_TEST_MODE") == "1":
            return
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._audio_out = QAudioOutput(self)
            self._audio_out.setVolume(0.9)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_out)
            self._player.positionChanged.connect(self._on_pos_changed)
            self._player.durationChanged.connect(self._on_dur_changed)
            self._player.mediaStatusChanged.connect(self._on_media_status)
        except Exception:
            self._player = None

    def refresh(self):
        """从 library.json 刷新曲目列表。"""
        cur_id = self._current_track_id()
        self._tracks = CL.load_library(self._cover_dir)
        self.list_w.blockSignals(True)
        self.list_w.clear()
        sel = -1
        for i, t in enumerate(self._tracks):
            title = t.get("title") or "未命名"
            artist = t.get("artist") or ""
            dur = _fmt_sec(float(t.get("duration") or 0))
            label = f"{title} - {artist}  [{dur}]" if artist else f"{title}  [{dur}]"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, t.get("id") or t.get("path"))
            self.list_w.addItem(item)
            if cur_id and item.data(Qt.ItemDataRole.UserRole) == cur_id:
                sel = i
        if sel < 0 and self._tracks:
            sel = 0
        self._cur_index = sel
        if sel >= 0:
            self.list_w.setCurrentRow(sel)
        self.list_w.blockSignals(False)
        self._sync_labels()

    def _current_track_id(self) -> str:
        if 0 <= self._cur_index < len(self._tracks):
            t = self._tracks[self._cur_index]
            return t.get("id") or t.get("path") or ""
        return ""

    def current_track_meta(self) -> tuple[str, str]:
        """返回当前正在播放曲目的 (title, artist)；暂停或停止时返回空串。"""
        if self._playing and 0 <= self._cur_index < len(self._tracks):
            t = self._tracks[self._cur_index]
            return (str(t.get("title") or "").strip(), str(t.get("artist") or "").strip())
        return ("", "")

    def _sync_labels(self):
        if not self._tracks or not (0 <= self._cur_index < len(self._tracks)):
            self.now_lab.setText("她的歌单 · 暂无曲目")
            self.time_lab.setText("00:00 / 00:00")
            self.play_btn.setText("▶ 播放")
            return
        t = self._tracks[self._cur_index]
        title = t.get("title") or "未命名"
        artist = t.get("artist") or ""
        prefix = "🎵 正在播：" if self._playing else "🎵 歌单："
        self.now_lab.setText(f"{prefix}{title}" + (f" - {artist}" if artist else ""))
        self.play_btn.setText("⏸ 暂停" if self._playing else "▶ 播放")
        if not self._playing:
            self.time_lab.setText(f"00:00 / {_fmt_sec(float(t.get('duration') or 0))}")

    def _on_row_changed(self, row: int):
        if 0 <= row < len(self._tracks):
            self._cur_index = row
            if not self._playing:
                self._sync_labels()

    def _on_item_activated(self, _item):
        row = self.list_w.currentRow()
        if 0 <= row < len(self._tracks):
            self.play_index(row)

    def play_track(self, track_id_or_path: str) -> bool:
        """按 id 或路径定位并播放指定曲目（供聊天秒播调用）。"""
        self.refresh()
        target = (track_id_or_path or "").strip()
        for i, t in enumerate(self._tracks):
            if target in (t.get("id"), t.get("path")):
                return self.play_index(i)
        if self._tracks:
            return self.play_index(0)
        return False

    def play_index(self, idx: int) -> bool:
        if not self._tracks or not (0 <= idx < len(self._tracks)):
            return False
        self._cur_index = idx
        self.list_w.blockSignals(True)
        self.list_w.setCurrentRow(idx)
        self.list_w.blockSignals(False)
        t = self._tracks[idx]
        path = t.get("path") or ""
        if not path or not os.path.isfile(path):
            self.status_lab.setText("音频文件已不存在，已刷新列表")
            self.refresh()
            return False
        self._ensure_player()
        self._playing = True
        if self._player is not None:
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        self._sync_labels()
        self.playback_changed.emit(t.get("title") or "翻唱")
        return True

    def toggle_play(self):
        if not self._tracks:
            self.status_lab.setText("还没有翻唱成品，在聊天里点一首歌吧～")
            return
        if self._playing:
            self._playing = False
            if self._player is not None:
                self._player.pause()
            self._sync_labels()
            self.playback_changed.emit("")
            return
        if self._player is not None and self._player.source().isValid() and 0 <= self._cur_index < len(self._tracks):
            self._playing = True
            self._player.play()
            self._sync_labels()
            self.playback_changed.emit(self._tracks[self._cur_index].get("title") or "翻唱")
            return
        self.play_index(max(0, self._cur_index))

    def stop_playback(self):
        self._playing = False
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        self._sync_labels()
        self.playback_changed.emit("")

    def play_next(self):
        if not self._tracks:
            return
        nxt = (self._cur_index + 1) % len(self._tracks)
        self.play_index(nxt)

    def play_prev(self):
        if not self._tracks:
            return
        prv = (self._cur_index - 1) % len(self._tracks)
        self.play_index(prv)

    def toggle_loop(self):
        self._loop_single = not self._loop_single
        self.loop_btn.setText("🔂 单曲" if self._loop_single else "🔁 列表")

    def _on_pos_changed(self, pos_ms: int):
        if self._seeking or self._player is None:
            return
        dur = self._player.duration()
        if dur > 0:
            self.slider.setValue(int(pos_ms * 1000 / dur))
            self.time_lab.setText(f"{_fmt_sec(pos_ms / 1000.0)} / {_fmt_sec(dur / 1000.0)}")

    def _on_dur_changed(self, dur_ms: int):
        if dur_ms > 0:
            self.time_lab.setText(f"00:00 / {_fmt_sec(dur_ms / 1000.0)}")

    def _on_slider_released(self):
        self._seeking = False
        if self._player is not None and self._player.duration() > 0:
            target = int(self.slider.value() * self._player.duration() / 1000)
            self._player.setPosition(target)

    def _on_media_status(self, status):
        try:
            from PySide6.QtMultimedia import QMediaPlayer
            if status == QMediaPlayer.MediaStatus.EndOfMedia:
                if self._loop_single:
                    self.play_index(self._cur_index)
                else:
                    self.play_next()
        except Exception:
            pass

    def cleanup_library(self):
        """一键去重并清理重复旧版、半成品与中间音轨。"""
        self.stop_playback()
        res = CL.cleanup_cover_dir(self._cover_dir, chats_path=self._chats_path)
        mb = res["freed_bytes"] / 1048576.0
        self.refresh()
        self.status_lab.setText(
            f"整理完成：保留 {res['kept']} 首，清理 {res['removed_dirs']} 个旧目录，释放 {mb:.1f} MB"
        )

    def delete_selected(self):
        if not (0 <= self._cur_index < len(self._tracks)):
            return
        t = self._tracks[self._cur_index]
        tid = t.get("id") or t.get("path") or ""
        title = t.get("title") or "该曲目"
        self.stop_playback()
        if CL.delete_track(self._cover_dir, tid):
            self.refresh()
            self.status_lab.setText(f"已删除《{title}》")
