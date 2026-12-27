# -*- coding: utf-8 -*-
"""layout_ui.py — ChatWindow 侧栏、顶栏、消息区与输入卡布局构造（原 chat/ui_mixin.py 拆出）。"""
import logging
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QWidget, QMenu, QLineEdit, QVBoxLayout, QHBoxLayout, QPushButton,
    QFrame, QLabel, QScrollArea, QStackedWidget, QTextEdit, QListWidget, QSizePolicy,
)
from petcore.consts import *  # noqa: F401,F403
from petcore.consts import log
from petcore.chat.svg_icons import render_svg_icon
from petcore.chat.topbar import ChatTopBar
from petcore.chat.ui_tokens import (
    BTN_TOOL, ICON_CHEVRON, ICON_DEFAULT, ICON_TOOL,
    PILL_HEIGHT, SKILL_BAR_GAP, TOOL_BTN_GAP,
)
from petcore.chat.widgets import SendButton, SidebarDragHandle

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
    from petcore.chat.chat_search_bar import attach_chat_search_to_window
    attach_chat_search_to_window(self, right, rlay)
    from petcore.chat.voice_call import VoiceCallPanel
    self.call_panel = VoiceCallPanel(right)
    self.call_panel.hide()
    rlay.addWidget(self.call_panel)
    from petcore.chat.task_hub import CoverTaskHub, TaskBannerWidget
    self.task_banner = TaskBannerWidget(right)
    self.task_hub = CoverTaskHub(self.task_banner, self)
    self.task_banner.cancel_requested.connect(lambda: self.cancel_cover_task(notify=True))
    self.task_banner.retry_local_requested.connect(
        lambda q, quick: self._start_cover_task(q, quick=quick, force_local=True))
    self.task_banner.queue_remove_requested.connect(
        lambda idx: self.task_hub.remove_queued(idx))
    rlay.addWidget(self.task_banner)
    _body = self._build_message_area(right, rlay)
    from petcore.chat.song_library_view import SongLibraryOverlay, bind_song_library_to_window
    self.song_library_overlay = SongLibraryOverlay(right)
    self.body_stack = QStackedWidget(right)
    rlay.removeWidget(_body)
    self.body_stack.addWidget(_body)
    self.body_stack.addWidget(self.song_library_overlay)
    from petcore.room import CompanionHubWidget, bind_companion_hub_to_window
    self.companion_hub = CompanionHubWidget(right)
    self.body_stack.addWidget(self.companion_hub)
    rlay.addWidget(self.body_stack, 1)
    bind_song_library_to_window(self, self.song_library_overlay)
    bind_companion_hub_to_window(self, self.companion_hub)
    self.open_sing_dialog = lambda: _open_sing_dialog(self)
    from petcore.chat.music_player import MiniPlayerBar
    self.mini_player = MiniPlayerBar(right)
    self.audio_arbiter = self.mini_player.arbiter
    if hasattr(self.top_bar, "call_active_changed"):
        self.top_bar.call_active_changed.connect(
            lambda active: (
                self.audio_arbiter.on_call_start()
                if active else self.audio_arbiter.on_call_end()
            )
        )
    rlay.addWidget(self.mini_player)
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
    self.top_bar.growth_journal_requested.connect(self.open_growth_journal)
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
    self.input.setFixedHeight(34)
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

    from petcore.chat.composer_tools import (
        SkillCapsuleBar, SlashCommandPopup,
        apply_slash_selection, on_skill_triggered, update_slash_popup,
    )
    self.skill_bar = SkillCapsuleBar(right)
    self.skill_bar.skill_triggered.connect(lambda sid: on_skill_triggered(self, sid))
    # 看屏入口已移入输入框底栏左下角（look_btn）；胶囊不再外显，保留属性兼容且不占纵向高度
    self.skill_bar.hide()
    rlay.addWidget(self.skill_bar)

    from petcore.chat.quick_chips_bar import QuickChipsBar
    from petcore.chat.chip_actions import handle_quick_chip_click
    self.quick_chips_bar = QuickChipsBar(right)
    self.quick_chips_bar.chip_clicked.connect(
        lambda txt: handle_quick_chip_click(self, txt)
    )
    rlay.addWidget(self.quick_chips_bar)
    # 技能胶囊与下方双层输入卡片之间保留 8px 呼吸间距
    rlay.addSpacing(SKILL_BAR_GAP)

    self.input_card = QFrame()
    self.input_card.setObjectName("InputCard")
    self.input_card.setProperty("focused", "false")   # 默认灰边，聚焦才蓝
    _card = QVBoxLayout(self.input_card)
    # 柔润双层卡片内边距：顶部 10px、左右 14px、底部 8px，留足呼吸感
    _card.setContentsMargins(14, 10, 14, 8)
    _card.setSpacing(6)
    from petcore.chat.quote_reply_bar import attach_quote_bar_to_window
    attach_quote_bar_to_window(self, right, _card)
    from petcore.chat.attachment_chip import AttachmentChipBar
    self.attach_chip_bar = AttachmentChipBar(self.input_card)
    self.attach_chip_bar.remove_requested.connect(self._remove_attachment)
    _card.addWidget(self.attach_chip_bar)
    _card.addWidget(self.attach_bar)
    _card.addLayout(self._inrow)
    _card.addLayout(self._botrow)
    _card_wrap = QHBoxLayout()
    _card_wrap.setContentsMargins(10, 0, 10, 0)
    _card_wrap.setSpacing(0)
    _card_wrap.addWidget(self.input_card, 1)
    rlay.addLayout(_card_wrap)
    self.slash_popup = SlashCommandPopup(self)
    self.slash_popup.command_selected.connect(
        lambda c, f, a: apply_slash_selection(self, c, f, a))
    self.input.textChanged.connect(lambda: update_slash_popup(self))
    self._refresh_model_label()
    from petcore.chat.voice_ptt import attach_ptt_to_chat
    attach_ptt_to_chat(self)
    from petcore.chat.voice_call import attach_voice_call_to_chat
    attach_voice_call_to_chat(self)
    from petcore.chat.sticker_drawer import attach_sticker_drawer_to_chat
    attach_sticker_drawer_to_chat(self)
    self._build_look_button()

