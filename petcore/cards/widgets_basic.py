# -*- coding: utf-8 -*-
"""基础交互卡控件：TimerCardWidget / ChecklistCardWidget 与共享卡片样式。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from petcore.cards.schema import LiveCardSpec

ACCENT = "#0A84FF"


def _palette(dark: bool) -> dict:
    if dark:
        return {
            "bg": "#1F1F24", "border": "#3A3A42", "text": "#F5F5F7", "muted": "#A1A1A6",
            "accent": ACCENT, "accent_hover": "#409CFF", "track": "#2C2C34", "chip": "#2A2A32",
            "chip_hover": "#34343E", "ok": "#30D158", "bad": "#FF453A",
        }
    return {
        "bg": "#FFFFFF", "border": "#E5E5EA", "text": "#1D1D1F", "muted": "#6E6E73",
        "accent": ACCENT, "accent_hover": "#0071E3", "track": "#ECECF0", "chip": "#F2F2F7",
        "chip_hover": "#E8E8ED", "ok": "#248A3D", "bad": "#D70015",
    }


def _qss_base(p: dict) -> str:
    return f"""
QFrame#dfyCard {{
    background: {p['bg']};
    border: 1px solid {p['border']};
    border-radius: 16px;
}}
QLabel#cardTitle {{
    color: {p['text']};
    font-size: 14px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QLabel#cardBody {{
    color: {p['text']};
    font-size: 13px;
    background: transparent;
    border: none;
}}
QLabel#cardMuted {{
    color: {p['muted']};
    font-size: 12px;
    background: transparent;
    border: none;
}}
QLabel#timerDigits {{
    color: {p['text']};
    font-family: "Consolas", "Menlo", "Courier New", monospace;
    font-size: 34px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QLabel#cardFeedbackOk {{
    color: {p['ok']};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QLabel#cardFeedbackBad {{
    color: {p['bad']};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    border: none;
}}
QProgressBar#cardProgress {{
    background: {p['track']};
    border: none;
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
}}
QProgressBar#cardProgress::chunk {{
    background: {p['accent']};
    border-radius: 4px;
}}
"""


def _qss_controls(p: dict) -> str:
    return f"""
