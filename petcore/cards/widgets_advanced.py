# -*- coding: utf-8 -*-
"""进阶交互卡控件：CalcCardWidget（滑块/步进器计算卡）与 ChartCardWidget（纯 QPainter 图表卡）。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from petcore.cards.formula import evaluate_calc_map, format_metric_value
from petcore.cards.schema import LiveCardSpec
from petcore.cards.widgets_basic import card_frame_qss

_ACCENT = "#0A84FF"
_TONES = {"ok": "#30D158", "bad": "#FF453A", "warn": "#FF9F0A", "accent": _ACCENT}
_DARK = {"bg": "#1F1F24", "border": "#3A3A42", "text": "#F5F5F7", "muted": "#A1A1A6", "accent": _ACCENT,
         "grid": "#33333C", "ok": "#30D158", "bad": "#FF453A", "warn": "#FF9F0A", "area": "#0A84FF"}
_LIGHT = {"bg": "#FFFFFF", "border": "#E5E5EA", "text": "#1D1D1F", "muted": "#6E6E73", "accent": _ACCENT,
          "grid": "#ECECF0", "ok": "#248A3D", "bad": "#D70015", "warn": "#B25000", "area": "#0A84FF"}


def _num(val, default: float = 0.0) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return default
    return float(val)


def _trim_num(val: float) -> str:
    if abs(val) >= 1000:
        return f"{val:,.0f}"
    if abs(val - round(val)) < 1e-6:
        return f"{val:.0f}"
    return f"{val:.1f}".rstrip("0").rstrip(".")


def _fmt(metric: dict, env: dict) -> str:
    return format_metric_value(
        env.get(str(metric["key"])),
        digits=int(_num(metric.get("digits"), 0.0)),
        prefix=str(metric.get("prefix") or ""),
        suffix=str(metric.get("suffix") or ""),
    )


class _AdvancedCard(QFrame):
    """进阶卡片基类：统一圆角外框、标题与深浅主题切换。"""

    def __init__(self, title: str, parent: QWidget | None = None, dark: bool = False):
        super().__init__(parent)
        self.setObjectName("dfyCard")
        self._dark = bool(dark)
        self._pal = _DARK if self._dark else _LIGHT
        self._title = title
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(card_frame_qss(self._dark))
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(18, 16, 18, 16)
        self._root.setSpacing(10)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("cardTitle")
        self._root.addWidget(self.title_label)

    @property
    def is_dark(self) -> bool:
        return self._dark

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._pal = _DARK if self._dark else _LIGHT
        self.setStyleSheet(card_frame_qss(self._dark))
        self._apply_theme()
        self.update()

    def _apply_theme(self) -> None:
        """子类覆盖：主题切换后刷新自定义颜色。"""


class CalcCardWidget(_AdvancedCard):
    """滑块 / 步进器计算卡：本地零 Token 即时重算派生指标。"""

    state_changed = Signal(dict)
    reply_requested = Signal(str)

    def __init__(self, spec: LiveCardSpec, parent: QWidget | None = None, dark: bool = False, initial_state: dict | None = None):
        data = spec.data or {}
        super().__init__(spec.title or "计算器", parent, dark)
        self._calc = data.get("calc") if isinstance(data.get("calc"), dict) else {}
        self._metrics = [m for m in (data.get("metrics") or []) if isinstance(m, dict) and m.get("key")]
        self._inputs = [i for i in (data.get("inputs") or []) if isinstance(i, dict) and i.get("bind")]
        self._values = self._init_values(data, initial_state)
        self._derived: dict[str, float] = {}
        self._metric_labels: dict[str, QLabel] = {}
        self._input_meta: list[tuple[dict, QWidget, QLabel]] = []
        self._build_ui()
        self._recompute(emit=False)

    def _init_values(self, data: dict, initial_state: dict | None) -> dict[str, float]:
        values: dict[str, float] = {}
        base = data.get("data") if isinstance(data.get("data"), dict) else {}
        for key, val in base.items():
            if isinstance(key, str) and not isinstance(val, bool) and isinstance(val, (int, float)):
                values[key] = float(val)
        for cfg in self._inputs:
            bind = str(cfg["bind"])
            if bind not in values:
                values[bind] = _num(cfg.get("min"), 0.0)
        src = initial_state
        if isinstance(src, dict) and isinstance(src.get("values"), dict):
            src = src["values"]
        if isinstance(src, dict):
            for key in list(values.keys()):
                if key in src and not isinstance(src[key], bool) and isinstance(src[key], (int, float)):
                    values[key] = float(src[key])
        return values

    def _build_ui(self) -> None:
        for metric in self._metrics:
            row_w = QWidget()
            row = QHBoxLayout(row_w)
            row.setContentsMargins(0, 2, 0, 2)
            row.setSpacing(8)
            label = QLabel(str(metric.get("label") or metric.get("key")))
            label.setObjectName("cardMuted")
            value_label = QLabel("—")
            font = QFont()
            font.setPointSize(16)
            font.setBold(True)
            value_label.setFont(font)
            value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(label)
            row.addStretch(1)
            row.addWidget(value_label)
            self._metric_labels[str(metric["key"])] = value_label
            self._root.addWidget(row_w)
        if self._metrics and self._inputs:
            self._root.addSpacing(2)
        for cfg in self._inputs:
            self._root.addWidget(self._build_input_row(cfg))
        row = QHBoxLayout()
        self.sync_button = QPushButton("同步当前方案")
        self.sync_button.setObjectName("cardBtnPrimary")
        self.sync_button.clicked.connect(self._on_sync)
        row.addWidget(self.sync_button)
        row.addStretch(1)
        self._root.addLayout(row)

    def _build_input_row(self, cfg: dict) -> QWidget:
        row_w = QWidget()
        row = QHBoxLayout(row_w)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(10)
        label = QLabel(str(cfg.get("label") or cfg.get("bind")))
        label.setObjectName("cardBody")
        label.setMinimumWidth(64)
        row.addWidget(label)
        bind = str(cfg["bind"])
        lo, hi = _num(cfg.get("min"), 0.0), _num(cfg.get("max"), 100.0)
        if hi <= lo:
            hi = lo + 1.0
        step = _num(cfg.get("step"), 1.0)
        if step <= 0:
            step = 1.0
        cur = max(lo, min(hi, self._values.get(bind, lo)))
        if str(cfg.get("kind") or "slider").lower() == "stepper":
            widget: QWidget = QDoubleSpinBox()
            widget.setDecimals(0 if step >= 1 and float(step).is_integer() else 2)
            widget.setRange(lo, hi)
            widget.setSingleStep(step)
            widget.setValue(cur)
            widget.setFixedWidth(96)
            widget.valueChanged.connect(lambda v, c=cfg: self._on_input(c, float(v)))
        else:
            widget = QSlider(Qt.Horizontal)
            widget.setRange(0, max(1, int(round((hi - lo) / step))))
            widget.setSingleStep(1)
            widget.setValue(int(round((cur - lo) / step)))
            widget.valueChanged.connect(
                lambda idx, c=cfg, l=lo, s=step, h=hi: self._on_input(c, min(h, l + int(idx) * s))
            )
        value_label = QLabel("")
        value_label.setObjectName("cardMuted")
        value_label.setMinimumWidth(64)
        value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(widget, 1)
        row.addWidget(value_label)
        self._input_meta.append((cfg, widget, value_label))
        return row_w

    def _on_input(self, cfg: dict, value: float) -> None:
        self._values[str(cfg["bind"])] = float(value)
        self._recompute(emit=True)

    def _refresh_input_labels(self) -> None:
        for cfg, _widget, label in self._input_meta:
            val = self._values.get(str(cfg["bind"]), 0.0)
            label.setText(f"{cfg.get('prefix') or ''}{_trim_num(val)}{cfg.get('suffix') or ''}")

    def _recompute(self, emit: bool = True) -> None:
        self._derived = evaluate_calc_map(self._values, self._calc)
        env = {**self._values, **self._derived}
        for metric in self._metrics:
            label = self._metric_labels.get(str(metric["key"]))
            if label is None:
                continue
            label.setText(_fmt(metric, env))
            tone = _TONES.get(str(metric.get("tone") or ""), self._pal["text"])
            label.setStyleSheet(f"color: {tone}; background: transparent; border: none;")
        self._refresh_input_labels()
        if emit:
            self.state_changed.emit(self.export_state())

    def export_state(self) -> dict:
        return {"values": dict(self._values), "derived": dict(self._derived)}

    def _summary_text(self) -> str:
        env = {**self._values, **self._derived}
        parts = [f"{m.get('label') or m['key']} {_fmt(m, env)}" for m in self._metrics]
        return f"「{self._title}」当前方案：" + "，".join(parts)

    def _on_sync(self) -> None:
        self.reply_requested.emit(self._summary_text())

    def _apply_theme(self) -> None:
        self._recompute(emit=False)


class _ChartCanvas(QWidget):
    """纯 QPainter 自绘图表画布：柱状 / 折线 / 面积。"""

    def __init__(self, values: list[float], labels: list[str], kind: str, unit: str, pal: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self._values = values
        self._labels = labels
        self._kind = kind if kind in ("bar", "line", "area") else "bar"
        self._unit = unit
        self._pal = pal
        self.setMinimumHeight(180)

    def set_palette_data(self, pal: dict) -> None:
        self._pal = pal
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(self.rect())
        if not self._values:
            painter.setPen(QColor(self._pal["muted"]))
            painter.drawText(rect, Qt.AlignCenter, "暂无数据")
            return
        plot = QRectF(rect.left() + 14.0, rect.top() + 26.0, max(10.0, rect.width() - 28.0), max(10.0, rect.height() - 52.0))
        vmin = min(min(self._values), 0.0)
        vmax = max(max(self._values), 0.0)
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0
        self._draw_grid(painter, plot)
        n = len(self._values)
        slot = plot.width() / n
        xs = [plot.left() + slot * (i + 0.5) for i in range(n)]

        def y_of(v: float) -> float:
            return plot.bottom() - (v - vmin) / (vmax - vmin) * plot.height()

        if self._kind == "bar":
            self._draw_bars(painter, xs, slot, y_of)
        else:
            self._draw_line(painter, plot, xs, y_of, vmin)
        self._draw_labels(painter, plot, xs, slot, y_of)

    def _draw_grid(self, painter: QPainter, plot: QRectF) -> None:
        pen = QPen(QColor(self._pal["grid"]))
        pen.setWidthF(1.0)
        painter.setPen(pen)
        for i in range(5):
            y = plot.bottom() - plot.height() * i / 4.0
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

    def _draw_bars(self, painter: QPainter, xs: list[float], slot: float, y_of) -> None:
        bar_w = max(6.0, min(46.0, slot * 0.52))
        zero_y = y_of(0.0)
        accent = QColor(self._pal["accent"])
        for x, val in zip(xs, self._values):
            top_y = y_of(val)
            bar = QRectF(x - bar_w / 2.0, min(top_y, zero_y), bar_w, max(2.0, abs(zero_y - top_y)))
            grad = QLinearGradient(bar.topLeft(), bar.bottomLeft())
            grad.setColorAt(0.0, accent.lighter(118))
            grad.setColorAt(1.0, accent)
            painter.setPen(Qt.NoPen)
            painter.setBrush(grad)
            radius = min(6.0, bar_w / 2.0)
            painter.drawRoundedRect(bar, radius, radius)

    def _draw_line(self, painter: QPainter, plot: QRectF, xs: list[float], y_of, vmin: float) -> None:
        pts = [QPointF(x, y_of(v)) for x, v in zip(xs, self._values)]
        accent = QColor(self._pal["accent"])
        path = QPainterPath()
        path.moveTo(pts[0])
        for i in range(len(pts) - 1):
            p0 = pts[i - 1] if i > 0 else pts[i]
            p1, p2 = pts[i], pts[i + 1]
            p3 = pts[i + 2] if i + 2 < len(pts) else p2
            c1 = QPointF(p1.x() + (p2.x() - p0.x()) / 6.0, p1.y() + (p2.y() - p0.y()) / 6.0)
            c2 = QPointF(p2.x() - (p3.x() - p1.x()) / 6.0, p2.y() - (p3.y() - p1.y()) / 6.0)
            path.cubicTo(c1, c2, p2)
        if self._kind == "area":
            area = QPainterPath(path)
            base_y = y_of(min(0.0, vmin))
            area.lineTo(pts[-1].x(), base_y)
            area.lineTo(pts[0].x(), base_y)
            area.closeSubpath()
            grad = QLinearGradient(plot.topLeft(), plot.bottomLeft())
            c_top, c_bot = QColor(self._pal["area"]), QColor(self._pal["area"])
            c_top.setAlpha(120)
            c_bot.setAlpha(12)
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)
            painter.setPen(Qt.NoPen)
            painter.setBrush(grad)
            painter.drawPath(area)
        pen = QPen(accent)
        pen.setWidthF(2.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(QPen(QColor(self._pal["bg"]), 1.6))
        painter.setBrush(accent)
        for pt in pts:
            painter.drawEllipse(pt, 3.6, 3.6)

    def _draw_labels(self, painter: QPainter, plot: QRectF, xs: list[float], slot: float, y_of) -> None:
        val_font = QFont()
        val_font.setPointSizeF(8.5)
        val_font.setBold(True)
        painter.setFont(val_font)
        painter.setPen(QColor(self._pal["text"]))
        for x, val in zip(xs, self._values):
            y = max(plot.top() - 6.0, y_of(val) - 7.0)
            painter.drawText(QRectF(x - slot / 2.0, y - 11.0, slot, 14.0), Qt.AlignHCenter | Qt.AlignBottom, _trim_num(val) + self._unit)
        lbl_font = QFont()
        lbl_font.setPointSizeF(8.5)
        painter.setFont(lbl_font)
        painter.setPen(QColor(self._pal["muted"]))
        fm = painter.fontMetrics()
        for x, label in zip(xs, self._labels):
            text = fm.elidedText(str(label), Qt.ElideRight, max(10, int(slot) - 4))
            painter.drawText(QRectF(x - slot / 2.0, plot.bottom() + 5.0, slot, 16.0), Qt.AlignHCenter | Qt.AlignTop, text)


class ChartCardWidget(_AdvancedCard):
    """纯 QPainter 图表卡：bar / line / area，深浅主题自适应。"""

    state_changed = Signal(dict)
    reply_requested = Signal(str)

    def __init__(self, spec: LiveCardSpec, parent: QWidget | None = None, dark: bool = False, initial_state: dict | None = None):
        data = spec.data or {}
        super().__init__(spec.title or "图表", parent, dark)
        self._kind = str(data.get("chart_kind") or "bar").lower()
        if self._kind not in ("bar", "line", "area"):
            self._kind = "bar"
        self._unit = str(data.get("unit") or "")
        self._labels = self._clean_labels(data.get("labels"), data.get("values"))
        self._values = self._clean_values(data.get("values"), len(self._labels))
        if isinstance(initial_state, dict) and isinstance(initial_state.get("values"), list):
            vals = self._clean_values(initial_state.get("values"), len(self._labels))
            if len(vals) == len(self._labels):
                self._values = vals
        subtitle = str(data.get("subtitle") or "")
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("cardMuted")
            self._root.addWidget(sub)
        self.canvas = _ChartCanvas(self._values, self._labels, self._kind, self._unit, self._pal)
        self._root.addWidget(self.canvas, 1)
        row = QHBoxLayout()
        self.sync_button = QPushButton("同步当前方案")
        self.sync_button.setObjectName("cardBtn")
        self.sync_button.clicked.connect(self._on_sync)
        row.addWidget(self.sync_button)
        row.addStretch(1)
        self._root.addLayout(row)
        self.state_changed.emit(self.export_state())

    @staticmethod
    def _clean_values(raw, limit: int) -> list[float]:
        vals: list[float] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, bool) and isinstance(item, (int, float)):
                    vals.append(float(item))
                if limit and len(vals) >= limit:
                    break
        return vals

    @staticmethod
    def _clean_labels(raw_labels, raw_values) -> list[str]:
        labels: list[str] = []
        if isinstance(raw_labels, list):
            labels = [str(x) for x in raw_labels]
        if not labels and isinstance(raw_values, list):
            labels = [str(i + 1) for i in range(len(raw_values))]
        return labels

    def export_state(self) -> dict:
        return {"chart_kind": self._kind, "labels": list(self._labels), "values": list(self._values)}

    def _summary_text(self) -> str:
        pairs = [f"{lbl} {_trim_num(v)}{self._unit}" for lbl, v in zip(self._labels, self._values)]
        return f"「{self._title}」" + "，".join(pairs)

    def _on_sync(self) -> None:
        self.reply_requested.emit(self._summary_text())

    def _apply_theme(self) -> None:
        self.canvas.set_palette_data(self._pal)
