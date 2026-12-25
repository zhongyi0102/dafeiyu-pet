# -*- coding: utf-8 -*-
"""hover_state.py — 灵动岛展开模式状态机（纯逻辑，零 Qt 依赖）。

三种状态：
  collapsed     折叠胶囊
  hover_preview 鼠标悬停 250ms 触发的预览展开
  pinned        点击锁定的固定展开

转换规则：
  collapsed     --悬停 250ms--> hover_preview
  hover_preview --移出 350ms--> collapsed
  collapsed     --点击胶囊--> pinned
  hover_preview --点击内部控件/胶囊--> pinned
  pinned        --点击外部 / Esc / 收起按钮--> collapsed
  提醒展示期间保持展开，不被移出或 Esc 误收回。
"""
from __future__ import annotations

COLLAPSED = "collapsed"
HOVER_PREVIEW = "hover_preview"
PINNED = "pinned"
STATES = (COLLAPSED, HOVER_PREVIEW, PINNED)

HOVER_DELAY_MS = 250
LEAVE_DELAY_MS = 350
HOVER_DELAY_S = HOVER_DELAY_MS / 1000.0
LEAVE_DELAY_S = LEAVE_DELAY_MS / 1000.0


class HoverStateMachine:
    """悬停预览 / 点击锁定 / 移出收回的纯状态机。时间由调用方传入（秒）。"""

    def __init__(self, state: str = COLLAPSED, reminder: bool = False) -> None:
        self.state = state if state in STATES else COLLAPSED
        self._reminder = bool(reminder)
        self._hover_since: float | None = None
        self._leave_since: float | None = None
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
        return self.state == HOVER_PREVIEW

    @property
    def reminder(self) -> bool:
        return self._reminder

    def _set(self, state: str) -> bool:
        changed = state != self.state
        self.state = state
        return changed

    # ---- 事件入口：返回状态是否发生变化 ----
    def hover_enter(self, now: float) -> bool:
        if self._reminder:
            return False
        if self.state == COLLAPSED:
            self._leave_since = None
            if self._hover_since is None:
                self._hover_since = float(now)
        elif self.state == HOVER_PREVIEW:
            self._leave_since = None
        return False

    def hover_leave(self, now: float) -> bool:
        if self._reminder:
            return False
        if self.state == COLLAPSED:
            self._hover_since = None
        elif self.state == HOVER_PREVIEW:
            if self._leave_since is None:
                self._leave_since = float(now)
        return False

    def click(self, *, collapse_button: bool = False, outside: bool = False) -> bool:
        """点击事件：收起按钮 / 岛外点击 / 胶囊或内部控件点击。"""
        if collapse_button:
            if self._reminder:
                return False
            self._hover_since = None
            self._leave_since = None
            return self._set(COLLAPSED)
        if outside:
            if self._reminder or self.state != PINNED:
                return False
            return self._set(COLLAPSED)
        if self._reminder:
            return False
        self._hover_since = None
        self._leave_since = None
        if self.state in (COLLAPSED, HOVER_PREVIEW):
            return self._set(PINNED)
        return False

    def toggle(self) -> bool:
        """点击折叠胶囊/顶栏：collapsed/hover_preview -> pinned；pinned -> collapsed。"""
        if self._reminder:
            return False
        if self.state == PINNED:
            return self.click(collapse_button=True)
        return self.click()

    def escape(self) -> bool:
        """Esc：从预览或锁定态收回；提醒期间不处理。"""
        if self._reminder:
            return False
        self._hover_since = None
        self._leave_since = None
        return self._set(COLLAPSED)

    def pin(self) -> bool:
        self._hover_since = None
        self._leave_since = None
        return self._set(PINNED)

    def enter_preview(self) -> bool:
        """直接进入悬停预览展开（不锁定）。"""
        self._hover_since = None
        self._leave_since = None
        return self._set(HOVER_PREVIEW)

    def collapse(self, force: bool = False) -> bool:
        if self._reminder and not force:
            return False
        self._hover_since = None
        self._leave_since = None
        return self._set(COLLAPSED)

    def set_reminder(self, active: bool) -> str:
        """提醒弹出/结束时同步；提醒期间保持 pinned，不被自动收回。"""
        active = bool(active)
        if active == self._reminder:
            return self.state
        self._reminder = active
        self._hover_since = None
        self._leave_since = None
        if active:
            self._before_reminder = self.state
            self.state = PINNED
        else:
            self.state = PINNED if self._before_reminder == PINNED else COLLAPSED
        return self.state

    def tick(self, now: float) -> str:
        """推进延迟计时；返回当前状态。"""
        if self._reminder:
            return self.state
        now = float(now)
        if self.state == COLLAPSED and self._hover_since is not None:
            if now - self._hover_since >= HOVER_DELAY_S - 1e-9:
                self._hover_since = None
                self._leave_since = None
                self.state = HOVER_PREVIEW
        elif self.state == HOVER_PREVIEW and self._leave_since is not None:
            if now - self._leave_since >= LEAVE_DELAY_S - 1e-9:
                self._leave_since = None
                self._hover_since = None
                self.state = COLLAPSED
        return self.state

    def next_delay_ms(self, now: float) -> int | None:
        """距下一次状态转换还需多少毫秒；无待处理转换返回 None。"""
        if self._reminder:
            return None
        now = float(now)
        if self.state == COLLAPSED and self._hover_since is not None:
            return max(1, int(round((HOVER_DELAY_S - (now - self._hover_since)) * 1000)))
        if self.state == HOVER_PREVIEW and self._leave_since is not None:
            return max(1, int(round((LEAVE_DELAY_S - (now - self._leave_since)) * 1000)))
        return None
