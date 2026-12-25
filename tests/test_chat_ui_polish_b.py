# -*- coding: utf-8 -*-
"""聊天窗 UI 重构方案 B 隔离单元测试（柔润轻伴侣风 + Lucide SVG + 4 痛点根治）。"""
from __future__ import annotations

import ast
import os
import shutil
import tempfile
from types import SimpleNamespace

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-chat-ui-polish-b")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ.setdefault("DFY_APP_DIR", TESTDIR)
os.environ.setdefault("DFY_BUNDLE_DIR", BASE)
os.environ["DFY_TEST_MODE"] = "1"

REQUIRED_ICONS = (
    "music", "eye", "disc", "bell", "plus", "smile", "mic",
    "arrow-up", "square", "chevron-down", "reply", "refresh-cw",
    "volume-2", "copy", "trash-2", "phone", "more-horizontal",
    "search", "settings", "sparkles",
)
FORBIDDEN_EMOJIS = ("🎵", "👀", "💿", "⏰", "📞", "😊", "🎤", "🔊", "🗑")


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_ui_tokens_pure_logic_and_isolation():
    import petcore.consts as consts
    from petcore.chat import ui_tokens

    assert os.path.abspath(consts.APP_DIR) == os.path.abspath(os.environ["DFY_APP_DIR"])
    assert os.path.abspath(consts.APP_DIR) != os.path.abspath(BASE)

    src = open(ui_tokens.__file__, "r", encoding="utf-8").read()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("PySide6", "PyQt5", "PyQt6"))
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(("PySide6", "PyQt5", "PyQt6"))

    assert ui_tokens.RADIUS_CARD == 16
    assert ui_tokens.PILL_HEIGHT == 28
    assert ui_tokens.BTN_TOOL == 30
    assert ui_tokens.BTN_SEND == 32
    assert ui_tokens.BTN_ACTION == 26


def test_svg_icons_render_all_and_cache():
    _app()
    from petcore.chat.svg_icons import LUCIDE_ICONS, render_svg_icon

    for name in REQUIRED_ICONS:
        assert name in LUCIDE_ICONS
        icon1 = render_svg_icon(name, color="#64748B", size=18)
        icon2 = render_svg_icon(name, color="#64748B", size=18)
        assert not icon1.isNull(), f"icon {name} rendered null"
        assert icon1 is icon2, f"icon {name} missed cache"
        pm = icon1.pixmap(18, 18)
        assert not pm.isNull() and pm.width() > 0 and pm.height() > 0


def test_skill_capsules_height_svg_and_no_emoji():
    _app()
    from petcore.chat.composer_tools import SkillCapsuleBar

    bar = SkillCapsuleBar()
    assert len(bar.buttons) == 1
    for sid, btn in bar.buttons.items():
        assert btn.height() == 28, f"{sid} height={btn.height()}"
        assert not btn.icon().isNull(), f"{sid} missing SVG icon"
        txt = btn.text()
        assert txt.strip(), f"{sid} empty label"
        for em in FORBIDDEN_EMOJIS:
            assert em not in txt, f"{sid} still contains emoji {em}"
    bar.close()


def test_composer_tool_buttons_and_topbar_dimensions():
    _app()
    from PySide6.QtWidgets import QTextEdit, QWidget
    from petcore.chat.layout_ui import _build_input_tool_row
    from petcore.chat.sticker_drawer import attach_sticker_drawer_to_chat
    from petcore.chat.topbar import ChatTopBar

    fake_win = QWidget()
    fake_win.input = QTextEdit(fake_win)
    fake_win.input_card = fake_win
    fake_win._show_attach_menu = lambda: None
    fake_win._on_send_clicked = lambda: None
    fake_win._show_model_menu = lambda: None
    fake_win._chat_runtime = {"APP_DIR": os.environ["DFY_APP_DIR"]}
    fake_win.pet = SimpleNamespace(cfg={})
    _build_input_tool_row(fake_win)
    attach_sticker_drawer_to_chat(fake_win)

    assert fake_win.attach_btn.width() >= 30 and fake_win.attach_btn.height() >= 30
    assert fake_win.attach_btn.text() == ""
    assert not fake_win.attach_btn.icon().isNull()

    assert fake_win.sticker_btn.width() >= 30 and fake_win.sticker_btn.height() >= 30
    assert fake_win.sticker_btn.text() == ""
    assert not fake_win.sticker_btn.icon().isNull()

    assert fake_win.mic_btn.width() >= 30 and fake_win.mic_btn.height() >= 30
    assert fake_win.mic_btn.text() == ""
    assert not fake_win.mic_btn.icon().isNull()

    assert fake_win.send_btn.width() >= 32 and fake_win.send_btn.height() >= 32
    assert fake_win.model_btn.height() == 28
    assert not fake_win.model_btn.icon().isNull()

    top_bar = ChatTopBar()
    assert not top_bar.call_btn.icon().isNull()
    assert "📞" not in top_bar.call_btn.text()
    assert not top_bar.more_btn.icon().isNull()
    assert top_bar.more_btn.text() == ""
    top_bar.close()
    fake_win.close()


def test_quick_chips_bar_close_button_and_left_alignment():
    _app()
    from petcore.chat.quick_chips_bar import QuickChipsBar

    bar = QuickChipsBar()
    assert bar.close_btn.objectName() == "QuickChipsCloseBtn"
    assert bar.close_btn.width() == 22 and bar.close_btn.height() == 22
    assert bar.close_btn.toolTip() == "收起快捷选项"
    # 芯片栏左缘与 InputCard 外层 wrap 边距一致（10px），绝不右缩错位
    assert bar._lay.contentsMargins().left() == 10

    bar.set_chips(["明天呢？", "要带伞吗？"])
    assert not bar.isHidden()
    assert bar.chips() == ["明天呢？", "要带伞吗？"]
    bar.close_btn.click()
    assert bar.isHidden()
    assert bar.chips() == []
    bar.close()


def test_bubble_action_bar_physically_below_bubble():
    app = _app()
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QMenu
    from petcore.chat.bubble_actions import (
        mount_bubble_with_action_bar,
        populate_bubble_context_menu,
    )
    from petcore.chat.widgets import ChatBubble

    for role, text in (
        ("assistant", "第一行正文内容测试\n第二行正文内容测试"),
        ("user", "用户发送的消息正文"),
    ):
        bubble = ChatBubble(role, text)
        col = mount_bubble_with_action_bar(bubble)
        col.resize(360, 140)
        col.show()
        app.sendEvent(col, QEvent(QEvent.Type.Enter))
        app.processEvents()

        # 悬停不再弹出底部操作条，不占纵向空间
        assert bubble.action_bar.isHidden() is True
        assert col.layout().count() == 1

        # 全部操作统一收进右键菜单
        menu = QMenu()
        populate_bubble_context_menu(bubble, menu)
        labels = [act.text() for act in menu.actions() if not act.isSeparator()]
        assert "引用回复" in labels
        assert "删除这条消息" in labels
        if role == "assistant":
            assert "换一版（重新生成）" in labels
            assert "朗读这条消息" in labels
        else:
            assert "编辑并重发" in labels
        menu.deleteLater()
        col.close()
