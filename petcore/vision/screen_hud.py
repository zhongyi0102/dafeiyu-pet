# -*- coding: utf-8 -*-
"""screen_hud.py — 语音通话屏幕高亮 HUD 与坐标标签解析器。

提供两个核心组件：
1. ``extract_hud_regions(text)``：从助手回复中提取 ``[HUD:x1,y1,x2,y2,label]``
   归一化（0..1000）屏幕高亮区域，并彻底剥离标记，避免 TTS 朗读坐标。
2. ``ScreenHighlightHud(QWidget)``：无边框、透明、鼠标穿透的置顶高亮浮层，
   绘制柔和发光圆角框与可选文字胶囊标签，默认显示 3500ms 后自动隐藏。
"""

from __future__ import annotations

import math
import os
import re
from typing import Any

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from petcore.vision.privacy_guard import (
    exclude_window_from_capture,
    resolve_widget_hwnd,
)

# 匹配 [HUD:x1,y1,x2,y2] 或 [HUD:x1,y1,x2,y2,label]，兼容全角冒号/逗号
_HUD_TAG_RE = re.compile(
    r"\[\s*HUD\s*[:：]\s*"
    r"(-?\d+(?:\.\d+)?)\s*[,，]\s*"
    r"(-?\d+(?:\.\d+)?)\s*[,，]\s*"
    r"(-?\d+(?:\.\d+)?)\s*[,，]\s*"
    r"(-?\d+(?:\.\d+)?)"
    r"(?:\s*[,，]\s*([^\]]*?))?\s*\]",
    re.IGNORECASE,
)

# 兜底清理格式不规范的 [HUD:...] 残留，确保 TTS 绝不读出坐标标记
_HUD_ANY_RE = re.compile(r"\[\s*HUD\s*[:：][^\]]*\]", re.IGNORECASE)


def _clamp_norm(val: float) -> int:
    return max(0, min(1000, int(round(val))))


def _clean_stripped_text(text: str) -> str:
    # 折叠因移除标签产生的多余空格，但保留换行结构
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(lines).strip()


def extract_hud_regions(text: Any) -> tuple[str, list[dict[str, Any]]]:
    """解析回复中的 ``[HUD:x1,y1,x2,y2,label]`` 标记。

    返回 ``(cleaned_text, regions)``：
      - ``cleaned_text``：移除全部 HUD 标记后的纯文本（可直接交给 TTS）。
      - ``regions``：``[{"x1": int, "y1": int, "x2": int, "y2": int, "label": str}, ...]``，
        坐标归一化到 ``0..1000``。
    """
    raw = str(text or "")
    if not raw:
        return "", []

    regions: list[dict[str, Any]] = []
    for m in _HUD_TAG_RE.finditer(raw):
        try:
            rx1 = _clamp_norm(float(m.group(1)))
            ry1 = _clamp_norm(float(m.group(2)))
            rx2 = _clamp_norm(float(m.group(3)))
            ry2 = _clamp_norm(float(m.group(4)))
        except (TypeError, ValueError):
            continue
        x1, x2 = (rx1, rx2) if rx1 <= rx2 else (rx2, rx1)
        y1, y2 = (ry1, ry2) if ry1 <= ry2 else (ry2, ry1)
        if x2 <= x1 or y2 <= y1:
            continue
        label = (m.group(5) or "").strip()
        regions.append(
            {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "label": label}
        )

    cleaned = _HUD_TAG_RE.sub("", raw)
    cleaned = _HUD_ANY_RE.sub("", cleaned)
    return _clean_stripped_text(cleaned), regions


