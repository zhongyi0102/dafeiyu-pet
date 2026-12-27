# -*- coding: utf-8 -*-
"""聊天顶部栏控件：44px 极简顶栏（≤4 可见元素：标题 + 在线状态 + 通话 + ⋯ 菜单）。"""
import logging

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QWidget,
)

from petcore.chat.svg_icons import render_svg_icon
from petcore.chat.ui_tokens import (
    ACCENT, ICON_DEFAULT, ICON_ON_ACCENT, ICON_PILL, ICON_TOPBAR, PILL_HEIGHT,
)
from petcore.consts import PET_NAME_DEFAULT, log

TOP_BAR_COMPACT_H = 44


class ChatTopBar(QWidget):
    """44px 极简顶部栏：左（标题 + 状态点/副标），右（📞 通话 + ⋯ 菜单）。"""

    name_changed = Signal(str)          # 用户改了显示名
    reply_mode_changed = Signal(bool)   # 回复形式切换：True=语音 False=文字
    autoplay_changed = Signal(bool)     # 聊天语音自动播放切换：True=自动播 False=静音手动播
    voice_status_clicked = Signal()     # 顶栏语音未启动提示被点击（触发一键拉起）
    call_toggled = Signal()             # 顶栏「📞 通话」全双工语音通话开关
    call_active_changed = Signal(bool)  # 通话态变化通知（联动 AudioArbiter）
    room_toggled = Signal()             # 顶栏「小屋」二合一伴侣小屋切换
    search_requested = Signal()         # 顶栏 ⋯ 菜单「搜索本会话」
    growth_journal_requested = Signal()  # 顶栏 ⋯ 菜单「大肥鱼成长日志」

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatTopBar")
        self.setFixedHeight(TOP_BAR_COMPACT_H)
        self._autoplay = True
        self._voice_master_on = True
        self._voice_reply = False
        self._voice_srv_state = ""
        self._edit = None
        self._build_visible_bar()
        self._build_more_menu()
        self._build_compat_controls()
        self._sync_mode_btn()

    def _build_visible_bar(self):
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 12, 0)
        lay.setSpacing(8)

        # 元素 1：标题（双击改名）
        self.title = QLabel(PET_NAME_DEFAULT, self)
        self.title.setObjectName("TopBarTitle")
        self.title.setToolTip("双击改名")
        self.title.setCursor(Qt.CursorShape.IBeamCursor)
        self.title.installEventFilter(self)
        lay.addWidget(self.title, 0)

        # 元素 2：在线状态组（状态点 + 紧凑状态文字）
        self.status_wrap = QWidget(self)
        self.status_wrap.setObjectName("TopBarStatusWrap")
        slay = QHBoxLayout(self.status_wrap)
        slay.setContentsMargins(0, 0, 0, 0)
        slay.setSpacing(4)
        self.status_dot = QLabel("●", self.status_wrap)
        self.status_dot.setObjectName("TopBarDot")
        self.status_dot.setProperty("state", "online")
        slay.addWidget(self.status_dot, 0)
        self.sub = QLabel("在线", self.status_wrap)
        self.sub.setObjectName("TopBarSub")
        self.sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.sub.setMinimumWidth(36)
        self.sub.installEventFilter(self)
        slay.addWidget(self.sub, 1)
        lay.addWidget(self.status_wrap, 1)

        # 元素 3a：伴侣小屋切换按钮（二合一模式）
        self.room_btn = QPushButton("小屋", self)
        self.room_btn.setObjectName("RoomModeBtn")
        self.room_btn.setProperty("active", "false")
        self.room_btn.setFixedHeight(PILL_HEIGHT)
        self.room_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.room_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.room_btn.setToolTip("打开伴侣小屋 / 门廊明信片 / 自然记忆本")
        self.room_btn.clicked.connect(self.room_toggled.emit)
        lay.addWidget(self.room_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # 元素 3：通话按钮（Lucide 线性 phone SVG + 纯净文字）
        self.call_btn = QPushButton("通话", self)
        self.call_btn.setObjectName("CallModeBtn")
        self.call_btn.setProperty("calling", "false")
        self.call_btn.setFixedHeight(PILL_HEIGHT)
        self.call_btn.setIcon(render_svg_icon("phone", color=ACCENT, size=ICON_PILL))
        self.call_btn.setIconSize(QSize(ICON_PILL, ICON_PILL))
        self.call_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.call_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.call_btn.setToolTip("开启免按键全双工语音通话（豆包级：说完就回、随时插嘴打断）")
        self.call_btn.clicked.connect(self.call_toggled.emit)
        lay.addWidget(self.call_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # 元素 4：⋯ 更多菜单（Lucide 线性 more-horizontal SVG）
        self.more_btn = QPushButton("", self)
        self.more_btn.setObjectName("TopBarMoreBtn")
        self.more_btn.setFixedSize(PILL_HEIGHT, PILL_HEIGHT)
        self.more_btn.setIcon(
            render_svg_icon("more-horizontal", color=ICON_DEFAULT, size=ICON_TOPBAR)
        )
        self.more_btn.setIconSize(QSize(ICON_TOPBAR, ICON_TOPBAR))
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more_btn.setToolTip("语音模式与播放选项")
        self.more_btn.clicked.connect(self._show_more_menu)
        lay.addWidget(self.more_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def _build_more_menu(self):
        self.more_menu = QMenu(self)
        self.more_menu.setObjectName("TopBarMoreMenu")
        self.reply_mode_action = self.more_menu.addAction("语音回复模式")
        self.reply_mode_action.setCheckable(True)
        self.reply_mode_action.triggered.connect(self._on_menu_reply_mode)

        self.autoplay_action = self.more_menu.addAction("收到语音自动播放")
        self.autoplay_action.setCheckable(True)
        self.autoplay_action.triggered.connect(self._on_menu_autoplay)

        self.more_menu.addSeparator()
        self.search_session_action = self.more_menu.addAction("搜索本会话 (Ctrl+F)")
        self.search_session_action.triggered.connect(self.search_requested.emit)
        self.growth_journal_action = self.more_menu.addAction("大肥鱼成长日志")
        self.growth_journal_action.triggered.connect(self.growth_journal_requested.emit)

        self.more_menu.addSeparator()
        self.voice_status_action = self.more_menu.addAction("语音状态：在线")
        self.voice_status_action.setEnabled(False)
        self.voice_status_action.triggered.connect(self._on_menu_voice_status)

    def _build_compat_controls(self):
        """隐藏兼容代理按钮：不占顶栏可见元素，保持旧测试与外部属性引用向后兼容。"""
        self._compat_box = QWidget(self)
        self._compat_box.hide()
        self.autoplay_btn = QPushButton(self._compat_box)
        self.autoplay_btn.setObjectName("AutoplayModeBtn")
        self.autoplay_btn.clicked.connect(self._toggle_autoplay)
        self.mode_btn = QPushButton(self._compat_box)
        self.mode_btn.setObjectName("ReplyModeBtn")
        self.mode_btn.clicked.connect(self._toggle_reply_mode)

    def _show_more_menu(self):
        self._sync_mode_btn()
        self.more_menu.popup(self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft()))

    def _on_menu_reply_mode(self, checked: bool):
        self._voice_reply = bool(checked)
        self._sync_mode_btn()
        self.reply_mode_changed.emit(self._voice_reply)

    def _on_menu_autoplay(self, checked: bool):
        self._autoplay = bool(checked)
        self._sync_mode_btn()
        self.autoplay_changed.emit(self._autoplay)

    def _on_menu_voice_status(self):
        if self._voice_srv_state == "offline":
            self.voice_status_clicked.emit()

    # ---- 回复形式 & 自动播放切换 ----
    def set_reply_mode(self, voice: bool):
        """外部（配置加载）设置回复形式，不触发信号。"""
        self._voice_reply = bool(voice)
        self._sync_mode_btn()

    def set_autoplay(self, on: bool):
        """外部（配置加载/设置页）同步自动播放状态，不触发信号。"""
        self._autoplay = bool(on)
        self._sync_mode_btn()

    def set_voice_enabled(self, enabled: bool):
        """外部同步设置页「启用语音」总开关状态。"""
        self._voice_master_on = bool(enabled)
        self._sync_mode_btn()

    def set_room_active(self, active: bool):
        """同步顶栏「小屋」按钮的激活态。"""
        on = bool(active)
        self.room_btn.setProperty("active", "true" if on else "false")
        self.room_btn.setText("返回聊天" if on else "小屋")
        st = self.room_btn.style()
        if st is not None:
            st.unpolish(self.room_btn)
            st.polish(self.room_btn)

    def set_call_active(self, active: bool):
        """同步顶栏「通话」按钮高亮状态与图标色。"""
        try:
            self.call_btn.setProperty("calling", "true" if active else "false")
            self.call_btn.setText("通话中" if active else "通话")
            icon_color = ICON_ON_ACCENT if active else ACCENT
            self.call_btn.setIcon(render_svg_icon("phone", color=icon_color, size=ICON_PILL))
            self.call_btn.style().unpolish(self.call_btn)
            self.call_btn.style().polish(self.call_btn)
            self.call_active_changed.emit(bool(active))
        except Exception:
            pass

    def set_voice_service_state(self, state: str):
        """更新顶栏状态点与副标题：''=在线 / ready=语音就绪 / loading=预热中 / offline=未启动（可点）。"""
        self._voice_srv_state = str(state or "")
        labels = {
            "fish_ready": ("在线 · Fish", "云端仿真人李诗雅，断网自动回退本地 GPT-SoVITS", "online"),
            "ready": ("在线 · 语音就绪", "", "online"),
            "loading": ("在线 · 语音预热中…", "模型正在后台加载，完成后即可开口", "loading"),
            "offline": ("在线 · 语音未启动（点此启动）", "点击后台拉起 GPT-SoVITS(9882)", "offline"),
        }
        txt, tip, dot_state = labels.get(self._voice_srv_state, ("在线", "", "online"))
        try:
            self.sub.setText(txt)
            self.sub.setToolTip(tip)
            self.sub.setCursor(
                Qt.CursorShape.PointingHandCursor
                if self._voice_srv_state == "offline"
                else Qt.CursorShape.ArrowCursor)
            self.status_dot.setProperty("state", dot_state)
            self.status_dot.style().unpolish(self.status_dot)
            self.status_dot.style().polish(self.status_dot)
            self.voice_status_action.setText(f"语音状态：{txt}")
            self.voice_status_action.setEnabled(self._voice_srv_state == "offline")
        except Exception:
            pass

    def _toggle_autoplay(self):
        self._autoplay = not self._autoplay
        self._sync_mode_btn()
        self.autoplay_changed.emit(self._autoplay)

    def _toggle_reply_mode(self):
        self._voice_reply = not self._voice_reply
        self._sync_mode_btn()
        self.reply_mode_changed.emit(self._voice_reply)

    def _sync_mode_btn(self):
        try:
            can_autoplay = bool(self._voice_reply and self._voice_master_on)
            self.reply_mode_action.setChecked(bool(self._voice_reply))
            self.reply_mode_action.setText(
                "🗣 语音回复（总开关已关）"
                if (self._voice_reply and not self._voice_master_on)
                else ("🗣 语音回复" if self._voice_reply else "💬 文字回复（点击切语音）")
            )
            self.autoplay_action.setEnabled(can_autoplay)
            self.autoplay_action.setChecked(bool(self._autoplay))
            self.autoplay_action.setText(
                "🔊 收到语音自动播放" if self._autoplay else "🔇 收到语音静音（手动点播）"
            )

            # 同步隐藏兼容代理控件
            self.autoplay_btn.setVisible(can_autoplay)
            self.autoplay_btn.setText("🔊" if self._autoplay else "🔇")
            if self._voice_reply:
                self.mode_btn.setText("🗣 语音" if self._voice_master_on else "🗣 语音(关)")
            else:
                self.mode_btn.setText("💬 文字")
        except Exception as ex:
            log("[聊天] 刷新顶栏模式菜单失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    # ---- 改名 ----
    def set_name(self, name):
        try:
            self.title.setText((name or "").strip() or PET_NAME_DEFAULT)
        except Exception:
            pass

    def eventFilter(self, obj, event):
        _sub = getattr(self, "sub", None)
        if _sub is not None and obj is _sub and event.type() == QEvent.Type.MouseButtonRelease:
            if getattr(self, "_voice_srv_state", "") == "offline":
                self.voice_status_clicked.emit()
                return True
        _ed = getattr(self, "_edit", None)
        if obj is self.title and event.type() == QEvent.Type.MouseButtonDblClick:
            self._begin_rename()
            return True
        if _ed is not None and obj is _ed and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._commit_rename()
                return True
            if key == Qt.Key.Key_Escape:
                self._cancel_rename()
                return True
        if _ed is not None and obj is _ed and event.type() == QEvent.Type.FocusOut:
            self._commit_rename()
            return False
        return super().eventFilter(obj, event)

    def _begin_rename(self):
        if self._edit is not None:
            return
        try:
            from PySide6.QtWidgets import QLineEdit
            lay = self.layout()
            self._edit = QLineEdit(self.title.text(), self)
            self._edit.setObjectName("TopBarRename")
            self._edit.setFixedWidth(140)
            self._edit.selectAll()
            self._edit.installEventFilter(self)
            idx = lay.indexOf(self.title)
            self.title.hide()
            lay.insertWidget(idx, self._edit)
            self._edit.setFocus()
        except Exception as ex:
            log("[聊天] 开始改名失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            self._edit = None

    def _commit_rename(self):
        if self._edit is None:
            return
        try:
            new = (self._edit.text() or "").strip()[:20]
            self._end_edit()
            if not new:
                return
            if new != self.title.text():
                self.set_name(new)
                self.name_changed.emit(new)
        except Exception as ex:
            log("[聊天] 提交改名失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _cancel_rename(self):
        self._end_edit()

    def _end_edit(self):
        try:
            if self._edit is None:
                return
            lay = self.layout()
            lay.removeWidget(self._edit)
            self._edit.deleteLater()
            self._edit = None
            self.title.show()
        except Exception:
            self._edit = None
