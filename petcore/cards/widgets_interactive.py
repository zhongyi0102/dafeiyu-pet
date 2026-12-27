# -*- coding: utf-8 -*-
"""交互选择卡：ChoicesCardWidget / QuizCardWidget 与卡片工厂函数。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from petcore.cards.schema import LiveCardSpec
from petcore.cards.widgets_basic import (
    ChecklistCardWidget,
    TimerCardWidget,
    _CardBase,
)


class ChoicesCardWidget(_CardBase):
    """选项卡：胶囊选项 / 星级评分，点选即锁定并回传一句自然语言。"""

    reply_requested = Signal(str)

    def __init__(self, spec: LiveCardSpec, parent: QWidget | None = None, dark: bool = False):
        super().__init__(parent, dark)
        data = spec.data or {}
        self._title = spec.title or "选一个"
        self._options = [str(x).strip() for x in (data.get("options") or []) if str(x).strip()]
        rating = data.get("rating_max") or 0
        try:
            self._rating_max = int(rating)
        except (TypeError, ValueError):
            self._rating_max = 0
        if self._rating_max < 0:
            self._rating_max = 0
        self._locked = False
        self.option_buttons: list[QPushButton] = []
        self.star_buttons: list[QPushButton] = []
        self.selected_value: str = ""
        self._build_ui()

    @property
    def locked(self) -> bool:
        return self._locked

    def _build_ui(self) -> None:
        title = QLabel(self._title)
        title.setObjectName("cardTitle")
        self._root.addWidget(title)

        if self._options:
            opts_layout = QVBoxLayout()
            opts_layout.setSpacing(6)
            for text in self._options:
                btn = QPushButton(text)
                btn.setObjectName("cardChip")
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda _=False, t=text: self._choose_option(t))
                opts_layout.addWidget(btn)
                self.option_buttons.append(btn)
            self._root.addLayout(opts_layout)

        if self._rating_max > 0:
            hint = QLabel(f"给「{self._title}」打个分（1-{self._rating_max}）")
            hint.setObjectName("cardMuted")
            self._root.addWidget(hint)
            stars = QHBoxLayout()
            stars.setSpacing(2)
            for score in range(1, self._rating_max + 1):
                star = QPushButton("★")
                star.setObjectName("starBtn")
                star.setCheckable(True)
                star.setCursor(Qt.PointingHandCursor)
                star.setToolTip(f"{score}/{self._rating_max}")
                star.clicked.connect(lambda _=False, s=score: self._choose_rating(s))
                stars.addWidget(star)
                self.star_buttons.append(star)
            stars.addStretch(1)
            self._root.addLayout(stars)

        self.feedback_label = QLabel("")
        self.feedback_label.setObjectName("cardMuted")
        self._root.addWidget(self.feedback_label)

    def _lock(self) -> bool:
        if self._locked:
            return False
        self._locked = True
        for b in self.option_buttons:
            b.setEnabled(False)
        for b in self.star_buttons:
            b.setEnabled(False)
        return True

    def _choose_option(self, text: str) -> None:
        if self._locked:
            # 还原按下状态，防止重复连点
            for b in self.option_buttons:
                b.setChecked(b.text() == self.selected_value)
            return
        self._lock()
        self.selected_value = text
        for b in self.option_buttons:
            b.setChecked(b.text() == text)
        self.feedback_label.setText(f"已选：{text}")
        self.reply_requested.emit(f"我选了：{text}")

    def _choose_rating(self, score: int) -> None:
        if self._locked:
            for idx, b in enumerate(self.star_buttons, start=1):
                b.setChecked(idx <= self._selected_score())
            return
        self._lock()
        self.selected_value = str(score)
        for idx, b in enumerate(self.star_buttons, start=1):
            b.setChecked(idx <= score)
        self.feedback_label.setText(f"已打分：{score}/{self._rating_max}")
        self.reply_requested.emit(f"给「{self._title}」打了 {score}/{self._rating_max} 分")

    def _selected_score(self) -> int:
        try:
            return int(self.selected_value or 0)
        except ValueError:
            return 0


class QuizCardWidget(_CardBase):
    """答题卡：本地判对错（零 Token），答错可重试。"""

    answered = Signal(bool)
    reply_requested = Signal(str)

    def __init__(self, spec: LiveCardSpec, parent: QWidget | None = None, dark: bool = False):
        super().__init__(parent, dark)
        data = spec.data or {}
        self._title = spec.title or "小测验"
        self._question = str(data.get("question") or "").strip()
        self._options = [str(x).strip() for x in (data.get("options") or []) if str(x).strip()]
        self._answer = data.get("answer")
        self._explain = str(data.get("explain") or "").strip()
        self._solved = False
        self.option_buttons: list[QPushButton] = []
        self._build_ui()

    @property
    def solved(self) -> bool:
        return self._solved

    def _build_ui(self) -> None:
        title = QLabel(self._title)
        title.setObjectName("cardTitle")
        self._root.addWidget(title)

        question = QLabel(self._question or "（题目缺失）")
        question.setObjectName("cardBody")
        question.setWordWrap(True)
        self._root.addWidget(question)

        opts_layout = QVBoxLayout()
        opts_layout.setSpacing(6)
        for idx, text in enumerate(self._options):
            letter = chr(ord("A") + idx)
            btn = QPushButton(f"{letter}. {text}")
            btn.setObjectName("cardChip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self._choose(i))
            opts_layout.addWidget(btn)
            self.option_buttons.append(btn)
        self._root.addLayout(opts_layout)

        self.feedback_label = QLabel("")
        self.feedback_label.setObjectName("cardMuted")
        self.feedback_label.setWordWrap(True)
        self._root.addWidget(self.feedback_label)

        self.retry_button = QPushButton("再试一次")
        self.retry_button.setObjectName("cardBtn")
        self.retry_button.clicked.connect(self.reset)
        self.retry_button.setVisible(False)
        self._root.addWidget(self.retry_button, 0, Qt.AlignLeft)

    def _is_correct(self, idx: int) -> bool:
        ans = self._answer
        if isinstance(ans, int) and not isinstance(ans, bool):
            return idx == ans
        if isinstance(ans, str):
            text = self._options[idx] if 0 <= idx < len(self._options) else ""
            norm = ans.strip()
            if norm == text:
                return True
            return norm.upper() == chr(ord("A") + idx)
        return False

    def _choose(self, idx: int) -> None:
        if self._solved or not (0 <= idx < len(self.option_buttons)):
            return
        btn = self.option_buttons[idx]
        chosen = self._options[idx] if idx < len(self._options) else btn.text()
        if self._is_correct(idx):
            self._solved = True
            btn.setChecked(True)
            for b in self.option_buttons:
                b.setEnabled(False)
            self.feedback_label.setObjectName("cardFeedbackOk")
            self.feedback_label.setText(
                f"回答正确！{chosen}" + (f" — {self._explain}" if self._explain else "")
            )
            self.retry_button.setVisible(False)
            self._repolish(self.feedback_label)
            self.answered.emit(True)
            self.reply_requested.emit(f"「{self._title}」我答对了：{chosen}")
            return
        btn.setChecked(False)
        self.feedback_label.setObjectName("cardFeedbackBad")
        self.feedback_label.setText("答错了，再想想～")
        self.retry_button.setVisible(True)
        self._repolish(self.feedback_label)
        self.answered.emit(False)

    def reset(self) -> None:
        self._solved = False
        for b in self.option_buttons:
            b.setChecked(False)
            b.setEnabled(True)
        self.feedback_label.setObjectName("cardMuted")
        self.feedback_label.setText("")
        self.retry_button.setVisible(False)
        self._repolish(self.feedback_label)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()


def build_live_card_widget(
    spec: LiveCardSpec,
    parent: QWidget | None = None,
    dark: bool = False,
    initial_state: dict | None = None,
) -> QWidget | None:
    """按 spec.kind 创建对应卡片控件；未知类型返回 None。"""
    if not isinstance(spec, LiveCardSpec):
        return None
    if spec.kind == "calc":
        from petcore.cards.widgets_advanced import CalcCardWidget
        return CalcCardWidget(spec, parent=parent, dark=dark, initial_state=initial_state)
    if spec.kind == "chart":
        from petcore.cards.widgets_advanced import ChartCardWidget
        return ChartCardWidget(spec, parent=parent, dark=dark, initial_state=initial_state)
    if spec.kind == "checklist":
        return ChecklistCardWidget(spec, parent=parent, dark=dark, initial_state=initial_state)
    builders = {
        "timer": TimerCardWidget,
        "choices": ChoicesCardWidget,
        "quiz": QuizCardWidget,
    }
    cls = builders.get(spec.kind)
    if cls is None:
        return None
    return cls(spec, parent=parent, dark=dark)
