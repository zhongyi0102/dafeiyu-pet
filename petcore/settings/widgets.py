# -*- coding: utf-8 -*-
"""设置窗口复用子组件（从 settings.py 拆出）。"""
from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)
from petcore import ui_style
from petcore.consts import FONT_SIZE, RADIUS, SPACE, _CHAT_THEME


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
        self._header.setMinimumHeight(34)
        self._header.setCheckable(False)
        self._header.setCursor(Qt.CursorShape.PointingHandCursor)
        self._header.clicked.connect(self.toggle)
        self._header.setToolTip("点击展开 / 收起")
        # 悬停高亮用 objectName 伪类，避免每次 hover 改样式字符串
        self._apply_header_qss()

        hrow = QHBoxLayout(self._header)
        hrow.setContentsMargins(SPACE[1], SPACE[1], SPACE[2], SPACE[1])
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

