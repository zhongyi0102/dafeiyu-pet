# -*- coding: utf-8 -*-
"""tests/test_chat_mode_phase1.py — 聊天模式方案 B Phase 1 隔离单元测试。"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("DFY_APP_DIR", os.path.join(tempfile.gettempdir(), "dfy-chat-mode-p1"))

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.chat.bubble_actions import (  # noqa: E402
    BubbleActionBar,
    VariantSwitcherWidget,
    append_message_variant,
    apply_regenerated_reply,
    bind_bubble_actions,
    delete_message_at,
    init_message_variants,
    switch_message_variant,
    truncate_after_edit,
)
from petcore.chat.code_block_widget import (  # noqa: E402
    CodeBlockWidget,
    has_fenced_code,
    split_markdown_code_blocks,
)
from petcore.chat.tool_trace_pill import (  # noqa: E402
    PILL_COLLAPSED_MAX_H,
    ToolTracePill,
    extract_turn_tool_traces,
    format_trace_summary,
    normalize_tool_traces,
)
from petcore.chat.widgets import ChatBubble  # noqa: E402
from petcore.dialogue.context_builder import assemble_messages  # noqa: E402


def _ensure_app():
    return QApplication.instance() or QApplication([])


def test_bubble_action_bar_roles_and_hidden_default():
    _ensure_app()
    bar_u = BubbleActionBar("user")
    assert bar_u.isHidden()
    assert set(bar_u.buttons.keys()) == {"quote", "edit", "copy", "delete"}

    bar_a = BubbleActionBar("assistant")
    assert bar_a.isHidden()
    assert set(bar_a.buttons.keys()) == {"quote", "regenerate", "speak", "copy", "delete"}


def test_variant_switcher_and_message_helpers():
    _ensure_app()
    msg = {"role": "assistant", "content": "第一版回复"}
    variants, idx = init_message_variants(msg)
    assert variants == ["第一版回复"] and idx == 0

    active, all_v = append_message_variant(msg, "第二版更自然")
    assert active == 1
    assert all_v == ["第一版回复", "第二版更自然"]
    assert msg["content"] == "第二版更自然"
    assert msg["active_variant"] == 1

    sw = VariantSwitcherWidget()
    sw.set_variants(msg["variants"], msg["active_variant"])
    assert not sw.isHidden()
    assert sw.counter.text() == "2/2"

    seen = []
    sw.variant_changed.connect(lambda i, t: seen.append((i, t)))
    sw.prev_variant()
    assert sw.counter.text() == "1/2"
    assert seen == [(0, "第一版回复")]

    nxt_idx, nxt_txt = switch_message_variant(msg, -1)
    assert nxt_idx == 0 and nxt_txt == "第一版回复"
    assert msg["content"] == "第一版回复"

    # 单版自动隐藏
    sw.set_variants(["唯一版"], 0)
    assert sw.isHidden()


def test_truncate_after_edit_and_delete_and_regen_inplace():
    _ensure_app()
    msgs = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "嗨"},
        {"role": "user", "content": "今天吃什么"},
        {"role": "assistant", "content": "吃火锅"},
    ]
    truncate_after_edit(msgs, 2, "今天喝什么")
    assert len(msgs) == 3
    assert msgs[-1]["content"] == "今天喝什么"

    removed = delete_message_at(msgs, 1)
    assert removed["content"] == "嗨"
    assert len(msgs) == 2

    # 原地重生成更新 variants 而不重建气泡
    b = ChatBubble("assistant", "旧版回复")
    target = {"role": "assistant", "content": "旧版回复"}

    class _FakeWin:
        def __init__(self):
            self.messages = [target]
            self.saved = 0
            self.finished = 0
            self._regen_target_msg = target
            self._regen_target_bubble = b
            self._regen_history_cut = 0

        def save_history(self):
            self.saved += 1

        def _finish_busy(self):
            self.finished += 1

    w = _FakeWin()
    bind_bubble_actions(w, b, msg_ref=target)
    assert apply_regenerated_reply(w, "新版回复") is True
    assert target["variants"] == ["旧版回复", "新版回复"]
    assert target["active_variant"] == 1
    assert b.plain_text() == "新版回复"
    assert b.variant_switcher.counter.text() == "2/2"
    assert w.saved == 1 and w.finished == 1


def test_tool_trace_pill_merge_height_and_toggle():
    _ensure_app()
    traces = [
        {"tool_name": "web_search", "elapsed_ms": 420, "status": "ok", "summary": "查到 3 条结果"},
        {"tool_name": "get_weather", "elapsed_ms": 480, "ok": True, "summary": "上海多云 22℃"},
    ]
    norm = normalize_tool_traces(traces)
    assert len(norm) == 2
    summary = format_trace_summary(norm, expanded=False)
    assert "已执行 2 个工具" in summary
    assert "0.9s" in summary
    assert summary.endswith("▸")

    pill = ToolTracePill(norm)
    assert not pill.isHidden()
    assert pill.maximumHeight() <= PILL_COLLAPSED_MAX_H
    assert pill.is_expanded() is False

    pill.toggle()
    assert pill.is_expanded() is True
    assert pill.summary_text().endswith("▾")

    pill.set_traces([])
    assert pill.isHidden()

    class _W:
        worker = type("Wk", (), {"last_tool_traces": traces})()

    extracted = extract_turn_tool_traces(_W())
    assert len(extracted) == 2


def test_code_block_widget_parse_copy_and_bubble_render():
    _ensure_app()
    md = "看下这段代码：\n```python\ndef hi():\n    return 42\n```\n结束啦。"
    assert has_fenced_code(md)
    segs = split_markdown_code_blocks(md)
    assert [s["kind"] for s in segs] == ["text", "code", "text"]
    assert segs[1]["lang"] == "python"
    assert "return 42" in segs[1]["code"]

    cbw = CodeBlockWidget("print('ok')", "python")
    cbw.copy_code()
    assert cbw.copy_btn.text() == "✓ 已复制"
    assert QGuiApplication.clipboard().text() == "print('ok')"

    b = ChatBubble("assistant", md)
    assert getattr(b, "_code_container", None) is not None
    assert len(b._code_container.code_blocks()) == 1
    assert b.plain_text() == md


def test_prefix_cache_strips_ui_metadata_fields():
    history = [
        {
            "role": "user",
            "content": "你好",
            "quote": {"role": "assistant", "text": "旧消息"},
        },
        {
            "role": "assistant",
            "content": "第二版回复",
            "variants": ["第一版", "第二版回复"],
            "active_variant": 1,
            "traces": [{"name": "web_search", "elapsed_ms": 300, "ok": True}],
            "sticker": "happy_fish",
        },
    ]
    assembled = assemble_messages(static_system="系统提示词", history=history)
    for m in assembled[1:]:
        assert set(m.keys()) == {"role", "content"}
    assert assembled[-1]["content"] == "第二版回复"
