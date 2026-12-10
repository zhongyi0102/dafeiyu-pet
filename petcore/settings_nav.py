# -*- coding: utf-8 -*-
"""settings_nav.py — 设置窗口左侧分组导航与关键词搜索面板。

将 14 个设置页按逻辑分为 4 组，提供顶部搜索框实时过滤，
并通过 current_key_changed 信号与 SettingsWindow 双向同步，
不改变 SettingsWindow.PAGES 顺序与隐藏 QListWidget 索引兼容性。
"""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from petcore.consts import _CHAT_THEME
from petcore.nav_icons import make_nav_icon

# 逻辑分组顺序（覆盖 SettingsWindow.PAGES 全部 14 页）
NAV_GROUPS = (
    ("桌宠与外观", ("features", "pet", "motion", "island")),
    ("AI 与互动", ("chat", "vision", "proactive", "voice", "partner")),
    ("提醒与感知", ("reminder", "context", "local_ocr")),
    ("系统与数据", ("general", "data")),
)

# 常用搜索关键词（小写匹配，提升搜功能直达对应页的命中率）
PAGE_KEYWORDS = {
    "features": "开关 启用 禁用 实时生成 功能 总开关",
    "pet": "宠物 形象 换装 缩放 透明 置顶 多宠 皮肤 尺寸",
    "motion": "物理 动画 拖拽 反弹 重力 帧率 动作 速度 贴边",
    "island": "灵动岛 边缘 音乐 歌词 悬浮 通知",
    "chat": "聊天 对话 模型 api key 人设 提示词 风格 温度 流式 llm",
    "vision": "视觉 看屏 识图 截图 多模态 key 模型 画面",
    "proactive": "主动 搭话 发呆 看屏 频率 冷却 时间段 静默 隐私",
    "voice": "语音 音色 翻唱 tts rvc 播报 离线 合成 语速",
    "partner": "伙伴 好友 互动 陪伴 关系",
    "reminder": "提醒 喝水 久坐 护眼 闹钟 待办 日程 定时",
    "context": "上下文 感知 窗口 前台 应用 记忆 情绪",
    "local_ocr": "本地 取字 ocr f2 框选 识别 截图 文字",
    "general": "通用 生日 城市 天气 开机 自启 更新 检查 诊断 健康",
    "data": "数据 导入 导出 备份 清理 缓存 日志 记忆 重置",
}


class SettingsNavPanel(QFrame):
    """带搜索框与逻辑分组的左侧导航栏。"""

    page_selected = Signal(str)

    def __init__(self, pages, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsNavPanel")
        self.setFixedWidth(188)
        self._labels = dict(pages)
        self._page_order = [k for k, _ in pages]
        self._buttons = {}
        self._group_widgets = []
        self._active_key = ""
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 10, 8, 8)
        root.setSpacing(8)

        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("SettingsNavSearch")
        self.search_edit.setPlaceholderText("搜索设置…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        self.search_edit.returnPressed.connect(self._activate_first_visible)
        root.addWidget(self.search_edit)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("SettingsNavScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)

        body = QWidget()
        body.setObjectName("SettingsNavBody")
        blay = QVBoxLayout(body)
        blay.setContentsMargins(0, 2, 2, 4)
        blay.setSpacing(4)

        grouped = set()
        for idx, (group_title, keys) in enumerate(NAV_GROUPS):
            valid_keys = [k for k in keys if k in self._labels]
            if not valid_keys:
                continue
            grouped.update(valid_keys)
            self._add_group(blay, group_title, valid_keys, first=(idx == 0))

        # 兜底：若未来新增页面未写入 NAV_GROUPS，自动放入「其他」组
        extra = [k for k in self._page_order if k not in grouped]
        if extra:
            self._add_group(blay, "其他", extra, first=(len(self._group_widgets) == 0))

        self._empty_lab = QLabel("未找到匹配设置")
        self._empty_lab.setObjectName("SettingsNavEmpty")
        self._empty_lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_lab.hide()
        blay.addWidget(self._empty_lab)
        blay.addStretch(1)

        self._scroll.setWidget(body)
        root.addWidget(self._scroll, 1)

    def _add_group(self, parent_lay, title, keys, first=False):
        box = QWidget()
        glay = QVBoxLayout(box)
        glay.setContentsMargins(0, 0 if first else 8, 0, 2)
        glay.setSpacing(2)

        hdr = QLabel(title)
        hdr.setObjectName("SettingsNavGroup")
        glay.addWidget(hdr)

        btns = []
        t = _CHAT_THEME or {}
        norm_c = t.get("sub", "#6c7486")
        act_c = t.get("accent", "#5686fe")
        for key in keys:
            label = self._labels[key]
            btn = QPushButton("  " + label)
            btn.setObjectName("SettingsNavItem")
            btn.setIcon(make_nav_icon(key, norm_c, act_c, px=15))
            btn.setIconSize(QSize(15, 15))
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("pageKey", key)
            btn.clicked.connect(lambda _checked=False, k=key: self.page_selected.emit(k))
            glay.addWidget(btn)
            self._buttons[key] = btn
            btns.append((key, btn))

        parent_lay.addWidget(box)
        self._group_widgets.append((box, btns))

    def set_active_key(self, key):
        """同步高亮当前激活页面并确保其在滚动区可见。"""
        self._active_key = key or ""
        for k, btn in self._buttons.items():
            btn.setChecked(k == self._active_key)
        active_btn = self._buttons.get(self._active_key)
        if active_btn is not None and active_btn.isVisible():
            self._scroll.ensureWidgetVisible(active_btn, 0, 16)

    def _matches(self, key, query):
        if not query:
            return True
        hay = (self._labels.get(key, "") + " " + key + " " + PAGE_KEYWORDS.get(key, "")).lower()
        return all(tok in hay for tok in query.split())

    def _apply_filter(self, text):
        query = (text or "").strip().lower()
        any_visible = False
        for box, btns in self._group_widgets:
            group_has = False
            for key, btn in btns:
                ok = self._matches(key, query)
                btn.setVisible(ok)
                if ok:
                    group_has = True
                    any_visible = True
            box.setVisible(group_has)
        self._empty_lab.setVisible(not any_visible)

    def _activate_first_visible(self):
        """搜索框按回车时，直接跳转到首个可见匹配页。"""
        for _box, btns in self._group_widgets:
            for key, btn in btns:
                if btn.isVisible():
                    self.page_selected.emit(key)
                    return

    def clear_search(self):
        """清空搜索词并恢复全部分组显示。"""
        if self.search_edit.text():
            self.search_edit.clear()
            return True
        return False

    def refresh_icons(self):
        """主题切换时同步刷新全部侧边栏矢量图标配色。"""
        t = _CHAT_THEME or {}
        norm_c = t.get("sub", "#6c7486")
        act_c = t.get("accent", "#5686fe")
        for key, btn in self._buttons.items():
            btn.setIcon(make_nav_icon(key, norm_c, act_c, px=15))
