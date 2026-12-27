# -*- coding: utf-8 -*-
"""ui_style.py — 设置页/聊天页反复用到的单行内联样式与主题感知样式工厂。

保留原静态常量（HINT / ERROR / OK / WARN / NOTE / LINK 等）向后兼容；
新增 *_qss() 主题感知函数，随 _CHAT_THEME（亮/暗双主题）自动适配颜色。
"""

# ---- 静态常量（兼容旧调用点） ----
HINT = "color:#8a8f9c;font-size:11px;"
HINT_INDENT = "color:#8a8f9c;font-size:11px;margin-left:22px;"
HINT_TIGHT = "color:#8a8f9c;font-size:11px;margin-left:2px;"
ERROR = "color:#d93025;font-size:11px;"
OK = "color:#1a7f37;font-size:11px;"
WARN = "color:#d08a00;font-size:11px;"
NOTE = "color:#777;font-size:11px;"
LINK = "color:#5686fe;font-size:12px;"
SCROLL_FLAT = "QScrollArea { background: transparent; border: none; }"
ICON_PLAIN = "background:transparent;border:none;font-size:20px;"


def theme_colors(t=None):
    """返回当前主题的语义色字典（自动识别亮/暗主题）。"""
    if t is None:
        try:
            from petcore.consts import _CHAT_THEME
            t = _CHAT_THEME or {}
        except Exception:
            t = {}
    win = str(t.get("window", "#f7f8fb")).lower()
    dark = win.startswith("#1") or win.startswith("#2")
    return {
        "fg": t.get("fg", "#e6e8ee" if dark else "#2c3040"),
        "sub": t.get("sub", "#9aa0ab" if dark else "#8a8f9c"),
        "ok": "#6dd58c" if dark else "#1a7f37",
        "err": t.get("error_fg", "#ff8a80" if dark else "#c0392b"),
        "warn": "#f0b840" if dark else "#d08a00",
        "accent": t.get("accent", "#4c7df0" if dark else "#5686fe"),
        "accent_fg": t.get("accent_fg", "#ffffff"),
        "card": t.get("card", "#272a31" if dark else "#ffffff"),
        "window": t.get("window", "#1e2026" if dark else "#f7f8fb"),
        "border": t.get("border", "#3a3e48" if dark else "#dfe3ec"),
        "secondary_bg": t.get("secondary_bg", "#2a2f38" if dark else "#f5f7fb"),
    }


def _text_qss(color_key, margin_left=0, bold=False, margin_top=0):
    c = theme_colors()
    parts = [f"color:{c[color_key]};font-size:11px;"]
    if bold:
        parts.append("font-weight:bold;")
    if margin_left:
        parts.append(f"margin-left:{int(margin_left)}px;")
    if margin_top:
        parts.append(f"margin-top:{int(margin_top)}px;")
    return "".join(parts)


def hint_qss(margin_left=0):
    return _text_qss("sub", margin_left=margin_left)


def fg_qss(margin_left=0, bold=False, margin_top=0):
    return _text_qss("fg", margin_left=margin_left, bold=bold, margin_top=margin_top)


def ok_qss(margin_left=0):
    return _text_qss("ok", margin_left=margin_left)


def err_qss(margin_left=0):
    return _text_qss("err", margin_left=margin_left)


def warn_qss(margin_left=0):
    return _text_qss("warn", margin_left=margin_left)


def box_qss(muted=False):
    """柔和背景说明/测试结果预览框（亮/暗主题均清晰不刺眼）。"""
    c = theme_colors()
    color = c["sub"] if muted else c["fg"]
    return (
        f"color:{color};font-size:11px;background:{c['secondary_bg']};"
        f"border:1px solid {c['border']};border-radius:6px;padding:8px;"
    )


def day_pill_qss():
    """星期紧凑切换按钮样式（支持亮/暗主题）。"""
    c = theme_colors()
    return (
        f"QPushButton{{border:1px solid {c['border']};border-radius:4px;"
        f"font-size:11px;background:{c['card']};color:{c['sub']};padding:0;}}"
        f"QPushButton:checked{{background:{c['accent']};color:{c['accent_fg']};"
        f"border:1px solid {c['accent']};}}"
    )


def menu_qss(t=None):
    """宠物右键菜单的统一圆角深浅主题样式（复用 CHAT_THEME menu_* 语义色）。"""
    if t is None:
        try:
            from petcore.consts import _CHAT_THEME
            t = _CHAT_THEME or {}
        except Exception:
            t = {}
    c = theme_colors(t)
    bg = t.get("menu_bg", c["card"])
    bd = t.get("menu_border", c["border"])
    fg = t.get("menu_item_fg", c["fg"])
    hov = t.get("menu_item_hover", c["secondary_bg"])
    sep = t.get("menu_sep", c["border"])
    return (
        f"QMenu{{background:{bg};color:{fg};border:1px solid {bd};"
        f"border-radius:10px;padding:6px;font-family:'Microsoft YaHei UI','Segoe UI';font-size:12px;}}"
        f"QMenu::item{{padding:6px 22px 6px 14px;border-radius:6px;background:transparent;}}"
        f"QMenu::item:selected{{background:{hov};color:{c['accent']};}}"
        f"QMenu::item:disabled{{color:{c['sub']};}}"
        f"QMenu::separator{{height:1px;background:{sep};margin:4px 8px;}}"
    )
