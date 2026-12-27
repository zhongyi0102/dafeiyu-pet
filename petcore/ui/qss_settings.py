# -*- coding: utf-8 -*-
"""qss_settings.py — 设置窗口的现代卡片化样式表（支持亮/暗双主题）。

设计语言与聊天窗口（CHAT_THEME_LIGHT / CHAT_THEME_DARK）保持一致：
- 窗口底色使用柔和中性灰/深灰（window），与内容卡片（card）形成清晰层次
- 左侧导航采用柔和选中底 + 左侧主题强调竖条
- 表单控件统一圆角、内边距与 hover/focus 反馈
- 按钮支持 btnRole="primary" | "secondary" | "danger" 分级
- 底部保存提示支持 saveState="idle" | "ok" | "error" 胶囊反馈
"""

from petcore.consts import FONT_SIZE, RADIUS, SPACE


def _tokens(t):
    """提取设置窗口所需语义色与尺寸 Token（亮/暗主题均带回落）。"""
    t = t or {}
    window = t.get("window", "#f7f8fb")
    card = t.get("card", "#ffffff")
    border = t.get("border", "#e4e7ef")
    fg = t.get("fg", "#2c3040")
    sub = t.get("sub", "#8a8f9c")
    accent = t.get("accent", "#5686fe")
    accent_fg = t.get("accent_fg", "#ffffff")
    accent_hover = t.get("accent_hover", "#477cfe")
    focus_bg = t.get("focus_bg", t.get("secondary_bg", "#eef0fd"))
    sidebar_sel = t.get("sidebar_sel", focus_bg)
    dark = window.lower().startswith("#1") or window.lower().startswith("#2")
    return {
        "window": window,
        "card": card,
        "border": border,
        "fg": fg,
        "sub": sub,
        "accent": accent,
        "accent_fg": accent_fg,
        "accent_hover": accent_hover,
        "focus_bg": focus_bg,
        "sidebar_sel": sidebar_sel,
        "input_bg": t.get("input_bg", card),
        "input_border": t.get("input_border", border),
        "btn_bg": t.get("secondary_bg", "#f2f5fb"),
        "btn_fg": fg,
        "btn_border": t.get("secondary_border", border),
        "danger_fg": t.get("danger_fg", "#d9534f"),
        "danger_hover_bg": t.get("menu_danger_hover", "#3d2626" if dark else "#fdeceb"),
        "ok_bg": "#1f3829" if dark else "#eaf7ee",
        "ok_fg": "#6dd58c" if dark else "#1a7f37",
        "ok_border": "#2d573d" if dark else "#bfe6cb",
        "err_bg": t.get("error_bg", "#3d2626" if dark else "#ffe9e9"),
        "err_fg": t.get("error_fg", "#ffb3b3" if dark else "#c0392b"),
        "err_border": t.get("error_border", "#5a3333" if dark else "#ffc2c2"),
        "bg_disabled": t.get("secondary_bg", "#2a2f38" if dark else "#f2f4f8"),
        "fg_disabled": sub,
        "scroll": t.get("scroll", "#3a3e48" if dark else "#dce1ec"),
        "scroll_hover": t.get("scroll_hover", "#4e5462" if dark else "#c2cadb"),
        "scroll_pressed": t.get("scroll_pressed", "#636a7c" if dark else "#a8b2c8"),
        "font": "Microsoft YaHei UI, Segoe UI, sans-serif",
        "r_sm": RADIUS["sm"],
        "r_md": RADIUS["md"],
        "r_lg": RADIUS["lg"],
        "r_xl": RADIUS["xl"],
        "fs_2xs": FONT_SIZE["2xs"],
        "fs_xs": FONT_SIZE["xs"],
        "fs_sm": FONT_SIZE["sm"],
        "px_1": SPACE[1],
        "px_2": SPACE[2],
    }


