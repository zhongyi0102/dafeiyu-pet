# -*- coding: utf-8 -*-
"""ChatWindow UI 构建、主题、空态与滚动控制 Mixin（从 chat.py 拆出）。"""
import logging
import os
import random
from PySide6.QtCore import (
    Qt, QTimer,
)
from PySide6.QtGui import (
    QPainter, QPixmap, QFont, QPainterPath,
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QMenu, QLineEdit,
    QVBoxLayout, QHBoxLayout, QPushButton, QFrame, QDialog, QLabel, QScrollArea, QTextEdit, QListWidget, QSizePolicy,
)
from petcore.consts import *  # noqa: F401,F403
from petcore.consts import (
    log, SPRITE_DIR, _CHAT_THEME,
)


from petcore.chat_topbar import ChatTopBar
from petcore.chat_widgets import ChatBubble, SendButton, SidebarDragHandle


class ChatUiMixin:

    def _build_layout(self):
        """整体布局：左栏（会话列表）+ 收起窄条 + 右栏（消息区 + 输入区）。"""
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_sidebar(root)
        right = self._build_right_pane()
        # 兼容旧代码里的"生成中禁用"引用（清空按钮已移到设置菜单，这里用动作代替）
        self.clear_btn = None
        root.addWidget(right, 1)

    def _build_sidebar(self, root):
        """左栏：新对话 + 会话列表 + 底部小按钮 + 收起后的窄条。"""
        self.sidebar = QWidget(self)
        self.sidebar.setObjectName("ChatSidebar")
        _side_w = int(self.pet.cfg.get("chat_sidebar_width",
                                       CHAT_LEFT_DEFAULT)
                      or CHAT_LEFT_DEFAULT)
        _side_w = max(CHAT_LEFT_MIN, min(CHAT_LEFT_MAX, _side_w))
        self.sidebar.setFixedWidth(_side_w)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(8, 9, 8, 8)
        side.setSpacing(7)

        self._build_sidebar_head(side)
        self._build_session_list(side)
        self._build_sidebar_foot(side)
        root.addWidget(self.sidebar)

        # 侧栏右边缘拖拽条：拖动调整宽度
        self.drag_handle = SidebarDragHandle(
            self.sidebar, self._save_sidebar_width)
        root.addWidget(self.drag_handle)
        self._build_sidebar_mini(root)

    def _build_sidebar_head(self, side):
        """左栏顶部：新对话按钮 + 收起按钮。"""
        head = QHBoxLayout()
        head.setSpacing(4)
        self.new_btn = QPushButton("＋ 新对话")
        self.new_btn.setObjectName("NewChatBtn")
        self.new_btn.clicked.connect(self._new_session)
        head.addWidget(self.new_btn, 1)
        self.collapse_btn = QPushButton("‹")
        self.collapse_btn.setObjectName("CollapseBtn")
        self.collapse_btn.setFixedWidth(18)
        self.collapse_btn.setToolTip("收起会话栏")
        self.collapse_btn.clicked.connect(lambda: self._set_sidebar_collapsed(True))
        head.addWidget(self.collapse_btn)
        side.addLayout(head)

    def _build_session_list(self, side):
        """左栏中部：跨会话搜索框 + 会话列表（右键菜单 + 选中联动）。"""
        self.session_search = QLineEdit(self.sidebar)
        self.session_search.setObjectName("SessionSearch")
        self.session_search.setPlaceholderText("搜索会话与消息…")
        self.session_search.setClearButtonEnabled(True)
        self.session_search.setFixedHeight(28)
        self.session_search.setStyleSheet(
            "QLineEdit{background:#f5f7fb;border:1px solid #e1e6f0;"
            "border-radius:7px;padding:0 8px;font-size:12px;}"
            "QLineEdit:focus{border-color:#7aa2f7;background:#ffffff;}")
        self.session_search.textChanged.connect(lambda _t: self._refresh_combo())
        side.addWidget(self.session_search)

        self.session_list = QListWidget(self.sidebar)
        self.session_list.setObjectName("SessionList")
        self.session_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.session_list.customContextMenuRequested.connect(self._session_context_menu)
        self.session_list.currentRowChanged.connect(self._on_session_row_changed)
        self.session_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.session_list, 1)

    def _build_sidebar_foot(self, side):
        """左栏底部：「设置」文字按钮 + 下拉菜单（记忆 / 人设 / 参数 / 清空）。"""
        foot = QHBoxLayout()
        foot.setSpacing(6)
        foot.setContentsMargins(4, 6, 4, 4)
        self.settings_btn = QPushButton("设置")
        self.settings_btn.setObjectName("SideTextBtn")
        self.settings_btn.setFixedHeight(30)
        self.settings_btn.setToolTip("设置与记忆")
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.settings_btn.setPopupMode = None
        self.settings_menu = QMenu(self.settings_btn)
        self.settings_menu.setFixedWidth(168)
        # 菜单项顺序：长期记忆 → 人设 → ─── → 对话参数 → 清空对话 → ─── → 完整设置
        # 文字在 aboutToShow 时刷新（每次打开菜单都重新读 Key 状态）
        # 菜单：长期记忆 + 人设 + 对话参数 + 清空对话 + 完整设置
        self.memory_action = self.settings_menu.addAction(
            "长期记忆…", lambda: self.pet._open_memory())
        self.settings_menu.addSeparator()
        self.settings_menu.addAction("对话参数…", self._open_dialog_params)
        self.settings_menu.addAction("清空对话…", self.clear_chat)
        self.settings_menu.addSeparator()
        self.settings_menu.addAction("打开完整设置…",
                                     lambda: self.pet.open_settings())
        self._apply_menu_shadow()
        self.settings_menu.aboutToShow.connect(self._refresh_settings_menu)
        # 展开时按钮保持高亮：换 objectName，收起后还原
        self.settings_menu.aboutToShow.connect(
            lambda: self.settings_btn.setObjectName("SideTextBtnActive"))
        self.settings_menu.aboutToHide.connect(self._restore_settings_btn_style)
        # 不用 setMenu 自动弹（会自动溢出窗口），改手动控制位置
        self.settings_btn.clicked.connect(self._show_settings_menu)
        foot.addWidget(self.settings_btn, 0)
        foot.addStretch(1)
        side.addLayout(foot)

    def _apply_menu_shadow(self):
        """菜单阴影（QSS 不支持 box-shadow，用 QGraphicsDropShadowEffect）。"""
        try:
            from PySide6.QtWidgets import QGraphicsDropShadowEffect
            from PySide6.QtGui import QColor as _QC
            _sh = QGraphicsDropShadowEffect(self.settings_menu)
            _sh.setBlurRadius(24)
            _sh.setXOffset(0)
            _sh.setYOffset(8)
            _sh.setColor(_QC(40, 50, 120, 38))
            self.settings_menu.setGraphicsEffect(_sh)
        except Exception:
            pass

    def _build_sidebar_mini(self, root):
        """收起后的窄条（只留一个展开按钮）。"""
        self.sidebar_mini = QWidget(self)
        self.sidebar_mini.setObjectName("ChatSidebarCollapsed")
        self.sidebar_mini.setFixedWidth(CHAT_LEFT_COLLAPSED)
        mini = QVBoxLayout(self.sidebar_mini)
        mini.setContentsMargins(3, 9, 3, 8)
        mini.setSpacing(6)
        self.expand_btn = QPushButton("›")
        self.expand_btn.setObjectName("CollapseBtn")
        self.expand_btn.setToolTip("展开会话栏")
        self.expand_btn.clicked.connect(lambda: self._set_sidebar_collapsed(False))
        mini.addWidget(self.expand_btn)
        mini.addStretch(1)
        self.sidebar_mini.hide()
        root.addWidget(self.sidebar_mini)

    def _build_right_pane(self):
        """右栏：顶栏 + 消息区 + 输入卡片 + 用量行。返回右栏容器。"""
        right = QWidget(self)
        right.setObjectName("ChatRoot")
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 8)
        rlay.setSpacing(0)
        self._build_top_bar(right, rlay)
        _body = self._build_message_area(right, rlay)
        self._build_input_card(right, rlay)
        # 允许拖拽文件进窗口
        self.setAcceptDrops(True)
        self._build_usage_row(rlay)
        return right

    def _build_top_bar(self, right, rlay):
        """顶部栏：标题 + 在线状态（标题双击可改名）+ 回复形式开关。"""
        self.top_bar = ChatTopBar(right)
        self.top_bar.set_name(pet_name_from_cfg(self.pet.cfg))
        self.top_bar.name_changed.connect(self._on_pet_name_changed)
        # 回复形式开关：初始值来自 voice.chat_voice_reply，切换即保存
        try:
            self.top_bar.set_reply_mode(
                bool(self.pet.voice_cfg().get("chat_voice_reply")))
        except Exception:
            pass
        self.top_bar.reply_mode_changed.connect(self._on_reply_mode_changed)
        self.top_bar.autoplay_changed.connect(self._on_autoplay_changed)
        self.top_bar.voice_status_clicked.connect(self._on_voice_status_clicked)
        self._voice_srv_state.connect(self.top_bar.set_voice_service_state)
        self.sync_voice_ui()
        rlay.addWidget(self.top_bar)

    def _build_message_area(self, right, rlay):
        """消息区：滚动容器 + 气泡布局 + 回到底部按钮 + 空态 + 加载更早。"""
        # 消息区容器（保留原有内边距）
        _body = QWidget(right)
        _bd = QVBoxLayout(_body)
        _bd.setContentsMargins(10, 8, 10, 0)
        _bd.setSpacing(7)

        self.scroll = QScrollArea(right)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.container = QWidget()
        self.container.setObjectName("ChatBody")
        self.msg_layout = QVBoxLayout(self.container)
        self.msg_layout.setContentsMargins(6, 4, 6, 14)
        self.msg_layout.setSpacing(CHAT_BUBBLE_GAP)
        self.msg_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        _bd.addWidget(self.scroll, 1)
        rlay.addWidget(_body, 1)

        # 右下角浮动「回到底部」按钮（父级是消息区容器，绝对定位）
        self._follow_bottom = True       # 兼容旧字段，语义同 _follow_tail
        self._msg_body = _body          # resizeEvent 里定位按钮用
        self._build_scroll_bottom_btn(_body)
        _sb = self.scroll.verticalScrollBar()
        _sb.valueChanged.connect(self._on_scroll_changed)
        _sb.rangeChanged.connect(self._on_scroll_range_changed)

        self._build_empty_state()

        self.load_more_btn = QPushButton("加载更早消息")
        self.load_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_more_btn.clicked.connect(self._load_earlier)
        return _body

    def _build_input_card(self, right, rlay):
        """输入区：输入框 + 附件条 + 加号/模型/发送工具行。"""
        # 输入框：2 行起，随内容增高，最多 6 行
        self.input = QTextEdit(right)
        self.input.setObjectName("ChatInput")
        self.input.setPlaceholderText("输入消息…")
        self.input.setAcceptRichText(False)
        # 复制粘贴等标准操作
        self.input.setUndoRedoEnabled(True)
        self.input.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.input.installEventFilter(self)
        self.input.textChanged.connect(self._autosize_input)
        self.input.setFixedHeight(CHAT_INPUT_MIN_H)
        # 附件缩略条（有附件时才显示）
        self._pending_atts = []
        self.attach_bar = QWidget()
        self.attach_bar.setMaximumHeight(64)   # 56px 缩略图 + 上下留白
        _ab = QHBoxLayout(self.attach_bar)
        _ab.setContentsMargins(0, 0, 0, 2)
        _ab.setSpacing(6)
        _ab.addStretch(1)
        self.attach_bar.hide()
        rlay.addWidget(self.attach_bar)

        self._build_input_tool_row()

        self.input_card = QFrame()
        self.input_card.setObjectName("InputCard")
        self.input_card.setProperty("focused", "false")   # 默认灰边，聚焦才蓝
        _card = QVBoxLayout(self.input_card)
        # P1-3：内边距用 SPACE Token（12 / 8 / 10 / 6，与原值一致）
        _card.setContentsMargins(SPACE[3], SPACE[2], SPACE[2] + SPACE[0.5],
                                 SPACE[1] + SPACE[0.5])
        _card.setSpacing(SPACE[1])
        _card.addWidget(self.attach_bar)
        _card.addLayout(self._inrow)
        _card.addLayout(self._botrow)
        rlay.addWidget(self.input_card)
        self._refresh_model_label()

    def _build_input_tool_row(self):
        """输入区工具行：加号 / 模型信息 / 发送。"""
        # 输入区卡片：附件条 + [加号 | 输入框 | 发送] 一行
        # 方案 A：加号嵌进输入框左侧，不再单独占一行
        self.attach_btn = QPushButton("+")
        self.attach_btn.setObjectName("PlusBtn")
        self.attach_btn.setFixedSize(30, 30)   # radius 15 = 真圆
        self.attach_btn.setToolTip("添加图片或文本文件")
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach_btn.clicked.connect(self._show_attach_menu)

        self.send_btn = SendButton()
        self.send_btn.setDefault(True)
        self.send_btn.setToolTip("发送")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self._on_send_clicked)

        # ---- 第一行：输入框（全宽，DSH 结构）----
        self._inrow = QHBoxLayout()
        self._inrow.setSpacing(0)
        self._inrow.setContentsMargins(2, 0, 2, 0)
        self._inrow.addWidget(self.input, 1)

        # ---- 第二行：加号 + 模型名 + 发送（DSH 工具行）----
        self._botrow = QHBoxLayout()
        self._botrow.setSpacing(8)
        self._botrow.setContentsMargins(0, 0, 0, 0)
        self._botrow.addWidget(self.attach_btn, 0)
        self._botrow.addStretch(1)
        # 模型信息按钮：点击弹菜单切换模型 / 推理等级
        self.model_btn = QPushButton("")
        self.model_btn.setObjectName("ModelBtn")
        self.model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.model_btn.setFlat(True)
        self.model_btn.clicked.connect(self._show_model_menu)
        self._botrow.addWidget(self.model_btn, 0)
        self._botrow.addWidget(self.send_btn, 0)

    def _build_usage_row(self, rlay):
        """底部用量行（无数据时整行隐藏）。"""
        # 截图问题：字号小、颜色淡、贴窗口边缘。这里给最小高度 + 左右留白，
        # 颜色在 QSS 的 #UsageLabel 里用主题 sub 色（不再用更淡的 fg_disabled）。
        self.token_label = QLabel("")
        self.token_label.setObjectName("UsageLabel")
        self.token_label.setToolTip(self._usage_tooltip())
        self.token_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                       QSizePolicy.Policy.Preferred)
        self.token_label.setAlignment(Qt.AlignmentFlag.AlignRight
                                      | Qt.AlignmentFlag.AlignVCenter)
        self.token_label.setMinimumHeight(18)
        self.token_label.setContentsMargins(SPACE[2], 0, SPACE[2], 0)
        self.token_label.setVisible(False)   # 没有用量数据时整行隐藏
        _ulrow = QHBoxLayout()
        _ulrow.setContentsMargins(SPACE[2], 0, SPACE[2], SPACE[1])
        _ulrow.addStretch(1)
        _ulrow.addWidget(self.token_label)
        rlay.addLayout(_ulrow)


    def _show_settings_menu(self):
        """弹出设置菜单，位置夹在聊天窗口内。"""
        try:
            self._exec_menu_in_window(self.settings_menu, self.settings_btn)
        except Exception as ex:
            log("[聊天] 打开设置菜单失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _restore_settings_btn_style(self):
        """菜单收起后把「设置」按钮还原成普通样式（重新应用 QSS）。"""
        try:
            self.settings_btn.setObjectName("SideTextBtn")
            # objectName 改变后必须重新 polish 才能生效
            self.settings_btn.style().unpolish(self.settings_btn)
            self.settings_btn.style().polish(self.settings_btn)
            self.settings_btn.update()
        except Exception:
            pass

    def _refresh_settings_menu(self):
        """菜单每次打开时重新读取：Key 是否已设置、生成中禁用哪些项。"""
        try:
            key = (self.pet.cfg.get("ds_api_key") or "").strip()
            _ka = getattr(self, "key_action", None)
            if _ka is not None:
                _ka.setText("设置 Key（已设置）" if key
                            else "设置 Key（未设置）")
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_refresh_settings_menu", type(ex).__name__, ex),
                logging.WARNING)
        busy = bool(self.busy)
        for act in (getattr(self, "rename_action", None),
                    getattr(self, "delete_action", None),
                    getattr(self, "clear_action", None)):
            if act is not None:
                act.setEnabled(not busy)


    # ---------- 主题 / 头像 / 空状态 ----------
    def _apply_theme(self):
        mode = "auto"
        try:
            mode = self.app.cfg.get("ui_theme", "auto")
        except Exception:
            pass
        t = apply_theme_mode(mode)
        try:
            self.setStyleSheet(chat_qss(t))
        except Exception:
            pass
        try:
            self.empty_text.setStyleSheet("color:%s;" % t["sub"])
        except Exception:
            pass
        for b in self.findChildren(ChatBubble):
            b._style(t)              # 用当前主题刷新底色
            b._refresh_voice_theme(t)   # 卡片内联样式/歌名色/波形

    def _load_avatar(self):
        for name in ("正面.png", "icon.png"):
            try:
                pix = QPixmap(os.path.join(SPRITE_DIR, name))
                if not pix.isNull():
                    return pix
            except Exception as ex:
                log("[%s] %s 失败: %s: %s"
                    % (__name__, "_load_avatar", type(ex).__name__, ex),
                    logging.WARNING)
        return QPixmap()

    def _round_icon(self, pix, size):
        try:
            if pix is None or pix.isNull():
                return QPixmap()
            pm = pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)
            out = QPixmap(size, size)
            out.fill(Qt.GlobalColor.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            path = QPainterPath()
            r = size * 0.3
            path.addRoundedRect(0, 0, size, size, r, r)
            p.setClipPath(path)
            p.drawPixmap(int((size - pm.width()) / 2), int((size - pm.height()) / 2), pm)
            p.end()
            return out
        except Exception:
            return pix

    def _build_empty_state(self):
        """空白状态：居中放大头像 + 一句欢迎语；有消息后自动隐藏。"""
        self.empty_state = QWidget(self.scroll.viewport())
        self.empty_state.setObjectName("ChatBody")
        self.empty_state.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self.empty_state)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        lay.addStretch(3)
        self.empty_avatar = QLabel()
        self.empty_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self._avatar_pix and not self._avatar_pix.isNull():
            self.empty_avatar.setPixmap(self._avatar_pix.scaledToHeight(
                int(CHAT_EMPTY_AVATAR * 0.8),     # 约 120px 高
                Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(self.empty_avatar)
        self.empty_text = QLabel(random.choice(
            self._empty_greetings()))
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = QFont(CHAT_FONT_FAMILY)
        f.setPixelSize(CHAT_FONT_SIZE + 1)
        self.empty_text.setFont(f)
        self.empty_text.setStyleSheet("color:%s;" % _CHAT_THEME["sub"])
        lay.addWidget(self.empty_text)
        self.empty_hint = QLabel("Enter 发送 · Shift+Enter 换行 · 说「记住：xxx」我会记住")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hf = QFont(CHAT_FONT_FAMILY)
        hf.setPixelSize(CHAT_SMALL_SIZE)
        self.empty_hint.setFont(hf)
        self.empty_hint.setStyleSheet("color:%s;" % _CHAT_THEME["sub"])
        lay.addWidget(self.empty_hint)
        lay.addStretch(4)
        self.empty_state.raise_()
        self.empty_state.hide()

    def _show_full_image(self, path):
        """点缩略图 → 弹窗看大图。"""
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle("截图")
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(8, 8, 8, 8)
            lab = QLabel()
            pm = QPixmap(path)
            if pm.isNull():
                lab.setText("图片读不出来")
            else:
                screen = QApplication.primaryScreen().availableGeometry()
                max_w = int(screen.width() * 0.8)
                max_h = int(screen.height() * 0.8)
                if pm.width() > max_w or pm.height() > max_h:
                    pm = pm.scaled(max_w, max_h,
                                   Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
                lab.setPixmap(pm)
            lay.addWidget(lab)
            dlg.exec()
        except Exception as ex:
            log("[聊天] 查看大图失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _update_empty_state(self):
        """无消息时显示居中的头像+欢迎语；有消息后隐藏。"""
        try:
            has_bubble = False
            for i in range(self.msg_layout.count()):
                it = self.msg_layout.itemAt(i)
                if it is not None and it.widget() is not None:
                    has_bubble = True
                    break
            show = (len(self.messages) == 0 and not has_bubble)
            # 每次进入空白状态都重新抽一条欢迎语（避免老是同一句）
            if show:
                try:
                    self.empty_text.setText(random.choice(
            self._empty_greetings()))
                except Exception as ex:
                    log("[%s] %s 失败: %s: %s"
                        % (__name__, "_update_empty_state", type(ex).__name__, ex),
                        logging.WARNING)
            self._fit_empty_state()
            self.empty_state.setVisible(show)
            if show:
                self.empty_state.raise_()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_update_empty_state", type(ex).__name__, ex),
                logging.WARNING)

    def _fit_empty_state(self):
        """把空白状态铺满消息区可视范围。"""
        try:
            vp = self.scroll.viewport()
            self.empty_state.setGeometry(0, 0, vp.width(), vp.height())
            self.empty_state.raise_()
        except Exception:
            pass

    # ---------- 位置记忆 ----------
    def _restore_geometry(self):
        """恢复窗口大小/位置与左栏收起状态（多屏安全）。"""
        try:
            g = self.pet.cfg.get("chat_window")
            if isinstance(g, dict):
                # 左栏收起状态
                self._set_sidebar_collapsed_quiet(bool(g.get("sidebar_collapsed",
                                                             self.pet.cfg.get("chat_sidebar_collapsed", False))))
            else:
                self._set_sidebar_collapsed_quiet(
                    bool(self.pet.cfg.get("chat_sidebar_collapsed", False)))
        except Exception:
            pass
        # 保留原chat_window和侧栏字段，只统一窗口边界规则。
        from PySide6.QtWidgets import QLayout
        self.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        restore_window_geometry(self.pet.cfg, "chat_window", self, 760, 620,
                                min_w=CHAT_MIN_WIDTH, min_h=460)

    def _save_geometry(self):
        try:
            g = self.geometry()
            self.pet.cfg["chat_window"] = {"x": g.x(), "y": g.y(),
                                           "w": max(CHAT_MIN_WIDTH, g.width()),
                                           "h": g.height(),
                                           "sidebar_collapsed": bool(self._sidebar_collapsed)}
            self.pet.cfg["chat_sidebar_collapsed"] = bool(self._sidebar_collapsed)
            self.pet._save_cfg()
        except Exception as ex:
            log("保存聊天窗口位置失败: %s" % ex, logging.WARNING)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        try:
            self._fit_empty_state()
            self._autosize_input()
            self._place_scroll_bottom_btn()
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        try:
            QTimer.singleShot(0, self._fit_empty_state)
            QTimer.singleShot(0, self._update_empty_state)
            QTimer.singleShot(200, self._probe_voice_service_async)
        except Exception:
            pass

    # ---------- 消息区 ----------
    def _is_at_bottom(self, threshold=40):
        """当前是否贴着底部（阈值内算在底部）。"""
        try:
            sb = self.scroll.verticalScrollBar()
            return (sb.maximum() - sb.value()) <= threshold
        except Exception:
            return True

    def _scroll_bottom(self):
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_scroll_range_changed(self, _min_v, max_v):
        """内容高度变化（新气泡/语音占位条/回复卡片布局完成）时，跟随态自动贴底，
        避免发消息后新气泡或语音条被截断在输入框下面、误弹回到底部按钮。
        """
        if getattr(self, "_follow_tail", True):
            try:
                sb = self.scroll.verticalScrollBar()
                if sb.value() != max_v:
                    sb.setValue(max_v)
                    self._last_scroll_value = sb.value()
            except Exception:
                pass
        self._update_scroll_btn()

    def _on_scroll_changed(self, value):
        """滚动条动一下：更新跟随状态，再刷新浮动按钮。

        状态机（读者永远赢）：
          · 贴底            → _follow_tail = True（恢复跟随）
          · 往上滚且离开底部 → _follow_tail = False（停止跟随）
          · 往下滚但还没到底 → 保持原状态（避免滚到底途中的抖动误判）
        """
        try:
            v = int(value)
        except Exception:
            v = 0
        try:
            if self._is_at_bottom():
                self._follow_tail = True
            elif v < self._last_scroll_value:
                # 向上翻：读者主动离开底部，别再拽他回去
                self._follow_tail = False
        except Exception:
            pass
        self._last_scroll_value = v
        self._update_scroll_btn()

    def _scroll_bottom_if_follow(self):
        """只有跟随状态为真时才滚到底；用户翻看历史时不打扰。"""
        if getattr(self, "_follow_tail", True):
            self._scroll_bottom()
            try:
                sb = self.scroll.verticalScrollBar()
                self._last_scroll_value = sb.value()
            except Exception:
                pass

    def _scroll_bottom_force(self):
        """强制滚到底并恢复跟随（发送自己的消息 / 点「回到底部」按钮）。"""
        self._follow_tail = True
        self._follow_bottom = True
        self._scroll_bottom()
        try:
            self._last_scroll_value = self.scroll.verticalScrollBar().value()
        except Exception:
            pass
        self._update_scroll_btn()

    def _update_scroll_btn(self):
        """按当前滚动位置显示/隐藏「回到底部」按钮。"""
        try:
            btn = getattr(self, "scroll_bottom_btn", None)
            if btn is None:
                return
            at_bottom = self._is_at_bottom()
            # 兼容旧字段：老代码读 _follow_bottom，跟着 _follow_tail 走
            self._follow_bottom = self._follow_tail
            if at_bottom:
                btn.hide()
            else:
                # 先定位再显示（布局可能刚变过）
                self._place_scroll_bottom_btn()
                btn.show()
                btn.raise_()
        except Exception:
            pass

    def _build_scroll_bottom_btn(self, parent):
        """右下角浮动「回到底部」圆形按钮。"""
        btn = QPushButton("∨", parent)
        btn.setObjectName("ScrollBottomBtn")
        btn.setFixedSize(32, 32)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip("回到底部")
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setStyleSheet(
            "QPushButton#ScrollBottomBtn {"
            "  background:#ffffff; color:#5a6070;"
            "  border:1px solid #dfe3ec; border-radius:16px;"
            "  font-size:14px; font-weight:700; padding:0 0 2px 0;"
            "}"
            "QPushButton#ScrollBottomBtn:hover {"
            "  background:#5686fe; color:#ffffff; border-color:#5686fe;"
            "}"
            "QPushButton#ScrollBottomBtn:pressed {"
            "  background:#3f6fe8; border-color:#3f6fe8;"
            "}")
        btn.clicked.connect(self._on_scroll_bottom_clicked)
        btn.hide()
        self.scroll_bottom_btn = btn
        return btn

    def _on_scroll_bottom_clicked(self):
        # 点按钮 = 明确的「我要回到最新」，恢复跟随
        self._scroll_bottom_force()

    def _place_scroll_bottom_btn(self):
        """把浮动按钮放到消息滚动区右下角。

        用 scroll 的实际几何（映射到父级坐标）算位置，
        不依赖父容器高度（布局未完成时父高度可能还是 0）。
        """
        try:
            btn = getattr(self, "scroll_bottom_btn", None)
            if btn is None:
                return
            host = btn.parentWidget()
            if host is None:
                return
            # scroll 在 host 坐标系里的矩形
            r = self.scroll.geometry()
            # 距滚动区右边缘 20px、下边缘 16px
            x = r.x() + r.width() - btn.width() - 20
            y = r.y() + r.height() - btn.height() - 16
            # 兜底：不越出 host
            x = max(0, min(x, host.width() - btn.width()))
            y = max(0, min(y, host.height() - btn.height()))
            btn.move(int(x), int(y))
        except Exception:
            pass

