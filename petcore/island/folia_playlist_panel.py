"""灵动岛 Folia 音乐卡扩展面板：收藏当前曲目、音量滑块、歌单/队列折叠抽屉。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from petcore.life.folia_playlists import (
    add_track_to_playlist,
    get_playlist,
    is_track_saved,
    list_playlist_names,
    remove_track_from_playlist,
)

LOG = logging.getLogger(__name__)

_DEFAULT_PLAYLIST = "我喜欢的"
_EMPTY_QUEUE_TEXT = "播放队列为空"


def _snap_to_track(snap: Any) -> dict[str, Any]:
    """将 FoliaNowPlaying 快照对象转换为歌单模块通用 track dict。"""
    if snap is None:
        return {}
    if isinstance(snap, dict):
        getter = snap.get
    else:
        getter = lambda k, d="": getattr(snap, k, d)
    title = str(getter("title", "") or "").strip()
    if not title:
        return {}
    song_id = str(getter("song_id", "") or "").strip()
    return {
        "id": song_id,
        "song_id": song_id,
        "title": title,
        "artist": str(getter("artist", "") or "").strip(),
        "album": str(getter("album", "") or "").strip(),
        "cover_url": str(getter("cover_url", "") or "").strip(),
        "duration_ms": int(getter("duration_ms", 0) or 0),
        "source": str(getter("source", "") or "").strip(),
    }


def _format_track_label(track: dict[str, Any]) -> str:
    """格式化列表项单行文本。"""
    title = str(track.get("title") or track.get("name") or "未知曲目").strip()
    artist = str(track.get("artist") or track.get("artists") or "").strip()
    return f"{title} - {artist}" if artist else title


class FoliaExtrasPanel(QWidget):
    """嵌入 FoliaMediaCard 播控栏下方的扩展面板。"""

    def __init__(
        self,
        app_dir: str,
        *,
        on_volume_change: Callable[[int], None] | None = None,
        on_play_playlist: Callable[[str], None] | None = None,
        on_play_track: Callable[[dict[str, Any]], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("IslandFoliaExtras")
        self._app_dir = str(app_dir or "")
        self._on_volume_change = on_volume_change
        self._on_play_playlist = on_play_playlist
        self._on_play_track = on_play_track
        self._current_track: dict[str, Any] = {}
        self._queue_items: list[dict[str, Any]] = []
        self._active_mode: str = ""  # "", "playlists", "queue"

        self._build_ui()
        self.refresh_playlists()
        self.set_queue_items([])

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(4)

        root.addLayout(self._build_toolbar())
        self.drawer = self._build_drawer()
        self.drawer.hide()
        root.addWidget(self.drawer)

    def _build_toolbar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        self.fav_btn = QPushButton("♡", self)
        self.fav_btn.setObjectName("IslandFoliaFav")
        self.fav_btn.setFixedSize(28, 26)
        self.fav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fav_btn.setToolTip(f"收藏到「{_DEFAULT_PLAYLIST}」歌单")
        self.fav_btn.clicked.connect(self._toggle_favorite)
        row.addWidget(self.fav_btn)

        self.vol_icon = QLabel("♪", self)
        self.vol_icon.setObjectName("IslandFoliaVolIcon")
        self.vol_icon.setToolTip("音量")
        row.addWidget(self.vol_icon)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.vol_slider.setObjectName("IslandFoliaVolSlider")
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(60)
        self.vol_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vol_slider.setMinimumWidth(56)
        self.vol_slider.sliderReleased.connect(self._emit_volume)
        row.addWidget(self.vol_slider, 1)

        self.btn_playlists = QPushButton("歌单", self)
        self.btn_playlists.setObjectName("IslandFoliaTabPlaylists")
        self.btn_playlists.setCheckable(True)
        self.btn_playlists.setFixedHeight(24)
        self.btn_playlists.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_playlists.clicked.connect(lambda: self._toggle_drawer("playlists"))
        row.addWidget(self.btn_playlists)

        self.btn_queue = QPushButton("队列", self)
        self.btn_queue.setObjectName("IslandFoliaTabQueue")
        self.btn_queue.setCheckable(True)
        self.btn_queue.setFixedHeight(24)
        self.btn_queue.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_queue.clicked.connect(lambda: self._toggle_drawer("queue"))
        row.addWidget(self.btn_queue)

        return row

    def _build_drawer(self) -> QWidget:
        drawer = QWidget(self)
        drawer.setObjectName("IslandFoliaDrawer")
        drawer.setMaximumHeight(132)
        lay = QVBoxLayout(drawer)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(4)

        self.drawer_stack = QStackedWidget(drawer)
        self.drawer_stack.addWidget(self._build_playlist_page())
        self.drawer_stack.addWidget(self._build_queue_page())
        lay.addWidget(self.drawer_stack)
        return drawer

    def _build_playlist_page(self) -> QWidget:
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)

        self.playlist_combo = QComboBox(page)
        self.playlist_combo.setObjectName("IslandFoliaPlaylistCombo")
        self.playlist_combo.setFixedHeight(24)
        self.playlist_combo.currentTextChanged.connect(self._reload_playlist_tracks)
        top.addWidget(self.playlist_combo, 1)

        self.play_all_btn = QPushButton("▶ 整单播", page)
        self.play_all_btn.setObjectName("IslandFoliaPlayAll")
        self.play_all_btn.setFixedHeight(24)
        self.play_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_all_btn.clicked.connect(self._emit_play_playlist)
        top.addWidget(self.play_all_btn)
        lay.addLayout(top)

        self.playlist_list = QListWidget(page)
        self.playlist_list.setObjectName("IslandFoliaPlaylistList")
        self.playlist_list.setMaximumHeight(92)
        self.playlist_list.itemDoubleClicked.connect(self._on_list_double_clicked)
        lay.addWidget(self.playlist_list)
        return page

    def _build_queue_page(self) -> QWidget:
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.queue_list = QListWidget(page)
        self.queue_list.setObjectName("IslandFoliaQueueList")
        self.queue_list.setMaximumHeight(120)
        self.queue_list.itemDoubleClicked.connect(self._on_list_double_clicked)
        lay.addWidget(self.queue_list)
        return page

    def _toggle_drawer(self, mode: str) -> None:
        if self._active_mode == mode and self.drawer.isVisible():
            self._active_mode = ""
            self.drawer.hide()
            self.btn_playlists.setChecked(False)
            self.btn_queue.setChecked(False)
            return

        self._active_mode = mode
        is_playlist = mode == "playlists"
        self.btn_playlists.setChecked(is_playlist)
        self.btn_queue.setChecked(not is_playlist)
        self.drawer_stack.setCurrentIndex(0 if is_playlist else 1)
        if is_playlist:
            self.refresh_playlists()
        self.drawer.show()

    def _toggle_favorite(self) -> None:
        if not self._current_track or not self._app_dir:
            return
        try:
            saved = is_track_saved(self._app_dir, self._current_track, _DEFAULT_PLAYLIST)
            if saved:
                key = str(
                    self._current_track.get("song_id")
                    or self._current_track.get("id")
                    or self._current_track.get("title")
                    or ""
                )
                remove_track_from_playlist(self._app_dir, key, _DEFAULT_PLAYLIST)
                self._set_fav_state(False)
            else:
                ok, _msg = add_track_to_playlist(
                    self._app_dir, self._current_track, _DEFAULT_PLAYLIST
                )
                if ok:
                    self._set_fav_state(True)
            self.refresh_playlists()
        except Exception as exc:
            LOG.debug("toggle favorite failed: %s", exc)

    def _set_fav_state(self, saved: bool) -> None:
        self.fav_btn.setText("♥" if saved else "♡")
        self.fav_btn.setProperty("saved", saved)
        tip = (
            f"从「{_DEFAULT_PLAYLIST}」取消收藏"
            if saved
            else f"收藏到「{_DEFAULT_PLAYLIST}」歌单"
        )
        self.fav_btn.setToolTip(tip)

    def _emit_volume(self) -> None:
        if callable(self._on_volume_change):
            try:
                self._on_volume_change(int(self.vol_slider.value()))
            except Exception as exc:
                LOG.debug("on_volume_change failed: %s", exc)

    def _emit_play_playlist(self) -> None:
        name = self.playlist_combo.currentText().strip() or _DEFAULT_PLAYLIST
        if callable(self._on_play_playlist):
            try:
                self._on_play_playlist(name)
            except Exception as exc:
                LOG.debug("on_play_playlist failed: %s", exc)

    def _on_list_double_clicked(self, item: QListWidgetItem) -> None:
        track = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(track, dict) and track and callable(self._on_play_track):
            try:
                self._on_play_track(track)
            except Exception as exc:
                LOG.debug("on_play_track failed: %s", exc)

    def _reload_playlist_tracks(self, name: str) -> None:
        self.playlist_list.clear()
        if not self._app_dir or not name:
            return
        try:
            tracks = get_playlist(self._app_dir, name)
        except Exception as exc:
            LOG.debug("get_playlist failed: %s", exc)
            return
        for track in tracks:
            item = QListWidgetItem(_format_track_label(track))
            item.setData(Qt.ItemDataRole.UserRole, track)
            self.playlist_list.addItem(item)

    def sync_snapshot(self, snap: Any) -> None:
        """同步当前曲目收藏状态与音量滑块（拖动中不覆盖）。"""
        self._current_track = _snap_to_track(snap)
        if self._current_track and self._app_dir:
            try:
                saved = is_track_saved(self._app_dir, self._current_track, _DEFAULT_PLAYLIST)
            except Exception as exc:
                LOG.debug("is_track_saved failed: %s", exc)
                saved = False
            self._set_fav_state(saved)
        else:
            self._set_fav_state(False)

        if snap is not None and not self.vol_slider.isSliderDown():
            raw_vol = snap.get("volume") if isinstance(snap, dict) else getattr(snap, "volume", None)
            if raw_vol is not None:
                try:
                    val = max(0, min(100, int(raw_vol)))
                    self.vol_slider.setValue(val)
                except Exception as exc:
                    LOG.debug("sync volume failed: %s", exc)

    def refresh_playlists(self) -> None:
        """重读歌单下拉列表并刷新当前选中歌单的曲目。"""
        if not self._app_dir:
            return
        try:
            names = list_playlist_names(self._app_dir) or [_DEFAULT_PLAYLIST]
        except Exception as exc:
            LOG.debug("list_playlist_names failed: %s", exc)
            names = [_DEFAULT_PLAYLIST]

        prev = self.playlist_combo.currentText()
        self.playlist_combo.blockSignals(True)
        self.playlist_combo.clear()
        self.playlist_combo.addItems(names)
        if prev in names:
            self.playlist_combo.setCurrentText(prev)
        self.playlist_combo.blockSignals(False)
        self._reload_playlist_tracks(self.playlist_combo.currentText())

    def set_queue_items(self, items: list[dict[str, Any]]) -> None:
        """更新队列视图；为空时显示占位提示。"""
        self._queue_items = list(items or [])
        self.queue_list.clear()
        if not self._queue_items:
            empty = QListWidgetItem(_EMPTY_QUEUE_TEXT)
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.queue_list.addItem(empty)
            return
        for track in self._queue_items:
            item = QListWidgetItem(_format_track_label(track))
            item.setData(Qt.ItemDataRole.UserRole, track)
            self.queue_list.addItem(item)

    def apply_theme(self, theme: Any) -> None:
        """随灵动岛主题配色。"""
        getter = theme.get if isinstance(theme, dict) else (lambda k, d: getattr(theme, k, d))
        fg = str(getter("text", "#F5F7FA"))
        muted = str(getter("muted", "#A8B3C2"))
        accent = str(getter("accent", "#6CA8FF"))
        surface = str(getter("surface_alt", "rgba(255,255,255,0.08)"))
        border = str(getter("border", "rgba(255,255,255,0.14)"))
        self.setStyleSheet(
            f"""
            QPushButton#IslandFoliaFav,
            QPushButton#IslandFoliaTabPlaylists,
            QPushButton#IslandFoliaTabQueue,
            QPushButton#IslandFoliaPlayAll {{
                color: {fg};
                background: {surface};
                border: 1px solid {border};
                border-radius: 6px;
                padding: 0 6px;
                font-size: 11px;
            }}
            QPushButton#IslandFoliaTabPlaylists:checked,
            QPushButton#IslandFoliaTabQueue:checked {{
                border-color: {accent};
                color: {accent};
            }}
            QPushButton#IslandFoliaFav[saved="true"] {{
                color: #FF5D7A;
            }}
            QLabel#IslandFoliaVolIcon {{
                color: {muted};
                font-size: 12px;
            }}
            QComboBox#IslandFoliaPlaylistCombo,
            QListWidget#IslandFoliaPlaylistList,
            QListWidget#IslandFoliaQueueList {{
                color: {fg};
                background: {surface};
                border: 1px solid {border};
                border-radius: 6px;
                font-size: 11px;
            }}
            QSlider#IslandFoliaVolSlider::groove:horizontal {{
                height: 4px;
                background: {border};
                border-radius: 2px;
            }}
            QSlider#IslandFoliaVolSlider::sub-page:horizontal {{
                background: {accent};
                border-radius: 2px;
            }}
            QSlider#IslandFoliaVolSlider::handle:horizontal {{
                width: 10px;
                margin: -3px 0;
                border-radius: 5px;
                background: {fg};
            }}
            """
        )
