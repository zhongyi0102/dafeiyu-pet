"""Wave 14 Slice 3: FoliaExtrasPanel 离屏单测。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from petcore.island.folia_playlist_panel import FoliaExtrasPanel


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _sample_snapshot(volume: int = 55) -> SimpleNamespace:
    return SimpleNamespace(
        active=True,
        playing=True,
        title="晴天",
        artist="周杰伦",
        album="叶惠美",
        cover_url="",
        position_ms=12000,
        duration_ms=269000,
        volume=volume,
        song_id="song_qingtian",
        source="folia",
    )


def test_favorite_toggle_and_persist(qt_app: QApplication, tmp_path: Path) -> None:
    panel = FoliaExtrasPanel(str(tmp_path))
    snap = _sample_snapshot()
    panel.sync_snapshot(snap)

    assert panel.fav_btn.text() == "♡"

    # 点击收藏
    panel.fav_btn.click()
    assert panel.fav_btn.text() == "♥"

    data_file = tmp_path / "data" / "state" / "folia_playlists.json"
    assert data_file.exists()
    raw = json.loads(data_file.read_text(encoding="utf-8"))
    assert "晴天" in json.dumps(raw, ensure_ascii=False)

    # 再次点击取消收藏
    panel.fav_btn.click()
    assert panel.fav_btn.text() == "♡"


def test_volume_slider_release_callback(qt_app: QApplication, tmp_path: Path) -> None:
    recorded: list[int] = []
    panel = FoliaExtrasPanel(str(tmp_path), on_volume_change=recorded.append)
    panel.sync_snapshot(_sample_snapshot(volume=42))
    assert panel.vol_slider.value() == 42

    panel.vol_slider.setValue(78)
    panel.vol_slider.sliderReleased.emit()
    assert recorded == [78]


def test_playlist_drawer_and_play_all(qt_app: QApplication, tmp_path: Path) -> None:
    played: list[str] = []
    panel = FoliaExtrasPanel(str(tmp_path), on_play_playlist=played.append)
    panel.sync_snapshot(_sample_snapshot())
    panel.fav_btn.click()

    assert panel.drawer.isHidden()
    panel.btn_playlists.click()
    assert not panel.drawer.isHidden()
    assert panel.playlist_list.count() >= 1
    assert "晴天" in panel.playlist_list.item(0).text()

    panel.play_all_btn.click()
    assert played == ["我喜欢的"]


def test_queue_drawer_empty_and_populated(qt_app: QApplication, tmp_path: Path) -> None:
    panel = FoliaExtrasPanel(str(tmp_path))
    panel.btn_queue.click()
    assert not panel.drawer.isHidden()
    assert panel.queue_list.count() == 1
    assert panel.queue_list.item(0).text() == "播放队列为空"

    panel.set_queue_items(
        [
            {"title": "稻香", "artist": "周杰伦", "song_id": "s1"},
            {"title": "七里香", "artist": "周杰伦", "song_id": "s2"},
        ]
    )
    assert panel.queue_list.count() == 2
    assert "稻香" in panel.queue_list.item(0).text()