def _base_and_nav_qss(p):
    """窗口底色、滚动区、卡片容器与说明按钮。"""
    return (
        "QDialog#SettingsWindow {"
        "  background: %(window)s; color: %(fg)s;"
        "  font-family: %(font)s; font-size: %(fs_xs)dpx;"
        "}"
        "QDialog#SettingsWindow QLabel { color: %(fg)s; background: transparent; }"
        "QDialog#SettingsWindow QScrollArea {"
        "  background: transparent; border: none;"
        "}"
        "QWidget#SettingsPageInner, QWidget#SettingsNavBody { background: transparent; }"
        "QFrame#SettingsCard {"
        "  background: %(card)s; border: 1px solid %(border)s;"
        "  border-radius: %(r_xl)dpx;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingsSectionTitle {"
        "  color: %(fg)s; font-size: %(fs_sm)dpx; font-weight: 600;"
        "  padding: 10px 4px 2px 4px;"
        "}"
        "QDialog#SettingsWindow QPushButton#SettingsCardHeader {"
        "  background: transparent; border: none; border-radius: %(r_md)dpx;"
        "  color: %(fg)s; font-size: %(fs_sm)dpx; font-weight: 600;"
        "  text-align: left; padding: 8px 8px 6px 6px;"
        "}"
        "QDialog#SettingsWindow QPushButton#SettingsCardHeader:hover {"
        "  background: %(focus_bg)s;"
        "}"
        "QFrame#SettingsSep, QFrame#SettingsFooterSep {"
        "  background: %(border)s; border: none; max-height: 1px; min-height: 1px;"
        "}"
        "QDialog#SettingsWindow QPushButton#DialogInfoBtn {"
        "  background: %(focus_bg)s; color: %(sub)s;"
        "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
        "  font-size: %(fs_xs)dpx; font-weight: 700; padding: 0 0 1px 0;"
        "  font-family: 'Segoe UI', 'Microsoft YaHei UI';"
        "}"
        "QDialog#SettingsWindow QPushButton#DialogInfoBtn:hover {"
        "  background: %(accent)s; color: %(accent_fg)s; border-color: %(accent)s;"
        "}"
        "QDialog#SettingsWindow QPushButton#DialogInfoBtn:pressed {"
        "  background: %(accent_hover)s; border-color: %(accent_hover)s;"
        "}"
    ) % p


def _nav_panel_qss(p):
    """左侧分组导航面板、搜索框与分组条目样式。"""
    return (
        "QFrame#SettingsNavPanel {"
        "  background: %(card)s; border: 1px solid %(border)s;"
        "  border-radius: %(r_xl)dpx;"
        "}"
        "QDialog#SettingsWindow QLineEdit#SettingsNavSearch {"
        "  background: %(window)s; color: %(fg)s;"
        "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
        "  padding: 5px 9px; font-size: %(fs_xs)dpx;"
        "}"
        "QDialog#SettingsWindow QLineEdit#SettingsNavSearch:hover,"
        "QDialog#SettingsWindow QLineEdit#SettingsNavSearch:focus {"
        "  background: %(input_bg)s; border-color: %(accent)s;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingsNavGroup {"
        "  color: %(sub)s; font-size: %(fs_2xs)dpx; font-weight: 600;"
        "  padding: 2px 10px 3px 10px;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingsNavEmpty {"
        "  color: %(sub)s; font-size: %(fs_xs)dpx; padding: 18px 8px;"
        "}"
        "QDialog#SettingsWindow QPushButton#SettingsNavItem {"
        "  background: transparent; color: %(fg)s;"
        "  border: none; border-left: 3px solid transparent;"
        "  border-radius: %(r_lg)dpx; padding: 7px 10px;"
        "  text-align: left; font-size: %(fs_sm)dpx; font-weight: 400;"
        "}"
        "QDialog#SettingsWindow QPushButton#SettingsNavItem:hover {"
        "  background: %(focus_bg)s; color: %(fg)s; border: none;"
        "  border-left: 3px solid transparent;"
        "}"
        "QDialog#SettingsWindow QPushButton#SettingsNavItem:checked {"
        "  background: %(sidebar_sel)s; color: %(accent)s;"
        "  border: none; border-left: 3px solid %(accent)s; font-weight: 600;"
        "}"
        "QDialog#SettingsWindow QPushButton#SettingsNavItem:checked:hover {"
        "  background: %(sidebar_sel)s; color: %(accent)s;"
        "  border: none; border-left: 3px solid %(accent)s;"
        "}"
        "QDialog#SettingsWindow QListWidget#SettingsNav {"
        "  background: %(input_bg)s; color: %(fg)s;"
        "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
        "  padding: 4px; outline: none;"
        "}"
        "QDialog#SettingsWindow QListWidget#SettingsNav::item {"
        "  padding: 6px 10px; margin: 1px 0; border-radius: %(r_md)dpx; color: %(fg)s;"
        "}"
        "QDialog#SettingsWindow QListWidget#SettingsNav::item:hover {"
        "  background: %(focus_bg)s;"
        "}"
        "QDialog#SettingsWindow QListWidget#SettingsNav::item:selected {"
        "  background: %(sidebar_sel)s; color: %(accent)s; font-weight: 600;"
        "}"
    ) % p


