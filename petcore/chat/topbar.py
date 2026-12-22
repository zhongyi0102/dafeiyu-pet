# -*- coding: utf-8 -*-
"""聊天顶部栏控件（从 chat.py 拆出，保持 petcore/chat.py 行数预算）。"""
import logging

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from petcore.consts import CHAT_TOP_BAR_H, PET_NAME_DEFAULT, log


class ChatTopBar(QWidget):
    """聊天顶部栏：标题 + 在线状态 + 回复形式与自动播切换。标题双击可改名。"""

    name_changed = Signal(str)      # 用户改了显示名
    reply_mode_changed = Signal(bool)   # 回复形式切换：True=语音 False=文字
    autoplay_changed = Signal(bool)     # 聊天语音自动播放切换：True=自动播 False=静音手动播
    voice_status_clicked = Signal()     # 顶栏语音未启动提示被点击（触发一键拉起）
    call_toggled = Signal()             # 顶栏「📞 通话」全双工语音通话开关

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatTopBar")
        self.setFixedHeight(CHAT_TOP_BAR_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(8)

        self.title = QLabel(PET_NAME_DEFAULT)
        self.title.setObjectName("TopBarTitle")
        self.title.setToolTip("双击改名")
        self.title.setCursor(Qt.CursorShape.IBeamCursor)
        self.title.installEventFilter(self)
        lay.addWidget(self.title)

        self.sub = QLabel("在线")
        self.sub.setObjectName("TopBarSub")
        self.sub.installEventFilter(self)
        self._voice_srv_state = ""
        lay.addWidget(self.sub)
        lay.addStretch(1)

        # 语音自动播放快捷钮（仅语音模式显示，与设置页双向同步）
        self._autoplay = True
        self._voice_master_on = True
        self.autoplay_btn = QPushButton(self)
        self.autoplay_btn.setObjectName("AutoplayModeBtn")
        self.autoplay_btn.setFixedSize(28, 26)
        self.autoplay_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.autoplay_btn.setStyleSheet(
            "QPushButton{border:1px solid #d7dce6;border-radius:13px;"
            "background:#f7f8fb;font-size:13px;padding:0;}"
            "QPushButton:hover{background:#edf1f8;}")
        self.autoplay_btn.clicked.connect(self._toggle_autoplay)
        lay.addWidget(self.autoplay_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # 回复形式切换：文字 💬 / 语音 🗣（二选一）
        self._voice_reply = False
        self.mode_btn = QPushButton(self)
        self.mode_btn.setObjectName("ReplyModeBtn")
        self.mode_btn.setFixedHeight(26)
        self.mode_btn.setFixedWidth(88)
        self.mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_btn.setToolTip(
            "回复形式：语音=只出语音条；文字=只出文字气泡。\n"
            "「唱/念」等明确要求不受影响。")
        self.mode_btn.clicked.connect(self._toggle_reply_mode)
        lay.addWidget(self.mode_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.call_btn = QPushButton("📞 通话", self)
        self.call_btn.setObjectName("CallModeBtn")
        self.call_btn.setProperty("calling", "false")
        self.call_btn.setFixedHeight(26)
        self.call_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.call_btn.setToolTip("开启免按键全双工语音通话（豆包级：说完就回、随时插嘴打断）")
        self.call_btn.clicked.connect(self.call_toggled.emit)
        lay.addWidget(self.call_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._sync_mode_btn()

        # 双击时临时替换成输入框
        self._edit = None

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

    def set_call_active(self, active: bool):
        """同步顶栏「📞 通话」按钮高亮状态。"""
        try:
            self.call_btn.setProperty("calling", "true" if active else "false")
            self.call_btn.setText("📞 通话中" if active else "📞 通话")
            self.call_btn.style().unpolish(self.call_btn)
            self.call_btn.style().polish(self.call_btn)
        except Exception:
            pass

    def set_voice_service_state(self, state: str):
        """更新顶栏副标题：''=在线 / ready=语音就绪 / loading=预热中 / offline=未启动（可点）。"""
        self._voice_srv_state = str(state or "")
        labels = {
            "fish_ready": ("在线 · Fish 李诗雅", "云端仿真人李诗雅，断网自动回退本地 GPT-SoVITS"),
            "ready": ("在线 · 语音就绪", ""),
            "loading": ("在线 · 语音预热中…", "模型正在后台加载，完成后即可开口"),
            "offline": ("在线 · 语音未启动（点此启动）", "点击后台拉起 GPT-SoVITS(9882)"),
        }
        txt, tip = labels.get(self._voice_srv_state, ("在线", ""))
        try:
            self.sub.setText(txt)
            self.sub.setToolTip(tip)
            self.sub.setCursor(
                Qt.CursorShape.PointingHandCursor
                if self._voice_srv_state == "offline"
                else Qt.CursorShape.ArrowCursor)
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
            self.autoplay_btn.setVisible(bool(self._voice_reply and self._voice_master_on))
            self.autoplay_btn.setText("🔊" if self._autoplay else "🔇")
            self.autoplay_btn.setToolTip(
                "收到语音自动边合成边播（点击改为仅生成语音条）"
                if self._autoplay else
                "当前静音：只生成语音条由你手动点播（点击恢复自动播放）")
            if self._voice_reply:
                self.mode_btn.setText("🗣 语音" if self._voice_master_on else "🗣 语音(关)")
                self.mode_btn.setToolTip(
                    "当前：语音回复（只出语音条）。点击切换为文字回复。"
                    if self._voice_master_on else
                    "语音总开关已在 设置 → 语音 中关闭，当前按文字回复。")
                self.mode_btn.setProperty("modeVoice", bool(self._voice_master_on))
                self.mode_btn.setProperty("modeText", not bool(self._voice_master_on))
            else:
                self.mode_btn.setText("💬 文字")
                self.mode_btn.setToolTip(
                    "当前：文字回复（只出文字气泡）。点击切换为语音回复。")
                self.mode_btn.setProperty("modeVoice", False)
                self.mode_btn.setProperty("modeText", True)
            self.mode_btn.style().unpolish(self.mode_btn)
            self.mode_btn.style().polish(self.mode_btn)
            self.mode_btn.update()
        except Exception as ex:
            log("[聊天] 刷新回复形式按钮失败: %s: %s"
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
