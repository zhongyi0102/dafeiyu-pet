# -*- coding: utf-8 -*-
"""Wave 9 阶段 1 聊天窗口体验单点深挖：隔离单测。"""
from __future__ import annotations

import json
import os
import random
import types

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _make_win(app_dir: str, *, music_page=None):
    sent: list[str] = []
    appended: list[tuple[str, str]] = []
    cleared = {"count": 0}

    class _FakeInput:
        def __init__(self):
            self.text = ""

        def setPlainText(self, s: str):
            self.text = s

    class _FakeBar:
        def __init__(self):
            self.chips: list[str] = []

        def set_chips(self, opts):
            self.chips = list(opts)

        def clear_chips(self):
            self.chips = []
            cleared["count"] += 1

    win = types.SimpleNamespace()
    win.app_dir = app_dir
    win.input = _FakeInput()
    win.quick_chips_bar = _FakeBar()
    win.pet = types.SimpleNamespace(
        island=types.SimpleNamespace(window=types.SimpleNamespace(music_page=music_page))
        if music_page is not None
        else None
    )
    win.sent = sent
    win.appended = appended
    win.cleared = cleared
    win.send_message = lambda: sent.append(win.input.text)
    win.append_external = lambda role, text, **kw: appended.append((role, text)) or {"role": role, "content": text}
    return win