def _inputs_qss(p):
    """输入框、下拉框与数字框样式。"""
    return (
        "QDialog#SettingsWindow QLineEdit,"
        "QDialog#SettingsWindow QTextEdit,"
        "QDialog#SettingsWindow QPlainTextEdit {"
        "  background: %(input_bg)s; color: %(fg)s;"
        "  border: 1px solid %(input_border)s; border-radius: %(r_lg)dpx;"
        "  padding: 5px 10px; selection-background-color: %(accent)s;"
        "  selection-color: %(accent_fg)s;"
        "}"
        "QDialog#SettingsWindow QLineEdit:hover,"
        "QDialog#SettingsWindow QTextEdit:hover,"
        "QDialog#SettingsWindow QPlainTextEdit:hover {"
        "  border-color: %(accent)s;"
        "}"
        "QDialog#SettingsWindow QLineEdit:focus,"
        "QDialog#SettingsWindow QTextEdit:focus,"
        "QDialog#SettingsWindow QPlainTextEdit:focus {"
        "  border: 1px solid %(accent)s; background: %(card)s;"
        "}"
        "QDialog#SettingsWindow QLineEdit:disabled,"
        "QDialog#SettingsWindow QTextEdit:disabled {"
        "  background: %(bg_disabled)s; color: %(fg_disabled)s;"
        "}"
        "QDialog#SettingsWindow QComboBox {"
        "  background: %(input_bg)s; color: %(fg)s;"
        "  border: 1px solid %(input_border)s; border-radius: %(r_lg)dpx;"
        "  padding: 5px 10px;"
        "}"
        "QDialog#SettingsWindow QComboBox:hover,"
        "QDialog#SettingsWindow QComboBox:focus {"
        "  border-color: %(accent)s;"
        "}"
        "QDialog#SettingsWindow QComboBox::drop-down {"
        "  border: none; width: 22px;"
        "}"
        "QDialog#SettingsWindow QComboBox QAbstractItemView {"
        "  background: %(card)s; color: %(fg)s;"
        "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
        "  selection-background-color: %(sidebar_sel)s;"
        "  selection-color: %(accent)s; padding: 4px; outline: none;"
        "}"
        "QDialog#SettingsWindow QSpinBox,"
        "QDialog#SettingsWindow QDoubleSpinBox {"
        "  min-height: 28px; padding: 2px 6px;"
        "  border: 1px solid %(input_border)s; border-radius: %(r_lg)dpx;"
        "  background: %(input_bg)s; color: %(fg)s;"
        "}"
        "QDialog#SettingsWindow QSpinBox:hover,"
        "QDialog#SettingsWindow QDoubleSpinBox:hover,"
        "QDialog#SettingsWindow QSpinBox:focus,"
        "QDialog#SettingsWindow QDoubleSpinBox:focus {"
        "  border-color: %(accent)s;"
        "}"
    ) % p


