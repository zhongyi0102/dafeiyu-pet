# -*- coding: utf-8 -*-
"""Wave 4 阶段 2 接线测试：CompanionProactiveBridge 定时接入 + 大肥鱼成长日志入口与导出闭环。"""

from __future__ import annotations

import json
import logging
import os
import time
from types import SimpleNamespace

from petcore.app import menus
from petcore.chat.growth_reply import maybe_handle_growth_selection_reply
from petcore.chat.sessions import ChatSessionDomain
from petcore.memory.growth_journal import GROWTH_SESSION_ID, GROWTH_SESSION_TITLE
from petcore.proactive.app_proactive import ProactiveDomain


def _ensure_qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _DummyChipsBar:
    def __init__(self):
        self.received: list[list[str]] = []

    def set_chips(self, chips):
        self.received.append(list(chips))


class _DummyProState:
    def __init__(self):
        self.used = 0
        self.ignored_streak = 0
        self.clicked = 0
        self.adopted = 0

    def mark_fire(self, _line):
        self.used += 1

    def mark_shown(self):
        pass

    def mark_clicked(self):
        self.clicked += 1

    def mark_adopted(self):
        self.adopted += 1


class _DummyProHost(ProactiveDomain):
    def __init__(self, app_dir: str):
        self._app_runtime = {
            "APP_DIR": app_dir,
            "TICK": 50,
            "time": time,
            "logging": logging,
            "log": lambda *a, **kw: None,
            "PRO": SimpleNamespace(input_idle_seconds=lambda: 240.0),
        }
        self.cfg = {"proactive_ai": {"enabled": True}, "weather_city": "上海"}
        self.chat_paused = False
        self.main_pet = SimpleNamespace(
            t=0,
            bubble_until=0.0,
            say=lambda _msg: None,
            update=lambda: None,
            isVisible=lambda: True,
        )
        self.chat_window = SimpleNamespace(
            messages=[],
            quick_chips_bar=_DummyChipsBar(),
            append_external=lambda role, content: self.appended.append((role, content)),
        )
        self.appended: list[tuple[str, str]] = []
        self.said: list[tuple[str, bool]] = []
        self.track_called = 0
        self._pro_state = _DummyProState()
        self._pro_last_info = {}
        self._pro_pending = None
        self._gate_allow = True
        self._opened_chat = False

    def proactive_cfg(self):
        return dict(self.cfg["proactive_ai"])

    def _in_dnd(self):
        return False

    def _pro_tick_gate(self, _cfg):
        return self._gate_allow

    def _pro_tick_track(self, _cfg):
        self.track_called += 1
        return None, 0.0, {}

    def _on_proactive_say(self, line, welcome):
        self.said.append((line, welcome))
        self._pro_pending = {"line": line, "info": {}, "ts": time.time(), "welcome": welcome}

    def open_chat(self):
        self._opened_chat = True


class _FakeBridge:
    def __init__(self, items=None, raise_err=False):
        self.items = items if items is not None else []
        self.raise_err = raise_err
        self.eval_calls: list[dict] = []
        self.reactions: list[bool] = []

    def evaluate_proactive_tick(self, signals, *, now=None):
        self.eval_calls.append(dict(signals))
        if self.raise_err:
            raise RuntimeError("simulated bridge error")
        return list(self.items)

    def record_user_reaction(self, engaged: bool):
        self.reactions.append(bool(engaged))
        return 1.0


def test_proactive_tick_gate_blocks_companion_bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    host = _DummyProHost(str(tmp_path))
    bridge = _FakeBridge(items=[{"capability": "topic_rescue", "message": "聊点轻松的？"}])
    host._companion_bridge = bridge
    host._gate_allow = False

    host._proactive_tick()

    assert bridge.eval_calls == []
    assert host.said == []
    assert host.track_called == 0