def test_chip_action_open_time_capsule_json_and_defer(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    from petcore.chat.chip_actions import execute_chip_action

    cap_path = tmp_path / "data" / "memory" / "time_capsules.json"
    cap_path.parent.mkdir(parents=True, exist_ok=True)
    cap_path.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "id": "cap-01",
                        "title": "年末小目标",
                        "content": "记得今年一定要多喝水早点睡",
                        "created_at": "2026-01-15",
                        "due_at": 1000.0,
                        "opened": False,
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    win = _make_win(str(tmp_path))

    # 点「晚点再看」不拆封
    defer = execute_chip_action(
        win, "晚点再看", context_kind="time_capsule", context_payload={"capsule_id": "cap-01"}
    )
    assert defer["handled"] is True
    assert defer["action"] == "time_capsule_defer"
    saved_before = json.loads(cap_path.read_text(encoding="utf-8"))
    assert saved_before["items"][0]["opened"] is False

    # 点「现在拆开」真实标记已拆封并返回内容与封存日期
    opened = execute_chip_action(
        win, "现在拆开", context_kind="time_capsule", context_payload={"capsule_id": "cap-01"}
    )
    assert opened["handled"] is True
    assert opened["action"] == "open_time_capsule"
    assert "记得今年一定要多喝水早点睡" in opened["reply"]
    assert "2026-01-15" in opened["reply"]

    saved_after = json.loads(cap_path.read_text(encoding="utf-8"))
    assert saved_after["items"][0]["opened"] is True
    assert saved_after["items"][0]["unsealed"] is True


def test_chip_action_open_time_capsule_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    from petcore.chat.chip_actions import execute_chip_action
    from petcore.life.life_ledger import LifeLedger

    db_path = tmp_path / "data" / "memory" / "life_ledger.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = LifeLedger(str(db_path))
    try:
        entry = ledger.create_journal_entry(
            kind="capsule",
            title="给未来自己的一句话",
            content="希望你现在已经写完 Wave 9 啦",
            trigger_refs=["event:1", "fact:1"],
        )
    finally:
        ledger.close()

    win = _make_win(str(tmp_path))
    res = execute_chip_action(
        win, "拆开看看", context_kind="time_capsule", context_payload={"capsule_id": str(entry.id)}
    )
    assert res["handled"] is True
    assert "希望你现在已经写完 Wave 9 啦" in res["reply"]

    ledger2 = LifeLedger(str(db_path))
    try:
        updated = ledger2.get_journal_entry(entry.id)
        assert updated is not None and updated.read_flag is True
    finally:
        ledger2.close()


def test_chip_action_know_me_quiz_writes_portrait_and_skip(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    from petcore.chat.chip_actions import execute_chip_action
    from petcore.memory import know_me_quiz, user_portrait

    win = _make_win(str(tmp_path))
    ans = execute_chip_action(
        win,
        "偏辣重口",
        context_kind="know_me_quiz",
        context_payload={"question_id": "taste"},
    )
    assert ans["handled"] is True
    assert ans["action"] == "know_me_quiz_answer"
    assert "偏辣重口" in ans["reply"]

    state = know_me_quiz.load_quiz_state(tmp_path)
    assert state["answers"]["taste"]["answer"] == "偏辣重口"
    portrait = user_portrait.load_portrait(tmp_path)
    joined_portrait = json.dumps(portrait, ensure_ascii=False)
    assert "偏辣重口" in joined_portrait

    skip = execute_chip_action(
        win,
        "先跳过",
        context_kind="know_me_quiz",
        context_payload={"question_id": "sleep_routine"},
    )
    assert skip["handled"] is True
    assert skip["action"] == "know_me_quiz_skip"
    assert "sleep_routine" in know_me_quiz.load_quiz_state(tmp_path)["skipped"]


def test_chip_action_music_next_and_fallback_and_wiring(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    from petcore.chat.chip_actions import execute_chip_action, handle_quick_chip_click
    from petcore.proactive.companion_tick import deliver_companion_item

    class _FakeMusicPage:
        def __init__(self):
            self._tracks = [{"title": "晴天"}, {"title": "稻香"}]
            self._cur_index = 0
            self.next_calls = 0

        def play_next(self):
            self.next_calls += 1
            self._cur_index = (self._cur_index + 1) % len(self._tracks)

        def current_track_meta(self):
            return (self._tracks[self._cur_index]["title"], "周杰伦")

    mp = _FakeMusicPage()
    win = _make_win(str(tmp_path), music_page=mp)

    res = execute_chip_action(win, "换首听听")
    assert res["handled"] is True
    assert res["action"] == "music_next_track"
    assert mp.next_calls == 1
    assert "稻香" in res["reply"]

    # 无播放器时优雅退回 handled=False
    win_no_player = _make_win(str(tmp_path), music_page=None)
    assert execute_chip_action(win_no_player, "换首听听")["handled"] is False

    # 普通芯片返回 handled=False 并回退 send_message
    assert execute_chip_action(win, "明天呢？")["handled"] is False
    assert handle_quick_chip_click(win, "明天呢？") is False
    assert win.sent == ["明天呢？"]

    # companion_tick 透传 _last_chip_context，消费后自动清空且零 LLM 调用
    host = types.SimpleNamespace(
        chat_window=win,
        cfg={"companion_polish_async": False},
        _pro_pending={},
        _companion_polish_fn=lambda _p, _t: "顺口问问你平时更偏爱哪种口味呀",
        _on_proactive_say=lambda msg, welcome: None,
        _app_runtime={"APP_DIR": str(tmp_path)},
    )
    deliver_companion_item(
        host,
        {
            "capability": "know_me_quiz",
            "message": "平时吃饭更偏哪种口味呀？",
            "quick_options": ["偏辣重口", "清淡甜口"],
            "question_id": "taste",
            "async_polish": False,
        },
    )
    assert win._last_chip_context["kind"] == "know_me_quiz"
    assert win._last_chip_context["payload"]["question_id"] == "taste"
    assert handle_quick_chip_click(win, "清淡甜口") is True
    assert win._last_chip_context is None
    assert len(win.sent) == 1  # 未再次触发 send_message
    assert any(role == "assistant" and "清淡甜口" in txt for role, txt in win.appended)


def test_im_rhythm_natural_split_and_protections():
    from petcore.chat.im_rhythm import split_im_bubbles

    # 1. 代码块不拆碎
    code_msg = "这段可以这样写：\n```python\nprint('hello!')\nprint('world?')\n```\n跑一下看看效果。"
    code_parts = split_im_bubbles(code_msg)
    assert len(code_parts) == 1
    assert "```python" in code_parts[0][0]

    # 2. URL 含 ? / ! 不拆碎
    url_msg = "我刚找到这个链接 https://example.com/watch?v=123&a=1! 你可以先点开看看，顺便告诉我喜不喜欢。"
    url_parts = split_im_bubbles(url_msg)
    joined = "".join(p for p, _ in url_parts)
    assert "https://example.com/watch?v=123&a=1" in joined
    assert any("https://example.com/watch?v=123&a=1" in p for p, _ in url_parts)

    # 3. 长句语义转折自然拆分且无空片段/孤立标点
    spoken = "我刚在窗边看你敲了好久代码，不过刚才那段逻辑其实已经挺顺了，对了等会儿记得站起来喝口水歇一歇！！"
    parts = split_im_bubbles(spoken)
    assert 2 <= len(parts) <= 3
    for txt, _delay in parts:
        assert txt.strip()
        assert not all(ch in "，。！？!?、；;：:~～…—-·. " for ch in txt)


def test_sticker_gate_new_scenes_and_guards():
    from petcore.chat.sticker_gate import (
        classify_scene_probability,
        pick_reply_sticker,
        reset_gate_state,
    )

    reset_gate_state()
    rng = random.Random(7)

    # 听歌场景精准命中音乐贴纸
    prob_music, is_strong = classify_scene_probability("陪我听歌吧，单曲循环这首", "好呀戴耳机一起听")
    assert is_strong is True and prob_music >= 0.6
    st_music = pick_reply_sticker(
        "陪我听歌吧，单曲循环这首",
        "戴耳机听歌超舒服",
        session_id="w9_music",
        now=1000.0,
        rng=rng,
        force_prob=1.0,
    )
    assert st_music is not None
    assert st_music["id"] in {"listen_headphones", "idle_music"}

    # 吐槽/无语场景命中对应情绪组
    st_tsukkomi = pick_reply_sticker(
        "今天遇到个大无语的事太离谱了",
        "真服了，这也太让人想吐槽了吧",
        session_id="w9_tsukkomi",
        now=1000.0,
        rng=rng,
        force_prob=1.0,
    )
    assert st_tsukkomi is not None
    assert st_tsukkomi["emo_group"] in {"playful", "angry", "surprised"}

    # 严守冷却与严肃排查 0% 门禁（普通闲聊间隔不足 2 轮且不足 45s 被冷却拦截）
    blocked_cool = pick_reply_sticker(
        "窗外今天风挺轻的",
        "慢慢散步还挺舒服",
        session_id="w9_music",
        now=1005.0,
        rng=rng,
        force_prob=1.0,
    )
    assert blocked_cool is None
    assert (
        pick_reply_sticker(
            "帮我看看这个 Traceback ValueError",
            "排查一下报错堆栈",
            session_id="w9_err",
            now=2000.0,
            rng=rng,
            force_prob=1.0,
        )
        is None
    )


def test_chat_bubble_double_click_quote_preserves_selection():
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from petcore.chat.widgets import ChatBubble

    app = QApplication.instance() or QApplication([])
    assert app is not None

    bubble = ChatBubble("assistant", "今天风很轻，适合听首老歌。")
    bubble_hits: list[bool] = []
    bar_hits: list[bool] = []
    bubble.quote_requested.connect(lambda: bubble_hits.append(True))
    bubble.action_bar.quote_requested.connect(lambda: bar_hits.append(True))

    # 双击气泡正文触发引用回复
    ev = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(10.0, 10.0),
        QPointF(10.0, 10.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bubble.label, ev)
    assert len(bubble_hits) == 1
    assert len(bar_hits) == 1

    # 文本选中能力与自定义右键菜单策略未被破坏
    assert bool(bubble.label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
    assert bubble.label.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
