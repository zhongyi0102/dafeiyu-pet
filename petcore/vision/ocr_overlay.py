# -*- coding: utf-8 -*-
"""QQ 风格原图划词取字浮层（PySide6）。

核心体验：
1. 冻结高 DPI 屏幕框选（复用 RegionSelectOverlay 清晰底图，支持小至 10×10 的单行标签）；
2. 识别后直接展示原截图 + 半透明蓝框高亮全部文字块：
   - 鼠标在原图上直接拉框划选多块文字，或单击切换单块选中，双击立刻复制该行；
   - 支持滚轮缩放、拖拽移动、Ctrl+C 复制选中/全文、Ctrl+A 全选、Esc 关闭；
   - 底部 QQ 风格悬浮工具条：复制选中 / 复制全部 / 编辑文本抽屉 / 复制图片 / 打开链接 / 钉在屏幕 / 重新框选 / 关闭。
"""
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from petcore.vision.ocr_layout import boxes_in_selection, extract_first_url, item_bbox
from petcore.vision.region_select import RegionSelectOverlay

_OVERLAY_QSS = """
QWidget#OcrOverlayRoot {
    background: #1E2128;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 12px;
}
QWidget#OcrHeader {
    background: #262A34;
    border-top-left-radius: 11px;
    border-top-right-radius: 11px;
}
QLabel#OcrTitle { color: #E8ECF4; font-size: 12px; font-weight: 600; }
QLabel#OcrBadge { color: #40A9FF; font-size: 11px; padding: 0 6px; }
QCheckBox#OcrAutoCopy { color: #C4CBD8; font-size: 11px; spacing: 5px; }
QPlainTextEdit#OcrTextEditor {
    background: #171A20;
    color: #E8ECF4;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px;
    padding: 6px 8px;
    font-family: "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: 13px;
    selection-background-color: #1890FF;
}
QPushButton.ocrBtn {
    background: #2E3440;
    color: #E5E9F0;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 6px;
    padding: 5px 11px;
    font-size: 12px;
}
QPushButton.ocrBtn:hover { background: #3B4252; }
QPushButton.ocrBtn[primary="true"] { background: #1677FF; color: #FFFFFF; border: none; }
QPushButton.ocrBtn[primary="true"]:hover { background: #4096FF; }
QPushButton.ocrBtn[checked="true"] { background: #177DDC; color: #FFFFFF; border: none; }
QPushButton#OcrCloseX {
    background: transparent; color: #9AA3B2; border: none;
    font-size: 14px; font-weight: bold; padding: 2px 7px; border-radius: 5px;
}
QPushButton#OcrCloseX:hover { background: #E5484D; color: #FFFFFF; }
"""


class OcrRegionSelector(RegionSelectOverlay):
    """支持小条/单行标签（最小 10px）的清晰冻结屏取字框选遮罩。"""

    MIN_SIDE = 10

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.fillRect(QRect(0, 0, self.width(), 44), QColor(0, 0, 0, 145))
        p.setPen(QColor(255, 255, 255))
        f = QFont("Microsoft YaHei", 11)
        f.setBold(True)
        p.setFont(f)
        p.drawText(
            QRect(0, 8, self.width(), 28),
            Qt.AlignmentFlag.AlignCenter,
            "拖动框选要提取文字的区域  ·  Esc / 右键取消",
        )


