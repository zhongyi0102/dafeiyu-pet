# -*- coding: utf-8 -*-
"""nav_icons.py — 设置侧边栏 16x16 线性矢量图标（Lucide/Fluent 风格）。

零外部资源文件：纯内联极简 SVG 路径，通过 QtSvg 渲染为高 DPI 清晰的
Off（默认色）/ On（主题高亮色）双态 QIcon，自动适配亮/暗双主题。
"""

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# 24x24 viewBox 下的极简线性路径
_PATHS = {
    "features": '<rect x="3" y="6" width="18" height="12" rx="6"/><circle cx="15" cy="12" r="3"/>',
    "pet": '<path d="M12 19c-4.5 0-7-2.5-7-6.5C5 9 7.5 6 12 6s7 3 7 6.5c0 4-2.5 6.5-7 6.5Z"/><circle cx="9.5" cy="11.5" r="1"/><circle cx="14.5" cy="11.5" r="1"/>',
    "motion": '<path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z"/>',
    "island": '<rect x="3" y="8" width="18" height="8" rx="4"/><circle cx="8" cy="12" r="1.2"/><line x1="12" y1="12" x2="17" y2="12"/>',
    "chat": '<path d="M21 11.5a8.5 8.5 0 0 1-12.4 7.5L3 20l1.3-4.6A8.5 8.5 0 1 1 21 11.5Z"/>',
    "vision": '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z"/><circle cx="12" cy="12" r="3"/>',
    "proactive": '<path d="M12 3l1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6L12 3Z"/><path d="M18 15l.8 2.2L21 18l-2.2.8L18 21l-.8-2.2L15 18l2.2-.8L18 15Z"/>',
    "voice": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><line x1="12" y1="18" x2="12" y2="21"/>',
    "partner": '<circle cx="9" cy="8" r="3"/><path d="M3 20c0-3.3 2.7-5 6-5s6 1.7 6 5"/><circle cx="17" cy="9" r="2.2"/><path d="M17 14.5c2.2.3 4 1.6 4 4.5"/>',
    "reminder": '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 8-3 8h18s-3-1-3-8"/><path d="M10.3 20a2 2 0 0 0 3.4 0"/>',
    "context": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a13 13 0 0 1 0 18 13 13 0 0 1 0-18Z"/>',
    "local_ocr": '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3"/><line x1="8" y1="12" x2="16" y2="12"/>',
    "general": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1"/>',
    "data": '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6"/><path d="M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3"/>',
}


def _render_svg(path_body, color, px=16):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'fill="none" stroke="%s" stroke-width="1.9" '
        'stroke-linecap="round" stroke-linejoin="round">%s</svg>'
        % (color, path_body)
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(px * 2, px * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    renderer.render(p, QRectF(0, 0, px, px))
    p.end()
    return pm


def make_nav_icon(key, normal_color="#5b6478", active_color="#5686fe", px=16):
    """生成 Off(默认) / On(选中) 双态高分 QIcon。"""
    body = _PATHS.get(key) or _PATHS["general"]
    icon = QIcon()
    icon.addPixmap(_render_svg(body, normal_color, px), QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(_render_svg(body, active_color, px), QIcon.Mode.Normal, QIcon.State.On)
    return icon
