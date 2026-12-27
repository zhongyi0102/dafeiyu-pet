# -*- coding: utf-8 -*-
"""伴侣中心容器：小屋 / 门廊明信片 / 记忆本 三段精简融合切换。

顶部 40px 轻盈融合次级栏：左侧分段胶囊（伴侣小屋 / 门廊明信片 / 记忆本，支持未读小红点），
右侧紧凑并排「四季切换（自动/春/夏/秋/冬）」与「沉浸展开」，释放最大四季小屋舞台面积。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from petcore.memory.solar_terms import (
    VALID_SEASON_MODES,
    normalize_season_mode,
    season_mode_label,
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
    """伴侣中心：40px 融合次级栏 + 四季切换 + 沉浸模式 + 子视图信号聚合。"""

    call_toggle_requested = Signal()
    immersive_toggled = Signal(bool)
    back_to_chat_requested = Signal()
    tab_changed = Signal(str)
    season_changed = Signal(str)
    collect_toggled = Signal(str)
    postcard_replied = Signal(str, str)
    send_today_postcard_requested = Signal()
    memory_edited = Signal(str, str)
    memory_forgotten = Signal(str)
    memory_added = Signal(str)
    pet_patted = Signal()
    prop_interacted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = False
        self._hour = 12
        self._weather = ""
        self._immersive = False
        self._active_tab = "room"
        self._season_mode = "auto"
        self._postcard_unread = False
        self._palette: RoomPalette = resolve_room_palette(False, 12, "")
        self.setMinimumSize(360, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header = QWidget(self)
        self._header.setObjectName("hubHeader")
        self._header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._header.setFixedHeight(40)
        header = QHBoxLayout(self._header)
        header.setContentsMargins(12, 4, 12, 4)
        header.setSpacing(6)

        # 轻盈分段胶囊容器
        self._seg = QFrame(self._header)
        self._seg.setObjectName("hubSeg")
        seg_lay = QHBoxLayout(self._seg)
        seg_lay.setContentsMargins(3, 2, 3, 2)
        seg_lay.setSpacing(3)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._tab_buttons: dict[str, QPushButton] = {}
        for key, label in _TABS:
            btn = QPushButton(label, self._seg)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("hubTab", True)
            btn.clicked.connect(lambda _=False, k=key: self.set_active_tab(k))
            self._group.addButton(btn)
            seg_lay.addWidget(btn)
            self._tab_buttons[key] = btn
        self._tab_buttons["room"].setChecked(True)
        header.addWidget(self._seg)
        header.addStretch(1)

        # 四季一键循环胶囊（自动 / 春 / 夏 / 秋 / 冬）
        self._season_btn = QPushButton("四季:自动", self._header)
        self._season_btn.setObjectName("hubSeasonBtn")
        self._season_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._season_btn.setProperty("hubAction", True)
        self._season_btn.setToolTip("点击循环切换伴侣小屋季节氛围：自动 / 春 / 夏 / 秋 / 冬")
        self._season_btn.clicked.connect(self._cycle_season)
        header.addWidget(self._season_btn)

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
        self._stage.prop_interacted.connect(self.prop_interacted.emit)
        self._postcards.collect_toggled.connect(self.collect_toggled.emit)
        self._postcards.reply_submitted.connect(self.postcard_replied.emit)
        self._postcards.send_today_requested.connect(self.send_today_postcard_requested.emit)
        self._memory.memory_edited.connect(self.memory_edited.emit)
        self._memory.memory_forgotten.connect(self.memory_forgotten.emit)
        self._memory.memory_added.connect(self.memory_added.emit)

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

    def season_mode(self) -> str:
        return self._season_mode

    # ---------- 精确槽方法 ----------
    def _cycle_season(self) -> None:
        idx = VALID_SEASON_MODES.index(self._season_mode)
        nxt = VALID_SEASON_MODES[(idx + 1) % len(VALID_SEASON_MODES)]
        self.set_season_mode(nxt, emit=True)

    def set_season_mode(self, mode: str, *, emit: bool = False) -> str:
        norm = normalize_season_mode(mode)
        self._season_mode = norm
        self._season_btn.setText(f"四季:{season_mode_label(norm)}")
        self._stage.set_season_mode(norm)
        if emit:
            self.season_changed.emit(norm)
        return norm

    def set_postcard_badge(self, unread: bool) -> None:
        self._postcard_unread = bool(unread)
        label = "门廊明信片 ·" if self._postcard_unread else "门廊明信片"
        self._tab_buttons["postcards"].setText(label)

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

    def set_souvenirs(self, items: list[str]) -> None:
        self._stage.set_souvenirs(items)

    def set_now_playing(self, title: str) -> None:
        self._stage.set_now_playing(title)

    def set_companion_days(self, days: int) -> None:
        self._memory.set_companion_days(days)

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
        if key == "postcards" and self._postcard_unread:
            self.set_postcard_badge(False)
        btn = self._tab_buttons[key]
        if not btn.isChecked():
            btn.setChecked(True)
        self._season_btn.setVisible(key == "room")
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
        hdr_bg = "#161B26" if self._dark else "#F6F8FC"
        seg_bg = "#202738" if self._dark else "#EAEFF8"
        tab_fg = "#AEB9D2" if self._dark else "#55647F"
        tab_hover = "#2A3348" if self._dark else "#DFE8F7"
        tab_act_bg = "#3E63D6" if self._dark else "#FFFFFF"
        tab_act_fg = "#FFFFFF" if self._dark else "#2B56C5"
        act_bg = "#202738" if self._dark else "#FFFFFF"
        act_bd = "#2F3950" if self._dark else "#D9E2F2"
        self._header.setStyleSheet(
            f"#hubHeader {{ background: {hdr_bg}; border: none; }}"
            f"#hubSeg {{ background: {seg_bg}; border-radius: 14px; }}"
            f"QPushButton[hubTab='true'] {{ background: transparent; color: {tab_fg};"
            f" border: none; border-radius: 11px; min-height: 24px; padding: 0 11px;"
            f" font-size: 12px; font-weight: 500; }}"
            f"QPushButton[hubTab='true']:hover {{ background: {tab_hover}; color: {tab_act_fg}; }}"
            f"QPushButton[hubTab='true']:checked {{ background: {tab_act_bg}; color: {tab_act_fg}; font-weight: 600; }}"
            f"QPushButton[hubAction='true'] {{ background: {act_bg}; color: {tab_fg};"
            f" border: 1px solid {act_bd}; border-radius: 12px; min-height: 24px; padding: 0 10px; font-size: 11.5px; }}"
            f"QPushButton[hubAction='true']:hover {{ border-color: #4F7DF3; color: #4F7DF3; }}"
        )