class _OcrCanvasWidget(QWidget):
    """原图 + QQ 风格半透明文字高亮层，支持单击切换、拉框多选、双击单行复制与滚轮缩放。"""

    selection_changed = Signal(list)
    line_double_clicked = Signal(str)

    def __init__(self, pixmap: QPixmap, items: list[dict], init_scale: float = 1.0, parent=None):
        super().__init__(parent)
        self._pix = pixmap
        self._items = list(items)
        self._scale = max(0.4, min(4.0, float(init_scale)))
        self._selected: set[int] = set()
        self._hover_idx: int = -1
        self._drag_origin: QPoint | None = None
        self._drag_cur: QPoint | None = None
        self._dragging_sel = False
        self.setMouseTracking(True)
        self._sync_size()

    def _sync_size(self):
        w = max(120, int(round(self._pix.width() * self._scale)))
        h = max(48, int(round(self._pix.height() * self._scale)))
        self.setFixedSize(QSize(w, h))
        self.update()

    def set_scale(self, scale: float):
        self._scale = max(0.5, min(3.5, float(scale)))
        self._sync_size()

    def select_all(self):
        self._selected = set(range(len(self._items)))
        self.selection_changed.emit(sorted(self._selected))
        self.update()

    def clear_selection(self):
        if self._selected:
            self._selected.clear()
            self.selection_changed.emit([])
            self.update()

    def selected_indices(self) -> list[int]:
        return sorted(self._selected)

    def _hit_index(self, pt: QPoint) -> int:
        ix, iy = pt.x() / self._scale, pt.y() / self._scale
        for idx, it in enumerate(self._items):
            x0, y0, x1, y1 = item_bbox(it)
            if x0 - 3 <= ix <= x1 + 3 and y0 - 3 <= iy <= y1 + 3:
                return idx
        return -1

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), self._pix)

        s = self._scale
        for idx, it in enumerate(self._items):
            poly = QPolygonF([QPointF(pt[0] * s, pt[1] * s) for pt in it["box"]])
            is_sel = idx in self._selected
            is_hov = (idx == self._hover_idx)
            if is_sel:
                p.setBrush(QColor(24, 144, 255, 110))
                p.setPen(QPen(QColor(24, 144, 255, 240), 2))
            elif is_hov:
                p.setBrush(QColor(64, 169, 255, 76))
                p.setPen(QPen(QColor(105, 192, 255, 220), 1.5))
            else:
                p.setBrush(QColor(64, 169, 255, 36))
                p.setPen(QPen(QColor(64, 169, 255, 145), 1))
            p.drawPolygon(poly)

        if self._dragging_sel and self._drag_origin is not None and self._drag_cur is not None:
            r = QRect(self._drag_origin, self._drag_cur).normalized()
            p.setBrush(QColor(24, 144, 255, 48))
            p.setPen(QPen(QColor(24, 144, 255, 220), 1.5, Qt.PenStyle.DashLine))
            p.drawRect(r)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pt = e.position().toPoint()
        self._drag_origin = pt
        self._drag_cur = pt
        self._dragging_sel = False

    def mouseMoveEvent(self, e):
        pt = e.position().toPoint()
        if self._drag_origin is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            if (pt - self._drag_origin).manhattanLength() >= 6:
                self._dragging_sel = True
            if self._dragging_sel:
                self._drag_cur = pt
                r = QRectF(self._drag_origin, self._drag_cur).normalized()
                sel_img = (r.left() / self._scale, r.top() / self._scale,
                           r.right() / self._scale, r.bottom() / self._scale)
                self._selected = set(boxes_in_selection(self._items, sel_img))
                self.selection_changed.emit(sorted(self._selected))
                self.update()
                return
        idx = self._hit_index(pt)
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.CrossCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._drag_origin is None:
            return
        pt = e.position().toPoint()
        was_drag = self._dragging_sel
        self._drag_origin = None
        self._drag_cur = None
        self._dragging_sel = False
        if not was_drag:
            idx = self._hit_index(pt)
            if idx >= 0:
                if idx in self._selected:
                    self._selected.remove(idx)
                else:
                    self._selected.add(idx)
            else:
                self._selected.clear()
            self.selection_changed.emit(sorted(self._selected))
        self.update()

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        idx = self._hit_index(e.position().toPoint())
        if idx >= 0:
            self._selected = {idx}
            self.selection_changed.emit([idx])
            self.line_double_clicked.emit(self._items[idx]["text"])
            self.update()

    def wheelEvent(self, e):
        delta = e.angleDelta().y()
        if delta != 0:
            factor = 1.12 if delta > 0 else (1.0 / 1.12)
            self.set_scale(self._scale * factor)
            e.accept()


