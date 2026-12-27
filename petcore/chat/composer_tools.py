# -*- coding: utf-8 -*-
"""composer_tools.py — 复合输入区技能胶囊栏（≤4 外显）与 `/` 指令浮层。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from petcore.chat.svg_icons import render_svg_icon
from petcore.chat.ui_tokens import ICON_DEFAULT, ICON_PILL, PILL_HEIGHT

SKILL_CAPSULES = (
    ("look", "看屏", "让大肥鱼看一眼你当前屏幕"),
)

SKILL_ICON_MAP: dict[str, str] = {
    "look": "eye",
}

# (命令, 显示标签, 说明, 补全前缀, 无参直接执行)
SLASH_COMMANDS = (
    ("/look", "/look", "看看当前屏幕", "/look", True),
    ("/timer", "/timer 25", "开启专注番茄钟卡片", "/timer ", False),
    ("/checklist", "/checklist 睡前 喝水 刷牙", "创建每日勾选清单卡", "/checklist ", False),
    ("/calc", "/calc 攒钱计划", "创建滑块实时计算卡", "/calc ", False),
    ("/cancel", "/cancel", "取消当前翻唱任务", "/cancel", True),
    ("/clear", "/clear", "清除上下文分隔线", "/clear", True),
)


class SkillCapsuleBar(QWidget):
    """输入框上方单行技能胶囊（固定 4 项、不折行，适配 420-560px 窄窗）。"""

    skill_triggered = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SkillCapsuleBar")
        self.setFixedHeight(PILL_HEIGHT + 2)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 1, 12, 1)
        lay.setSpacing(6)
        self.buttons: dict[str, QPushButton] = {}
        for sid, label, tip in SKILL_CAPSULES:
            btn = QPushButton(label, self)
            btn.setObjectName("SkillCapsuleBtn")
            btn.setFixedHeight(PILL_HEIGHT)
            icon_name = SKILL_ICON_MAP.get(sid, "")
            if icon_name:
                btn.setIcon(render_svg_icon(icon_name, color=ICON_DEFAULT, size=ICON_PILL))
                btn.setIconSize(QSize(ICON_PILL, ICON_PILL))
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _c=False, k=sid: self.skill_triggered.emit(k))
            self.buttons[sid] = btn
            lay.addWidget(btn, 0)
        lay.addStretch(1)


class SlashCommandPopup(QFrame):
    """输入 `/` 时在输入框上方弹出的无边框命令浮层（不抢输入框焦点）。"""

    command_selected = Signal(str, str, bool)  # (cmd, fill_text, auto_send)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SlashCommandPopup")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        self.list_widget = QListWidget(self)
        self.list_widget.setObjectName("SlashCommandList")
        self.list_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self.list_widget)
        self._items_meta: list[tuple[str, str, bool]] = []
        self.hide()

    def filter_commands(self, raw_text: str) -> int:
        """按前缀过滤命令列表，返回匹配数量。"""
        txt = (raw_text or "").strip()
        if not txt.startswith("/") or "\n" in raw_text or " " in txt:
            self.hide()
            return 0
        key = txt.lower()
        self.list_widget.clear()
        self._items_meta.clear()
        for cmd, title, desc, fill, auto_send in SLASH_COMMANDS:
            if cmd.startswith(key) or key == "/":
                item = QListWidgetItem(f"{title}   ·   {desc}")
                self.list_widget.addItem(item)
                self._items_meta.append((cmd, fill, auto_send))
        count = len(self._items_meta)
        if count <= 0:
            self.hide()
            return 0
        self.list_widget.setCurrentRow(0)
        row_h = 30
        self.setFixedHeight(min(210, count * row_h + 10))
        return count

    def move_selection(self, delta: int) -> None:
        count = self.list_widget.count()
        if count <= 0:
            return
        cur = self.list_widget.currentRow()
        nxt = (cur + delta) % count
        self.list_widget.setCurrentRow(nxt)

    def activate_current(self) -> bool:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._items_meta):
            cmd, fill, auto_send = self._items_meta[row]
            self.hide()
            self.command_selected.emit(cmd, fill, auto_send)
            return True
        return False

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        row = self.list_widget.row(item)
        if 0 <= row < len(self._items_meta):
            cmd, fill, auto_send = self._items_meta[row]
            self.hide()
            self.command_selected.emit(cmd, fill, auto_send)

    def position_above(self, anchor: QWidget) -> None:
        parent = self.parentWidget()
        if parent is None or anchor is None:
            return
        top_left = anchor.mapTo(parent, QPoint(0, 0))
        w = max(240, min(anchor.width(), 380))
        self.setFixedWidth(w)
        x = max(8, min(top_left.x(), parent.width() - w - 8))
        y = max(8, top_left.y() - self.height() - 6)
        self.move(x, y)
        self.raise_()
        self.show()


def update_slash_popup(win) -> None:
    """输入文本变化时刷新 `/` 浮层。"""
    popup = getattr(win, "slash_popup", None)
    inp = getattr(win, "input", None)
    if popup is None or inp is None:
        return
    txt = inp.toPlainText()
    if popup.filter_commands(txt) > 0:
        anchor = getattr(win, "input_card", inp)
        popup.position_above(anchor)


def handle_slash_key(win, event) -> bool:
    """当 `/` 浮层可见时接管 Up/Down/Enter/Tab/Escape。"""
    popup = getattr(win, "slash_popup", None)
    if popup is None or popup.isHidden():
        return False
    if event.type() != QEvent.Type.KeyPress:
        return False
    key = event.key()
    if key == Qt.Key.Key_Up:
        popup.move_selection(-1)
        return True
    if key == Qt.Key.Key_Down:
        popup.move_selection(1)
        return True
    if key == Qt.Key.Key_Escape:
        popup.hide()
        return True
    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
        return popup.activate_current()
    return False


def apply_slash_selection(win, cmd: str, fill_text: str, auto_send: bool) -> None:
    """浮层选中某项后的动作：直接触发无参指令，或补全到输入框。"""
    inp = getattr(win, "input", None)
    if auto_send:
        if inp is not None:
            inp.clear()
        dispatch_slash_command(win, cmd)
        return
    if inp is not None:
        inp.setPlainText(fill_text)
        cur = inp.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        inp.setTextCursor(cur)
        inp.setFocus()


def _trigger_look_screen(win) -> bool:
    """触发真正的「看看屏幕」框选看屏流程（PetApp._begin_region_select）。"""
    pet = getattr(win, "pet", None)
    fn = getattr(pet, "_begin_region_select", None)
    if callable(fn):
        fn()
        return True
    if hasattr(win, "_add_notice"):
        win._add_notice("当前窗口暂未挂载看屏入口，可右键桌宠点「看看屏幕」。")
    return False


def dispatch_slash_command(win, text: str) -> bool:
    """在发送消息前拦截 `/sing` `/quick` `/look` `/songs` `/todo` `/cancel`。"""
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return False
    parts = raw.split(None, 1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/cancel":
        ok = bool(win.cancel_cover_task(notify=True)) if hasattr(win, "cancel_cover_task") else False
        if not ok and hasattr(win, "_add_notice"):
            win._add_notice("当前没有进行中的翻唱任务。")
        return True

    if cmd == "/look":
        return _trigger_look_screen(win)

    if cmd == "/clear":
        from petcore.chat.chat_ops_ui import insert_context_break
        insert_context_break(win)
        return True

    if cmd == "/timer":
        return _spawn_local_timer_card(win, arg)

    if cmd == "/checklist":
        return _spawn_local_checklist_card(win, arg)

    if cmd == "/calc":
        from petcore.cards.schema import build_local_calc_card
        return _append_local_card(win, build_local_calc_card(title=arg or "每日小目标计算器"))

    if cmd == "/songs":
        if hasattr(win, "open_song_library"):
            win.open_song_library()
        elif hasattr(win, "_add_notice"):
            win._add_notice("💿 曲库视图将在后续打开，可先发「放歌」播放已翻唱曲目。")
        return True

    if cmd == "/sing":
        if not arg:
            on_skill_triggered(win, "sing")
            return True
        if hasattr(win, "_start_cover_task"):
            win._start_cover_task(arg, quick=False)
            return True
        return False

    if cmd == "/quick":
        if not arg:
            on_skill_triggered(win, "sing")
            return True
        if hasattr(win, "_start_cover_task"):
            win._start_cover_task(arg, quick=True)
            return True
        return False

    if cmd == "/todo":
        if arg and hasattr(win, "pet") and hasattr(win.pet, "handle_remind_chat"):
            if win.pet.handle_remind_chat("提醒我 " + arg):
                if hasattr(win, "_add_notice"):
                    win._add_notice("⏰ 已设置提醒：" + arg)
                return True
        on_skill_triggered(win, "todo")
        return True

    return False


def _append_local_card(win, card_md: str) -> bool:
    if hasattr(win, "_add_bubble"):
        win._add_bubble("assistant", card_md)
    if isinstance(getattr(win, "messages", None), list):
        import time
        win.messages.append({"role": "assistant", "content": card_md, "ts": time.time()})
    if callable(getattr(win, "save_history", None)):
        win.save_history()
    return True


def _spawn_local_timer_card(win, arg: str) -> bool:
    from petcore.cards.schema import build_local_timer_card
    parts = arg.split(None, 1) if arg else []
    minutes = 25
    title = "专注番茄钟"
    if parts and parts[0].isdigit():
        minutes = max(1, min(180, int(parts[0])))
        if len(parts) > 1 and parts[1].strip():
            title = parts[1].strip()
    elif arg:
        title = arg
    return _append_local_card(win, build_local_timer_card(minutes=minutes, title=title))


def _spawn_local_checklist_card(win, arg: str) -> bool:
    from petcore.cards.schema import build_local_checklist_card
    tokens = [t.strip() for t in arg.replace("，", " ").replace(",", " ").split() if t.strip()]
    if len(tokens) >= 2:
        title, items = tokens[0], tokens[1:]
    elif len(tokens) == 1:
        title, items = tokens[0], ["开始第一步", "中途休息一下", "收尾打卡"]
    else:
        title, items = "今日小清单", ["喝一杯温水", "活动肩颈 2 分钟", "完成当前小目标"]
    return _append_local_card(win, build_local_checklist_card(title=title, items=items))


def on_skill_triggered(win, skill_id: str) -> None:
    """响应技能胶囊点击。"""
    if skill_id == "look":
        _trigger_look_screen(win)
        return
    if skill_id == "songs":
        if hasattr(win, "open_song_library"):
            win.open_song_library()
        elif hasattr(win, "_add_notice"):
            win._add_notice("💿 曲库入口已就绪。")
        return
    if skill_id == "sing":
        if hasattr(win, "open_sing_dialog"):
            win.open_sing_dialog()
            return
        apply_slash_selection(win, "/sing", "/sing ", False)
        return
    if skill_id == "todo":
        apply_slash_selection(win, "/todo", "提醒我 ", False)
