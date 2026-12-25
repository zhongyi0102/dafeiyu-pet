"""灵动岛独立主题；只定义颜色和样式，不参与布局或提醒调度。

三层色阶：surface（主底板）→ card（子卡片面）→ control/badge（控件/微胶囊），
配 card_border 细描边与 highlight 1px 顶部玻璃高光；surface_alpha 控制微透底板。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class IslandTheme:
    name: str
    surface: str
    control: str
    border: str
    text: str
    muted: str
    accent: str
    primary: str
    primary_text: str
    hover: str
    card: str = "#15171c"
    card_border: str = "#2a2d35"
    highlight: str = "#ffffff"
    surface_alpha: int = 240
    badge: str = "#23262e"


THEMES = {
    "obsidian": IslandTheme(
        "深邃黑曜", "#0c0d10", "#1a1c21", "#333640", "#f5f6f8", "#aeb3bf",
        "#5ee0d0", "#ff7a6b", "#140a09", "#2a2d35",
        card="#14161b", card_border="#282b33", highlight="#ffffff",
        surface_alpha=240, badge="#23262e"),
    "classic": IslandTheme(
        "经典黑", "#151517", "#242427", "#36363a", "#f3f2ef", "#b7b6b2",
        "#e8bc85", "#e8bc85", "#151517", "#36363a",
        card="#1e1e21", card_border="#323236", highlight="#ffffff",
        surface_alpha=240, badge="#2b2b2f"),
    "apricot": IslandTheme(
        "奶油杏色", "#fff8ed", "#fffdf8", "#e6d6c3", "#3b2b21", "#6d594b",
        "#a34a20", "#ffe0bd", "#3b2b21", "#f3e8d9",
        card="#fffdf8", card_border="#eadccb", highlight="#ffffff",
        surface_alpha=242, badge="#f6e7d4"),
    "mint": IslandTheme(
        "瓷白薄荷", "#f4fbf7", "#fcfefc", "#ccdcd3", "#233a31", "#486054",
        "#22694d", "#d6f1e2", "#233a31", "#e7f2eb",
        card="#fcfefc", card_border="#d6e4dc", highlight="#ffffff",
        surface_alpha=242, badge="#e3f1e9"),
    "sakura": IslandTheme(
        "柔白樱粉", "#fff6f9", "#fffcfd", "#e6cfd8", "#422d37", "#6e5360",
        "#94415f", "#f9dce6", "#422d37", "#f5e7ed",
        card="#fffcfd", card_border="#efdbe3", highlight="#ffffff",
        surface_alpha=242, badge="#f9e3eb"),
}

DEFAULT_THEME = "obsidian"


def theme_key(value):
    """旧配置保持原键；未知值和损坏字段回退默认黑曜主题，不隐式写回。"""
    return value if isinstance(value, str) and value in THEMES else DEFAULT_THEME


def _card_control_qss(theme):
    """子卡片、分段胶囊与顶栏图标按钮的样式（从主题样式表拆出，控制函数行数）。"""
    primary_hover = theme.text if theme.primary_text == theme.surface else theme.hover
    return f"""
        QFrame#IslandCard {{ background: {theme.card}; border: 1px solid {theme.card_border};
            border-radius: 14px; }}
        QFrame#IslandOverviewHero {{ background: {theme.card}; border: 1px solid {theme.card_border};
            border-radius: 14px; }}
        QFrame#IslandCard[clickable="true"]:hover {{ border: 1px solid {theme.accent};
            background: {theme.hover}; }}
        QFrame#IslandOverviewHero[clickable="true"]:hover {{ border: 1px solid {theme.accent};
            background: {theme.hover}; }}
        QFrame#IslandCard QLabel, QFrame#IslandOverviewHero QLabel {{ background: transparent; }}
        QFrame#IslandSegBar {{ background: {theme.control}; border: 1px solid {theme.card_border};
            border-radius: 14px; }}
        QPushButton {{ background: transparent; border: 1px solid {theme.border};
            border-radius: 12px; padding: 4px 12px; min-height: 22px; }}
        QPushButton:hover, QPushButton:pressed {{ background: {theme.hover}; }}
        QPushButton:focus {{ border: 1px solid {theme.accent}; }}
        QPushButton:disabled {{ color: {theme.muted}; }}
        QPushButton#IslandHeader {{ background: transparent; border: none; padding: 0; min-height: 0; }}
        QPushButton#IslandHeader:focus {{ border: 1px solid {theme.accent}; border-radius: 16px; }}
        QPushButton#IslandSegBtn {{ background: transparent; border: none; border-radius: 12px;
            padding: 4px 12px; min-height: 28px; color: {theme.muted}; font-size: 13px; }}
        QPushButton#IslandSegBtn:hover {{ color: {theme.text}; background: {theme.hover}; }}
        QPushButton#IslandSegBtn:checked {{ background: {theme.primary}; color: {theme.primary_text};
            font-weight: 600; }}
        QPushButton#IslandSegBtn:focus {{ border: 1px solid {theme.accent}; }}
        QPushButton#IslandWakeBadge {{ background: {theme.badge}; border: 1px solid {theme.card_border};
            border-radius: 14px; padding: 0; min-height: 0; font-size: 13px; }}
        QPushButton#IslandWakeBadge:hover {{ background: {theme.hover}; }}
        QPushButton#IslandWakeBadge[islandUnread="true"] {{ border-color: {theme.accent};
            color: {theme.accent}; }}
        QPushButton#IslandPinBtn {{ background: transparent; border: 1px solid {theme.card_border};
            border-radius: 14px; padding: 0; min-height: 0; font-size: 12px; }}
        QPushButton#IslandPinBtn:hover {{ background: {theme.hover}; }}
        QPushButton#IslandPinBtn:checked {{ background: {theme.primary}; color: {theme.primary_text};
            border-color: {theme.accent}; }}
        QPushButton#IslandCompactBtn {{ background: transparent; border: 1px solid {theme.card_border};
            border-radius: 14px; padding: 0; min-height: 26px; max-height: 26px; font-size: 12px; }}
        QPushButton#IslandCompactBtn:hover {{ background: {theme.hover}; border-color: {theme.accent}; }}
        QPushButton#IslandCollapseBtn {{ background: transparent; border: 1px solid {theme.card_border};
            border-radius: 14px; padding: 0; min-height: 0; font-size: 12px; }}
        QPushButton#IslandCollapseBtn:hover {{ background: {theme.hover}; border-color: {theme.accent}; }}
        QPushButton#IslandCardAction {{ background: {theme.badge}; border: 1px solid {theme.card_border};
            border-radius: 12px; padding: 0; min-height: 0; font-size: 11px; }}
        QPushButton#IslandCardAction:hover {{ background: {theme.hover}; }}
        QFrame#IslandTodoItem {{ background: {theme.control}; border: 1px solid {theme.card_border};
            border-radius: 10px; }}
        QFrame#IslandTodoItem:hover {{ background: {theme.hover}; border-color: {theme.accent}; }}
        QFrame#IslandTodoItem[selected="true"] {{ border-color: {theme.accent}; }}
        QLabel#IslandTodoTitle {{ font-size: 13px; font-weight: 600; }}
        QLabel#IslandTodoSub {{ font-size: 11px; }}
        QPushButton#IslandTodoCheck {{ background: transparent; border: 1px solid {theme.border};
            border-radius: 11px; padding: 0; min-height: 0; min-width: 0; color: {theme.muted};
            font-size: 12px; }}
        QPushButton#IslandTodoCheck:hover {{ border-color: {theme.accent}; color: {theme.accent};
            background: {theme.hover}; }}
        QLineEdit#IslandQuickAdd {{ background: {theme.control}; color: {theme.text};
            border: 1px solid {theme.card_border}; border-radius: 10px; padding: 5px 10px;
            selection-background-color: {theme.accent}; selection-color: {theme.surface}; }}
        QLineEdit#IslandQuickAdd:focus {{ border-color: {theme.accent}; background: {theme.hover}; }}
        QPushButton#IslandQuickAddBtn {{ background: {theme.primary}; color: {theme.primary_text};
            border: 1px solid {theme.accent}; border-radius: 10px; padding: 0; min-height: 0;
            font-size: 15px; font-weight: 600; }}
        QPushButton#IslandQuickAddBtn:hover, QPushButton#IslandQuickAddBtn:pressed {{
            background: {primary_hover}; border-color: {theme.accent}; }}
        QFrame#IslandHealthCard {{ background: {theme.control}; border: 1px solid {theme.card_border};
            border-radius: 10px; }}
        QLabel#IslandHealthIcon {{ font-size: 15px; }}
        QLabel#IslandHealthInterval {{ color: {theme.muted}; background: {theme.badge};
            border-radius: 8px; padding: 1px 6px; font-size: 11px; }}
        QPushButton#IslandHealthCheckin {{ background: {theme.badge}; border: 1px solid {theme.card_border};
            border-radius: 10px; padding: 0 8px; min-height: 0; font-size: 11px; }}
        QPushButton#IslandHealthCheckin:hover {{ background: {theme.hover};
            border-color: {theme.accent}; color: {theme.accent}; }}
        QProgressBar#IslandHealthProgress {{ background: {theme.border}; border: none; border-radius: 2px; }}
        QProgressBar#IslandHealthProgress::chunk {{ background: {theme.accent}; border-radius: 2px; }}
        QPushButton#IslandFoliaCtrl {{ background: {theme.badge}; border: 1px solid {theme.card_border};
            border-radius: 12px; padding: 2px 12px; min-height: 24px; }}
        QPushButton#IslandFoliaCtrl:hover {{ background: {theme.hover}; border-color: {theme.accent};
            color: {theme.accent}; }}
        QPushButton#IslandFoliaCtrl:pressed {{ background: {theme.control}; }}
    """


def theme_stylesheet(theme, font_family):
    """始终返回100%尺寸基准，主题切换不叠加已有缩放。"""
    primary_hover = theme.text if theme.primary_text == theme.surface else theme.hover
    return f"""
        QWidget {{ color: {theme.text}; font-family: '{font_family}'; font-size: 13px; }}
        QLabel {{ background: transparent; }}
        QLabel[islandTone="muted"] {{ color: {theme.muted}; }}
        QLabel[islandTone="accent"] {{ color: {theme.accent}; }}
        QLabel[islandTone="primary"] {{ color: {theme.text}; }}
        QLabel[islandSmall="true"] {{ font-size: 12px; }}
        QLabel[islandEmphasis="true"] {{ font-weight: 600; }}
        QLabel#IslandHealthPrimary {{ font-size: 15px; }}
        QLabel#IslandWeatherCity {{ font-size: 17px; font-weight: 600; }}
        QLabel#IslandReading {{ font-size: 32px; font-weight: 600; }}
        QLabel#IslandBluetoothName {{ font-size: 15px; font-weight: 600; }}
        QLabel#IslandBluetoothBattery {{ font-size: 24px; font-weight: 600; }}
        QLabel#IslandBluetoothBattery[islandUnknown="true"] {{
            color: {theme.muted}; font-size: 12px; font-weight: 400; }}
        QLabel#IslandBluetoothBattery[islandLowBattery="true"] {{ color: {theme.accent}; }}
        QLabel#IslandForecastRange {{ font-size: 15px; font-weight: 600; }}
        QLabel#IslandCardHeading {{ color: {theme.muted}; font-size: 11px; font-weight: 600; }}
        QLabel#IslandOverviewTitle {{ font-size: 14px; font-weight: 600; }}
        QLabel#IslandOverviewSub {{ color: {theme.muted}; font-size: 12px; }}
        QFrame#IslandDivider {{ background: {theme.border}; border: none;
            min-height: 1px; max-height: 1px; }}
        {_card_control_qss(theme)}
        QPushButton#IslandTodoAdd {{ background: {theme.primary}; color: {theme.primary_text};
            border-color: {theme.accent}; font-weight: 600; }}
        QPushButton#IslandTodoAdd:hover, QPushButton#IslandTodoAdd:pressed {{
            background: {primary_hover}; border-color: {theme.accent}; }}
        QPushButton#IslandTodoAdd:focus {{ border: 1px dashed {theme.text}; }}
        QTabWidget::pane {{ border: none; top: 0; }}
        QTabBar {{ background: transparent; }}
        QTabBar::tab {{ background: {theme.control}; color: {theme.muted}; padding: 5px 12px;
            margin: 0 3px 4px 0; border: 1px solid {theme.border}; border-radius: 13px; }}
        QTabBar::tab:hover {{ color: {theme.text}; }}
        QTabBar::tab:selected {{ background: {theme.primary}; color: {theme.primary_text};
            border-color: {theme.primary}; font-weight: 600; }}
        QTabBar::tab:focus {{ border: 1px solid {theme.accent}; }}
        QTableWidget {{ background: transparent; alternate-background-color: transparent;
            gridline-color: {theme.border}; border: none; }}
        QTableWidget::item {{ border: none; padding: 4px; }}
        QTableWidget#IslandTodoPreview {{ background: transparent; border: none;
            selection-background-color: {theme.hover}; selection-color: {theme.text}; }}
        QTableWidget#IslandTodoPreview:focus {{ border: 1px solid {theme.accent}; }}
        QTableWidget#IslandTodoPreview QHeaderView::section {{
            background: {theme.card}; color: {theme.muted}; border: none;
            border-bottom: 1px solid {theme.card_border}; padding: 8px; font-weight: 600; }}
        QTableWidget#IslandTodoPreview QTableCornerButton::section {{
            background: {theme.card}; border: none; }}
        QListWidget {{ background: {theme.control}; color: {theme.text};
            border: 1px solid {theme.card_border}; border-radius: 10px; padding: 2px; }}
        QListWidget::item {{ padding: 3px 4px; border-radius: 6px; }}
        QListWidget::item:hover {{ background: {theme.hover}; }}
        QListWidget::item:selected {{ background: {theme.primary}; color: {theme.primary_text}; }}
        QSlider::groove:horizontal {{ height: 4px; background: {theme.border}; border-radius: 2px; }}
        QSlider::sub-page:horizontal {{ background: {theme.accent}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ width: 12px; margin: -4px 0; border-radius: 6px;
            background: {theme.accent}; }}
        QProgressBar {{ background: {theme.border}; border: none; border-radius: 2px; }}
        QProgressBar::chunk {{ background: {theme.accent}; border-radius: 2px; }}
        QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 6px; margin: 0; }}
        QScrollBar::handle {{ background: {theme.border}; border-radius: 3px; min-height: 24px; min-width: 24px; }}
        QScrollBar::handle:hover {{ background: {theme.muted}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        QToolTip {{ color: {theme.text}; background: {theme.control}; border: 1px solid {theme.border}; }}
    """
