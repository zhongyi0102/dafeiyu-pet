# -*- coding: utf-8 -*-
"""Phase 3 单元测试：轻曲库覆盖层、点歌整合弹窗、FIFO 排队闭环与失败切本地重试。"""
from __future__ import annotations

import os
import threading
from types import SimpleNamespace

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("DFY_BUNDLE_DIR", r"E:\dafeiyu-pet")


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_song_library_overlay_filter_play_chain_and_actions():
    _app()
    from petcore.chat.song_library_view import SongLibraryOverlay

    tracks = [
        {"id": "t1", "title": "晴天", "artist": "周杰伦", "path": "a.wav", "duration": 269.0},
        {"id": "t2", "title": "稻香", "artist": "周杰伦", "path": "b.wav", "duration": 223.0},
        {"id": "t3", "title": "小幸运", "artist": "田馥甄", "path": "c.wav", "duration": 265.0},
    ]
    lib = SongLibraryOverlay(loader=lambda: tracks)
    lib.reload()
    assert lib.track_list.count() == 3
    assert lib.count_label.text() == "3 首"

    # 搜索过滤
    lib.search_input.setText("周杰伦")
    assert lib.track_list.count() == 2
    assert lib.count_label.text() == "2 首"

    # 点播 / 连播 / 重唱 / 删除 / 返回信号
    events = []
    lib.play_track_requested.connect(lambda t: events.append(("play", t["id"])))
    lib.play_all_requested.connect(lambda lst, idx: events.append(("all", len(lst), idx)))
    lib.recover_requested.connect(lambda q: events.append(("recover", q)))
    lib.delete_requested.connect(lambda tid: events.append(("del", tid)))
    lib.back_requested.connect(lambda: events.append(("back",)))

    lib.play_btn.click()
    lib.play_all_btn.click()
    lib.recover_btn.click()
    lib.delete_btn.click()
    lib.back_btn.click()
    assert events == [
        ("play", "t1"),
        ("all", 2, 0),
        ("recover", "晴天 周杰伦"),
        ("del", "t1"),
        ("back",),
    ]
    lib.close()


def test_sing_request_dialog_modes_and_eta():
    _app()
    from petcore.chat.sing_dialog import SingRequestDialog

    dlg = SingRequestDialog(initial_query="勇气 梁静茹")
    assert dlg.query_text() == "勇气 梁静茹"
    assert dlg.is_quick() is False
    assert "3–4" in dlg.eta_label.text()

    dlg.quick_radio.setChecked(True)
    assert dlg.is_quick() is True
    assert "25" in dlg.eta_label.text()
    assert dlg.ref_combo.count() >= 1
    dlg.close()


def test_fifo_cover_queue_and_cloud_fail_local_retry(monkeypatch):
    _app()
    from petcore.chat import cover_cancel
    from petcore.chat.task_hub import CoverTaskHub, MAX_QUEUE_SIZE, TaskBannerWidget

    banner = TaskBannerWidget()
    hub = CoverTaskHub(banner)
    notices = []
    started_threads = []

    win = SimpleNamespace(
        current_id="s1",
        task_hub=hub,
        task_banner=banner,
        _cover_session_id=None,
        _cover_job_gen=0,
        _cover_progress=SimpleNamespace(emit=lambda m: None),
        _cover_ready=SimpleNamespace(emit=lambda *a: None),
        _on_cover_tick=lambda: None,
        _add_notice=lambda m: notices.append(m),
        _close_cover_status=lambda: (setattr(win, "_cover_session_id", None), hub.finish_task()),
        _chat_runtime={"log": lambda *a: None, "logging": SimpleNamespace(INFO=20, WARNING=30), "time": __import__("time")},
    )
    win._cover_timer = SimpleNamespace(start=lambda ms: None, stop=lambda: None)
    monkeypatch.setattr(
        threading,
        "Thread",
        lambda *a, **k: SimpleNamespace(start=lambda: started_threads.append(win._cover_query)),
    )

    # 第 1 首立即开唱，第 2/3/4 首进入 FIFO 队列，第 5 首提示队列已满
    cover_cancel.start_cover_task(win, "歌1", quick=False)
    cover_cancel.start_cover_task(win, "歌2", quick=True)
    cover_cancel.start_cover_task(win, "歌3", quick=False)
    cover_cancel.start_cover_task(win, "歌4", quick=False)
    cover_cancel.start_cover_task(win, "歌5", quick=False)

    assert started_threads == ["歌1"]
    assert len(hub.state.queue) == MAX_QUEUE_SIZE == 3
    assert [x["query"] for x in hub.state.queue] == ["歌2", "歌3", "歌4"]
    assert any("第 1 位" in n for n in notices)
    assert any("已满" in n for n in notices)

    # 手动移出队列中的「歌3」
    removed = hub.remove_queued(1)
    assert removed is not None and removed["query"] == "歌3"
    assert [x["query"] for x in hub.state.queue] == ["歌2", "歌4"]

    # 取消当前「歌1」→ 自动拉起 FIFO 下一首「歌2」(quick=True)
    assert cover_cancel.cancel_cover_task(win, notify=False) is True
    assert started_threads == ["歌1", "歌2"]
    assert win._cover_query == "歌2"
    assert win._cover_quick is True

    # 云端失败 → TaskBanner 显示「切本地重试」按钮并正确发射信号
    retries = []
    banner.retry_local_requested.connect(lambda q, qk: retries.append((q, qk)))
    hub.fail_task("歌2", "Colab 超时", quick=True)
    assert not banner.isHidden()
    assert not banner.retry_btn.isHidden()
    banner.retry_btn.click()
    assert retries == [("歌2", True)]
    assert banner.isHidden()
    banner.close()
