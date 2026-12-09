# -*- coding: utf-8 -*-
"""toggle_switch.py — 现代圆角滑动开关与统一 SettingRow 家族组件。

借鉴 WinUI 3 SettingsCard / PyQt-Fluent-Widgets 原子设置行范式：
- ToggleSwitch：继承 QCheckBox，150ms 平滑滑动动画，100% 兼容原生信号与状态 API
- SettingControlRow：统一「左标题+副说明，右对齐任意控件」标准设置行
- SettingToggleRow：开关设置行（支持 sub_item 柔和子项视觉与整行点击切换）
"""

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from petcore.consts import _CHAT_THEME


def _cur_theme():
    try:
        return _CHAT_THEME or {}
    except Exception:
        return {}


def _is_dark(t):
    win = str(t.get("window", "#f7f8fb")).lower()
    return win.startswith("#1") or win.startswith("#2")


def _lerp_color(c1, c2, ratio):
    r = max(0.0, min(1.0, float(ratio)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * r)),
        int(round(c1.green() + (c2.green() - c1.green()) * r)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * r)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * r)),
    )


class ToggleSwitch(QCheckBox):
    """自绘圆角滑动开关（带 150ms 平滑过渡，兼容 QCheckBox 全部 API）。"""

    _TRACK_W = 40
    _TRACK_H = 22
    _KNOB_D = 16
    _TEXT_GAP = 8

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hovered = False
        self._pos = 1.0 if self.isChecked() else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)
        self.toggled.connect(self._animate_to)
        if not text:
            self.setFixedSize(self._TRACK_W, self._TRACK_H)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _on_anim_val(self, val):
        self._pos = float(val)
        self.update()

    def _animate_to(self, checked):
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._anim.stop()
            self._pos = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def setChecked(self, checked):
        super().setChecked(bool(checked))
        if not self.isVisible() or self.signalsBlocked():
            self._anim.stop()
            self._pos = 1.0 if checked else 0.0
            self.update()

    def sizeHint(self):
        text = self.text()
        if not text:
            return QSize(self._TRACK_W, self._TRACK_H)
        fm = self.fontMetrics()
        w = self._TRACK_W + self._TEXT_GAP + fm.horizontalAdvance(text) + 4
        h = max(self._TRACK_H + 4, fm.height() + 4)
        return QSize(w, h)

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        t = _cur_theme()
        dark = _is_dark(t)
        enabled = self.isEnabled()

        accent = QColor(t.get("accent", "#5686fe"))
        accent_hover = QColor(t.get("accent_hover", "#477cfe"))
        off_bg = QColor("#454c5a" if dark else "#cfd6e4")
        off_hover = QColor("#535b6c" if dark else "#bcc5d6")
        fg = QColor(t.get("fg", "#2c3040"))
        sub = QColor(t.get("sub", "#8a8f9c"))

        c_off = off_hover if (self._hovered and enabled) else off_bg
        c_on = accent_hover if (self._hovered and enabled) else accent
        track_color = _lerp_color(c_off, c_on, self._pos)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not enabled:
            p.setOpacity(0.45)

        ty = (self.height() - self._TRACK_H) / 2.0
        track_rect = QRectF(0.0, ty, self._TRACK_W, self._TRACK_H)
        radius = self._TRACK_H / 2.0

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track_color)
        p.drawRoundedRect(track_rect, radius, radius)

        margin = (self._TRACK_H - self._KNOB_D) / 2.0
        travel = self._TRACK_W - self._KNOB_D - margin * 2.0
        knob_x = margin + travel * self._pos
        knob_rect = QRectF(knob_x, ty + margin, self._KNOB_D, self._KNOB_D)

        p.setBrush(QColor("#ffffff"))
        p.setPen(QPen(QColor(0, 0, 0, 24), 0.6))
        p.drawEllipse(knob_rect)

        text = self.text()
        if text:
            p.setOpacity(1.0)
            p.setPen(fg if enabled else sub)
            text_rect = QRectF(
                self._TRACK_W + self._TEXT_GAP,
                0.0,
                max(0.0, self.width() - self._TRACK_W - self._TEXT_GAP),
                float(self.height()),
            )
            p.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                text,
            )
        p.end()


def _build_row_text_block(label, desc=None, note=None):
    """构建标准设置行左侧文本区（单行标题 + 可选角标 + 浅灰副说明）。"""
    left = QVBoxLayout()
    left.setContentsMargins(0, 0, 0, 0)
    left.setSpacing(2)

    title_row = QHBoxLayout()
    title_row.setContentsMargins(0, 0, 0, 0)
    title_row.setSpacing(6)

    title_lab = QLabel(label)
    title_lab.setObjectName("SettingRowTitle")
    title_row.addWidget(title_lab)

    if note:
        badge = QLabel(note)
        badge.setObjectName("SettingNoteBadge")
        title_row.addWidget(badge)
    title_row.addStretch(1)
    left.addLayout(title_row)

    desc_lab = None
    if desc:
        summary = " ".join(s.strip() for s in str(desc).splitlines() if s.strip())
        desc_lab = QLabel(summary)
        desc_lab.setObjectName("SettingRowDesc")
        desc_lab.setWordWrap(True)
        left.addWidget(desc_lab)
    return left, title_lab, desc_lab


