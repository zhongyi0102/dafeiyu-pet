# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 统一设置窗口（10 个分页）。

从 桌宠.py 拆分（第 23 批重构）。依赖 petcore.consts，
通过 `self.app`（PetApp）访问应用级功能。
"""
import datetime
import copy
import json
import logging
import math
import os
import random
import re
import sys
import io
import time

from PySide6.QtCore import (Qt, QTimer, QPoint, QPointF, QRectF, QThread, Signal,
                            QEvent, QObject, QBuffer, QIODevice)
from PySide6.QtGui import (QPainter, QPixmap, QFont, QColor, QIcon, QFontMetrics,
                           QPolygonF, QPalette, QPainterPath, QPen, QImage,
                           QRadialGradient, QCursor, QLinearGradient, QBrush)
from PySide6.QtWidgets import (QApplication, QWidget, QMenu, QSystemTrayIcon,
                               QMessageBox, QInputDialog, QLineEdit, QVBoxLayout,
                               QHBoxLayout, QPushButton, QFrame, QDialog, QToolButton,
                               QLabel, QScrollArea, QTextEdit, QListWidget,
                               QListWidgetItem, QSizePolicy, QComboBox, QCheckBox,
                               QSlider, QSpinBox, QDoubleSpinBox, QStackedWidget,
                               QAbstractItemView, QFormLayout, QTabWidget, QGridLayout, QLayout,
                               QDialogButtonBox)

from petcore.consts import *          # noqa: F401,F403
from petcore.form_layout import form_sizing_qss
import petcore.proactive_screen as PS   # noqa: F401  主动看屏配置（设置页要用）
import petcore.vision_services as VS    # noqa: F401  多服务多 Key（设置页要用）
import petcore.llm_services as LS       # noqa: F401  通用多服务（聊天侧要用）
from petcore import ui_style
from petcore.consts import (log, LOG, APP_DIR, BUNDLE_DIR, SPRITE_DIR,   # noqa: F401
                            CONFIG_PATH, CHAT_PATH, MEMORY_PATH, LOG_PATH,
                            _FRAME_CACHE, _CHAT_THEME, _CHAT_CODE_RE,
                            _LENGTH_LINE_RE, _RECT, _LOG_READY,
                            _coerce_pet, _default_features,
                            _default_pet, _default_remind_extras,
                            _default_reminders, _default_usage,
                            _excepthook, _html_escape_text, _is_number,
                            _merge_remind_extras, _migrate_legacy_features,
                            _setup_logging, _thread_excepthook, _valid_hhmm)

class _VisionBus(QObject):
    """视觉识别 → UI 的跨线程信号总线。

    worker 线程只 emit；Qt 自动把这些调用排队到主线程执行，
    因此不依赖「该线程有自己的事件循环」（QTimer.singleShot 就会失效）。
    """
    base_found = Signal(str, str, object)      # base, provider, stale
    model_found = Signal(str, object)          # model, stale
    progress = Signal(int, object)             # 候选数, stale
    test_done = Signal(object, bool, str, str, list, object)   # stale,ok,err,base,found,total
    real_done = Signal(object, bool, str, str, int, int, object, str, object, object)
    # real_done: stale, ok, err, text, used, mt, finish, reason

    def __init__(self, win):
        super().__init__(win)
        self.win = win


class _ChatBus(QObject):
    """聊天 Key 识别 → UI 的跨线程信号总线（与 _VisionBus 同构）。"""
    base_found = Signal(str, str, object)      # base, provider, stale
    model_found = Signal(str, object)          # model, stale
    progress = Signal(int, object)             # 候选数, stale
    test_done = Signal(object, bool, str, str, list, object)  # stale,ok,err,base,found,total

    def __init__(self, win):
        super().__init__(win)
        self.win = win


class CollapsibleSection(QWidget):
    """可收缩区块：标题行（箭头 + 标题 + 状态小字）+ 内容区。

    行为：
      - 点击标题行切换展开/收起，箭头 ▾ / ▸
      - 收起只隐藏内容，不影响内部控件的读写
      - 状态小字由外部通过 set_state() 更新
      - 展开状态可持久化（由外部读写配置）

    样式（P1-4）：颜色取自 _CHAT_THEME，支持 Light / Dark；
    间距/圆角/字号取自 P0 Primitive Tokens（SPACE / RADIUS / FONT_SIZE）。
    """

    toggled = Signal(bool)   # True=展开

    def __init__(self, title, parent=None, expanded=True, state_key=None,
                 app=None):
        super().__init__(parent)
        # 状态持久化：给了 state_key 就自己读写 cfg["ui_sections"]
        self._state_key = state_key
        self._app = app
        if state_key and app is not None:
            try:
                saved = (app.cfg.get("ui_sections") or {}).get(state_key)
                if isinstance(saved, bool):
                    expanded = saved
            except Exception:
                pass
        self._expanded = bool(expanded)
        self._title_text = title
        self._state_text = ""
        # 默认状态色 = 主题的次要文字色（不再硬编码 #8a8f9c）
        self._state_color = self._theme_color("sub", "#8a8f9c")
        self._summary_text = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- 标题行（整行可点）----
        self._header = QPushButton()
        self._header.setObjectName("SectionHeader")
        self._header.setCheckable(False)
        self._header.setCursor(Qt.CursorShape.PointingHandCursor)
        self._header.clicked.connect(self.toggle)
        self._header.setToolTip("点击展开 / 收起")
        # 悬停高亮用 objectName 伪类，避免每次 hover 改样式字符串
        self._apply_header_qss()

        hrow = QHBoxLayout(self._header)
        hrow.setContentsMargins(SPACE[0.5], 0, SPACE[2], 0)
        hrow.setSpacing(SPACE[1] + SPACE[0.5])   # 4+2=6，与原值一致
        self._arrow = QLabel("▾")
        self._arrow.setFixedWidth(SPACE[3])
        hrow.addWidget(self._arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        self._title_lab = QLabel(title)
        f = QFont()
        f.setPixelSize(FONT_SIZE["xs"])
        f.setBold(True)
        self._title_lab.setFont(f)
        hrow.addWidget(self._title_lab, 0, Qt.AlignmentFlag.AlignVCenter)
        hrow.addStretch(1)
        self._state_lab = QLabel("")
        hrow.addWidget(self._state_lab, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(self._header)

        # ---- 内容区（外部往里 addWidget）----
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(SPACE[1] + SPACE[0.5])  # 4+2=6，与原值一致
        outer.addWidget(self.body)

        self._apply_visibility()

    # ---------- 主题 ----------
    @staticmethod
    def _theme():
        """取当前主题字典；settings 通过 consts 的 * 导入拿到 _CHAT_THEME。"""
        try:
            return _CHAT_THEME or {}
        except Exception:
            return {}

    def _theme_color(self, key, fallback):
        """从主题取色，缺键回落。"""
        try:
            return self._theme().get(key, fallback)
        except Exception:
            return fallback

    def _apply_header_qss(self):
        """标题行 QSS：透明底 + 圆角 + hover / pressed 反馈。"""
        fg = self._theme_color("fg", "#2c3040")
        focus_bg = self._theme_color("focus_bg", "#eef0fd")
        border = self._theme_color("border", "#e4e7ef")
        r = RADIUS["md"]
        px_y = SPACE[1] + SPACE[0.5]   # 4+2=6，与原 padding 一致
        px_x = SPACE[0.5]
        fs = FONT_SIZE["sm"]
        self._header.setStyleSheet(
            "QPushButton#SectionHeader {"
            "  border:none; background:transparent; text-align:left;"
            "  padding:%(py)dpx %(px)dpx;"
            "  border-radius:%(r)dpx;"
            "  color:%(fg)s; font-size:%(fs)dpx;"
            "}"
            "QPushButton#SectionHeader:hover {"
            "  background:%(hover)s;"
            "}"
            "QPushButton#SectionHeader:pressed {"
            "  background:%(border)s;"
            "}"
            % {"py": px_y, "px": px_x, "r": r, "fg": fg,
               "fs": fs, "hover": focus_bg, "border": border})

    def _refresh_labels(self):
        """箭头 / 标题 / 状态小字配色（跟随主题）。"""
        arrow_fg = self._theme_color("sub", "#5a6070")
        title_fg = self._theme_color("fg", "#2f3542")
        self._arrow.setStyleSheet(
            "color:%s;font-size:%dpx;" % (arrow_fg, FONT_SIZE["xs"]))
        self._title_lab.setStyleSheet("color:%s;" % title_fg)
        self._state_lab.setStyleSheet(
            "color:%s;font-size:%dpx;" % (self._state_color, FONT_SIZE["2xs"]))

    # ---------- 对外 ----------
    def body_add(self, w):
        self.body_layout.addWidget(w)
        return w

    def body_add_layout(self, l):
        self.body_layout.addLayout(l)
        return l

    def is_expanded(self):
        return self._expanded

    def set_expanded(self, on, emit=True, remember=True):
        on = bool(on)
        if on == self._expanded:
            self._apply_visibility()
            return
        self._expanded = on
        self._apply_visibility()
        # 状态持久化：记住这次展开/收起
        if remember and self._state_key and self._app is not None:
            try:
                sec = self._app.cfg.get("ui_sections")
                if not isinstance(sec, dict):
                    sec = {}
                sec[self._state_key] = bool(on)
                self._app.cfg["ui_sections"] = sec
                self._app.save_cfg()
            except Exception:
                pass
        if emit:
            self.toggled.emit(on)

    def toggle(self):
        self.set_expanded(not self._expanded)

    def set_summary(self, text):
        """收起时标题行右侧显示的当前值摘要（展开时隐藏）。"""
        self._summary_text = text or ""
        self._refresh_header_tail()

    def _refresh_header_tail(self):
        """标题行右侧：展开显示 state，收起显示 summary（无 summary 则显示 state）。"""
        if not self._expanded and self._summary_text:
            self._state_lab.setText(self._summary_text)
        else:
            self._state_lab.setText(self._state_text)
        self._refresh_labels()

    def set_state(self, text, color="#8a8f9c"):
        """标题行右侧状态小字（展开时显示）。

        color 传 None 或省略时用主题的 sub 色；调用方仍可传具体色值
        （如成功绿 / 警告金），保持向后兼容。
        """
        self._state_text = text or ""
        if color is None or color == "#8a8f9c":
            # 旧的默认值 #8a8f9c 自动升级为当前主题的次要文字色
            self._state_color = self._theme_color("sub", "#8a8f9c")
        else:
            self._state_color = color
        self._refresh_header_tail()

    def _apply_visibility(self):
        self._arrow.setText("▾" if self._expanded else "▸")
        self._refresh_header_tail()
        self.body.setVisible(self._expanded)


class ChatGroupBox(QWidget):
    """聊天页里的一个可折叠分组（外壳）。

    只做三件事：套一个 CollapsibleSection、暴露 body_layout、转发状态小字。
    具体内容由 SettingsWindow 既有的 build 代码填充 —— 不重写、不复制，
    这样原来的视觉页 / 记忆页控件可以原样搬进来。
    """

    def __init__(self, title, expanded=True, parent=None, state_key=None,
                 app=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.section = CollapsibleSection(title, expanded=expanded,
                                          state_key=state_key, app=app)
        outer.addWidget(self.section)

    @property
    def body_layout(self):
        """内容区布局（build 方法往里 addWidget / addLayout）。"""
        return self.section.body_layout

    def set_state(self, text, color="#8a8f9c"):
        self.section.set_state(text, color)

    def set_summary(self, text):
        self.section.set_summary(text)

    def is_expanded(self):
        return self.section.is_expanded()

    def set_expanded(self, on):
        self.section.set_expanded(on, emit=False)


class _ChatModelGroup(ChatGroupBox):
    """① 聊天模型：Key / 地址 / 模型 + 单次输出上限。默认展开。"""

    def __init__(self, parent=None, app=None):
        super().__init__("聊天模型", expanded=True, parent=parent, state_key="chat_model", app=app)


class _PersonaGroup(ChatGroupBox):
    """② 人设：风格的唯一来源。默认折叠，标题右侧显示「无风格」或人设摘要。"""

    def __init__(self, parent=None, app=None):
        super().__init__("人设", expanded=False, parent=parent, state_key="persona", app=app)


class _MemoryGroup(ChatGroupBox):
    """③ 长期记忆：说明 + 打开记忆管理。默认折叠，标题右侧显示「N 条」。"""

    def __init__(self, parent=None, app=None):
        super().__init__("长期记忆", expanded=False, parent=parent, state_key="sec_memory", app=app)


class _VisionGroup(ChatGroupBox):
    """④ 看屏幕 / 视觉：原「视觉」页全部控件原样搬入。

    独立成页后默认展开——折叠状态下整页是空的，用户会以为坏了。
    标题右侧显示「模型名 已配置」或「未配置」。
    """

    def __init__(self, parent=None, app=None, expanded=True):
        super().__init__("看屏幕 / 视觉", expanded=expanded,
                         parent=parent, state_key="sec_vision", app=app)


class _FieldDialog(QDialog):
    """带中文按钮的输入对话框基类。

    - 父窗口是设置窗口 → 居中于设置窗口，不再跑到屏幕角落
    - 模态，层级高于宠物窗口
    - 打开期间临时取消宠物置顶，关闭后恢复（否则宠物压住对话框按钮）
    - 按钮文字中文「确定 / 取消」
    - 校验失败用对话框内红色小字，不弹第二个窗口
    """

    def __init__(self, parent, title, label_text, value="", password=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(360)
        self._restore_topmost = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(8)

        lab = QLabel(label_text)
        lab.setWordWrap(True)
        outer.addWidget(lab)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.edit = QLineEdit(value or "")
        self.edit.setMinimumHeight(30)
        if password:
            self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.textChanged.connect(self._clear_error)
        row.addWidget(self.edit, 1)
        if password:
            self._eye = QPushButton("显示")
            self._eye.setFixedWidth(52)
            self._eye.setMinimumHeight(30)
            self._eye.setToolTip("显示 / 隐藏")
            self._eye.clicked.connect(self._toggle_echo)
            row.addWidget(self._eye)
        outer.addLayout(row)

        self._err = QLabel("")
        self._err.setWordWrap(True)
        self._err.setStyleSheet(ui_style.ERROR)
        self._err.hide()
        outer.addWidget(self._err)

        brow = QHBoxLayout()
        brow.addStretch(1)
        self._ok = QPushButton("确定")
        self._ok.setFixedWidth(84)
        self._ok.setDefault(True)
        self._ok.clicked.connect(self._on_ok)
        brow.addWidget(self._ok)
        self._cancel = QPushButton("取消")
        self._cancel.setFixedWidth(84)
        self._cancel.clicked.connect(self.reject)
        brow.addWidget(self._cancel)
        outer.addLayout(brow)

    # ---- 宠物置顶临时取消 ----
    def showEvent(self, e):
        super().showEvent(e)
        try:
            for w in getattr(self.parent().app, "pets", []) if self.parent() else []:
                if w.isVisible() and (w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
                    self._restore_topmost.append(w)
                    w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
                    w.show()
        except Exception:
            pass
        self._center_on_parent()

    def closeEvent(self, e):
        self._restore_pets_topmost()
        super().closeEvent(e)

    def done(self, r):
        self._restore_pets_topmost()
        super().done(r)

    def _restore_pets_topmost(self):
        for w in self._restore_topmost:
            try:
                w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
                w.show()
            except Exception:
                pass
        self._restore_topmost = []

    def _center_on_parent(self):
        try:
            p = self.parent()
            if p is None:
                return
            pg = p.frameGeometry()
            self.adjustSize()
            x = pg.center().x() - self.width() // 2
            y = pg.center().y() - self.height() // 2
            self.move(x, y)
        except Exception:
            pass

    def _toggle_echo(self):
        if self.edit.echoMode() == QLineEdit.EchoMode.Password:
            self.edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self._eye.setText("隐藏")
        else:
            self.edit.setEchoMode(QLineEdit.EchoMode.Password)
            self._eye.setText("显示")

    def _clear_error(self):
        if self._err.isVisible():
            self._err.hide()

    def set_error(self, msg):
        self._err.setText(msg)
        self._err.show()

    def _on_ok(self):
        self.accept()


class _CityDialog(_FieldDialog):
    """设置城市。"""

    def __init__(self, parent, value=""):
        super().__init__(parent, "设置城市",
                         "天气查询用的城市名（如 重庆 / 汕头）：", value)

    def _on_ok(self):
        if not (self.edit.text() or "").strip():
            self.set_error("城市名不能为空")
            return
        parent = self.parent()
        city = self.edit.text().strip()
        if not parent._save_settings({"city": city}):
            self.set_error("保存失败，原城市仍生效；输入已保留，请重试。")
            return
        parent._refresh_general_values()
        parent.app.say_main("城市已设置为%s" % city)
        self.accept()


class ReminderTabs(QTabWidget):
    """只按当前提醒标签内容占高度，不为隐藏的定时列表保留空白。"""
    def __init__(self):
        super().__init__()
        self.currentChanged.connect(self.fit_content)

    def fit_content(self, *_):
        page = self.currentWidget()
        if page is None:
            return
        layout = page.layout()
        width = max(1, self.width() - 16)
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()
        self.setFixedHeight(max(0, height) + self.tabBar().sizeHint().height() + 12)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_content()


from petcore.settings_partner import PartnerSettingsPage
from petcore.settings_chat import ChatSettingsPage
from petcore.settings_vision import VisionSettingsPage
from petcore.settings_persona import PersonaSettingsPage
from petcore.settings_proactive import ProactiveSettingsPage
from petcore.settings_pet_motion import PetMotionSettingsPage
from petcore.settings_services import ServiceSettingsPages
from petcore.settings_general import GeneralSettingsPage

class SettingsWindow(PartnerSettingsPage, ChatSettingsPage, VisionSettingsPage, PersonaSettingsPage, ProactiveSettingsPage, PetMotionSettingsPage, ServiceSettingsPages, GeneralSettingsPage, QDialog):
    """统一设置窗口：左侧分页，右侧内容。所有入口都从这里进（右键「设置…」/ 托盘）。"""

    # 主动搭话测试结果回主线程（worker 线程只 emit）
    _pro_test_done = Signal(object, str, str, float, str, bool, bool)
    _voice_test_done = Signal(object, str, float)   # 测试语音：wav, err, 耗时
    _update_done = Signal(str, str, str)            # 检查更新：tag, page, err

    PAGES = [
        ("features", "功能开关"),
        ("pet", "宠物"),
        ("motion", "物理·动画"),
        ("reminder", "提醒"),
        ("partner", "伙伴"),
        ("chat", "聊天"),
        ("vision", "视觉"),
        ("proactive", "主动搭话"),
        ("voice", "语音"),
        ("general", "通用"),
        ("local_ocr", "本地取字"),
        ("island", "灵动岛"),
    ]

    # 人设台词生成完成: 成功, 消息, 池数量
    _persona_gen_result = Signal(object)   # 台词池生成结果（dict）

    def __init__(self, app, page=None):
        self._settings_runtime = globals()
        super().__init__(app.main_pet)
        self.app = app
        self.pet = app.main_pet
        self.setWindowTitle("大肥鱼桌宠 · 设置")
        self.setMinimumSize(760, 560)
        # 恢复上次的位置/尺寸（多屏安全，不合法则居中 820x600）
        restore_window_geometry(app.cfg, "win_settings", self, 820, 600,
                                min_w=760, min_h=560)
        # P2-1：应用全局基础控件 QSS（theme_qss）+ 窗口专属规则。
        # theme_qss 不含 objectName 选择器，不会覆盖下面的 #DialogInfoBtn。
        self._apply_window_qss()
        self._init_persona_widgets()
        self._build_ui()
        # 视觉识别的跨线程信号（替代在线程里用 QTimer.singleShot）
        self._vbus = _VisionBus(self)
        self._vbus.base_found.connect(self._on_vision_base_found)
        self._vbus.model_found.connect(self._on_vision_model_found)
        self._vbus.progress.connect(self._on_vision_progress)
        self._vbus.test_done.connect(self._on_vision_test_done)
        self._vbus.real_done.connect(self._vision_real_test_done)

        # 聊天 Key 识别的跨线程信号
        self._cbus = _ChatBus(self)
        self._cbus.base_found.connect(self._on_chat_base_found)
        self._cbus.model_found.connect(self._on_chat_model_found)
        self._cbus.progress.connect(self._on_chat_progress)
        self._cbus.test_done.connect(self._on_chat_test_done)
        if page:
            self._select_page(page)
        self.reload()
        self.setStyleSheet(self.styleSheet() + form_sizing_qss())
        # 分领域只读快照：无关功能变化不刷新当前设置页。
        try:
            self.app.state.pet_changed.connect(self._on_pet_state_snapshot)
        except Exception:
            pass
        self.app.state.reminder_changed.connect(self._on_reminder_state_changed)

    def _theme(self):
        """取当前主题字典（P2-1：设置窗口统一的取色入口）。"""
        try:
            return _CHAT_THEME or {}
        except Exception:
            return {}

    def _apply_window_qss(self):
        """窗口级样式：theme_qss（基础控件） + 设置窗口专属规则。

        P2-1：与聊天窗口共用同一套设计系统。
        theme_qss 只含基础控件选择器，不含 objectName，
        因此不会覆盖下方的 #DialogInfoBtn / #SettingsNav 等专属规则。
        """
        try:
            t = _CHAT_THEME or {}
        except Exception:
            t = {}
        if not t:
            try:
                t = CHAT_THEME_LIGHT
            except Exception:
                t = {}
        # 语义色（带回落）
        sub = t.get("sub", "#8a8f9c")
        accent = t.get("accent", "#5686fe")
        accent_fg = t.get("accent_fg", "#ffffff")
        accent_hover = t.get("accent_hover", accent)
        card = t.get("card", "#ffffff")
        border = t.get("border", "#e4e7ef")
        focus_bg = t.get("focus_bg", t.get("secondary_bg", "#eef0fd"))
        fg = t.get("fg", "#2c3040")
        # Token
        r_lg = RADIUS["lg"]
        r_md = RADIUS["md"]
        fs_xs = FONT_SIZE["xs"]
        px_1 = SPACE[1]
        px_2 = SPACE[2]

        own = (
            # ---- 说明图标 i（窗口级，所有页生效）----
            "QPushButton#DialogInfoBtn {"
            "  background: %(focus_bg)s; color: %(sub)s;"
            "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
            "  font-size: %(fs_xs)dpx; font-weight: 700; padding: 0 0 1px 0;"
            "  font-family: 'Segoe UI', 'Microsoft YaHei UI';"
            "}"
            "QPushButton#DialogInfoBtn:hover {"
            "  background: %(accent)s; color: %(accent_fg)s;"
            "  border-color: %(accent)s;"
            "}"
            "QPushButton#DialogInfoBtn:pressed {"
            "  background: %(accent_hover)s; border-color: %(accent_hover)s;"
            "}"
            # ---- 左侧导航列表 ----
            "QListWidget#SettingsNav {"
            "  background: %(card)s; color: %(fg)s;"
            "  border: 1px solid %(border)s; border-radius: %(r_lg)dpx;"
            "  padding: %(px_1)dpx; outline: none;"
            "}"
            "QListWidget#SettingsNav::item {"
            "  padding: %(px_2)dpx; border-radius: %(r_md)dpx;"
            "  color: %(fg)s;"
            "}"
            "QListWidget#SettingsNav::item:hover { background: %(focus_bg)s; }"
            "QListWidget#SettingsNav::item:selected {"
            "  background: %(accent)s; color: %(accent_fg)s;"
            "}"
            # ---- 滑块（P2-2-3：theme_qss 未覆盖，设置窗口自己补）----
            "QSlider::groove:horizontal {"
            "  height: %(groove_h)dpx; background: %(border)s;"
            "  border-radius: %(groove_r)dpx;"
            "}"
            "QSlider::sub-page:horizontal {"
            "  background: %(accent)s; border-radius: %(groove_r)dpx;"
            "}"
            "QSlider::handle:horizontal {"
            "  background: %(card)s; border: 2px solid %(accent)s;"
            "  width: %(handle_w)dpx; height: %(handle_h)dpx;"
            "  margin: -%(handle_margin)dpx 0; border-radius: %(handle_r)dpx;"
            "}"
            "QSlider::handle:horizontal:hover {"
            "  background: %(accent)s; border-color: %(accent)s;"
            "}"
            "QSlider::handle:horizontal:pressed {"
            "  background: %(accent_hover)s; border-color: %(accent_hover)s;"
            "}"
            "QSlider::groove:horizontal:disabled { background: %(bg_disabled)s; }"
            "QSlider::sub-page:horizontal:disabled { background: %(fg_disabled)s; }"
            "QSlider::handle:horizontal:disabled {"
            "  background: %(bg_disabled)s; border-color: %(border)s;"
            "}"
        ) % {
            "sub": sub, "accent": accent, "accent_fg": accent_fg,
            "accent_hover": accent_hover, "card": card, "border": border,
            "focus_bg": focus_bg, "fg": fg,
            "bg_disabled": t.get("bg_disabled", t.get("secondary_bg", "#f2f4f8")),
            "fg_disabled": t.get("fg_disabled", sub),
            "r_lg": r_lg, "r_md": r_md, "fs_xs": fs_xs,
            "px_1": px_1, "px_2": px_2,
            "groove_h": 6, "groove_r": 3,
            "handle_w": 16, "handle_h": 16, "handle_r": 8,
            "handle_margin": 5,
        }
        try:
            base = theme_qss(t) if callable(globals().get("theme_qss")) else ""
        except Exception:
            base = ""
        self.setStyleSheet((base or "") + "\n" + own)

    def _remember_geometry(self):
        """记住窗口位置/尺寸（closeEvent / hideEvent 共用）。"""
        try:
            save_window_geometry(self.app.cfg, "win_settings", self)
            self.app.save_cfg()
        except Exception as ex:
            log("[窗口] 保存设置窗口位置失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    # ---------- 骨架 ----------
    def _build_ui(self):
        root = QHBoxLayout(self)
        # 小逻辑屏由页面原滚动区承接，不能让布局重新抬高已夹取的整窗下限。
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        self.list = QListWidget(self)
        # P2-1：样式由 _apply_window_qss 的 QListWidget#SettingsNav 提供
        self.list.setObjectName("SettingsNav")
        self.list.setFixedWidth(132)
        for key, label in self.PAGES:
            self.list.addItem(label)
        self.list.currentRowChanged.connect(self._on_page_changed)
        root.addWidget(self.list)

        right = QVBoxLayout()
        right.setSpacing(8)
        self.stack = QStackedWidget(self)
        self._pages = {}
        # 主动搭话测试结果（一次性连接，避免重复触发）
        self._pro_test_done.connect(self._on_pro_test_done)
        # 检查更新结果（后台线程 → 主线程）
        self._update_done.connect(self._on_update_done)
        # 台词池生成结果（后台线程 → 主线程）
        self._persona_gen_result.connect(self._on_persona_gen_result)
        for key, label in self.PAGES:
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(14, 12, 14, 12)
            lay.setSpacing(9)
            scroll = QScrollArea(w)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            inner = QWidget()
            inner.setLayout(lay)
            scroll.setWidget(inner)
            outer = QVBoxLayout(w)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(scroll)
            self._pages[key] = lay
            self.stack.addWidget(w)
        right.addWidget(self.stack, 1)

        btn_row = QHBoxLayout()
        self._settings_save_hint = QLabel("")
        self._settings_save_hint.setWordWrap(True)
        self._settings_save_hint.setAccessibleName("设置保存结果")
        self._settings_save_hint.setTextFormat(Qt.TextFormat.PlainText)
        btn_row.addWidget(self._settings_save_hint, 1)
        btn_row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        btn_row.addWidget(close)
        right.addLayout(btn_row)
        root.addLayout(right, 1)

        self._build_features_page(self._pages["features"])
        self._build_pet_page(self._pages["pet"])
        self._build_motion_page(self._pages["motion"])
        self._build_reminder_page(self._pages["reminder"])
        self._build_partner_page(self._pages["partner"])
        self._build_chat_page(self._pages["chat"])
        self._build_vision_page(self._pages["vision"])
        self._build_proactive_page(self._pages["proactive"])
        self._build_voice_page(self._pages["voice"])
        self._build_general_page(self._pages["general"])
        self._build_local_ocr_page(self._pages["local_ocr"])
        self._build_island_page(self._pages["island"])

    def _select_page(self, key):
        for i, (k, _label) in enumerate(self.PAGES):
            if k == key:
                self.list.setCurrentRow(i)
                return

    def _on_page_changed(self, row):
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)
        # 切到宠物页时刷新一次（列表状态可能已变）
        try:
            if row >= 0 and self.PAGES[row][0] == "pet":
                self.refresh_pet_page()
        except Exception:
            pass

        if 0 <= row < len(self.PAGES) and self.PAGES[row][0] == "island":
            self._refresh_island_controls()
        if 0 <= row < len(self.PAGES) and self.PAGES[row][0] == "reminder" and hasattr(self, "_rem_tabs"):
            self._refresh_reminder_controls()
            self._refresh_remind_lists()

    # ---------- 通用小组件 ----------
    def _setting_feedback(self, saved, message=None):
        if hasattr(self, "_settings_save_hint"):
            self._settings_save_hint.setText(message or ("已保存。" if saved else
                "保存失败，原设置仍生效；输入未清空，可重试。"))
        return saved

    def _save_settings(self, changes):
        return self._setting_feedback(self.app.save_settings_changes(changes))

    def _sync_setting_values(self):
        for sync in getattr(self, "_setting_sync", []):
            sync()

    def _run_setting(self, callback, value, restore, failure_message=None):
        """原生值控件失败回填；文本表单由保存函数保留原输入。"""
        try:
            saved = callback(value)
        except Exception as error:
            log("[设置] 修改失败: %s" % type(error).__name__, logging.WARNING)
            saved = False
        if saved is False:
            restore()
            self._setting_feedback(False, failure_message() if failure_message else None)
            return False
        if saved is True:
            self._setting_feedback(True)
        return True  # 尚未迁移的旧回调返回None，保留兼容，不猜已落盘。

    def _title(self, lay, text, desc=None):
        """页面标题。desc 不为空时，改为标题行右侧的可点击 i 图标。

        P2-1：字号用 FONT_SIZE Token（像素制，与聊天窗口一致），
        颜色走主题 fg，不再硬编码。
        """
        t = self._theme()
        title_fg = t.get("fg", "#2c3040")
        if desc:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(SPACE[1] + SPACE[0.5])
            lab = QLabel(text)
            f = QFont()
            f.setPixelSize(FONT_SIZE["sm"])
            f.setBold(True)
            lab.setFont(f)
            lab.setStyleSheet("color:%s;" % title_fg)
            row.addWidget(lab)
            row.addStretch(1)
            row.addWidget(self._info_btn(text, desc))
            lay.addLayout(row)
        else:
            lab = QLabel(text)
            f = QFont()
            f.setPixelSize(FONT_SIZE["sm"])
            f.setBold(True)
            lab.setFont(f)
            lab.setStyleSheet("color:%s;" % title_fg)
            lay.addWidget(lab)

    def _check(self, lay, label, checked, on_toggle, desc=None, note=None,
               indent=0, failure_message=None):
        """复选框。desc 改为复选框右侧的可点击 i 图标。"""
        cb = QCheckBox(label)
        cb.setChecked(bool(checked))
        def changed(value):
            def restore():
                blocked = cb.blockSignals(True)
                cb.setChecked(not value)
                cb.blockSignals(blocked)
            self._run_setting(on_toggle, value, restore, failure_message)
        cb.toggled.connect(changed)
        if desc:
            wrap = QHBoxLayout()
            wrap.setContentsMargins(int(indent), 0, 0, 0)
            wrap.setSpacing(6)
            wrap.addWidget(cb)
            wrap.addWidget(self._info_btn(label, desc), 0)
            wrap.addStretch(1)
            lay.addLayout(wrap)
        elif indent:
            wrap = QHBoxLayout()
            wrap.setContentsMargins(int(indent), 0, 0, 0)
            wrap.addWidget(cb)
            wrap.addStretch(1)
            lay.addLayout(wrap)
        else:
            lay.addWidget(cb)
        if note:
            n = QLabel(note)
            t = self._theme()
            n.setStyleSheet(
                "color:%s;font-size:%dpx;margin-left:%dpx;"
                % (t.get("warning_fg", "#d08a00"), FONT_SIZE["2xs"],
                   22 + int(indent)))
            lay.addWidget(n)
        return cb

    def _slider_row(self, lay, label, value, lo, hi, step, fmt, on_change, suffix=""):
        """一行：标签 + 滑块 + 数值框（双向同步）

        step 为小数时（如弹性 0.05），QSlider 内部用整数刻度
        [0, (hi-lo)/step]，显示时再乘回 step —— 否则 0.05 会被
        QSlider 的 int 截成 0，滑条只能整档跳（0 或 1）。
        """
        row = QHBoxLayout()
        name = QLabel(label)
        name.setFixedWidth(96)
        row.addWidget(name)

        is_float_step = isinstance(step, float) and step < 1
        if is_float_step:
            scale = step
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(0, int(round((hi - lo) / scale)))
            s.setSingleStep(1)
            s.setPageStep(5)
            s.setValue(int(round((float(value) - lo) / scale)))
        else:
            scale = 1.0
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(int(lo), int(hi))
            s.setSingleStep(int(step))
            s.setPageStep(int(step) * 5)
            s.setValue(int(value))
        s.setMinimumWidth(220)
        row.addWidget(s, 1)
        box = QDoubleSpinBox()
        box.setRange(lo, hi)
        box.setSingleStep(step)
        box.setDecimals(2 if is_float_step else 0)
        box.setValue(float(value))
        box.setFixedWidth(96)
        row.addWidget(box)
        unit = QLabel(suffix)
        _t = self._theme()
        unit.setStyleSheet("color:%s;font-size:%dpx;"
                           % (_t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"]))
        row.addWidget(unit)
        lay.addLayout(row)

        def slider_to_val(iv):
            return lo + iv * scale if is_float_step else float(iv)

        def val_to_slider(v):
            return int(round((float(v) - lo) / scale)) if is_float_step else int(round(v))

        confirmed = [float(value)]
        self.__dict__.setdefault("_setting_sync", []).append(lambda: confirmed.__setitem__(0, box.value()))
        def restore():
            for control, old in ((s, val_to_slider(confirmed[0])), (box, confirmed[0])):
                blocked = control.blockSignals(True)
                control.setValue(old)
                control.blockSignals(blocked)

        def from_slider(iv):
            v = slider_to_val(iv)
            if abs(box.value() - v) > 1e-9:
                box.blockSignals(True)
                box.setValue(v)
                box.blockSignals(False)
            if self._run_setting(on_change, v, restore):
                confirmed[0] = box.value()

        def from_box(v):
            iv = val_to_slider(v)
            if s.value() != iv:
                s.blockSignals(True)
                s.setValue(iv)
                s.blockSignals(False)
            if self._run_setting(on_change, float(v), restore):
                confirmed[0] = box.value()

        s.valueChanged.connect(from_slider)
        box.valueChanged.connect(from_box)
        return s, box

    def _group_hdr(self, text):
        """分组小标题（P2-2：accent 色 + Token 字号/间距，随主题）。

        与 Features 页分组标题同一套视觉：accent + 粗体 + 2xs 字号 + 4px 上边距。
        """
        t = self._theme()
        w = QLabel(text)
        w.setStyleSheet(
            "color:%s;font-weight:bold;font-size:%dpx;margin-top:%dpx;"
            % (t.get("accent", "#5686fe"), FONT_SIZE["2xs"], SPACE[1]))
        return w

    def _sep_line(self):
        """分组之间的水平分隔线（P2-2：颜色随主题 border）。"""
        t = self._theme()
        f = QFrame()
        f.setFrameShape(QFrame.Shape.HLine)
        f.setStyleSheet("color:%s;" % t.get("border", "#e4e7ef"))
        return f

    def _hint_label(self, text):
        """统一风格的灰色小字说明（P2-1：颜色/字号走主题与 Token）。"""
        w = QLabel(text)
        w.setWordWrap(True)
        t = self._theme()
        w.setStyleSheet(
            "color:%s;font-size:%dpx;margin-left:%dpx;"
            % (t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"], SPACE[5] + SPACE[0.5]))
        return w


    def _sub_hint(self, text):
        """紧贴控件的单行小字：灰色、比控件标签小一号、无左缩进。

        放在 QFormLayout 的字段列，与上方控件留小间距（由行距控制）。
        P2-1：颜色/字号走主题与 Token。

        宽度：QFormLayout 的字段列宽度受同行控件约束——同一行的控件窄
        （如下拉框只有 120px），提示就会被挤成两三行、右边留一大片空白。
        用 add_hint() 添加可让它跨两列（占满整行宽度）。
        """
        w = QLabel(text)
        w.setWordWrap(True)
        t = self._theme()
        w.setStyleSheet("color:%s;font-size:%dpx;"
                        % (t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"]))
        w.setContentsMargins(0, 0, 0, 0)
        return w

    def _add_hint(self, form, text):
        """把说明文字加进表单并**跨两列**（占满整行，不会被窄控件挤成多行）。"""
        w = self._sub_hint(text)
        try:
            form.addRow(w)
            # 跨列：QFormLayout.addRow(单控件) 会占满整行
        except Exception:
            form.addRow("", w)
        return w


    def _tokens_field(self, value, lo, hi, step, on_change, suffix="tokens"):
        """滑块 + 数字框 + 单位，装进一个 QWidget（供 QFormLayout 用）。

        返回 (容器 widget, 滑块, 数字框)。
        """
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setPageStep(step * 5)
        s.setValue(int(value))
        s.setMinimumWidth(200)
        h.addWidget(s, 1)

        box = QDoubleSpinBox()
        box.setRange(lo, hi)
        box.setSingleStep(step)
        box.setDecimals(0)
        box.setValue(float(value))
        box.setFixedWidth(96)
        h.addWidget(box)

        unit = QLabel(suffix)
        _t = self._theme()
        unit.setStyleSheet("color:%s;font-size:%dpx;"
                           % (_t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"]))
        h.addWidget(unit)

        def from_slider(v):
            if abs(box.value() - v) > 1e-9:
                box.blockSignals(True)
                box.setValue(float(v))
                box.blockSignals(False)
            on_change(float(v))

        def from_box(v):
            iv = int(round(v))
            if s.value() != iv:
                s.blockSignals(True)
                s.setValue(iv)
                s.blockSignals(False)
            on_change(float(v))

        s.valueChanged.connect(from_slider)
        box.valueChanged.connect(from_box)
        return w, s, box


    def _combo_row(self, lay, label, items, current, on_change):
        row = QHBoxLayout()
        name = QLabel(label)
        name.setFixedWidth(96)
        row.addWidget(name)
        cb = QComboBox()
        for text, value in items:
            cb.addItem(text, value)
        for i in range(cb.count()):
            if cb.itemData(i) == current:
                cb.setCurrentIndex(i)
                break
        confirmed = [cb.currentIndex()]
        self.__dict__.setdefault("_setting_sync", []).append(lambda: confirmed.__setitem__(0, cb.currentIndex()))
        def changed(_index):
            def restore():
                blocked = cb.blockSignals(True)
                cb.setCurrentIndex(confirmed[0])
                cb.blockSignals(blocked)
            if self._run_setting(on_change, cb.currentData(), restore):
                confirmed[0] = cb.currentIndex()
        cb.currentIndexChanged.connect(changed)
        row.addWidget(cb, 1)
        lay.addLayout(row)
        return cb

    # ---------- 功能开关页 ----------
    def _build_live_gen_row(self, lay):
        """「提醒也实时生成」开关 + 今日已用次数。"""
        try:
            from petcore.consts import LIVE_GEN_DAILY_MAX
            used = 0
            try:
                if getattr(self.app, "_care", None) is not None:
                    used = self.app._care.live_gen_used_today()
            except Exception:
                pass
            _lg_tip = (
                "关闭时固定台词只从缓存池或中性池抽取（0 token）。\n"
                "开启后弹提醒时现场生成一句，每天最多 %d 次，"
                "超时 3 秒或失败自动回落。\n今日已用 %d 次。"
                % (LIVE_GEN_DAILY_MAX, used))
            # 复选框 + 右侧说明图标，同一行
            _lg_row = QHBoxLayout()
            _lg_row.setContentsMargins(0, 0, 0, 0)
            cb = QCheckBox("提醒也实时生成（耗 token）")
            cb.setChecked(bool(self.app.is_enabled("care_live_generate")))
            confirmed = [cb.isChecked()]
            def changed(on):
                saved = self.app.set_feature("care_live_generate", on)
                if not saved:
                    blocked = cb.blockSignals(True)
                    cb.setChecked(confirmed[0])
                    cb.blockSignals(blocked)
                else:
                    confirmed[0] = cb.isChecked()
                self._setting_feedback(bool(saved))
            cb.toggled.connect(changed)
            _lg_row.addWidget(cb)
            _lg_row.addStretch(1)
            _lg_row.addWidget(self._info_btn("提醒也实时生成", _lg_tip))
            lay.addLayout(_lg_row)
        except Exception as ex:
            log("[设置] 实时生成开关失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _info_btn(self, title, text, size=18):
        """创建一个可点击的说明图标：点开弹出 text。"""
        b = QPushButton("i")
        b.setObjectName("DialogInfoBtn")
        # 图标会被移入人设等弹窗；局部零内边距不能依赖原父窗口的样式。
        t = _CHAT_THEME or {}
        b.setStyleSheet(
            "QPushButton#DialogInfoBtn { padding: 0; font-size: 12px; font-weight: 700;"
            "border: 1px solid %s; border-radius: %dpx; background: %s; color: %s; }"
            "QPushButton#DialogInfoBtn:hover { background: %s; color: %s; }"
            % (t.get("border", "#e4e7ef"), size // 2, t.get("focus_bg", "#eef0fd"),
               t.get("sub", "#8a8f9c"), t.get("accent", "#5686fe"), t.get("accent_fg", "#ffffff")))
        b.setFixedSize(size, size)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(text)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(
            lambda _=False, t=text, n=title:
            QMessageBox.information(self, n, t))
        return b

    def _info_row(self, layout, title, text, add_stretch=True):
        """在给定布局末尾追加一个说明图标。"""
        if add_stretch:
            layout.addStretch(1)
        layout.addWidget(self._info_btn(title, text), 0)
        return layout

    def _build_features_page(self, lay):
        self._title(lay, "功能开关",
                    "关掉的功能不会再触发。带「重启生效」的要重启程序。")
        # P2-2-1：颜色全部取自主题，支持 Light / Dark
        _t = self._theme()
        _accent = _t.get("accent", "#5686fe")
        _border = _t.get("border", "#e4e7ef")
        self._feature_boxes = {}
        groups = {}
        for key, spec in FEATURES.items():
            if key in FEATURE_HIDDEN_IN_LIST:
                continue        # 只在专属页显示，不在总开关页重复
            groups.setdefault(spec.get("group", "其它"), []).append((key, spec))
        order = [g for g in FEATURE_GROUP_ORDER if g in groups]
        order += [g for g in groups if g not in order]
        for gi, gname in enumerate(order):
            if gi > 0:
                line = QFrame()
                line.setFrameShape(QFrame.Shape.HLine)
                line.setStyleSheet("color:%s;" % _border)
                lay.addWidget(line)
            h = QLabel(gname)
            h.setStyleSheet(
                "color:%s;font-weight:bold;font-size:%dpx;margin-top:%dpx;"
                % (_accent, FONT_SIZE["2xs"], SPACE[1]))
            lay.addWidget(h)
            for key, spec in groups[gname]:
                if key == "care_live_generate":
                    continue        # 已由 _build_live_gen_row 显示（带今日计数），不重复
                note = "重启生效" if spec.get("needs_restart") else None
                cb = self._check(
                    lay, spec["name"], self.app.is_enabled(key),
                    lambda on, k=key: self.app.set_feature(k, on),
                    spec.get("desc"), note)
                self._feature_boxes[key] = cb
        self._build_live_gen_row(lay)
        lay.addStretch(1)

    # ---------- 宠物页 ----------
    def _build_pet_page(self, lay):
        """宠物页：四组 —— 宠物管理 / 选中的宠物 / 物理 / 窗口。

        控件创建顺序与拆分前逐行一致。
        """
        self._build_pet_list_group(lay)
        self._build_pet_selected_group(lay)
        self._build_pet_physics_group(lay)
        self._build_pet_window_group(lay)
        lay.addStretch(1)
        self._refresh_pet_physics_state()

    def _build_pet_list_group(self, lay):
        """① 宠物管理：列表 + 添加/删除按钮。"""
        self._title(lay, "宠物管理", "可以养多只。至少要留一只。")
        self.pet_list = QListWidget()
        # P2-2：复用 SettingsNav 的主题化列表样式（原来用 Qt 默认，深色不协调）
        self.pet_list.setObjectName("SettingsNav")
        self.pet_list.setFixedHeight(120)
        self.pet_list.currentRowChanged.connect(lambda _r: self.refresh_pet_page())
        lay.addWidget(self.pet_list)

        row = QHBoxLayout()
        add = QPushButton("添加宠物")
        add.clicked.connect(self._on_add_pet)
        rm = QPushButton("删除选中")
        rm.clicked.connect(self._delete_selected_pet)
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch(1)
        lay.addLayout(row)

    def _build_pet_selected_group(self, lay):
        """② 选中的宠物：大小 / 模式 / 位置 / 显隐。"""
        lay.addWidget(self._sep_line())
        lay.addWidget(self._group_hdr("选中的宠物"))

        self._pet_size_row = QHBoxLayout()
        self.pet_size_box = self._combo_row(
            lay, "大小", [(k, v) for k, v in SIZE_LEVELS.items()], 0.7,
            lambda v: self._apply_to_selected("size", v))
        self.pet_mode_box = self._combo_row(
            lay, "模式",
            [("自由散步", "wander"), ("跟随鼠标", "follow"), ("原地待着", "still")], "wander",
            lambda v: self._apply_to_selected("mode", v))

        # 位置：X / Y / 应用位置 / 居中 全在一行
        pos = QHBoxLayout()
        name = QLabel("位置")
        name.setFixedWidth(96)
        pos.addWidget(name)
        self.pos_x = QSpinBox()
        self.pos_x.setRange(-10000, 10000)
        self.pos_y = QSpinBox()
        self.pos_y.setRange(-10000, 10000)
        pos.addWidget(QLabel("X"))
        pos.addWidget(self.pos_x)
        pos.addWidget(QLabel("Y"))
        pos.addWidget(self.pos_y)
        apply_pos = QPushButton("应用位置")
        apply_pos.clicked.connect(self._apply_position)
        pos.addWidget(apply_pos)
        center = QPushButton("居中")
        center.clicked.connect(lambda _=False: self._apply_position(center=True))
        pos.addWidget(center)
        pos.addStretch(1)
        lay.addLayout(pos)

        vis_row = QHBoxLayout()
        vis_row.addSpacing(96)
        self.pet_vis_btn = QPushButton("隐藏这只")
        self.pet_vis_btn.clicked.connect(self._toggle_selected_visible)
        vis_row.addWidget(self.pet_vis_btn)
        snap = QPushButton("回到屏幕内")
        snap.clicked.connect(lambda _=False: self._apply_position(snap=True))
        vis_row.addWidget(snap)
        vis_row.addStretch(1)
        lay.addLayout(vis_row)

    def _build_pet_physics_group(self, lay):
        """③ 物理：甩抛物理 / 顶部反弹 / 撞飞彩蛋 / 宠物互撞。"""
        lay.addWidget(self._sep_line())
        lay.addWidget(self._group_hdr("物理"))

        _ph = self.app._physics_cfg()
        self._feature_boxes["physics"] = self._check(
            lay, "甩抛物理", self.app.is_enabled("physics"),
            lambda on: self._on_physics_toggle(on),
            "拖拽用弹簧跟随、松手按速度甩抛、落地反弹与挤压")

        # 缩进的子项：甩抛物理关闭时置灰
        self._top_bounce_box = self._check(
            lay, "顶部反弹", bool(_ph.get("top_bounce", True)),
            lambda on: self.app.set_physics("top_bounce", bool(on)),
            "撞到屏幕顶部时反弹；关闭则贴顶停住",
            indent=22)
        self._smash_spin_box = self._check(
            lay, "撞飞彩蛋", bool(self.app.cfg.get("smash_spin", True)),
            lambda on: self._set_anim_cfg("smash_spin", bool(on)),
            "高速甩飞撞到屏幕边缘时，头部跟随速度方向旋转，停稳后回正",
            indent=22)

        # 宠物互撞：只有一只时置灰
        _col_row = QHBoxLayout()
        _col_row.setContentsMargins(22, 0, 0, 0)
        _col_row.setSpacing(6)
        self._pet_collision_box = QCheckBox("宠物互撞")
        self._pet_collision_box.setChecked(bool(_ph.get("pet_collision", False)))

        def collision_changed(on):
            if not self.app.set_physics("pet_collision", bool(on)):
                blocked = self._pet_collision_box.blockSignals(True)
                self._pet_collision_box.setChecked(not on)
                self._pet_collision_box.blockSignals(blocked)
                self._setting_feedback(False)

        self._pet_collision_box.toggled.connect(collision_changed)
        _col_row.addWidget(self._pet_collision_box)
        _col_row.addWidget(self._info_btn(
            "宠物互撞",
            "多只宠物碰到会互相弹开。\n只有一只宠物时此项不可用。"), 0)
        self._collision_hint = QLabel("多只时生效")
        self._collision_hint.setStyleSheet(self._hint_style())
        _col_row.addWidget(self._collision_hint)
        _col_row.addStretch(1)
        lay.addLayout(_col_row)

    def _build_pet_window_group(self, lay):
        """④ 窗口：置顶 / 鼠标穿透 / 截屏时隐藏。"""
        lay.addWidget(self._sep_line())
        lay.addWidget(self._group_hdr("窗口"))

        cfg = self.app.cfg
        self._check(lay, "窗口置顶", bool(cfg.get("topmost", True)),
                    lambda on: self.app.set_topmost(on))
        self._check(lay, "鼠标穿透（点不到它）", bool(cfg.get("passthrough", False)),
                    lambda on: self.app.set_passthrough(on),
                    "开启后只能从托盘菜单取消")
        self._feature_boxes["capture_hide"] = self._check(
            lay, "截屏时隐藏",
            self.app.is_enabled("capture_hide"),
            lambda on: self.app.set_feature("capture_hide", bool(on)),
            "从系统截图 / 录屏里排除，并在截图工具出现时自动隐藏（关闭后就能被拍到）")

    def _hint_style(self):
        """P2-2：hint 小字的主题化 QSS（sub 色 + 2xs 字号）。"""
        t = self._theme()
        return "color:%s;font-size:%dpx;" % (
            t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"])


    def _refresh_pet_physics_state(self):
        """物理组联动：主开关关 → 子项置灰；宠物只有一只 → 互撞置灰。"""
        try:
            physics_on = self.app.is_enabled("physics")
            for w in (getattr(self, "_top_bounce_box", None),
                      getattr(self, "_smash_spin_box", None)):
                if w is not None:
                    w.setEnabled(physics_on)
            box = getattr(self, "_pet_collision_box", None)
            hint = getattr(self, "_collision_hint", None)
            if box is not None:
                n = len(self.app.cfg.get("pets") or [])
                multi = n > 1
                # 互撞要同时满足：有甩抛物理 + 多只宠物
                box.setEnabled(physics_on and multi)
                if hint is not None:
                    if not multi:
                        hint.setText("多只时生效")
                        hint.setStyleSheet(self._hint_style())
                    elif not physics_on:
                        hint.setText("需先开启甩抛物理")
                        hint.setStyleSheet(self._hint_style())
                    else:
                        hint.setText("多只时生效")
                        hint.setStyleSheet(self._hint_style())
        except Exception as ex:
            log("[设置] 刷新物理组状态失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    # 兼容旧名字（别处可能还在调）


    # ---------- 物理·动画页 ----------
    def _build_motion_page(self, lay):
        """物理 · 动画设置页。

        按职责分六段，控件创建顺序与拆分前逐行一致：
          ① _build_motion_physics   物理滑块 + 恢复默认
          ② _build_motion_anim      动画权重 / 减少动效 / 播放速率 / 气泡文字
          ③ _build_motion_frame     帧序列动画（可收缩）
          ④ _build_motion_strength  转向 / 代码动作强度
          ⑤ _build_motion_tiers     待机 tier 概率
          ⑥ _build_motion_debug     当前状态面板 + 定时器 + 收尾刷新
        """
        self._title(lay, "物理 · 动画", "物理：拖拽手感和反弹。动画：动作频率和帧素材。改完立即生效。\n"
                    "「顶部反弹 / 宠物互撞 / 隐藏时暂停动画 / 撞飞彩蛋」在「宠物」页。")
        self._build_motion_physics(lay)
        self._build_motion_anim(lay)
        self._build_motion_frame(lay)
        self._build_motion_strength(lay)
        self._build_motion_tiers(lay)
        self._build_motion_debug(lay)

    def _build_motion_physics(self, lay):
        """① 物理滑块：重力 / 弹性 / 摩擦 / 总力度 / 弹簧刚度 / 弹簧阻尼。"""
        ph = self.app._physics_cfg()
        self._physics_sliders = {}
        specs = [
            ("gravity", "重力", 200, 6000, 50, "像素/秒²"),
            ("elasticity", "弹性", 0.0, 1.0, 0.05, "0~1"),
            ("friction", "摩擦", 0.0, 20.0, 0.5, ""),
            ("power", "总力度", 0.2, 3.0, 0.1, "倍率"),
            ("spring_stiffness", "弹簧刚度", 20, 1200, 20, ""),
            ("spring_damping", "弹簧阻尼", 2, 120, 2, ""),
        ]
        for key, label, lo, hi, step, suffix in specs:
            cur = ph.get(key, DEFAULT_PHYSICS.get(key, lo))
            self._physics_sliders[key] = self._slider_row(
                lay, label, cur, lo, hi, step, None,
                lambda v, k=key: self.app.set_physics(k, v), suffix)

        # 「顶部反弹 / 宠物互撞」已移到「宠物」页（用户指定）

        btn = QPushButton("恢复默认（物理）")
        btn.clicked.connect(self._reset_physics)
        lay.addWidget(btn)

    def _build_motion_anim(self, lay):
        """② 动画：待机/转向/移动权重 + 减少动效 + 播放速率 + 气泡文字。"""
        lay.addWidget(self._sep_line())
        self._anim_sliders = {}
        weights = self.app.cfg.get("animation_weights") or {}
        labels = {"idle": "待机权重", "turn": "转向权重", "move": "移动权重"}
        for key in ("idle", "turn", "move"):
            cur = weights.get(key, ACTION_CATEGORY_WEIGHTS.get(key, 5))
            self._anim_sliders[key] = self._slider_row(
                lay, labels[key], cur, 0, 50, 1, None,
                lambda v, k=key: self._set_anim_weight(k, v), "")

        lay.addWidget(self._sep_line())
        self._combo_row(
            lay, "减少动效",
            [(label, key) for label, key in ANIMATION_MODE_CHOICES],
            self.app.cfg.get("animation_mode", "auto"),
            lambda v: self.app.set_animation_mode(str(v)))

        # ---- 播放速率 ----
        lay.addWidget(self._sep_line())
        self._combo_row(
            lay, "播放速率",
            [("%.2gx" % r, r) for r in ANIM_RATE_CHOICES],
            self.app.cfg.get("anim_rate", ANIM_RATE_DEFAULT),
            lambda v: self._set_anim_rate(float(v)))

        # ---- 气泡文字大小 ----
        self._bubble_scale_row = self._slider_row(
            lay, "气泡文字", int(round(float(self.app.cfg.get("bubble_scale", 1.0)) * 100)),
            50, 300, 10, None,
            lambda v: self._set_bubble_scale(int(v)), "%")

        # 「隐藏时暂停动画 / 撞飞彩蛋」已移到「宠物」页（用户指定）

        # 主动搭话已独立成页（见「主动搭话」）

    def _build_motion_frame(self, lay):
        """③ 帧序列动画（可收缩）：开关 + 重新扫描 / 释放缓存。"""
        lay.addWidget(self._sep_line())
        fa = self.app.cfg.get("frame_anim")
        if not isinstance(fa, dict):
            fa = {}
        self._frame_section = CollapsibleSection("帧序列动画", expanded=True, state_key="sec_frame", app=self.app)
        _fbody = self._frame_section.body_layout

        # 说明改为「启用帧序列动画」右侧的 i 图标
        self._frame_anim_box = self._check(
            _fbody, "启用帧序列动画", bool(fa.get("enabled", True)),
            lambda on: self._set_frame_anim(on),
            "桌宠有两套动画引擎：\n"
            "· 代码变形——实时拉伸/旋转一张图，省内存但略僵。\n"
            "· 帧序列动画——每个动作一整套手绘 PNG 逐帧播放（12 fps），"
            "像看动画一样流畅。\n"
            "动作目录 sprites/anim/<动作名>/ 里有 png 就走帧序列，"
            "没有的仍用代码变形。\n\n"
            "关掉后所有动作退回代码变形，画面变糙但能省内存"
            "（缓存 4 个动作约 92 MB）。")

        row = QHBoxLayout()
        row.addSpacing(22)
        reload_btn = QPushButton("重新扫描帧目录")
        reload_btn.setToolTip("往 sprites/anim/ 加了新动作文件夹后点这里，不用重启")
        reload_btn.clicked.connect(lambda _=False: self._reload_frames())
        row.addWidget(reload_btn)
        clear_btn = QPushButton("释放帧缓存")
        clear_btn.setToolTip("立刻清空内存里的帧图，下次播放时再从磁盘加载")
        clear_btn.clicked.connect(lambda _=False: self._clear_frames())
        row.addWidget(clear_btn)
        row.addStretch(1)
        _fbody.addLayout(row)

        lay.addWidget(self._frame_section)

    def _build_motion_strength(self, lay):
        """④ 强度：转向强度 + 代码动作强度。"""
        lay.addWidget(self._sep_line())
        self._combo_row(
            lay, "转向强度",
            [(label, v) for label, v in TURN_STRENGTH_CHOICES],
            self.app.cfg.get("turn_strength", TURN_STRENGTH_DEFAULT),
            lambda v: self._set_strength("turn_strength", v))
        self._combo_row(
            lay, "代码动作强度",
            [(label, v) for label, v in ACTION_STRENGTH_CHOICES],
            self.app.cfg.get("action_strength", ACTION_STRENGTH_DEFAULT),
            lambda v: self._set_strength("action_strength", v))

    def _build_motion_tiers(self, lay):
        """⑤ 待机 tier 概率：小 / 中 / 大动作。"""
        lay.addWidget(self._sep_line())
        tiers = self.app.cfg.get("animation_tiers") or {}
        self._tier_sliders = {}
        tier_labels = {"small": "小动作概率", "medium": "中动作概率", "large": "大动作概率"}
        for key in ("small", "medium", "large"):
            cur = float(tiers.get(key, ANIMATION_TIERS_DEFAULT.get(key, 0)) or 0) * 100.0
            self._tier_sliders[key] = self._slider_row(
                lay, tier_labels[key], cur, 0, 100, 5, None,
                lambda v, k=key: self._set_tier_weight(k, v), "%")

    def _build_motion_debug(self, lay):
        """⑥ 当前状态（折叠组）+ 自动刷新定时器 + 恢复默认 + 首次刷新。"""
        lay.addWidget(self._sep_line())
        self._debug_section = CollapsibleSection(
            "当前状态", expanded=False, state_key="sec_debug", app=self.app)
        _dbgbody = self._debug_section.body_layout
        self._idle_state = QLabel("")
        self._idle_state.setWordWrap(True)
        _t = self._theme()
        self._idle_state.setStyleSheet(
            "color:%s;font-size:%dpx;margin-left:%dpx;"
            % (_t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"], SPACE[2]))
        _dbgbody.addWidget(self._idle_state)
        self._action_log = QLabel("")
        self._action_log.setWordWrap(True)
        self._action_log.setStyleSheet(
            "color:%s;font-size:%dpx;margin-left:%dpx;"
            "font-family:Consolas,monospace;"
            % (_t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"], SPACE[2]))
        _dbgbody.addWidget(self._action_log)
        lay.addWidget(self._debug_section)

        # 自动刷新定时器：只在展开时运行
        self._debug_timer = QTimer(self)
        self._debug_timer.setInterval(2000)
        self._debug_timer.timeout.connect(self._refresh_debug)
        self._debug_section.toggled.connect(self._on_debug_toggled)

        btn = QPushButton("恢复默认（动画）")
        btn.clicked.connect(self._reset_anim)
        lay.addWidget(btn)
        self._refresh_frame_stat()
        self._refresh_debug()


    # ---- 强度 / tier / 调试 ----


    def _set_bubble_scale(self, percent):
        v = max(50, min(150, int(percent))) / 100.0
        if not self._save_settings({"bubble_scale": v}):
            return False
        # 立即生效：重设窗口尺寸（气泡区跟着变）
        for w in self.app.pets:
            try:
                w.apply_bubble_scale()
            except Exception:
                pass
        return True


    # ---------- 提醒页 ----------


    # ---- 提醒页辅助 ----


    # ---------- 余额页 ----------


    # ---------- 聊天页 ----------

    # ---------- 看看屏幕：视觉配置 ----------


    # ---------- 识别规则（视觉 system） ----------


    def _save_section_state(self, name, expanded):
        """把区块展开状态写进配置（只影响显示）。"""
        try:
            sec = self.app.cfg.get("ui_sections")
            if not isinstance(sec, dict):
                sec = {}
            sec[str(name)] = bool(expanded)
            self.app.cfg["ui_sections"] = sec
            self.app.save_cfg()
        except Exception as ex:
            log("保存区块状态失败: %s" % ex, logging.WARNING)


    def _hsep(self):
        """通用页用的分隔线。"""
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        return line


    # ---- 生日：页内内联编辑 ----


    def keyPressEvent(self, e):
        """生日编辑区打开时，Esc 收起。"""
        try:
            if (e.key() == Qt.Key.Key_Escape
                    and getattr(self, "_birthday_editor", None) is not None
                    and self._birthday_editor.isVisible()):
                self._hide_birthday_editor()
                e.accept()
                return
        except Exception:
            pass
        super().keyPressEvent(e)

    # ---- 城市：子对话框（父窗口 = 设置窗口）----

    # ---- 检查更新（只在点击时联网，0 token）----


    @staticmethod
    def _version_tuple(v):
        """'v1.2.0' → (1, 2, 0)；无法解析返回 ()。"""
        try:
            s = (v or "").strip().lstrip("vV")
            parts = [int(x) for x in re.findall(r"\d+", s)[:4]]
            return tuple(parts)
        except Exception:
            return ()


    # 生日解析：带年份 / 只有月日 两种格式分开匹配
    _BD_FULL_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
    _BD_MD_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})$")


    # ---------- 语音页 ----------


    def timerEvent(self, ev):
        """轮询语音服务启动/重启结果。"""
        res = getattr(self, "_voice_srv_result", None)
        if res is not None:
            self.killTimer(self._voice_srv_poll)
            self._voice_srv_result = None
            btn = getattr(self, "_voice_start_btn", None)
            if btn is not None:
                btn.setEnabled(True)
            rbtn = getattr(self, "_voice_restart_btn", None)
            if rbtn is not None:
                rbtn.setEnabled(True)
            if res.get("ok"):
                # 启动/重启成功：配置已生效，清掉「需重启」标记
                self._voice_restart_needed = False
                self._voice_loaded_name = ""
                self._voice_status.setText(
                    "✓ %s——现在可以点「测试语音」了" % res.get("msg"))
                # 拉一次服务端实际加载的音色，回填状态行
                try:
                    self._refresh_voice_loaded()
                except Exception:
                    pass
                # 稍等再刷状态（等 /health 有返回）
                try:
                    from PySide6.QtCore import QTimer as _QT
                    _QT.singleShot(2500, self._refresh_voice_status)
                except Exception:
                    pass
            else:
                self._voice_status.setText("✗ %s" % res.get("msg"))
        super().timerEvent(ev)


    # ---------- 主动搭话页 ----------

    # ---- 主动搭话页的小工具 ----


    # ---- 时间段渲染 ----

    @staticmethod
    def _pro_time_state(start, end):
        """判断时间段状态：('cross', '次日') / ('equal', '时间相同') / ('ok', '')。

        检测逻辑（proactive.in_work_session）已支持跨夜：a > b 时按
        「cur >= a or cur < b」判定。所以这里只做提示，不改逻辑。
        """
        def _min(t):
            m = re.match(r"^(\d{1,2}):(\d{2})$", (t or "").strip())
            if not m:
                return -1
            hh, mm = int(m.group(1)), int(m.group(2))
            if hh > 23 or mm > 59:
                return -1
            return hh * 60 + mm
        a, b = _min(start), _min(end)
        if a < 0 or b < 0:
            return "ok", ""
        if a == b:
            return "equal", "时间相同"
        if a > b:
            return "cross", "次日"
        return "ok", ""


    # ---- 保存 ----


    # ---- 测试按钮 ----


    def _on_pro_test_done(self, seq, text, err, dt, preview, welcome, real):
        if seq != getattr(self, "_pro_test_seq", 0):
            return
        self._pro_testing = False
        self._pro_test_btn.setEnabled(True)
        self._pro_test_welcome_btn.setEnabled(True)
        self._pro_test_cancel_btn.hide()

        if err:
            self._pro_set_test_out(
                "✗ 调用失败（%.1fs）：%s\n\n【发送内容】\n%s" % (dt, err, preview),
                "#c0392b")
            return
        line = ""
        try:
            import proactive as _P
            line = _P.clean_reply(text)
        except Exception:
            line = (text or "").strip()
        if not line:
            self._pro_set_test_out(
                "模型返回 [SKIP]（表示这次没什么值得说的，实际运行时会静默）\n"
                "耗时 %.1fs\n\n【原始返回】\n%s\n\n【发送内容】\n%s"
                % (dt, (text or "（空）")[:200], preview),
                "#d08a00")
            return
        self._pro_set_test_out(
            "✓ %.1fs\n\n【宠物会说】\n%s\n\n【发送内容】\n%s"
            % (dt, line, preview), "#1a7f37")
        # 真实弹气泡（走测试专用路径，不计入每日次数、不写搭话记忆）
        if real:
            try:
                pet = self.app.main_pet
                if pet is not None:
                    pet.say(line)
                    # 与正式主动搭话一致：8 秒
                    pet.bubble_until = pet.t * TICK / 1000.0 + 8.0
                    pet.update()
            except Exception:
                pass
            # 同步写进聊天（与正式搭话一致）
            try:
                label = "[主动打招呼]" if welcome else "[主动搭话]"
                pairs = [("user", label), ("assistant", line)]
                cw = self.app.chat_window
                if cw is not None:
                    for role, content in pairs:
                        cw.append_external(role, content)
                else:
                    self.app._append_pairs_to_chat_file(pairs)
            except Exception:
                pass


    # ---------- 刷新 ----------
    def reload(self):
        """重新读取配置并刷新所有控件（外部改了配置后调用）。"""
        self._refresh_island_controls()
        for key, cb in getattr(self, "_feature_boxes", {}).items():
            cb.blockSignals(True)
            cb.setChecked(self.app.is_enabled(key))
            cb.blockSignals(False)

        # 宠物页统一走 refresh_pet_page（列表与按钮共用同一套状态逻辑）
        self.refresh_pet_page()
        # 宠物页物理组联动（甩抛物理 / 互撞 置灰状态）
        self._refresh_pet_physics_state()
        # 通用页三个当前值
        try:
            self._refresh_general_values()
        except Exception:
            pass

        # 提醒页：列表 / 标签条数 / 每行今日次数 / 间隔框
        try:
            self._refresh_reminder_controls()
            self._refresh_remind_lists()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "reload", type(ex).__name__, ex),
                logging.WARNING)

        # 台词池状态行（重新打开窗口时恢复上次结果）
        try:
            self._refresh_persona_lines_status()
        except Exception:
            pass

        # 视觉字段：复用窗口时重新填，避免输入框变空
        try:
            if not getattr(self, "_vision_testing", False):
                self._vision_filling = True
                self._vision_fill_from_cfg()
                self._vision_filling = False
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "reload", type(ex).__name__, ex),
                logging.WARNING)
        # 单次输出上限跟着配置走
        try:
            mt = int(self.app.cfg.get("max_tokens", MAX_TOKENS_DEFAULT))
            self.max_tokens_spin.blockSignals(True)
            self.max_tokens_spin.setValue(mt)
            self.max_tokens_spin.blockSignals(False)
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "reload", type(ex).__name__, ex),
                logging.WARNING)
        self._refresh_chat_hint()

    def show_page(self, page=None):
        if page:
            self._select_page(page)
        self.reload()
        self._sync_setting_values()
        self.show()
        self.raise_()
        self.activateWindow()

    # ---------- 生命周期：识别状态必须复位 ----------
    def hideEvent(self, e):
        """隐藏（含关闭）时取消识别 + 记住窗口位置。"""
        try:
            if getattr(self, "_vision_testing", False):
                self._reset_vision_test_ui()
                self._set_vision_status("已取消识别（窗口已关闭）", "info")
        except Exception as ex:
            log("[设置] hideEvent 复位视觉识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        try:
            if getattr(self, "_chat_testing", False):
                self._reset_chat_test_ui()
                self._set_chat_status("已取消识别（窗口已关闭）", "info")
        except Exception as ex:
            log("[设置] hideEvent 复位聊天识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        self._remember_geometry()
        super().hideEvent(e)

    def closeEvent(self, e):
        """关闭时同样复位（视觉 + 聊天）+ 记住窗口位置。"""
        try:
            if getattr(self, "_vision_testing", False):
                self._reset_vision_test_ui()
        except Exception as ex:
            log("[设置] closeEvent 复位视觉识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        try:
            if getattr(self, "_chat_testing", False):
                self._reset_chat_test_ui()
        except Exception as ex:
            log("[设置] closeEvent 复位聊天识别失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        self._remember_geometry()
        super().closeEvent(e)

class PersonaLinesDialog(QDialog):
    """台词查看/编辑：按池列出当前人设生成出的台词，可手动修改。"""

    def __init__(self, app, parent=None):
        super().__init__(parent or app.main_pet)
        self.app = app
        self.setWindowTitle("台词查看 / 编辑")
        # 恢复上次位置/尺寸
        restore_window_geometry(app.cfg, "win_persona_lines", self, 720, 560,
                                min_w=560, min_h=400)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "这里显示当前人设已生成的台词池。人设为空或某池未生成时，"
            "该池使用中性台词。修改后点「保存修改」写入缓存。")
        tip.setWordWrap(True)
        tip.setStyleSheet(ui_style.NOTE)
        lay.addWidget(tip)

        row = QHBoxLayout()
        row.addWidget(QLabel("台词池"))
        self.pool_box = QComboBox()
        self.pool_box.setMinimumWidth(320)          # 池名较长，避免被压成乱码
        self.pool_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pool_box.setMinimumContentsLength(28)
        self.pool_box.currentIndexChanged.connect(
            lambda _i: self._load_pool(self.pool_box.currentData()))
        row.addWidget(self.pool_box, 1)
        lay.addLayout(row)

        # 失败池原因（选中失败池时显示）
        self.fail_tip = QLabel("")
        self.fail_tip.setWordWrap(True)
        self.fail_tip.setStyleSheet(ui_style.ERROR)
        self.fail_tip.hide()
        lay.addWidget(self.fail_tip)

        self.edit = QTextEdit()
        self.edit.setStyleSheet(
            "QTextEdit{background:#fff;border:1px solid #dfe3ec;"
            "border-radius:8px;padding:8px;font-family:'Microsoft YaHei UI';"
            "font-size:12px;}")
        lay.addWidget(self.edit, 1)

        btn_row = QHBoxLayout()
        save = QPushButton("保存修改")
        save.clicked.connect(self._save_pool)
        btn_row.addWidget(save)
        reset = QPushButton("该池恢复中性")
        reset.clicked.connect(self._reset_pool)
        btn_row.addWidget(reset)
        btn_row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        btn_row.addWidget(close)
        lay.addLayout(btn_row)

        self._fill_pools()

    def closeEvent(self, e):
        """关闭时记住窗口位置/尺寸。"""
        self._remember_geometry()
        super().closeEvent(e)

    def hideEvent(self, e):
        """隐藏也记住（accept() 在已隐藏时不触发 closeEvent）。"""
        self._remember_geometry()
        super().hideEvent(e)

    def _remember_geometry(self):
        try:
            save_window_geometry(self.app.cfg, "win_persona_lines", self)
            self.app.save_cfg()
        except Exception:
            pass

    def _persona(self):
        try:
            from petcore.consts import persona_from_cfg
            return persona_from_cfg(self.app.cfg)
        except Exception:
            return ""

    def _fill_pools(self):
        try:
            from petcore import persona_lines as PL
            self.pool_box.clear()
            names = sorted(PL.POOL_SPECS.keys())
            # 失败池用红色标记，并显示中文名
            failed = self._failed_map()
            for n in names:
                label = PL.pool_label(n)
                if n in failed:
                    self.pool_box.addItem("✕ %s（%s）" % (label, n), n)
                else:
                    self.pool_box.addItem(label, n)
            # 失败项标红：QComboBox 不支持逐项着色，用 tooltip + 上方提示
            self._refresh_fail_marks(failed)
        except Exception as ex:
            log("[台词] 载入池列表失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _failed_map(self):
        """当前人设的失败池 → 失败项 dict。"""
        try:
            from petcore import persona_lines as PL
            p = self._persona()
            if not p:
                return {}
            lr = PL.load_last_result(APP_DIR, p) or {}
            out = {}
            for f in (lr.get("failed_pools") or []):
                if isinstance(f, dict) and f.get("pool"):
                    out[f["pool"]] = f
                elif isinstance(f, str):
                    out[f] = {"pool": f, "reason_code": "",
                              "detail": {}, "fail_count": 1}
            return out
        except Exception:
            return {}

    def _refresh_fail_marks(self, failed):
        """给失败池的下拉项加 tooltip（原因文案）。"""
        try:
            from petcore import persona_lines as PL
            for i in range(self.pool_box.count()):
                n = self.pool_box.itemData(i)
                if n in failed:
                    self.pool_box.setItemData(
                        i, PL.format_failure(failed[n]),
                        Qt.ItemDataRole.ToolTipRole)
        except Exception:
            pass

    def _load_pool(self, _text=None):
        name = self.pool_box.currentData() or self.pool_box.currentText()
        if not name:
            return
        try:
            from petcore import persona_lines as PL
            p = self._persona()
            pools = PL.get_persona_pools(APP_DIR, p) if p else {}
            lines = pools.get(name)
            if not isinstance(lines, list) or not lines:
                from petcore.consts import neutral_pool
                lines = neutral_pool(name)
                self.edit.setPlaceholderText(
                    "（该池尚未按人设生成，当前显示中性台词）")
            else:
                self.edit.setPlaceholderText("")
            self.edit.setPlainText("\n".join(lines))
            # 失败池：显示原因
            f = self._failed_map().get(name)
            if f:
                self.fail_tip.setText("该池生成失败：%s" % PL.format_failure(f))
                self.fail_tip.show()
            else:
                self.fail_tip.hide()
        except Exception as ex:
            log("[台词] 载入池失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _save_pool(self):
        name = self.pool_box.currentData() or self.pool_box.currentText()
        if not name:
            return
        p = self._persona()
        if not p:
            QMessageBox.information(
                self, "台词", "人设为空，台词固定使用中性池，无需保存。")
            return
        try:
            from petcore import persona_lines as PL
            raw_lines = (self.edit.toPlainText() or "").split("\n")
            okk, why, clean = PL.validate_pool(name, raw_lines, min_count=1)
            if not clean:
                QMessageBox.warning(self, "台词", "没有合格台词：%s" % why)
                return
            # 手写保存视为已生成：从失败列表移除、fail_count 清零
            PL.save_pool_manually(APP_DIR, p, name, clean)
            self._fill_pools()
            self.pool_box.setCurrentIndex(
                self.pool_box.findData(name))
            QMessageBox.information(
                self, "台词", "已保存 %d 句（原 %d 句，已过滤不合规的）。"
                % (len(clean), len(raw_lines)))
        except Exception as ex:
            QMessageBox.warning(self, "台词", "保存失败：%s" % ex)

    def _reset_pool(self):
        name = self.pool_box.currentData() or self.pool_box.currentText()
        p = self._persona()
        if not name or not p:
            return
        try:
            from petcore import persona_lines as PL
            pools = PL.get_persona_pools(APP_DIR, p)
            pools.pop(name, None)
            PL.save_persona_pools(APP_DIR, p, pools)
            self._load_pool(name)
            QMessageBox.information(self, "台词", "已恢复该池为中性台词。")
        except Exception as ex:
            QMessageBox.warning(self, "台词", "恢复失败：%s" % ex)

