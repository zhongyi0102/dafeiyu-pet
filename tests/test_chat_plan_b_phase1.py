# -*- coding: utf-8 -*-
"""Phase 1 单元测试：极简顶栏(44px/≤4元素)、Sticky TaskBanner、技能胶囊与 `/` 指令浮层。"""
from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("DFY_BUNDLE_DIR", r"E:\dafeiyu-pet")


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_minimal_topbar_layout_and_more_menu():
    _app()
    from petcore.chat.topbar import ChatTopBar, TOP_BAR_COMPACT_H

    bar = ChatTopBar()
    assert bar.height() == TOP_BAR_COMPACT_H == 44
    # 顶栏可见布局严格 ≤4 个元素：title + status_wrap + call_btn + more_btn
    lay = bar.layout()
    assert lay.count() == 4
    assert lay.itemAt(0).widget() is bar.title
    assert lay.itemAt(1).widget() is bar.status_wrap
    assert lay.itemAt(2).widget() is bar.call_btn
    assert lay.itemAt(3).widget() is bar.more_btn

    # ⋯ 菜单收纳回复模式与自动播放，并保持信号与状态同步
    reply_events = []
    auto_events = []
    bar.reply_mode_changed.connect(reply_events.append)
    bar.autoplay_changed.connect(auto_events.append)

    bar.set_voice_enabled(True)
    bar.set_reply_mode(False)
    assert not bar.autoplay_action.isEnabled()

    bar.reply_mode_action.trigger()
    assert reply_events == [True]
    assert bar.autoplay_action.isEnabled()

    bar.set_autoplay(True)
    bar.autoplay_action.trigger()
    assert auto_events == [False]
    bar.close()


def test_task_banner_lifecycle_and_cancel_protection():
    _app()
    from petcore.chat.task_hub import (
        COLLAPSED_HEIGHT, EXPANDED_HEIGHT,
        CoverTaskHub, TaskBannerWidget, parse_cover_stage,
    )

    assert parse_cover_stage("[1/4] 搜索原曲")[0] == 0
    assert parse_cover_stage("[3/4] 正在换成大肥鱼的声音…")[0] == 1
    assert parse_cover_stage("[4/4] 正在混音收尾…")[0] == 2
    assert parse_cover_stage("完成！")[0] == 3

    banner = TaskBannerWidget()
    hub = CoverTaskHub(banner)
    assert banner.isHidden()

    cancelled = []
    banner.cancel_requested.connect(lambda: cancelled.append(True))

    # 启动任务 → 折叠态 34px
    hub.state.start("很长很长的测试歌曲名称用来验证窄窗截断行为", "s1", quick=False, engine="Colab T4", now=100.0)
    hub.sync(now=105.0)
    assert not banner.isHidden()
    assert banner.height() == COLLAPSED_HEIGHT == 34
    assert "可继续聊" in banner.meta_label.text()

    # 展开 → 84px，可见 4 阶段节点与引擎徽章
    banner.toggle_expanded()
    assert banner.is_expanded()
    assert banner.height() == EXPANDED_HEIGHT == 84
    assert banner.engine_badge.text() == "Colab T4"

    # 准备阶段点 × 直接取消（无需二次确认）
    assert not hub.state.needs_cancel_confirm(now=110.0)
    banner._on_cancel_clicked()
    assert cancelled == [True]

    # 转换阶段超过 30s → 需要非阻塞 QMenu 二次确认，不直接发 cancel_requested
    cancelled.clear()
    hub.state.start("勇气", "s1", now=200.0)
    hub.state.update_progress("[3/4] 正在音色转换", now=210.0)
    assert not hub.state.needs_cancel_confirm(now=235.0)
    assert hub.state.needs_cancel_confirm(now=245.0)

    # 完成后自动隐藏
    hub.finish_task()
    assert banner.isHidden()
    banner.close()


