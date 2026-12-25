# -*- coding: utf-8 -*-
"""hover_state.py — 灵动岛展开模式状态机（纯逻辑，零 Qt 依赖）。

三态语义（彻底取消自动悬停展开，悬停只做视觉提亮）：
  collapsed     折叠胶囊
  open          左键单击胶囊展开、未钉住
  pinned        用户主动点击「📌钉住」常驻

转换规则：
  collapsed --左键单击胶囊--> open
  open      --WindowDeactivate / 点岛外 / Esc / 收起按钮--> collapsed
  open      --点击「📌钉住」--> pinned
  pinned    --再次点击「📌取消钉住」--> open
  pinned    --点击「✕收起」/ Esc--> collapsed
  提醒展示期间保持展开，不被失焦或 Esc 误收回。
"""
from __future__ import annotations

COLLAPSED = "collapsed"
OPEN = "open"
PINNED = "pinned"
STATES = (COLLAPSED, OPEN, PINNED)
# 旧导入兼容：阶段 1 的 hover_preview 语义并入 open（悬停不再自动展开）。
HOVER_PREVIEW = OPEN


class HoverStateMachine:
    """折叠 / 点击展开 / 钉住常驻的纯状态机。时间参数仅作兼容，不再驱动转换。"""

    def __init__(self, state: str = COLLAPSED, reminder: bool = False) -> None:
        self.state = state if state in STATES else COLLAPSED
        self._reminder = bool(reminder)
        self._before_reminder = self.state

    # ---- 只读属性 ----
    @property
    def expanded(self) -> bool:
        return self.state != COLLAPSED

    @property
    def pinned(self) -> bool:
        return self.state == PINNED

    @property
    def in_preview(self) -> bool:
        """兼容旧属性：open 即旧「未钉住的展开态」。"""
        return self.state == OPEN

    @property
    def reminder(self) -> bool:
        return self._reminder

    def _set(self, state: str) -> bool:
        changed = state != self.state
        self.state = state
        return changed

    # ---- 兼容旧入口：悬停不再触发任何自动展开 ----
    def hover_enter(self, now: float = 0.0) -> bool:
        return False

    def hover_leave(self, now: float = 0.0) -> bool:
        return False

    def tick(self, now: float = 0.0) -> str:
        return self.state

    def next_delay_ms(self, now: float = 0.0) -> int | None:
        return None

    # ---- 真实事件入口：返回状态是否发生变化 ----
    def click(self, *, collapse_button: bool = False, outside: bool = False) -> bool:
        """左键点击胶囊 / 收起按钮 / 点岛外。"""
        if collapse_button:
            if self._reminder:
                return False
            return self._set(COLLAPSED)
        if outside:
            if self._reminder or self.state != OPEN:
                return False
            return self._set(COLLAPSED)
        if self._reminder:
            return False
        if self.state == COLLAPSED:
            return self._set(OPEN)
        return False

    def deactivate(self) -> bool:
        """窗口失焦：仅 open 收回；pinned 与提醒期间保持展开。"""
        if self._reminder or self.state != OPEN:
            return False
        return self._set(COLLAPSED)

    def toggle(self) -> bool:
        """点击折叠胶囊：collapsed -> open；已展开则收起。"""
        if self._reminder:
            return False
        if self.state == COLLAPSED:
            return self._set(OPEN)
        return self._set(COLLAPSED)

    def escape(self) -> bool:
        """Esc：收回展开态；提醒期间不处理。"""
        if self._reminder:
            return False
        return self._set(COLLAPSED)

    def pin(self) -> bool:
        return self._set(PINNED)

    def unpin(self) -> bool:
        if self._reminder or self.state != PINNED:
            return False
        return self._set(OPEN)

    def toggle_pin(self) -> bool:
        """「📌」按钮：pinned <-> open。"""
        if self._reminder:
            return False
        if self.state == PINNED:
            return self.unpin()
        return self.pin()

    def open(self) -> bool:
        """从折叠态进入未钉住展开。"""
        if self._reminder:
            return False
        return self._set(OPEN)

    def enter_preview(self) -> bool:
        """兼容旧入口：等价于 open()。"""
        return self.open()

    def collapse(self, force: bool = False) -> bool:
        if self._reminder and not force:
            return False
        return self._set(COLLAPSED)

    def set_reminder(self, active: bool) -> str:
        """提醒弹出/结束时同步；提醒期间强制保持展开，结束后恢复原状态。"""
        active = bool(active)
        if active == self._reminder:
            return self.state
        self._reminder = active
        if active:
            self._before_reminder = self.state
            self.state = PINNED
        else:
            self.state = self._before_reminder if self._before_reminder in STATES else COLLAPSED
        return self.state