QPushButton#cardBtnPrimary {{
    background: {p['accent']};
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 7px 16px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#cardBtnPrimary:hover {{ background: {p['accent_hover']}; }}
QPushButton#cardBtnPrimary:disabled {{ background: {p['track']}; color: {p['muted']}; }}
QPushButton#cardBtn {{
    background: {p['chip']};
    color: {p['text']};
    border: none;
    border-radius: 10px;
    padding: 7px 14px;
    font-size: 13px;
}}
QPushButton#cardBtn:hover {{ background: {p['chip_hover']}; }}
QPushButton#cardBtn:disabled {{ color: {p['muted']}; }}
QPushButton#cardChip {{
    background: {p['chip']};
    color: {p['text']};
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 7px 14px;
    font-size: 13px;
    text-align: left;
}}
QPushButton#cardChip:hover {{ background: {p['chip_hover']}; }}
QPushButton#cardChip:checked {{
    background: {p['accent']};
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton#cardChip:disabled {{ color: {p['muted']}; }}
QPushButton#cardChip:checked:disabled {{ color: #FFFFFF; background: {p['accent']}; }}
QPushButton#starBtn {{
    background: transparent;
    color: {p['muted']};
    border: none;
    font-size: 22px;
    padding: 0px 2px;
}}
QPushButton#starBtn:checked {{ color: #FFB300; }}
QCheckBox#cardCheck {{
    color: {p['text']};
    font-size: 13px;
    spacing: 8px;
    background: transparent;
}}
QCheckBox#cardCheck::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {p['border']};
    background: {p['chip']};
}}
QCheckBox#cardCheck::indicator:checked {{
    background: {p['accent']};
    border-color: {p['accent']};
}}
"""


def card_frame_qss(dark: bool = False) -> str:
    """Apple / Claude 风克制圆润卡片样式表（深 / 浅主题）。"""
    p = _palette(dark)
    return _qss_base(p) + _qss_controls(p)


class _CardBase(QFrame):
    """卡片基类：统一圆角外框与主题切换。"""

    def __init__(self, parent: QWidget | None = None, dark: bool = False):
        super().__init__(parent)
        self.setObjectName("dfyCard")
        self._dark = bool(dark)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(card_frame_qss(self._dark))
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(18, 16, 18, 16)
        self._root.setSpacing(10)

    @property
    def is_dark(self) -> bool:
        return self._dark

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.setStyleSheet(card_frame_qss(self._dark))
        self.update()


def set_dark_mode(widget: QWidget, dark: bool) -> None:
    """通用主题切换入口；控件支持 set_dark_mode 时转交，否则直接套用卡片样式。"""
    fn = getattr(widget, "set_dark_mode", None)
    if callable(fn):
        fn(dark)
    else:
        widget.setStyleSheet(card_frame_qss(bool(dark)))
        widget.update()


class TimerCardWidget(_CardBase):
    """计时 / 番茄钟卡：大号 MM:SS 倒计时 + 柔润进度条。"""

    timer_finished = Signal(str)
    reply_requested = Signal(str)

    def __init__(self, spec: LiveCardSpec, parent: QWidget | None = None, dark: bool = False):
        super().__init__(parent, dark)
        data = spec.data or {}
        self._title = spec.title or "计时器"
        if data.get("seconds"):
            total = int(round(float(data["seconds"])))
        else:
            total = int(round(float(data.get("minutes", 25)) * 60))
        self._total = max(1, total)
        self._remaining = self._total
        self._running = False
        self._build_ui()
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.step_second)
        self._refresh()

    def _build_ui(self) -> None:
        title = QLabel(self._title)
        title.setObjectName("cardTitle")
        self._root.addWidget(title)

        self.digits_label = QLabel("")
        self.digits_label.setObjectName("timerDigits")
        self.digits_label.setAlignment(Qt.AlignCenter)
        self._root.addWidget(self.digits_label)

        self.progress = QProgressBar()
        self.progress.setObjectName("cardProgress")
        self.progress.setTextVisible(False)
        self.progress.setRange(0, self._total)
        self._root.addWidget(self.progress)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.start_button = QPushButton("开始")
        self.start_button.setObjectName("cardBtnPrimary")
        self.start_button.clicked.connect(self._toggle)
        self.reset_button = QPushButton("重置")
        self.reset_button.setObjectName("cardBtn")
        self.reset_button.clicked.connect(self.reset)
        row.addWidget(self.start_button)
        row.addWidget(self.reset_button)
        row.addStretch(1)
        self._root.addLayout(row)

    @property
    def remaining(self) -> int:
        return self._remaining

    @property
    def total(self) -> int:
        return self._total

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._remaining <= 0 or self._running:
            return
        self._running = True
        self._timer.start()
        self.start_button.setText("暂停")

    def pause(self) -> None:
        if not self._running:
            return
        self._running = False
        self._timer.stop()
        self.start_button.setText("继续")

    def _toggle(self) -> None:
        if self._running:
            self.pause()
        else:
            self.start()

    def reset(self) -> None:
        self._timer.stop()
        self._running = False
        self._remaining = self._total
        self.start_button.setEnabled(True)
        self.start_button.setText("开始")
        self._refresh()

    def step_second(self) -> None:
        """推进一秒；归零时停表并发出 timer_finished。"""
        if self._remaining <= 0:
            return
        self._remaining -= 1
        self._refresh()
        if self._remaining == 0:
            self._timer.stop()
            self._running = False
            self.start_button.setText("开始")
            self.start_button.setEnabled(False)
            self.timer_finished.emit(self._title)

    def _refresh(self) -> None:
        mins, secs = divmod(self._remaining, 60)
        self.digits_label.setText(f"{mins:02d}:{secs:02d}")
        self.progress.setValue(self._remaining)


class ChecklistCardWidget(_CardBase):
    """勾选清单卡：逐项勾选 + 实时进度 + 一键打卡反馈。"""

    reply_requested = Signal(str)
    progress_changed = Signal(int, int)
    state_changed = Signal(dict)

    def __init__(
        self,
        spec: LiveCardSpec,
        parent: QWidget | None = None,
        dark: bool = False,
        initial_state: dict | None = None,
    ):
        super().__init__(parent, dark)
        data = spec.data or {}
        self._title = spec.title or "清单"
        items = data.get("items") or []
        self._items = [str(x).strip() for x in items if str(x).strip()]
        if not self._items:
            self._items = ["（空清单）"]
        self.boxes: list[QCheckBox] = []
        self._build_ui()
        self._restore_state(initial_state)
        self._refresh()

    def _restore_state(self, state: dict | None) -> None:
        if not isinstance(state, dict):
            return
        checked = state.get("checked")
        if not isinstance(checked, list):
            return
        for box, flag in zip(self.boxes, checked):
            box.blockSignals(True)
            box.setChecked(bool(flag))
            box.blockSignals(False)

    def export_state(self) -> dict:
        return {"checked": [bool(b.isChecked()) for b in self.boxes]}

    def _build_ui(self) -> None:
        title = QLabel(self._title)
        title.setObjectName("cardTitle")
        self._root.addWidget(title)

        for text in self._items:
            box = QCheckBox(text)
            box.setObjectName("cardCheck")
            box.toggled.connect(self._on_toggled)
            self._root.addWidget(box)
            self.boxes.append(box)

        self.progress_label = QLabel("")
        self.progress_label.setObjectName("cardMuted")
        self._root.addWidget(self.progress_label)

        self.progress = QProgressBar()
        self.progress.setObjectName("cardProgress")
        self.progress.setTextVisible(False)
        self.progress.setRange(0, len(self._items))
        self._root.addWidget(self.progress)

        row = QHBoxLayout()
        self.feedback_button = QPushButton("打卡反馈")
        self.feedback_button.setObjectName("cardBtn")
        self.feedback_button.clicked.connect(self._on_feedback)
        row.addWidget(self.feedback_button)
        row.addStretch(1)
        self._root.addLayout(row)

    @property
    def title(self) -> str:
        return self._title

    @property
    def items(self) -> list[str]:
        return list(self._items)

    @property
    def total(self) -> int:
        return len(self._items)

    def done_count(self) -> int:
        return sum(1 for b in self.boxes if b.isChecked())

    def progress_text(self) -> str:
        return f"{self.done_count()}/{self.total} 已完成"

    def summary_text(self) -> str:
        done = [t for t, b in zip(self._items, self.boxes) if b.isChecked()]
        todo = [t for t, b in zip(self._items, self.boxes) if not b.isChecked()]
        done_txt = "、".join(done) if done else "无"
        todo_txt = "、".join(todo) if todo else "无"
        return f"「{self._title}」进度 {self.done_count()}/{self.total} 已完成：{done_txt}；还没做：{todo_txt}"

    def _on_toggled(self, _checked: bool) -> None:
        self._refresh()
        self.progress_changed.emit(self.done_count(), self.total)
        self.state_changed.emit(self.export_state())

    def _on_feedback(self) -> None:
        self.reply_requested.emit(self.summary_text())

    def _refresh(self) -> None:
        done = self.done_count()
        self.progress_label.setText(self.progress_text())
        self.progress.setValue(done)