def _build_look_button(self):
    """输入框底栏左下角「看屏」轻图标按钮（原顶部技能胶囊收编，紧随 + / 表情按钮右侧）。"""
    from petcore.chat.composer_tools import on_skill_triggered
    self.look_btn = QPushButton("")
    self.look_btn.setObjectName("InputLookBtn")
    self.look_btn.setFixedSize(BTN_TOOL, 28)
    self.look_btn.setIcon(render_svg_icon("eye", color=ICON_DEFAULT, size=ICON_TOOL))
    self.look_btn.setIconSize(QSize(ICON_TOOL, ICON_TOOL))
    self.look_btn.setToolTip("看看屏幕")
    self.look_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.look_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    self.look_btn.clicked.connect(lambda: on_skill_triggered(self, "look"))
    self._left_tools.addWidget(self.look_btn, 0)

    from petcore.chat.chat_ops_ui import insert_context_break
    self.clear_ctx_btn = QPushButton("")
    self.clear_ctx_btn.setObjectName("InputClearCtxBtn")
    self.clear_ctx_btn.setFixedSize(BTN_TOOL, 28)
    self.clear_ctx_btn.setIcon(render_svg_icon("trash-2", color=ICON_DEFAULT, size=ICON_TOOL))
    self.clear_ctx_btn.setIconSize(QSize(ICON_TOOL, ICON_TOOL))
    self.clear_ctx_btn.setToolTip("清除上下文（开启新话题）")
    self.clear_ctx_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.clear_ctx_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    self.clear_ctx_btn.clicked.connect(lambda: insert_context_break(self))
    self._left_tools.addWidget(self.clear_ctx_btn, 0)