class ScreenHighlightHud(QWidget):
    """无边框、透明、鼠标穿透的屏幕区域高亮浮层。"""

    DEFAULT_DURATION_MS = 3500

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        if hasattr(Qt.WindowType, "WindowTransparentForInput"):
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._regions: list[dict[str, Any]] = []
        self._pulse_phase: float = 0.0
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide_hud)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(40)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)

        self._apply_capture_exclusion()

    def _apply_capture_exclusion(self, *, allow_in_test_mode: bool = False) -> bool:
        """确保 HUD 呼吸光圈不会被下一帧截屏自己捕获。"""
        return exclude_window_from_capture(
            resolve_widget_hwnd(self),
            allow_in_test_mode=allow_in_test_mode,
        )

    @property
    def is_pulsing(self) -> bool:
        """呼吸光圈动画定时器当前是否处于激活状态。"""
        return bool(self._pulse_timer.isActive())

    @property
    def pulse_alpha_factor(self) -> float:
        """当前呼吸脉冲透明度倍率（0.55..1.0）。"""
        return 0.775 + 0.225 * math.sin(self._pulse_phase)

    def _on_pulse_tick(self) -> None:
        self._pulse_phase = (self._pulse_phase + 0.22) % (2.0 * math.pi)
        if self.isVisible():
            self.update()

    @property
    def active_regions(self) -> list[dict[str, Any]]:
        """当前高亮区域只读副本。"""
        return [dict(r) for r in self._regions]

    def show_regions(
        self,
        regions: list[dict[str, Any]],
        duration_ms: int = DEFAULT_DURATION_MS,
        *,
        screen: Any = None,
        allow_in_test_mode: bool = False,
    ) -> bool:
        """在屏幕上显示高亮框，持续 ``duration_ms`` 毫秒后自动隐藏。

        ``DFY_TEST_MODE == "1"`` 时默认跳过真实弹窗并返回 ``False``。
        """
        valid = [
            r for r in (regions or [])
            if isinstance(r, dict)
            and r.get("x2", 0) > r.get("x1", 0)
            and r.get("y2", 0) > r.get("y1", 0)
        ]
        if not valid:
            self.hide_hud()
            return False

        self._regions = [dict(r) for r in valid]
        if os.environ.get("DFY_TEST_MODE") == "1" and not allow_in_test_mode:
            return False

        target_screen = screen or QGuiApplication.primaryScreen()
        if target_screen is not None:
            self.setGeometry(target_screen.geometry())

        self._hide_timer.stop()
        self._pulse_timer.stop()
        self._pulse_phase = 0.0
        self._apply_capture_exclusion(allow_in_test_mode=allow_in_test_mode)
        self.show()
        self.raise_()
        self.update()
        self._pulse_timer.start()
        self._hide_timer.start(max(200, int(duration_ms)))
        return True

    def hide_hud(self) -> None:
        """立即隐藏高亮浮层并清空区域，自动停表避免泄漏。"""
        self._hide_timer.stop()
        self._pulse_timer.stop()
        self._pulse_phase = 0.0
        self._regions = []
        if self.isVisible():
            self.hide()

    def hideEvent(self, event: Any) -> None:
        self._hide_timer.stop()
        self._pulse_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event: Any) -> None:
        self._hide_timer.stop()
        self._pulse_timer.stop()
        super().closeEvent(event)

    def _draw_region(self, painter: QPainter, region: dict[str, Any]) -> None:
        w = float(max(1, self.width()))
        h = float(max(1, self.height()))
        x1 = _clamp_norm(float(region["x1"])) / 1000.0 * w
        y1 = _clamp_norm(float(region["y1"])) / 1000.0 * h
        x2 = _clamp_norm(float(region["x2"])) / 1000.0 * w
        y2 = _clamp_norm(float(region["y2"])) / 1000.0 * h
        rect = QRectF(x1, y1, max(4.0, x2 - x1), max(4.0, y2 - y1))
        radius = 10.0

        # 多层柔和珊瑚色外发光（随呼吸光圈脉冲调节 alpha）
        pulse = self.pulse_alpha_factor
        for width, base_alpha in ((10.0, 28), (6.0, 62), (2.5, 225)):
            alpha = max(8, min(255, int(round(base_alpha * pulse))))
            pen = QPen(QColor(255, 107, 107, alpha), width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, radius, radius)

        painter.setPen(Qt.PenStyle.NoPen)
        fill_alpha = max(6, min(255, int(round(24 * pulse))))
        painter.setBrush(QColor(255, 107, 107, fill_alpha))
        painter.drawRoundedRect(rect, radius, radius)

        label = str(region.get("label") or "").strip()
        if label:
            self._draw_label_pill(painter, rect, label)

    def _draw_label_pill(self, painter: QPainter, rect: QRectF, label: str) -> None:
        font = QFont("Microsoft YaHei", 10)
        font.setBold(True)
        painter.setFont(font)
        fm = QFontMetricsF(font)
        pad_x, pad_y = 10.0, 4.0
        pill_w = min(float(self.width()) - 16.0, fm.horizontalAdvance(label) + pad_x * 2)
        pill_h = fm.height() + pad_y * 2
        px = max(8.0, min(rect.left(), float(self.width()) - pill_w - 8.0))
        py = rect.top() - pill_h - 6.0
        if py < 8.0:
            py = rect.top() + 6.0
        pill = QRectF(px, py, pill_w, pill_h)

        painter.setPen(QPen(QColor(255, 107, 107, 210), 1.2))
        painter.setBrush(QColor(24, 26, 34, 220))
        painter.drawRoundedRect(pill, pill_h / 2.0, pill_h / 2.0)

        painter.setPen(QColor(255, 255, 255))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)

    def paintEvent(self, event: Any) -> None:
        if not self._regions:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for region in self._regions:
            self._draw_region(painter, region)
        painter.end()