def _buttons_and_checks_qss(p):
    """复选框与主/次/危险按钮分级样式。"""
    return (
        "QDialog#SettingsWindow QCheckBox {"
        "  spacing: 8px; color: %(fg)s; background: transparent;"
        "  padding: 2px 0;"
        "}"
        "QDialog#SettingsWindow QCheckBox:disabled {"
        "  color: %(fg_disabled)s;"
        "}"
        "QDialog#SettingsWindow QFrame#SettingToggleRow,"
        "QDialog#SettingsWindow QFrame#SettingControlRow {"
        "  background: transparent; border: none; border-radius: %(r_lg)dpx;"
        "  padding: 2px 6px;"
        "}"
        "QDialog#SettingsWindow QFrame#SettingToggleRow:hover,"
        "QDialog#SettingsWindow QFrame#SettingControlRow:hover {"
        "  background: %(focus_bg)s;"
        "}"
        "QDialog#SettingsWindow QFrame#SettingToggleRow[subItem=\"true\"],"
        "QDialog#SettingsWindow QFrame#SettingControlRow[subItem=\"true\"] {"
        "  margin-left: 10px; border-left: 2px solid %(border)s;"
        "  border-top-left-radius: 2px; border-bottom-left-radius: 2px;"
        "}"
        "QDialog#SettingsWindow QFrame#SettingRowSep {"
        "  background: %(border)s; border: none; max-height: 1px; min-height: 1px;"
        "  margin: 0 6px;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingRowTitle {"
        "  color: %(fg)s; font-size: %(fs_sm)dpx; font-weight: 500;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingRowDesc {"
        "  color: %(sub)s; font-size: %(fs_2xs)dpx;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingNoteBadge {"
        "  background: %(focus_bg)s; color: %(accent)s;"
        "  border-radius: %(r_sm)dpx; padding: 1px 6px;"
        "  font-size: %(fs_2xs)dpx; font-weight: 500;"
        "}"
        "QDialog#SettingsWindow QPushButton#ValuePillBtn {"
        "  background: %(window)s; color: %(fg)s;"
        "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
        "  padding: 2px 10px; font-size: %(fs_xs)dpx; font-weight: 500;"
        "}"
        "QDialog#SettingsWindow QPushButton#ValuePillBtn:hover {"
        "  background: %(focus_bg)s; border-color: %(accent)s; color: %(accent)s;"
        "}"
        "QDialog#SettingsWindow QLineEdit#ValuePillEdit {"
        "  background: %(input_bg)s; color: %(fg)s;"
        "  border: 1px solid %(accent)s; border-radius: %(r_lg)dpx;"
        "  padding: 2px 8px; font-size: %(fs_xs)dpx;"
        "}"
        "QDialog#SettingsWindow QPushButton {"
        "  background: %(btn_bg)s; color: %(btn_fg)s;"
        "  border: 1px solid %(btn_border)s; border-radius: %(r_lg)dpx;"
        "  padding: 4px 12px;"
        "}"
        "QDialog#SettingsWindow QPushButton:hover {"
        "  background: %(focus_bg)s; border-color: %(accent)s; color: %(accent)s;"
        "}"
        "QDialog#SettingsWindow QPushButton:pressed {"
        "  background: %(sidebar_sel)s;"
        "}"
        "QDialog#SettingsWindow QPushButton:disabled {"
        "  background: %(bg_disabled)s; color: %(fg_disabled)s; border-color: %(border)s;"
        "}"
        "QDialog#SettingsWindow QPushButton[btnRole=\"primary\"] {"
        "  background: %(accent)s; color: %(accent_fg)s; border-color: %(accent)s;"
        "  font-weight: 600;"
        "}"
        "QDialog#SettingsWindow QPushButton[btnRole=\"primary\"]:hover {"
        "  background: %(accent_hover)s; border-color: %(accent_hover)s; color: %(accent_fg)s;"
        "}"
        "QDialog#SettingsWindow QPushButton[btnRole=\"danger\"] {"
        "  background: transparent; color: %(danger_fg)s; border-color: %(border)s;"
        "}"
        "QDialog#SettingsWindow QPushButton[btnRole=\"danger\"]:hover {"
        "  background: %(danger_hover_bg)s; border-color: %(danger_fg)s; color: %(danger_fg)s;"
        "}"
    ) % p