def test_proactive_tick_companion_delivers_message_and_chips(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    host = _DummyProHost(str(tmp_path))
    host._companion_polish_fn = lambda _p, _t: "安安静静待着也挺舒服的，想聊点什么呀？"
    bridge = _FakeBridge(items=[{
        "capability": "topic_rescue",
        "message": "安静待着也挺舒服，想聊点啥？",
        "quick_options": ["随便聊聊", "听首歌吧"],
    }])
    host._companion_bridge = bridge

    host._proactive_tick()

    assert len(bridge.eval_calls) == 1
    assert host.said == [("安安静静待着也挺舒服的，想聊点什么呀？", False)]
    assert host.chat_window.quick_chips_bar.received == [["随便聊聊", "听首歌吧"]]
    # 命中 companion 后本 tick 直接返回，不重复进入屏幕观察主链路
    assert host.track_called == 0


def test_proactive_clicked_forwards_reaction_to_bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    host = _DummyProHost(str(tmp_path))
    bridge = _FakeBridge()
    host._companion_bridge = bridge
    host._pro_pending = {"line": "早安呀", "info": {}, "ts": time.time(), "welcome": True}

    ok = host._on_proactive_clicked()

    assert ok is True
    assert bridge.reactions == [True]
    assert host._opened_chat is True


def test_proactive_bridge_exception_is_isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    host = _DummyProHost(str(tmp_path))
    host._app_runtime["PRO"] = SimpleNamespace(
        in_work_session=lambda _c: (True, None),
        StateTracker=lambda: SimpleNamespace(reset=lambda: None),
    )
    host._companion_bridge = _FakeBridge(raise_err=True)

    host._proactive_tick()

    assert host.said == []
    # 异常被隔离后平滑回落到原有 _pro_tick_track
    assert host.track_called == 1


def test_build_menu_and_topbar_have_growth_journal_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    _ensure_qapp()
    from PySide6.QtWidgets import QMenu, QWidget
    from petcore.chat.topbar import ChatTopBar

    parent = QWidget()
    triggered = []
    fake_pet = SimpleNamespace(
        mode="wander",
        set_mode=lambda _k: None,
        perch_enabled=lambda: False,
        set_perch_enabled=lambda _on: None,
        perch_side=lambda: "auto",
        set_perch_side=lambda _s: None,
        reset_perch_position=lambda: None,
    )
    fake_app = SimpleNamespace(
        main_pet=fake_pet,
        cfg={"ui_theme": "light"},
        _app_runtime={"QMenu": lambda _p=None: QMenu(parent)},
        _open_chat=lambda: triggered.append("chat"),
        open_growth_journal=lambda: triggered.append("growth"),
        _build_action_menu=lambda _m, _p: None,
        _build_outfit_menu=lambda _m, _p: None,
        open_settings=lambda: None,
        quit_app=lambda: None,
    )

    menu = menus.build_menu(fake_app, fake_pet)
    texts = [a.text() for a in menu.actions() if a.text()]
    assert "聊天" in texts
    assert "成长日志" in texts
    assert texts.index("成长日志") == texts.index("聊天") + 1
    growth_act = next(a for a in menu.actions() if a.text() == "成长日志")
    growth_act.trigger()
    assert triggered == ["growth"]

    topbar = ChatTopBar()
    bar_texts = [a.text() for a in topbar.more_menu.actions() if a.text()]
    assert "大肥鱼成长日志" in bar_texts
    emitted = []
    topbar.growth_journal_requested.connect(lambda: emitted.append(True))
    topbar.growth_journal_action.trigger()
    assert emitted == [True]


class _DummySessionWindow(ChatSessionDomain):
    _MSG_KEEP_FIELDS = ("ts", "kind")

    def __init__(self, app_dir: str):
        chat_path = os.path.join(app_dir, "data", "chat", "chats.json")
        os.makedirs(os.path.dirname(chat_path), exist_ok=True)
        self._chat_runtime = {
            "APP_DIR": app_dir,
            "CHAT_PATH": chat_path,
            "os": os,
            "json": json,
            "time": time,
            "logging": logging,
            "log": lambda *a, **kw: None,
        }
        self.busy = False
        self.sessions = [{
            "id": "s_user",
            "title": "日常聊天",
            "messages": [{"role": "user", "content": "你好"}],
            "summary": "",
            "summarized_upto": 0,
            "mem_extracted_upto": 0,
            "created": "2026-12-24 10:00:00",
            "updated": "2026-12-24 10:00:00",
        }]
        self.current_id = "s_user"
        self.messages = self.sessions[0]["messages"]
        self.summary = ""
        self.summarized_upto = 0
        self._mem_extracted_upto = 0
        self._mem_pending = 0
        self._render_limit = 50
        self.rendered = 0
        self.combo_refreshed = 0
        self.finished_busy = 0

    def _render_current_session(self):
        self.rendered += 1

    def _set_usage_label(self, _txt):
        pass

    def _refresh_combo(self):
        self.combo_refreshed += 1

    def _update_busy_ui(self):
        pass

    def _refresh_attach_bar(self):
        pass

    def render_message(self, *args, **kwargs):
        pass

    def _scroll_bottom(self):
        pass

    def _finish_busy(self):
        self.finished_busy += 1


def test_open_growth_journal_creates_and_switches_session(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    win = _DummySessionWindow(str(tmp_path))

    # 校验 menus.open_growth_journal 控制层串联
    opened = []
    app_stub = SimpleNamespace(
        chat_window=win,
        _open_chat=lambda: opened.append(True),
    )
    sess = menus.open_growth_journal(app_stub)

    assert opened == [True]
    assert sess is not None
    assert sess["id"] == GROWTH_SESSION_ID
    assert sess["title"] == GROWTH_SESSION_TITLE
    assert win.current_id == GROWTH_SESSION_ID
    assert any(s["id"] == "s_user" for s in win.sessions)
    assert win.rendered >= 1
    assert win.combo_refreshed >= 1


def test_growth_journal_selection_reply_exports_dev_cards(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    mem_dir = tmp_path / "data" / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    state_path = mem_dir / "self_checkup_state.json"
    state_path.write_text(
        json.dumps(
            {
                "options": [
                    {
                        "option_id": "1",
                        "title": "增加番茄钟联动提醒",
                        "reason": "用户连续多次提到专注计时需求",
                        "category": "capability",
                        "evidence": "2026-12-24 聊天记录",
                    }
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    win = _DummySessionWindow(str(tmp_path))
    # 普通会话回复「选 1」不应被拦截
    assert maybe_handle_growth_selection_reply(win, "选 1") is False

    # 切换到成长日志会话后回复「选 1」应触发本地导出
    win.open_growth_journal()
    assert maybe_handle_growth_selection_reply(win, "选 1") is True
    assert win.finished_busy == 1

    dev_cards_dir = mem_dir / "dev_cards"
    cards = list(dev_cards_dir.glob("*.md"))
    assert len(cards) == 1
    assert any("已批准 1 项建议" in m.get("content", "") for m in win.messages)
