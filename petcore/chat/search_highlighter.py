# -*- coding: utf-8 -*-
"""search_highlighter.py — 会话内气泡关键词扫描、居中滚动定位与脉冲高亮（方案 B Phase 3）。

设计要点：
- 扫描当前会话已渲染气泡，支持大小写不敏感匹配；
- 跳转时将目标气泡平滑居中滚动到 QScrollArea 视口中央；
- 给予约 0.6s 脉冲高亮边框反馈，快速连续跳转时自动取消上次定时器并恢复原样式。
"""
from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import QObject, QPoint, QPropertyAnimation, QEasingCurve, QTimer

PULSE_HIGHLIGHT_MS = 600
SCROLL_ANIM_MS = 180


def collect_chat_bubbles(msg_layout) -> list[Any]:
    """从消息区 QVBoxLayout 按顺序收集全部有效 ChatBubble。"""
    if msg_layout is None:
        return []
    from petcore.chat.widgets import ChatBubble

    out: list[Any] = []
    for i in range(msg_layout.count()):
        item = msg_layout.itemAt(i)
        if item is None:
            continue
        w = item.widget()
        if w is None:
            continue
        if isinstance(w, ChatBubble):
            out.append(w)
        else:
            b = w.findChild(ChatBubble)
            if b is not None:
                out.append(b)
    return out


def find_matching_bubbles(bubbles: Sequence[Any], query: str) -> list[Any]:
    """返回正文包含关键字（忽略大小写）的气泡列表。"""
    q = (query or "").strip().lower()
    if not q:
        return []
    hits: list[Any] = []
    for b in bubbles:
        try:
            txt = str(b.plain_text() or "").lower()
        except Exception:
            txt = ""
        if q in txt:
            hits.append(b)
    return hits


def compute_center_scroll_value(
    bubble_y: int, bubble_h: int, viewport_h: int, max_scroll: int
) -> int:
    """计算让目标气泡在视口垂直居中的滚动条目标值。"""
    if max_scroll <= 0:
        return 0
    target = int(bubble_y + (bubble_h / 2.0) - (viewport_h / 2.0))
    return max(0, min(int(max_scroll), target))


def scroll_bubble_to_center(scroll_area, bubble, *, animate: bool = True) -> int:
    """将目标气泡滚动到 QScrollArea 视口居中位置，返回目标滚动值。"""
    if scroll_area is None or bubble is None:
        return 0
    container = scroll_area.widget()
    sb = scroll_area.verticalScrollBar()
    if container is None or sb is None:
        return 0
    pos = bubble.mapTo(container, QPoint(0, 0))
    vp_h = scroll_area.viewport().height() if scroll_area.viewport() else 0
    target = compute_center_scroll_value(pos.y(), bubble.height(), vp_h, sb.maximum())
    if not animate or abs(sb.value() - target) < 4:
        sb.setValue(target)
        return target
    prev_anim = getattr(scroll_area, "_search_scroll_anim", None)
    if prev_anim is not None:
        try:
            prev_anim.stop()
        except Exception:
            pass
    anim = QPropertyAnimation(sb, b"value", scroll_area)
    anim.setDuration(SCROLL_ANIM_MS)
    anim.setStartValue(sb.value())
    anim.setEndValue(target)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    scroll_area._search_scroll_anim = anim
    anim.start()
    return target


def pulse_highlight_bubble(bubble, duration_ms: int = PULSE_HIGHLIGHT_MS) -> None:
    """给目标气泡施加约 0.6s 的高亮脉冲边框反馈，到期后自动还原。"""
    if bubble is None:
        return
    prev_timer = getattr(bubble, "_pulse_timer", None)
    if prev_timer is not None:
        try:
            prev_timer.stop()
        except Exception:
            pass
    if not hasattr(bubble, "_pulse_orig_qss"):
        bubble._pulse_orig_qss = bubble.styleSheet()
    base_qss = bubble._pulse_orig_qss or ""
    pulse_qss = (
        base_qss
        + "\nQFrame#Bubble{border:2px solid #4c8bf5;}"
    )
    bubble.setProperty("searchPulse", "true")
    bubble.setStyleSheet(pulse_qss)

    def _restore():
        try:
            bubble.setProperty("searchPulse", "false")
            orig = getattr(bubble, "_pulse_orig_qss", None)
            if orig is not None:
                bubble.setStyleSheet(orig)
                delattr(bubble, "_pulse_orig_qss")
        except Exception:
            pass

    t = QTimer(bubble)
    t.setSingleShot(True)
    t.setInterval(max(100, int(duration_ms)))
    t.timeout.connect(_restore)
    bubble._pulse_timer = t
    t.start()


class SessionSearchController(QObject):
    """当前会话搜索控制器：维护匹配列表、当前索引、居中滚动与脉冲高亮。"""

    def __init__(self, win, search_bar=None, parent: QObject | None = None):
        super().__init__(parent or win)
        self._win = win
        self._bar = search_bar
        self._query = ""
        self._matches: list[Any] = []
        self._idx = -1

    def query(self) -> str:
        return self._query

    def match_count(self) -> int:
        return len(self._matches)

    def current_index(self) -> int:
        return self._idx

    def current_bubble(self):
        if 0 <= self._idx < len(self._matches):
            return self._matches[self._idx]
        return None

    def search(self, query: str) -> int:
        self._query = (query or "").strip()
        bubbles = collect_chat_bubbles(getattr(self._win, "msg_layout", None))
        self._matches = find_matching_bubbles(bubbles, self._query)
        if not self._matches:
            self._idx = -1
            self._sync_bar()
            return 0
        self._idx = 0
        self._focus_current()
        return len(self._matches)

    def next_match(self) -> int:
        if not self._matches:
            self._sync_bar()
            return -1
        self._idx = (self._idx + 1) % len(self._matches)
        self._focus_current()
        return self._idx

    def prev_match(self) -> int:
        if not self._matches:
            self._sync_bar()
            return -1
        self._idx = (self._idx - 1) % len(self._matches)
        self._focus_current()
        return self._idx

    def clear(self):
        self._query = ""
        self._matches = []
        self._idx = -1
        self._sync_bar()

    def _focus_current(self):
        b = self.current_bubble()
        if b is not None:
            scroll_bubble_to_center(getattr(self._win, "scroll", None), b)
            pulse_highlight_bubble(b)
        self._sync_bar()

    def _sync_bar(self):
        if self._bar is not None and hasattr(self._bar, "set_match_status"):
            cur = (self._idx + 1) if self._idx >= 0 else 0
            self._bar.set_match_status(cur, len(self._matches))
