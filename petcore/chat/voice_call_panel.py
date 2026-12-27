# -*- coding: utf-8 -*-
"""voice_call_panel.py — 全双工语音通话内嵌面板组件（从 voice_call.py 拆出）。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from petcore.chat.voice_call_helpers import _CallSpectrum

_STATE_META = {
    "listening": ("#3b82f6", "聆听中 · 直接说话即可"),
    "hearing": ("#e85d5d", "听到你在说…"),
    "thinking": ("#8b5cf6", "大肥鱼思考中…"),
    "speaking": ("#14b8a6", "大肥鱼正在说 · 随时可插嘴"),
    "singing": ("#f59e0b", "翻唱中 · 已自动暂停收麦"),
    "muted": ("#94a3b8", "麦克风已静音"),
}


_SENS_ORDER = ("normal", "quick", "patient")
_SENS_LABELS = {
    "quick": "打断:快",
    "normal": "打断:标准",
    "patient": "打断:耐心",
}


class VoiceCallPanel(QFrame):
    """豆包风格全双工语音通话面板（嵌入聊天顶栏下方，不挡聊天与工具）。"""

    mute_toggled = Signal(bool)
    screen_toggled = Signal(bool)
    barge_in_clicked = Signal()
    hangup_clicked = Signal()
    sensitivity_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("VoiceCallPanel")
        self._muted = False
        self._screen_on = False
        self._offline_fallback = False
        self._sensitivity = "normal"
        self._base_status = "聆听中 · 直接说话即可"

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)

        self._spec = _CallSpectrum(self)
        top.addWidget(self._spec, 0)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(2)
        self._status = QLabel("聆听中 · 直接说话即可")
        self._status.setObjectName("CallStatusLabel")
        self._sub = QLabel("支持随时插嘴打断 · 看屏 / 记待办 / 聊天全互通")
        self._sub.setObjectName("CallSubLabel")
        txt_col.addWidget(self._status)
        txt_col.addWidget(self._sub)
        top.addLayout(txt_col, 1)

        self._screen_btn = QPushButton("🖥 看屏")
        self._screen_btn.setObjectName("CallScreenBtn")
        self._screen_btn.setProperty("active", "false")
        self._screen_btn.setFixedHeight(28)
        self._screen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._screen_btn.setToolTip("开启后每次说话自动静默截屏发给大肥鱼看")
        self._screen_btn.clicked.connect(self._on_screen)
        top.addWidget(self._screen_btn, 0)

        self._mute_btn = QPushButton("🎙 静音")
        self._mute_btn.setObjectName("CallMuteBtn")
        self._mute_btn.setFixedHeight(28)
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.clicked.connect(self._on_mute)
        top.addWidget(self._mute_btn, 0)

        self._sens_btn = QPushButton(_SENS_LABELS["normal"])
        self._sens_btn.setObjectName("CallSensBtn")
        self._sens_btn.setFixedHeight(28)
        self._sens_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sens_btn.setToolTip("点击切换插嘴打断灵敏度：标准 / 快 / 耐心")
        self._sens_btn.clicked.connect(self._on_sens)
        top.addWidget(self._sens_btn, 0)

        self._cut_btn = QPushButton("✋ 打断")
        self._cut_btn.setObjectName("CallCutBtn")
        self._cut_btn.setFixedHeight(28)
        self._cut_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cut_btn.clicked.connect(self.barge_in_clicked.emit)
        top.addWidget(self._cut_btn, 0)

        self._hang_btn = QPushButton("挂断")
        self._hang_btn.setObjectName("CallHangBtn")
        self._hang_btn.setFixedHeight(28)
        self._hang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hang_btn.clicked.connect(self.hangup_clicked.emit)
        top.addWidget(self._hang_btn, 0)

        root.addLayout(top)

    @property
    def screen_enabled(self) -> bool:
        return bool(self._screen_on)

    @property
    def sensitivity(self) -> str:
        return self._sensitivity

    @staticmethod
    def _norm_sens(mode) -> str:
        m = str(mode or "").strip().lower()
        return m if m in _SENS_LABELS else "normal"

    def _refresh_sens_btn(self) -> None:
        self._sens_btn.setText(_SENS_LABELS.get(self._sensitivity, "打断:标准"))

    def _on_sens(self) -> None:
        idx = _SENS_ORDER.index(self._sensitivity)
        self.set_sensitivity(_SENS_ORDER[(idx + 1) % len(_SENS_ORDER)], emit=True)

    def set_sensitivity(self, mode: str, *, emit: bool = False) -> str:
        norm = self._norm_sens(mode)
        self._sensitivity = norm
        self._refresh_sens_btn()
        if emit:
            self.sensitivity_changed.emit(norm)
        return norm

    def _refresh_screen_btn(self) -> None:
        self._screen_btn.setText("🖥 看屏中" if self._screen_on else "🖥 看屏")
        self._screen_btn.setProperty("active", "true" if self._screen_on else "false")
        st = self._screen_btn.style()
        if st is not None:
            st.unpolish(self._screen_btn)
            st.polish(self._screen_btn)

    def _on_screen(self) -> None:
        self._screen_on = not self._screen_on
        self._refresh_screen_btn()
        self.screen_toggled.emit(self._screen_on)

    def _on_mute(self) -> None:
        self._muted = not self._muted
        self._mute_btn.setText("🔇 已静音" if self._muted else "🎙 静音")
        self.mute_toggled.emit(self._muted)

    def _render_status(self) -> None:
        base = self._base_status or "聆听中 · 直接说话即可"
        txt = f"{base} · 离线本地李诗雅" if self._offline_fallback else base
        self._status.setText(txt)

    def set_offline_fallback(self, active: bool) -> None:
        flag = bool(active)
        if flag == self._offline_fallback:
            return
        self._offline_fallback = flag
        self._render_status()

    def set_call_state(self, state: str, label: str) -> None:
        color, default_label = _STATE_META.get(state, ("#3b82f6", label))
        self._spec.set_color(color)
        self._base_status = label or default_label
        self._render_status()
        self._cut_btn.setVisible(state in ("speaking", "thinking"))

    def set_subtitle(self, text: str) -> None:
        s = (text or "").strip()
        if s:
            self._sub.setText(s[:48] + ("…" if len(s) > 48 else ""))

    def set_level(self, lvl: float) -> None:
        self._spec.push_level(lvl)

    def reset_ui(self) -> None:
        self._muted = False
        self._screen_on = False
        self._offline_fallback = False
        self._mute_btn.setText("🎙 静音")
        self._refresh_screen_btn()
        self.set_call_state("listening", "聆听中 · 直接说话即可")
        self._sub.setText("支持随时插嘴打断 · 看屏 / 记待办 / 聊天全互通")