class OcrResultOverlay(QWidget):
    """QQ 风格原图取字悬浮窗：原图高亮划词 + 底部快捷工具条 + 可展开文本编辑区。"""

    closed_signal = Signal()
    recapture_requested = Signal()
    auto_copy_toggled = Signal(bool)

    def __init__(
        self,
        pixmap: QPixmap,
        items: list[dict],
        full_text: str,
        *,
        auto_copy: bool = True,
        anchor_rect: QRect | None = None,
        screen_geo: QRect | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._pix = pixmap
        self._items = list(items)
        self._full_text = str(full_text or "")
        self._pinned = True
        self._drag_pos: QPoint | None = None
        self._url = extract_first_url(self._full_text)

        self.setObjectName("OcrOverlayRoot")
        self.setWindowTitle("提取文字")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setStyleSheet(_OVERLAY_QSS)

        scr_geo = screen_geo or QApplication.primaryScreen().availableGeometry()
        init_scale = self._calc_initial_scale(pixmap, scr_geo)
        self._build_ui(auto_copy, init_scale, scr_geo)
        self._place_near(anchor_rect, scr_geo)

        if auto_copy and self._full_text:
            self._copy_text(self._full_text, badge="已自动复制全文")

    @staticmethod
    def _calc_initial_scale(pix: QPixmap, scr_geo: QRect) -> float:
        pw, ph = max(1, pix.width()), max(1, pix.height())
        max_w, max_h = int(scr_geo.width() * 0.72), int(scr_geo.height() * 0.62)
        scale = min(1.0, max_w / float(pw), max_h / float(ph))
        if pw < 420 and ph < 140:
            scale = min(2.0, max(1.35, 480.0 / float(pw)), max_h / float(ph))
        return scale

    def _build_ui(self, auto_copy: bool, init_scale: float, scr_geo: QRect):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 10)
        root.setSpacing(8)

        hdr = QWidget()
        hdr.setObjectName("OcrHeader")
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(12, 7, 8, 7)
        hlay.setSpacing(8)
        avg = (sum(float(it.get("score", 0.0)) for it in self._items) / max(1, len(self._items)))
        self._title_lab = QLabel(f"提取文字 · {len(self._items)} 处  ({avg:.1%})")
        self._title_lab.setObjectName("OcrTitle")
        self._badge_lab = QLabel("在原图上拉框/点选文字，双击复制单行")
        self._badge_lab.setObjectName("OcrBadge")
        self._auto_cb = QCheckBox("自动复制")
        self._auto_cb.setObjectName("OcrAutoCopy")
        self._auto_cb.setChecked(bool(auto_copy))
        self._auto_cb.toggled.connect(self._on_auto_copy_toggled)
        close_x = QPushButton("×")
        close_x.setObjectName("OcrCloseX")
        close_x.clicked.connect(self.close)
        hlay.addWidget(self._title_lab)
        hlay.addWidget(self._badge_lab, 1)
        hlay.addWidget(self._auto_cb)
        hlay.addWidget(close_x)
        root.addWidget(hdr)

        self._canvas = _OcrCanvasWidget(self._pix, self._items, init_scale=init_scale)
        self._canvas.selection_changed.connect(self._on_selection_changed)
        self._canvas.line_double_clicked.connect(lambda t: self._copy_text(t, badge="已复制该行"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("background:#15181E;")
        scroll.setWidget(self._canvas)
        max_vw = min(int(scr_geo.width() * 0.76), max(520, self._canvas.width() + 24))
        max_vh = min(int(scr_geo.height() * 0.64), max(110, self._canvas.height() + 24))
        scroll.setFixedSize(max_vw, max_vh)
        root.addWidget(scroll)

        self._editor = QPlainTextEdit(self._full_text)
        self._editor.setObjectName("OcrTextEditor")
        self._editor.setFixedHeight(110)
        self._editor.hide()
        edit_wrap = QHBoxLayout()
        edit_wrap.setContentsMargins(10, 0, 10, 0)
        edit_wrap.addWidget(self._editor)
        root.addLayout(edit_wrap)

        bar = QHBoxLayout()
        bar.setContentsMargins(10, 0, 10, 0)
        bar.setSpacing(6)
        self._btn_copy_sel = self._make_btn("复制选中", primary=True, slot=self._copy_selected)
        self._btn_copy_sel.hide()
        self._btn_copy_all = self._make_btn("复制全部", primary=True, slot=lambda: self._copy_text(self._current_all_text(), badge="已复制全部"))
        self._btn_edit = self._make_btn("编辑文本", slot=self._toggle_editor)
        self._btn_img = self._make_btn("复制图片", slot=self._copy_image)
        bar.addWidget(self._btn_copy_sel)
        bar.addWidget(self._btn_copy_all)
        bar.addWidget(self._btn_edit)
        bar.addWidget(self._btn_img)
        if self._url:
            bar.addWidget(self._make_btn("打开链接", slot=self._open_url))
        bar.addStretch(1)
        self._btn_pin = self._make_btn("已钉住", slot=self._toggle_pin)
        self._btn_pin.setProperty("checked", "true")
        bar.addWidget(self._btn_pin)
        bar.addWidget(self._make_btn("重新框选", slot=self._trigger_recapture))
        bar.addWidget(self._make_btn("关闭 (Esc)", slot=self.close))
        root.addLayout(bar)
        self.adjustSize()

    def _make_btn(self, text: str, *, primary: bool = False, slot=None) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("class", "ocrBtn")
        if primary:
            btn.setProperty("primary", "true")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _place_near(self, anchor: QRect | None, scr_geo: QRect):
        w, h = self.width(), self.height()
        if anchor is not None and not anchor.isNull():
            x = anchor.center().x() - w // 2
            y = anchor.center().y() - h // 2
        else:
            x = scr_geo.center().x() - w // 2
            y = scr_geo.center().y() - h // 2
        x = max(scr_geo.left() + 12, min(scr_geo.right() - w - 12, x))
        y = max(scr_geo.top() + 12, min(scr_geo.bottom() - h - 12, y))
        self.move(x, y)

    def _current_all_text(self) -> str:
        return self._editor.toPlainText() if self._editor.isVisible() else self._full_text

    def _selected_text(self) -> str:
        idxs = self._canvas.selected_indices()
        if not idxs:
            return ""
        return "\n".join(self._items[i]["text"] for i in idxs if 0 <= i < len(self._items))

    def _copy_text(self, text: str, *, badge: str = "已复制"):
        if not text:
            return
        QApplication.clipboard().setText(text)
        self._badge_lab.setText(f"✓ {badge}（{len(text)} 字）")

    def _copy_selected(self):
        txt = self._selected_text() or self._current_all_text()
        self._copy_text(txt, badge="已复制选中")

    def _copy_image(self):
        QApplication.clipboard().setPixmap(self._pix)
        self._badge_lab.setText("✓ 已复制原图到剪贴板")

    def _open_url(self):
        if self._url:
            QDesktopServices.openUrl(QUrl(self._url))
            self._badge_lab.setText(f"已打开 {self._url}")

    def _toggle_editor(self):
        show = self._editor.isHidden()
        self._editor.setVisible(show)
        self._btn_edit.setText("收起文本" if show else "编辑文本")
        if show:
            sel = self._selected_text()
            self._editor.setPlainText(sel or self._full_text)
            self._editor.setFocus()
        self.adjustSize()

    def _toggle_pin(self):
        self._pinned = not self._pinned
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self._pinned)
        self._btn_pin.setText("已钉住" if self._pinned else "钉在屏幕")
        self._btn_pin.setProperty("checked", "true" if self._pinned else "false")
        self._btn_pin.style().unpolish(self._btn_pin)
        self._btn_pin.style().polish(self._btn_pin)
        self.show()

    def _on_auto_copy_toggled(self, on: bool):
        self.auto_copy_toggled.emit(bool(on))
        if on:
            self._copy_text(self._current_all_text(), badge="已开启自动复制")

    def _on_selection_changed(self, idxs: list):
        if idxs:
            sel_txt = self._selected_text()
            self._btn_copy_sel.setText(f"复制选中 ({len(idxs)})")
            self._btn_copy_sel.show()
            self._btn_copy_all.setProperty("primary", "false")
            self._badge_lab.setText(f"已选中 {len(idxs)} 处（{len(sel_txt)} 字），Ctrl+C 复制")
            if self._editor.isVisible():
                self._editor.setPlainText(sel_txt)
        else:
            self._btn_copy_sel.hide()
            self._btn_copy_all.setProperty("primary", "true")
            self._badge_lab.setText("在原图上拉框/点选文字，双击复制单行")
        self._btn_copy_all.style().unpolish(self._btn_copy_all)
        self._btn_copy_all.style().polish(self._btn_copy_all)

    def _trigger_recapture(self):
        self.close()
        self.recapture_requested.emit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
        elif (e.modifiers() & Qt.KeyboardModifier.ControlModifier) and e.key() == Qt.Key.Key_C:
            if self._editor.hasFocus() and self._editor.textCursor().hasSelection():
                super().keyPressEvent(e)
            else:
                self._copy_selected()
        elif (e.modifiers() & Qt.KeyboardModifier.ControlModifier) and e.key() == Qt.Key.Key_A:
            if not self._editor.hasFocus():
                self._canvas.select_all()
            else:
                super().keyPressEvent(e)
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and e.position().y() <= 42:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag_pos is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, _e):
        self._drag_pos = None

    def closeEvent(self, e):
        self.closed_signal.emit()
        super().closeEvent(e)


def show_ocr_empty_toast(anchor_rect: QRect | None = None, screen_geo: QRect | None = None):
    """未识别到文字时的轻量无边框气泡提示（1.6s 自动消失）。"""
    toast = QLabel("未识别到文字，可尝试放大区域重选")
    toast.setWindowFlags(
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Tool
    )
    toast.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    toast.setStyleSheet(
        "background:#262A34;color:#FF7875;border:1px solid rgba(255,120,117,0.4);"
        "border-radius:10px;padding:10px 18px;font-family:'Microsoft YaHei';font-size:13px;"
    )
    toast.adjustSize()
    geo = screen_geo or QApplication.primaryScreen().availableGeometry()
    if anchor_rect is not None and not anchor_rect.isNull():
        x = anchor_rect.center().x() - toast.width() // 2
        y = anchor_rect.center().y() - toast.height() // 2
    else:
        x = geo.center().x() - toast.width() // 2
        y = geo.center().y() - toast.height() // 2
    toast.move(
        max(geo.left() + 12, min(geo.right() - toast.width() - 12, x)),
        max(geo.top() + 12, min(geo.bottom() - toast.height() - 12, y)),
    )
    toast.show()
    QTimer.singleShot(1600, toast.close)
    return toast