def _build_input_tool_row(self):
    """输入区工具行：左侧（+ / 表情）+ 右侧（模型胶囊 / 麦克风 / 发送）。"""
    self.attach_btn = QPushButton("")
    self.attach_btn.setObjectName("PlusBtn")
    self.attach_btn.setFixedSize(BTN_TOOL, BTN_TOOL)
    self.attach_btn.setIcon(render_svg_icon("plus", color=ICON_DEFAULT, size=ICON_TOOL))
    self.attach_btn.setIconSize(QSize(ICON_TOOL, ICON_TOOL))
    self.attach_btn.setToolTip("添加图片或文本文件")
    self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.attach_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    self.attach_btn.clicked.connect(self._show_attach_menu)

    self.mic_btn = QPushButton("")
    self.mic_btn.setObjectName("MicBtn")
    self.mic_btn.setProperty("recording", "false")
    self.mic_btn.setFixedSize(BTN_TOOL, BTN_TOOL)
    self.mic_btn.setIcon(render_svg_icon("mic", color=ICON_DEFAULT, size=ICON_TOOL))
    self.mic_btn.setIconSize(QSize(ICON_TOOL, ICON_TOOL))
    self.mic_btn.setToolTip("语音输入（点击开关，或按 Alt+Space 说话）")
    self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.mic_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    self.send_btn = SendButton()
    self.send_btn.setDefault(True)
    self.send_btn.setToolTip("发送")
    self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.send_btn.clicked.connect(self._on_send_clicked)

    # ---- 第一行：输入框 + 录音态原位动态声波条 ----
    from petcore.chat.voice_ptt import PttWaveBar
    self.ptt_bar = PttWaveBar()
    self.ptt_bar.hide()
    self._inrow = QHBoxLayout()
    self._inrow.setSpacing(0)
    self._inrow.setContentsMargins(0, 0, 0, 4)
    self._inrow.addWidget(self.input, 1)
    self._inrow.addWidget(self.ptt_bar, 1)

    # ---- 第二行：左（+ / 表情） + 右（模型胶囊 / 麦克风 / 发送） ----
    self._left_tools = QHBoxLayout()
    self._left_tools.setContentsMargins(0, 0, 0, 0)
    self._left_tools.setSpacing(TOOL_BTN_GAP)
    self._left_tools.addWidget(self.attach_btn, 0)

    self._botrow = QHBoxLayout()
    self._botrow.setSpacing(TOOL_BTN_GAP)
    self._botrow.setContentsMargins(0, 0, 0, 0)
    self._botrow.addLayout(self._left_tools)
    self._botrow.addStretch(1)
    # 模型信息按钮：柔润胶囊 + 右侧 12px 线性下箭头 SVG
    self.model_btn = QPushButton("")
    self.model_btn.setObjectName("ModelBtn")
    self.model_btn.setFixedHeight(PILL_HEIGHT)
    self.model_btn.setIcon(
        render_svg_icon("chevron-down", color=ICON_DEFAULT, size=ICON_CHEVRON)
    )
    self.model_btn.setIconSize(QSize(ICON_CHEVRON, ICON_CHEVRON))
    self.model_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    self.model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.model_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    self.model_btn.clicked.connect(self._show_model_menu)
    self._botrow.addWidget(self.model_btn, 0)
    self._botrow.addWidget(self.mic_btn, 0)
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


def _open_sing_dialog(win):
    """打开点歌整合弹窗（全曲 / 20s 速唱 + 音色参考 + 预估耗时）。"""
    try:
        from petcore.chat.sing_dialog import SingRequestDialog
        base = getattr(getattr(win, "pet", None), "base_dir", "") or ""
        dlg = SingRequestDialog(win, base_dir=base)
        if dlg.exec() and dlg.query_text():
            win._start_cover_task(dlg.query_text(), quick=dlg.is_quick())
    except Exception as ex:
        log("[聊天] 打开点歌弹窗失败: %s: %s" % (type(ex).__name__, ex), logging.WARNING)

