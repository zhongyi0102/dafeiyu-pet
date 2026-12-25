"""灵动岛独立主题；只定义颜色和样式，不参与布局或提醒调度。"""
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


THEMES = {
    "obsidian": IslandTheme("深邃黑曜", "#0c0d10", "#1a1c21", "#3a3d46",
                            "#f5f6f8", "#aeb3bf", "#5ee0d0", "#ff7a6b", "#140a09", "#2a2d35"),
    "classic": IslandTheme("经典黑", "#151517", "#242427", "#36363a",
                           "#f3f2ef", "#b7b6b2", "#e8bc85", "#e8bc85", "#151517", "#36363a"),
    "apricot": IslandTheme("奶油杏色", "#fff8ed", "#fffdf8", "#e6d6c3",
                           "#3b2b21", "#746052", "#a34a20", "#ffe0bd", "#3b2b21", "#f3e8d9"),
    "mint": IslandTheme("瓷白薄荷", "#f4fbf7", "#fcfefc", "#ccdcd3",
                        "#233a31", "#526a5e", "#22694d", "#d6f1e2", "#233a31", "#e7f2eb"),
    "sakura": IslandTheme("柔白樱粉", "#fff6f9", "#fffcfd", "#e6cfd8",
                          "#422d37", "#765c69", "#94415f", "#f9dce6", "#422d37", "#f5e7ed"),
}

DEFAULT_THEME = "obsidian"


def theme_key(value):
    """旧配置保持原键；未知值和损坏字段回退默认黑曜主题，不隐式写回。"""
    return value if isinstance(value, str) and value in THEMES else DEFAULT_THEME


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
        QLabel#IslandForecastRange {{ font-size: 15px; font-weight: 600; }}
        QFrame#IslandDivider {{ background: {theme.border}; border: none;
            min-height: 1px; max-height: 1px; }}
        QPushButton {{ background: transparent; border: 1px solid {theme.border};
            border-radius: 12px; padding: 4px 12px; min-height: 22px; }}
        QPushButton:hover, QPushButton:pressed {{ background: {theme.hover}; }}
        QPushButton:focus {{ border: 1px solid {theme.accent}; }}
        QPushButton:disabled {{ color: {theme.muted}; }}
        QPushButton#IslandHeader {{ background: transparent; border: none; padding: 0; min-height: 0; }}
        QPushButton#IslandHeader:focus {{ border: 1px solid {theme.accent}; border-radius: 16px; }}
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
            background: {theme.surface}; color: {theme.muted}; border: none;
            border-bottom: 1px solid {theme.border}; padding: 8px; font-weight: 600; }}
        QTableWidget#IslandTodoPreview QTableCornerButton::section {{
            background: {theme.surface}; border: none; }}
        QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 6px; margin: 0; }}
        QScrollBar::handle {{ background: {theme.border}; border-radius: 3px; min-height: 24px; min-width: 24px; }}
        QScrollBar::handle:hover {{ background: {theme.muted}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        QToolTip {{ color: {theme.text}; background: {theme.control}; border: 1px solid {theme.border}; }}
    """
