"""Qt逻辑坐标下的窗口恢复边界；不写配置、不重复乘DPI。"""
from PySide6.QtCore import QObject, QEvent, QRect, QTimer
from PySide6.QtWidgets import QApplication, QLayout, QStyle


def _work_area(rect):
    screens = QApplication.screens()
    if not screens:
        return None, False
    areas = [screen.availableGeometry() for screen in screens]
    overlap = [area.intersected(rect) for area in areas]
    sizes = [max(0, part.width()) * max(0, part.height()) for part in overlap]
    best = max(range(len(areas)), key=lambda index: sizes[index])
    if sizes[best]:
        return areas[best], True
    primary = QApplication.primaryScreen()
    return (primary.availableGeometry() if primary else areas[0]), False


def fit_window(widget, rect, minimum, center=False):
    area, intersects = _work_area(rect)
    if center and QApplication.primaryScreen():
        area = QApplication.primaryScreen().availableGeometry()
    if area is None:
        return False
    # 显示后用真实装饰宽度；显示前预留标题栏，避免客户区在屏内但标题在屏外。
    frame = widget.frameGeometry()
    client = widget.geometry()
    if widget.isVisible() and frame != client:
        left = max(0, client.left() - frame.left())
        top = max(0, client.top() - frame.top())
        right = max(0, frame.right() - client.right())
        bottom = max(0, frame.bottom() - client.bottom())
    else:
        border = max(2, widget.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth))
        left = right = bottom = border
        top = max(border, widget.style().pixelMetric(QStyle.PixelMetric.PM_TitleBarHeight))
    safe = area.adjusted(left, top, -right, -bottom)
    if safe.isEmpty():
        safe = area
    min_w, min_h = min(minimum[0], safe.width()), min(minimum[1], safe.height())
    widget.setMinimumSize(max(1, min_w), max(1, min_h))
    width = min(safe.width(), max(min_w, rect.width()))
    height = min(safe.height(), max(min_h, rect.height()))
    if center or not intersects:
        x = safe.x() + (safe.width() - width) // 2
        y = safe.y() + (safe.height() - height) // 2
    else:
        x = max(safe.left(), min(rect.x(), safe.right() - width + 1))
        y = max(safe.top(), min(rect.y(), safe.bottom() - height + 1))
    widget.setGeometry(x, y, width, height)
    return intersects


class WindowGeometryGuard(QObject):
    """打开/屏幕变化时复查，不轮询、不在普通拖动时抢位置。"""
    def __init__(self, widget, minimum):
        super().__init__(widget)
        self.widget = widget
        self.minimum = minimum
        self.pending = False
        self._screens = set()
        self._handle = None
        widget.installEventFilter(self)
        app = QApplication.instance()
        app.screenAdded.connect(self._screens_changed)
        app.screenRemoved.connect(self._screens_changed)
        self._screens_changed()

    def _screens_changed(self, *_args):
        current = set(QApplication.screens())
        self._screens.intersection_update(current)
        for screen in current:
            if screen not in self._screens:
                screen.availableGeometryChanged.connect(self.schedule)
                self._screens.add(screen)
        self.schedule()

    def schedule(self, *_args):
        if not self.pending:
            self.pending = True
            QTimer.singleShot(0, self.enforce)

    def enforce(self):
        self.pending = False
        if not self.widget.isVisible():
            return
        if self.widget.layout():
            self.widget.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        fit_window(self.widget, self.widget.geometry(), self.minimum)
        # 平台窗口创建/最小尺寸调整可能延迟同步装饰坐标，只补一次，不轮询。
        QTimer.singleShot(0, self._verify_frame)

    def _verify_frame(self):
        if not self.widget.isVisible():
            return
        area, _ = _work_area(self.widget.geometry())
        if area is not None and not area.contains(self.widget.frameGeometry()):
            fit_window(self.widget, self.widget.geometry(), self.minimum)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show:
            handle = self.widget.windowHandle()
            if handle is not None and handle is not self._handle:
                handle.screenChanged.connect(self.schedule)
                self._handle = handle
            self.schedule()
        return False


def restore_geometry(cfg, key, widget, default_w, default_h, min_w=200, min_h=150):
    minimum = (max(min_w, widget.minimumWidth()), max(min_h, widget.minimumHeight()))
    saved = (cfg or {}).get(key)
    valid = False
    try:
        if isinstance(saved, dict):
            rect = QRect(*(int(saved.get(field, 0)) for field in ("x", "y", "w", "h")))
            valid = rect.width() >= min_w and rect.height() >= min_h
    except (ValueError, TypeError, OverflowError):
        valid = False
    if not valid:
        rect = QRect(0, 0, max(min_w, int(default_w)), max(min_h, int(default_h)))
    result = fit_window(widget, rect, minimum, center=not valid)
    guard = getattr(widget, "_geometry_guard", None)
    if guard is None:
        widget._geometry_guard = WindowGeometryGuard(widget, minimum)
    else:
        guard.minimum = minimum
    return valid and result
