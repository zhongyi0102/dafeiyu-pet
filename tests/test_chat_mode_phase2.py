# -*- coding: utf-8 -*-
"""tests/test_chat_mode_phase2.py — 聊天模式方案 B Phase 2 隔离单元测试。"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["DFY_TEST_MODE"] = "1"
os.environ.setdefault("DFY_APP_DIR", os.path.join(tempfile.gettempdir(), "dfy-chat-mode-p2"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.chat.attachment_chip import (  # noqa: E402
    CHIP_BAR_MAX_H,
    AttachmentChipBar,
)
from petcore.chat.im_rhythm import (  # noqa: E402
    DELAY_MAX_SEC,
    DELAY_MIN_SEC,
    should_split_im_bubbles,
    split_im_bubbles,
)
from petcore.chat.quick_chips_bar import (  # noqa: E402
    MAX_CHIP_CHARS,
    MAX_CHIPS,
    QuickChipsBar,
    StickerBubbleWidget,
    extract_sticker_tag,
    generate_followup_chips,
    resolve_sticker_spec,
)
from petcore.chat.quote_reply_bar import (  # noqa: E402
    QUOTE_BAR_MAX_H,
    BubbleQuoteBlock,
    QuoteReplyBar,
    format_quoted_prompt,
)
from petcore.chat.widgets import ChatBubble  # noqa: E402


def _ensure_app():
    return QApplication.instance() or QApplication([])


def test_im_rhythm_skips_structured_and_splits_casual():
    # 代码块/表格/长列表/结构化报告跳过不拆
    assert should_split_im_bubbles("看代码：\n```python\nprint(1)\n```\n好了。") is False
    assert should_split_im_bubbles("| A | B |\n| --- | --- |\n| 1 | 2 |") is False
    assert should_split_im_bubbles("1. 第一点\n2. 第二点\n3. 第三点\n4. 第四点") is False
    assert should_split_im_bubbles("## 报告\n今天一切正常。明天继续。") is False
    assert should_split_im_bubbles("城市：上海\n温度：22℃\n湿度：60%") is False

    # 口语闲聊拆分为 2-3 条且延迟在 0.4-0.8s
    casual = "哈哈今天也太开心了吧！刚刚看到窗外夕阳超级好看，粉紫色的。你下班路上看到没呀？"
    assert should_split_im_bubbles(casual) is True
    parts = split_im_bubbles(casual)
    assert 2 <= len(parts) <= 3
    assert parts[0][1] == 0.0
    for txt, delay in parts[1:]:
        assert txt.strip()
        assert DELAY_MIN_SEC <= delay <= DELAY_MAX_SEC


def test_quote_reply_bar_and_bubble_quote_block():
    _ensure_app()
    bar = QuoteReplyBar()
    assert bar.isHidden()
    assert bar.maximumHeight() <= QUOTE_BAR_MAX_H

    bar.set_quote("assistant", "今天上海多云转晴，晚上有点凉记得加外套。", ts=1234.5)
    assert not bar.isHidden()
    assert bar.has_quote() is True
    q = bar.active_quote()
    assert q["role"] == "assistant" and q["ts"] == 1234.5

    prompt = format_quoted_prompt(q, "那明天呢？")
    assert "[引用 大肥鱼 的消息：" in prompt
    assert prompt.endswith("那明天呢？")

    bar.clear_quote()
    assert bar.isHidden() and bar.has_quote() is False

    blk = BubbleQuoteBlock(q)
    assert not blk.isHidden()
    assert "大肥鱼" in blk.label.text()

    b = ChatBubble("user", "那明天呢？")
    b.set_quote_block(q)
    assert not b.quote_block.isHidden()


def test_quick_chips_bar_and_sticker_fallback():
    _ensure_app()
    w_chips = generate_followup_chips("上海今天多云 22℃", traces=[{"name": "get_weather"}])
    assert 1 <= len(w_chips) <= MAX_CHIPS
    assert all(len(c) <= MAX_CHIP_CHARS for c in w_chips)
    assert "明天呢？" in w_chips

    m_chips = generate_followup_chips("🎵 晴天唱完啦", traces=[{"name": "sing_song"}])
    assert "单曲循环" in m_chips

    esm_chips = generate_followup_chips("别太累啦", esm_state="tired")
    assert "抱抱我" in esm_chips

    bar = QuickChipsBar()
    clicked = []
    bar.chip_clicked.connect(clicked.append)
    bar.set_chips(["明天呢？", "要带伞吗？", "穿什么合适", "第四个应截断"])
    assert len(bar.chips()) == 3
    assert not bar.isHidden()
    bar._on_click("明天呢？")
    assert clicked == ["明天呢？"]
    assert bar.isHidden()

    # Sticker 解析与缺失素材优雅降级
    cleaned, key = extract_sticker_tag("晚安啦 [sticker:sleepy]")
    assert cleaned == "晚安啦" and key == "sleepy"

    spec = resolve_sticker_spec("sleepy", assets_dir=os.path.join(tempfile.gettempdir(), "nonexistent_dir_xyz"))
    assert spec["image_path"] == ""
    assert spec["emoji"] == "😴💤"

    sw = StickerBubbleWidget("sleepy", assets_dir=os.path.join(tempfile.gettempdir(), "nonexistent_dir_xyz"))
    assert not sw.isHidden()
    assert sw.visual_label.text() == "😴💤"


def test_attachment_chip_bar_compact_height_and_remove():
    _ensure_app()
    bar = AttachmentChipBar()
    assert bar.isHidden()
    assert bar.maximumHeight() <= CHIP_BAR_MAX_H

    atts = [
        {"kind": "image", "name": "screenshot_2026_very_long_filename.png", "path": ""},
        {"kind": "text", "name": "notes.md", "path": ""},
    ]
    bar.set_attachments(atts)
    assert not bar.isHidden()
    assert bar.chip_count() == 2

    removed = []
    bar.remove_requested.connect(removed.append)
    bar.chips()[0].close_btn.click()
    assert removed == [0]

    bar.set_attachments([])
    assert bar.isHidden()