def test_skill_capsules_and_slash_popup_dispatch():
    _app()
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QTextEdit, QWidget
    from petcore.chat.composer_tools import (
        SKILL_CAPSULES, SkillCapsuleBar, SlashCommandPopup,
        dispatch_slash_command, handle_slash_key,
    )

    bar = SkillCapsuleBar()
    assert len(SKILL_CAPSULES) == 4
    assert list(bar.buttons.keys()) == ["sing", "look", "songs", "todo"]
    fired = []
    bar.skill_triggered.connect(fired.append)
    bar.buttons["sing"].click()
    bar.buttons["songs"].click()
    assert fired == ["sing", "songs"]
    bar.close()

    host = QWidget()
    host.resize(480, 400)
    popup = SlashCommandPopup(host)
    assert popup.filter_commands("/") == 6
    assert popup.filter_commands("/s") == 2  # /sing, /songs
    popup.position_above(host)

    selected = []
    popup.command_selected.connect(lambda c, f, a: selected.append((c, f, a)))
    fake_win = SimpleNamespace(slash_popup=popup, input=QTextEdit(host))
    ev_down = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
    ev_enter = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    assert handle_slash_key(fake_win, ev_down) is True
    assert handle_slash_key(fake_win, ev_enter) is True
    assert selected == [("/songs", "/songs", True)]

    # dispatch_slash_command 路由测试
    calls = []
    dummy = SimpleNamespace(
        _start_cover_task=lambda q, quick=False: calls.append(("cover", q, quick)),
        cancel_cover_task=lambda notify=True: (calls.append(("cancel", notify)) or True),
        _run_vision_tool_async=lambda kind, arg: calls.append(("vision", kind, arg)),
        open_song_library=lambda: calls.append(("songs",)),
        _add_notice=lambda msg: calls.append(("notice", msg)),
    )
    assert dispatch_slash_command(dummy, "/sing 晴天") is True
    assert dispatch_slash_command(dummy, "/quick 稻香") is True
    assert dispatch_slash_command(dummy, "/look") is True
    assert dispatch_slash_command(dummy, "/songs") is True
    assert dispatch_slash_command(dummy, "/cancel") is True
    assert dispatch_slash_command(dummy, "普通聊天") is False
    assert calls == [
        ("cover", "晴天", False),
        ("cover", "稻香", True),
        ("vision", "look_screen", "看看屏幕"),
        ("songs",),
        ("cancel", True),
    ]
    host.close()


def test_cover_task_decoupled_from_message_bubbles(monkeypatch):
    _app()
    tmp_dir = tempfile.mkdtemp(prefix="dfy-p1-")
    monkeypatch.setenv("DFY_APP_DIR", tmp_dir)
    from petcore.chat import cover_cancel
    from petcore.chat.task_hub import CoverTaskHub, TaskBannerWidget

    banner = TaskBannerWidget()
    hub = CoverTaskHub(banner)
    bubbles = []
    win = SimpleNamespace(
        current_id="sess_1",
        task_hub=hub,
        task_banner=banner,
        _cover_session_id=None,
        _cover_job_gen=0,
        _cover_progress=SimpleNamespace(emit=lambda m: None),
        _cover_ready=SimpleNamespace(emit=lambda *a: None),
        _on_cover_tick=lambda: None,
        _add_bubble=lambda *a, **k: bubbles.append((a, k)),
        _close_cover_status=lambda: (setattr(win, "_cover_session_id", None), hub.finish_task()),
        _chat_runtime={"log": lambda *a: None, "logging": SimpleNamespace(INFO=20, WARNING=30), "time": __import__("time")},
    )
    # 阻止后台线程真的调 make_cover
    import threading
    monkeypatch.setattr(threading, "Thread", lambda *a, **k: SimpleNamespace(start=lambda: None))
    win._cover_timer = SimpleNamespace(start=lambda ms: None, stop=lambda: None)

    cover_cancel.start_cover_task(win, "小幸运", quick=True)
    # 绝不在消息流插入 _cover_status_bubble
    assert bubbles == []
    assert win._cover_status_bubble is None
    assert hub.state.active is True
    assert hub.state.quick is True
    assert not banner.isHidden()

    # 取消任务 → 关闭 Sticky TaskBanner
    assert cover_cancel.cancel_cover_task(win, notify=False) is True
    assert hub.state.active is False
    assert banner.isHidden()
    banner.close()