def _controls_and_footer_qss(p):
    """滑块、标签页、细滚动条、底部保存提示胶囊与 ToolTip。"""
    return (
        "QSlider::groove:horizontal {"
        "  height: 6px; background: %(border)s; border-radius: 3px;"
        "}"
        "QSlider::sub-page:horizontal {"
        "  background: %(accent)s; border-radius: 3px;"
        "}"
        "QSlider::handle:horizontal {"
        "  background: %(card)s; border: 2px solid %(accent)s;"
        "  width: 16px; height: 16px; margin: -5px 0; border-radius: 8px;"
        "}"
        "QSlider::handle:horizontal:hover { background: %(accent)s; }"
        "QSlider::handle:horizontal:pressed {"
        "  background: %(accent_hover)s; border-color: %(accent_hover)s;"
        "}"
        "QSlider::groove:horizontal:disabled { background: %(bg_disabled)s; }"
        "QSlider::sub-page:horizontal:disabled { background: %(fg_disabled)s; }"
        "QSlider::handle:horizontal:disabled {"
        "  background: %(bg_disabled)s; border-color: %(border)s;"
        "}"
        "QDialog#SettingsWindow QTabWidget::pane {"
        "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
        "  background: %(card)s; top: -1px; padding: 6px;"
        "}"
        "QDialog#SettingsWindow QTabBar::tab {"
        "  background: transparent; color: %(sub)s;"
        "  border: none; border-bottom: 2px solid transparent;"
        "  padding: 7px 14px; margin-right: 4px; font-weight: 500;"
        "}"
        "QDialog#SettingsWindow QTabBar::tab:hover { color: %(fg)s; }"
        "QDialog#SettingsWindow QTabBar::tab:selected {"
        "  color: %(accent)s; border-bottom: 2px solid %(accent)s; font-weight: 600;"
        "}"
        "QDialog#SettingsWindow QScrollBar:vertical {"
        "  background: transparent; width: 8px; margin: 2px 1px;"
        "}"
        "QDialog#SettingsWindow QScrollBar::handle:vertical {"
        "  background: %(scroll)s; border-radius: 4px; min-height: 28px;"
        "}"
        "QDialog#SettingsWindow QScrollBar::handle:vertical:hover { background: %(scroll_hover)s; }"
        "QDialog#SettingsWindow QScrollBar::handle:vertical:pressed { background: %(scroll_pressed)s; }"
        "QDialog#SettingsWindow QScrollBar::add-line:vertical,"
        "QDialog#SettingsWindow QScrollBar::sub-line:vertical,"
        "QDialog#SettingsWindow QScrollBar::add-page:vertical,"
        "QDialog#SettingsWindow QScrollBar::sub-page:vertical { background: none; height: 0; }"
        "QDialog#SettingsWindow QScrollBar:horizontal {"
        "  background: transparent; height: 8px; margin: 1px 2px;"
        "}"
        "QDialog#SettingsWindow QScrollBar::handle:horizontal {"
        "  background: %(scroll)s; border-radius: 4px; min-width: 28px;"
        "}"
        "QDialog#SettingsWindow QScrollBar::handle:horizontal:hover { background: %(scroll_hover)s; }"
        "QDialog#SettingsWindow QScrollBar::add-line:horizontal,"
        "QDialog#SettingsWindow QScrollBar::sub-line:horizontal,"
        "QDialog#SettingsWindow QScrollBar::add-page:horizontal,"
        "QDialog#SettingsWindow QScrollBar::sub-page:horizontal { background: none; width: 0; }"
        "QDialog#SettingsWindow QLabel#SettingsSaveHint {"
        "  font-size: %(fs_xs)dpx; padding: 4px 10px; border-radius: %(r_md)dpx;"
        "  background: transparent; color: %(sub)s;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingsSaveHint[saveState=\"ok\"] {"
        "  background: %(ok_bg)s; color: %(ok_fg)s; border: 1px solid %(ok_border)s;"
        "}"
        "QDialog#SettingsWindow QLabel#SettingsSaveHint[saveState=\"error\"] {"
        "  background: %(err_bg)s; color: %(err_fg)s; border: 1px solid %(err_border)s;"
        "}"
        "QToolTip {"
        "  background: %(card)s; color: %(fg)s;"
        "  border: 1px solid %(border)s; border-radius: %(r_md)dpx;"
        "  padding: 5px 8px; font-size: %(fs_2xs)dpx;"
        "}"
    ) % p


def settings_qss(t):
    """组装设置窗口完整 QSS。"""
    p = _tokens(t)
    return "\n".join((
        _base_and_nav_qss(p),
        _nav_panel_qss(p),
        _inputs_qss(p),
        _buttons_and_checks_qss(p),
        _controls_and_footer_qss(p),
    ))
