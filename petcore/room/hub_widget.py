# -*- coding: utf-8 -*-
"""伴侣中心容器：小屋 / 门廊明信片 / 记忆本 三段切换。

顶部为简洁胶囊切换条 + 沉浸展开/收起 + 返回聊天按钮，下方 QStackedWidget
承载 CompanionRoomStage、PostcardDeckWidget、MemorySheetWidget，并把子控件
的信号统一转发给外部宿主。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from petcore.room.memory_sheet import MemorySheetWidget
from petcore.room.postcard_deck import PostcardDeckWidget
from petcore.room.room_stage import CompanionRoomStage
from petcore.room.theme_tokens import RoomPalette, resolve_room_palette

_TABS = (
    ("room", "伴侣小屋"),
    ("postcards", "门廊明信片"),
    ("memory", "记忆本"),
)


class CompanionHubWidget(QWidget):
    """伴侣中心：三段胶囊切换 + 沉浸模式 + 子视图信号聚合。"""

    call_toggle_requested = Signal()
    immersive_toggled = Signal(bool)
    back_to_chat_requested = Signal()
    tab_changed = Signal(str)
    collect_toggled = Signal(str)
    memory_edited = Signal(str, str)
    memory_forgotten = Signal(str)
    pet_patted = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = False
        self._hour = 12
        self._weather = ""
        self._immersive = False
        self._active_tab = "room"
        self._palette: RoomPalette = resolve_room_palette(False, 12, "")
        self.setMinimumSize(360, 420)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._header = QWidget(self)
        self._header.setObjectName("hubHeader")
        header = QHBoxLayout(self._header)
        header.setContentsMargins(14, 10, 14, 10)
        header.setSpacing(8)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._tab_buttons: dict[str, QPushButton] = {}
        for key, label in _TABS:
            btn = QPushButton(label, self._header)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("hubTab", True)
            btn.clicked.connect(lambda _=False, k=key: self.set_active_tab(k))
            self._group.addButton(btn)
            header.addWidget(btn)
            self._tab_buttons[key] = btn
        self._tab_buttons["room"].setChecked(True)
        header.addStretch(1)
        self._immersive_btn = QPushButton("沉浸展开", self._header)
        self._immersive_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._immersive_btn.setProperty("hubAction", True)
        self._immersive_btn.clicked.connect(lambda: self.set_immersive(not self._immersive))
        header.addWidget(self._immersive_btn)
        self._back_btn = QPushButton("返回聊天", self._header)
        self._back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_btn.setProperty("hubAction", True)
        self._back_btn.clicked.connect(self.back_to_chat_requested.emit)
        header.addWidget(self._back_btn)
        root.addWidget(self._header)
        self._stack = QStackedWidget(self)
        self._stage = CompanionRoomStage(self._stack)
        self._postcards = PostcardDeckWidget(self._stack)
        self._memory = MemorySheetWidget(self._stack)
        self._stack.addWidget(self._stage)
        self._stack.addWidget(self._postcards)
        self._stack.addWidget(self._memory)
        root.addWidget(self._stack, 1)
        self._wire_signals()
        self._apply_styles()

    def _wire_signals(self) -> None:
        self._stage.call_toggle_requested.connect(self.call_toggle_requested.emit)
        self._stage.pet_patted.connect(self.pet_patted.emit)
        self._postcards.collect_toggled.connect(self.collect_toggled.emit)
        self._memory.memory_edited.connect(self.memory_edited.emit)
        self._memory.memory_forgotten.connect(self.memory_forgotten.emit)

    # ---------- 访问器 ----------
    def palette(self) -> RoomPalette:
        return self._palette

    def stage(self) -> CompanionRoomStage:
        return self._stage

    def postcards(self) -> PostcardDeckWidget:
        return self._postcards

    def memory_sheet(self) -> MemorySheetWidget:
        return self._memory

    def active_tab(self) -> str:
        return self._active_tab

    def is_immersive(self) -> bool:
        return self._immersive

    # ---------- 精确槽方法 ----------
    def set_dark_mode(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._palette = resolve_room_palette(self._dark, self._hour, self._weather)
        self._stage.set_dark_mode(self._dark)
        self._postcards.set_dark_mode(self._dark)
        self._memory.set_dark_mode(self._dark)
        self._apply_styles()

    def set_voice_call_state(self, state: str, label: str) -> None:
        self._stage.set_voice_call_state(state, label)

    def set_voice_levels(self, mic_level: float, play_level: float) -> None:
        self._stage.set_voice_levels(mic_level, play_level)

    def set_assistant_subtitle(self, text: str) -> None:
        self._stage.set_assistant_subtitle(text)

    def set_room_context(self, hour: int, weather: str, arc_summary: str, pet_pixmap=None) -> None:
        self._hour = int(hour) % 24
        self._weather = str(weather or "")
        self._palette = resolve_room_palette(self._dark, self._hour, self._weather)
        self._stage.set_room_context(self._hour, self._weather)
        self._stage.set_arc_summary(arc_summary)
        self._stage.set_pet_pixmap(pet_pixmap)
        self._apply_styles()

    def set_postcards(self, items) -> None:
        self._postcards.set_postcards(items)

    def set_memories(self, entries) -> None:
        self._memory.set_memories(entries)

    def set_embedded_in_chat(self, embedded: bool) -> None:
        """嵌入聊天窗二合一模式时隐藏重复的「返回聊天」与右下角「语音通话」按钮。"""
        flag = bool(embedded)
        self._back_btn.setVisible(not flag)
        self._stage.set_show_call_button(not flag)

    def set_active_tab(self, tab_name: str) -> None:
        key = str(tab_name or "room").strip().lower()
        if key not in self._tab_buttons:
            key = "room"
        changed = key != self._active_tab
        self._active_tab = key
        btn = self._tab_buttons[key]
        if not btn.isChecked():
            btn.setChecked(True)
        self._stack.setCurrentIndex(("room", "postcards", "memory").index(key))
        if changed:
            self.tab_changed.emit(key)

    def set_immersive(self, immersive: bool) -> None:
        flag = bool(immersive)
        if flag == self._immersive:
            return
        self._immersive = flag
        self._header.setVisible(not self._immersive)
        self._immersive_btn.setText("沉浸收起" if self._immersive else "沉浸展开")
        self.immersive_toggled.emit(self._immersive)

    # ---------- 样式 ----------
    def _apply_styles(self) -> None:
        pal = self._palette
        hdr_bg = "#1A1E28" if self._dark else "#F8FAFF"
        hdr_div = "#2B3245" if self._dark else "#E6ECF7"
        tab_bg = "#252B3B" if self._dark else "#EDF2FB"
        tab_fg = "#B6C1D9" if self._dark else "#52607A"
        tab_hover = "#2E364B" if self._dark else "#E1EAFA"
        tab_act_bg = "#4F7DF3" if not self._dark else "#3B5CC9"
        tab_act_fg = "#FFFFFF"
        act_bd = "#333C52" if self._dark else "#D6E0F2"
        self._header.setStyleSheet(
            f"#hubHeader {{ background: {hdr_bg}; border-bottom: 1px solid {hdr_div}; }}"
            f"QPushButton[hubTab='true'] {{ background: {tab_bg}; color: {tab_fg};"
            f" border: none; border-radius: 14px; min-height: 28px; padding: 0 14px;"
            f" font-size: 12px; font-weight: 500; }}"
            f"QPushButton[hubTab='true']:hover {{ background: {tab_hover}; color: {tab_act_bg}; }}"
            f"QPushButton[hubTab='true']:checked {{ background: {tab_act_bg};"
            f" color: {tab_act_fg}; font-weight: 600; }}"
            f"QPushButton[hubAction='true'] {{ background: transparent; color: {tab_fg};"
            f" border: 1px solid {act_bd}; border-radius: 14px; min-height: 28px;"
            f" padding: 0 12px; font-size: 12px; }}"
            f"QPushButton[hubAction='true']:hover {{ background: {tab_hover};"
            f" color: {tab_act_bg}; border-color: {tab_act_bg}; }}"
        )
        self.setStyleSheet(f"CompanionHubWidget {{ background: {pal.wall_bottom}; }}")
