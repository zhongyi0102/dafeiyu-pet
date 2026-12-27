# -*- coding: utf-8 -*-
"""quick_talk.py — 桌宠原地悬浮聊独立组件。

在桌宠旁边弹出一个无边框圆角小窗，支持最近 5 条消息、流式增量、
看屏吐槽 seed 上下文、草稿保留与失焦自动收起（图钉固定除外）。
仅负责展示与交互信号，不直接触碰聊天/模型逻辑。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

SIDE_GAP = 10
EDGE_MARGIN = 12
MAX_MESSAGES = 5
SHADOW = 10
CARD_W = 320
SCREEN_TAG = "来自刚才的看屏"
_BUSY_TEXT = "大肥鱼正在想…"

_ROLE_MAP = {
    "user": "user",
    "me": "user",
    "self": "user",
    "assistant": "assistant",
    "pet": "assistant",
    "bot": "assistant",
    "her": "assistant",
}
_SCREEN_SOURCES = ("screen", "lookscreen", "watch_screen", "watch")


def compute_quick_talk_pos(pet_rect: QRect, popup_size: QSize, screen_rect: QRect) -> QPoint:
    """计算悬浮聊窗口位置：优先桌宠右侧，放不下翻左侧，越界则安全 clamp。"""
    w = max(1, int(popup_size.width()))
    h = max(1, int(popup_size.height()))
    min_x = screen_rect.x() + EDGE_MARGIN
    max_x = screen_rect.x() + screen_rect.width() - EDGE_MARGIN - w
    min_y = screen_rect.y() + EDGE_MARGIN
    max_y = screen_rect.y() + screen_rect.height() - EDGE_MARGIN - h

    right_x = pet_rect.x() + pet_rect.width() + SIDE_GAP
    left_x = pet_rect.x() - SIDE_GAP - w
    if max_x < min_x:
        x = min_x
    elif right_x <= max_x:
        x = max(min_x, right_x)
    elif left_x >= min_x:
        x = left_x
    elif right_x - max_x <= min_x - left_x:
        x = max_x
    else:
        x = min_x

    y = pet_rect.y() + pet_rect.height() - h
    if max_y < min_y:
        y = min_y
    else:
        y = min(max(y, min_y), max_y)
    return QPoint(x, y)


def _normalize_role(role: str) -> str:
    key = str(role or "").strip().lower()
    return _ROLE_MAP.get(key, "assistant")


def _normalize_tag(item: dict) -> str:
    tag = str(item.get("tag") or item.get("label") or item.get("context_label") or "").strip()
    if tag:
        return tag
    source = str(item.get("source") or "").strip().lower()
    if item.get("from_screen") or any(s in source for s in _SCREEN_SOURCES):
        return SCREEN_TAG
    return ""


def normalize_message(item) -> dict:
    """把外部消息 dict 统一为内部结构（空文本返回空 dict）。"""
    if not isinstance(item, dict):
        return {}
    text = str(item.get("text") if item.get("text") is not None else item.get("content", "") or "")
    text = text.strip()
    if not text:
        return {}
    return {
        "role": _normalize_role(item.get("role", "assistant")),
        "text": text,
        "tag": _normalize_tag(item),
        "streaming": bool(item.get("streaming", False)),
    }


class _QuickInput(QPlainTextEdit):
    """紧凑输入框：Enter 发送，Shift+Enter 换行，Esc 收起。"""

    submit = Signal()
    escape = Signal()

    def keyPressEvent(self, ev) -> None:
        key = ev.key()
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not shift:
            ev.accept()
            self.submit.emit()
            return
        if key == Qt.Key.Key_Escape:
            ev.accept()
            self.escape.emit()
            return
        super().keyPressEvent(ev)


class PetQuickTalkPopup(QWidget):
    """桌宠原地悬浮聊小窗（无边框圆角 + 柔影 + 双主题）。"""

    send_requested = Signal(str)
    open_full_chat_requested = Signal()
    closed_with_draft = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("petQuickTalkPopup")

        self._dark = False
        self._pinned = False
        self._busy = False
        self._seed = ""
        self._messages: list[dict] = []

        self._build_ui()
        self.set_dark_mode(False)
        self._render_messages()

    # ---------- 构建 UI ----------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        outer.setSpacing(0)
        self._card = QFrame(self)
        self._card.setObjectName("qtCard")
        outer.addWidget(self._card)

        root = QVBoxLayout(self._card)
        root.setContentsMargins(12, 6, 12, 10)
        root.setSpacing(6)
        root.addLayout(self._build_header())
        root.addWidget(self._build_messages())
        root.addLayout(self._build_input())

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(0)
        self._name_lbl = QLabel("大肥鱼", self._card)
        self._name_lbl.setObjectName("qtName")
        self._status_lbl = QLabel("在你身边", self._card)
        self._status_lbl.setObjectName("qtStatus")
        titles.addWidget(self._name_lbl)
        titles.addWidget(self._status_lbl)
        row.addLayout(titles, 1)

        self._pin_btn = QToolButton(self._card)
        self._pin_btn.setObjectName("qtPinBtn")
        self._pin_btn.setText("📌")
        self._pin_btn.setToolTip("图钉固定（失焦不收起）")
        self._pin_btn.setCheckable(True)
        self._pin_btn.setFixedSize(26, 26)
        self._pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pin_btn.clicked.connect(lambda: self.set_pinned(self._pin_btn.isChecked()))
        row.addWidget(self._pin_btn)

        self._expand_btn = QToolButton(self._card)
        self._expand_btn.setObjectName("qtExpandBtn")
        self._expand_btn.setText("⤢")
        self._expand_btn.setToolTip("展开大窗")
        self._expand_btn.setFixedSize(26, 26)
        self._expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._expand_btn.clicked.connect(self.open_full_chat_requested.emit)
        row.addWidget(self._expand_btn)
        return row

    def _build_messages(self) -> QScrollArea:
        self._scroll = QScrollArea(self._card)
        self._scroll.setObjectName("qtScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFixedHeight(178)
        self._msg_host = QWidget(self._scroll)
        self._msg_host.setObjectName("qtMsgHost")
        self._msg_layout = QVBoxLayout(self._msg_host)
        self._msg_layout.setContentsMargins(2, 2, 2, 2)
        self._msg_layout.setSpacing(6)
        self._scroll.setWidget(self._msg_host)
        return self._scroll

    def _build_input(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self._input = _QuickInput(self._card)
        self._input.setObjectName("qtInput")
        self._input.setPlaceholderText("说点什么… Enter 发送，Shift+Enter 换行")
        self._input.setFixedHeight(48)
        self._input.submit.connect(self._on_send)
        self._input.escape.connect(self._dismiss_keep_draft)
        row.addWidget(self._input, 1)

        self._send_btn = QPushButton("发送", self._card)
        self._send_btn.setObjectName("qtSendBtn")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setFixedHeight(34)
        self._send_btn.clicked.connect(self._on_send)
        row.addWidget(self._send_btn, 0, Qt.AlignmentFlag.AlignBottom)
        return row

    # ---------- 主题 ----------
    def set_dark_mode(self, dark: bool) -> None:
        """切换深/浅主题样式。"""
        self._dark = bool(dark)
        self._card.setStyleSheet(self._build_qss(self._dark))
        self.update()

    def is_dark_mode(self) -> bool:
        return self._dark

    @staticmethod
    def _build_qss(dark: bool) -> str:
        if dark:
            pal = {
                "card": "#2a2b33", "border": "#454857", "text": "#f2f3f7",
                "sub": "#a7abbb", "accent": "#ff7a6b", "pet_bg": "#3a3c48",
                "pet_fg": "#eef0f6", "input_bg": "#22232b", "input_bd": "#4a4d5e",
                "seed_bg": "#3b3340", "seed_fg": "#d9c9e8", "hover": "#3f4250",
            }
        else:
            pal = {
                "card": "#ffffff", "border": "#e3e5ee", "text": "#23252e",
                "sub": "#7a7f92", "accent": "#ff7a6b", "pet_bg": "#f1f2f7",
                "pet_fg": "#2b2d38", "input_bg": "#f6f7fb", "input_bd": "#d9dce8",
                "seed_bg": "#f3edf8", "seed_fg": "#6b4e86", "hover": "#eef0f6",
            }
        return (
            f"#qtCard {{ background: {pal['card']}; border: 1px solid {pal['border']};"
            " border-radius: 14px; }"
            f"#qtName {{ color: {pal['text']}; font-size: 13px; font-weight: 600; }}"
            f"#qtStatus {{ color: {pal['sub']}; font-size: 11px; }}"
            "#qtPinBtn, #qtExpandBtn { background: transparent; border: none;"
            f" border-radius: 6px; color: {pal['sub']}; font-size: 13px; }}"
            f"#qtPinBtn:hover, #qtExpandBtn:hover {{ background: {pal['hover']}; }}"
            f"#qtPinBtn:checked {{ background: {pal['hover']}; color: {pal['accent']}; }}"
            "#qtScroll, #qtMsgHost { background: transparent; border: none; }"
            f"#qtUserMsg {{ background: {pal['accent']}; color: #ffffff;"
            " border-radius: 10px; padding: 6px 10px; font-size: 12px; }"
            f"#qtPetMsg {{ background: {pal['pet_bg']}; color: {pal['pet_fg']};"
            " border-radius: 10px; padding: 6px 10px; font-size: 12px; }"
            f"#qtSeedTag {{ color: {pal['seed_fg']}; font-size: 10px; }}"
            f"#qtSeedText {{ background: {pal['seed_bg']}; color: {pal['seed_fg']};"
            " border-radius: 8px; padding: 4px 8px; font-size: 11px; }"
            f"#qtBusy {{ color: {pal['sub']}; font-size: 11px; }}"
            f"#qtInput {{ background: {pal['input_bg']}; color: {pal['text']};"
            f" border: 1px solid {pal['input_bd']}; border-radius: 10px;"
            " padding: 6px 8px; font-size: 12px; }"
            f"#qtSendBtn {{ background: {pal['accent']}; color: #ffffff; border: none;"
            " border-radius: 10px; padding: 6px 14px; font-size: 12px; font-weight: 600; }"
        )

    def paintEvent(self, event) -> None:
        """在卡片外侧绘制柔和投影。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        card = QRectF(self.rect()).adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)
        for i in range(SHADOW, 0, -1):
            alpha = max(2, int(24 * (1.0 - i / (SHADOW + 1.0)) ** 2))
            painter.setBrush(QColor(0, 0, 0, alpha))
            rr = card.adjusted(-i * 0.6, -i * 0.4, i * 0.6, i * 0.8)
            painter.drawRoundedRect(rr, 14 + i * 0.5, 14 + i * 0.5)
        painter.end()

    # ---------- 顶栏 ----------
    def set_header(self, name: str, status: str = "") -> None:
        self._name_lbl.setText(str(name or "大肥鱼"))
        self._status_lbl.setText(str(status or ""))

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = bool(pinned)
        self._pin_btn.blockSignals(True)
        self._pin_btn.setChecked(self._pinned)
        self._pin_btn.blockSignals(False)

    def is_pinned(self) -> bool:
        return self._pinned

    # ---------- 消息区 ----------
    def set_messages(self, items: list[dict]) -> None:
        """设置消息列表，仅保留最近 MAX_MESSAGES 条。"""
        clean = [m for m in (normalize_message(it) for it in (items or [])) if m]
        self._messages = clean[-MAX_MESSAGES:]
        self._render_messages()

    def visible_messages(self) -> list[dict]:
        return [dict(m) for m in self._messages]

    def append_or_update_stream(self, role: str, text: str) -> None:
        """流式追加/更新：同角色连续流增量合并，否则新起一条。"""
        role_n = _normalize_role(role)
        chunk = str(text or "")
        last = self._messages[-1] if self._messages else None
        if last is not None and last.get("streaming") and last.get("role") == role_n:
            old = last.get("text", "")
            last["text"] = chunk if chunk.startswith(old) else old + chunk
        else:
            if last is not None:
                last["streaming"] = False
            self._messages.append({
                "role": role_n, "text": chunk, "tag": "", "streaming": True,
            })
        self._messages = self._messages[-MAX_MESSAGES:]
        self._render_messages()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._render_messages()

    def is_busy(self) -> bool:
        return self._busy

    def seed_context(self) -> str:
        return self._seed

    def _clear_layout(self) -> None:
        while self._msg_layout.count():
            item = self._msg_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _make_label(self, text: str, object_name: str, parent: QWidget) -> QLabel:
        lbl = QLabel(text, parent)
        lbl.setObjectName(object_name)
        lbl.setWordWrap(True)
        lbl.setMaximumWidth(250)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    def _render_messages(self) -> None:
        self._clear_layout()
        host = self._msg_host
        if self._seed:
            tag = QLabel(SCREEN_TAG, host)
            tag.setObjectName("qtSeedTag")
            self._msg_layout.addWidget(tag)
            seed_lbl = self._make_label(self._seed, "qtSeedText", host)
            self._msg_layout.addWidget(seed_lbl, 0, Qt.AlignmentFlag.AlignLeft)
        for msg in self._messages:
            box = QWidget(host)
            box.setObjectName("qtMsgBox")
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(2)
            if msg.get("tag"):
                tag_lbl = QLabel(str(msg["tag"]), box)
                tag_lbl.setObjectName("qtSeedTag")
                lay.addWidget(tag_lbl)
            is_user = msg.get("role") == "user"
            obj = "qtUserMsg" if is_user else "qtPetMsg"
            bubble = self._make_label(str(msg.get("text", "")), obj, box)
            align = Qt.AlignmentFlag.AlignRight if is_user else Qt.AlignmentFlag.AlignLeft
            lay.addWidget(bubble, 0, align)
            self._msg_layout.addWidget(box, 0, align)
        if self._busy:
            busy = QLabel(_BUSY_TEXT, host)
            busy.setObjectName("qtBusy")
            self._msg_layout.addWidget(busy, 0, Qt.AlignmentFlag.AlignLeft)
        self._msg_layout.addStretch(1)
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    # ---------- 输入与草稿 ----------
    def draft_text(self) -> str:
        return self._input.toPlainText()

    def set_draft_text(self, text: str) -> None:
        self._input.setPlainText(str(text or ""))

    def _on_send(self) -> None:
        text = self._input.toPlainText().strip()
        if not text:
            return
        self._input.clear()
        self.send_requested.emit(text)

    def _dismiss_keep_draft(self) -> None:
        if not self.isVisible():
            return
        draft = self.draft_text()
        self.hide()
        self.closed_with_draft.emit(draft)

    # ---------- 桌面交互 ----------
    def event(self, ev) -> bool:
        if (
            ev.type() == QEvent.Type.WindowDeactivate
            and not self._pinned
            and self.isVisible()
        ):
            self._dismiss_keep_draft()
        return super().event(ev)

    def _resolve_screen_rect(self, pet_rect: QRect, screen_rect: QRect | None) -> QRect:
        if screen_rect is not None:
            return screen_rect
        center = pet_rect.center()
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1920, 1080)
        return screen.availableGeometry()

    def popup_near(
        self,
        pet_rect: QRect,
        screen_rect: QRect | None = None,
        *,
        seed_bubble: str = "",
    ) -> QPoint:
        """在桌宠旁弹出：定位、置顶激活并聚焦输入框。"""
        seed = str(seed_bubble or "").strip()
        self._seed = seed
        self._render_messages()
        self.adjustSize()
        size = QSize(max(self.sizeHint().width(), CARD_W + SHADOW * 2), self.sizeHint().height())
        self.resize(size)
        rect = self._resolve_screen_rect(pet_rect, screen_rect)
        pos = compute_quick_talk_pos(pet_rect, size, rect)
        self.move(pos)
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()
        return pos