class SettingControlRow(QFrame):
    """通用现代设置行：左为标题+浅灰说明，右为任意对齐控件（下拉/按钮/数值）。"""

    def __init__(self, label, control=None, desc=None, note=None, indent=0, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingControlRow")
        self.setProperty("subItem", bool(indent > 0))

        self._row_lay = QHBoxLayout(self)
        left_pad = 14 if indent > 0 else 4
        self._row_lay.setContentsMargins(left_pad, 7, 4, 7)
        self._row_lay.setSpacing(14)

        left, self._title_lab, self._desc_lab = _build_row_text_block(label, desc, note)
        if desc and (len(str(desc)) > 70 or "\n" in str(desc)):
            self.setToolTip(str(desc))
        self._row_lay.addLayout(left, 1)

        self.control = control
        if control is not None:
            self._row_lay.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_desc(self, text):
        """动态更新副说明文字（如通用页生日/城市状态）。"""
        if self._desc_lab is not None:
            self._desc_lab.setText(text or "")


class SettingToggleRow(SettingControlRow):
    """标准开关设置行：左标题+说明，右平滑滑动开关，支持整行点击切换。"""

    def __init__(self, label, checked=False, desc=None, note=None, indent=0, parent=None):
        self.switch = ToggleSwitch("")
        self.switch.setChecked(bool(checked))
        self.switch.setAccessibleName(label)
        if desc:
            self.switch.setToolTip(str(desc))
        super().__init__(label, control=self.switch, desc=desc, note=note, indent=indent, parent=parent)
        self.setObjectName("SettingToggleRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.switch.isEnabled():
            if not self.switch.geometry().contains(event.position().toPoint()):
                self.switch.toggle()
                event.accept()
                return
        super().mouseReleaseEvent(event)


class ValuePill(QWidget):
    """Fluent 风格滑块数值胶囊：平时柔和展示「数值 单位」，单击切换为精确输入框。"""

    valueChanged = Signal(float)

    def __init__(self, value=0.0, lo=0.0, hi=100.0, step=1.0, decimals=0, suffix="", parent=None):
        super().__init__(parent)
        self._lo = float(lo)
        self._hi = float(hi)
        self._step = float(step)
        self._decimals = int(decimals)
        self._suffix = (suffix or "").strip()
        self._val = self._clamp(float(value))
        self.setFixedHeight(28)

        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)

        self._btn = QPushButton()
        self._btn.setObjectName("ValuePillBtn")
        self._btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn.setToolTip("单击可直接输入精确数值，也可用滚轮微调")
        self._btn.clicked.connect(self._enter_edit)
        self._stack.addWidget(self._btn)

        self._edit = QLineEdit()
        self._edit.setObjectName("ValuePillEdit")
        self._edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._edit.returnPressed.connect(self._commit_edit)
        self._edit.editingFinished.connect(self._commit_edit)
        self._stack.addWidget(self._edit)

        self._refresh_text()

    def _clamp(self, v):
        return max(self._lo, min(self._hi, float(v)))

    def _fmt_num(self, v):
        return f"{v:.{self._decimals}f}" if self._decimals > 0 else str(int(round(v)))

    def _refresh_text(self):
        num = self._fmt_num(self._val)
        self._btn.setText(f"{num} {self._suffix}" if self._suffix else num)

    def value(self):
        return self._val

    def minimum(self):
        return self._lo

    def maximum(self):
        return self._hi

    def singleStep(self):
        return self._step

    def decimals(self):
        return self._decimals

    def setRange(self, lo, hi):
        self._lo, self._hi = float(lo), float(hi)
        self._val = self._clamp(self._val)
        self._refresh_text()

    def setSingleStep(self, step):
        self._step = float(step)

    def setDecimals(self, d):
        self._decimals = int(d)
        self._refresh_text()

    def setValue(self, v):
        nv = self._clamp(float(v))
        changed = abs(nv - self._val) > 1e-9
        self._val = nv
        self._refresh_text()
        if changed and not self.signalsBlocked():
            self.valueChanged.emit(self._val)

    def _enter_edit(self):
        self._edit.setText(self._fmt_num(self._val))
        self._stack.setCurrentWidget(self._edit)
        self._edit.setFocus()
        self._edit.selectAll()

    def _commit_edit(self):
        if self._stack.currentWidget() is not self._edit:
            return
        raw = self._edit.text().strip()
        self._stack.setCurrentWidget(self._btn)
        try:
            nv = self._clamp(float(raw))
        except Exception:
            return
        self.setValue(nv)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._stack.currentWidget() is self._edit:
            self._stack.setCurrentWidget(self._btn)
            event.accept()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        if not self.isEnabled():
            return
        delta = event.angleDelta().y()
        if delta != 0:
            step = self._step if delta > 0 else -self._step
            self.setValue(self._val + step)
            event.accept()
