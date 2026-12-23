# -*- coding: utf-8 -*-
"""sing_dialog.py — 点歌整合弹窗（全曲翻唱 vs 20s 速唱 + 音色参考 + 预估耗时）。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)


def discover_voice_refs(base_dir: str = "") -> list[tuple[str, str]]:
    """扫描现有音色参考文件（零硬编码，找不到则仅返回默认项）。"""
    refs: list[tuple[str, str]] = [("默认大肥鱼音色", "")]
    if not base_dir:
        return refs
    ref_dir = os.path.join(base_dir, "voice-server", "refs")
    if not os.path.isdir(ref_dir):
        return refs
    try:
        for fn in sorted(os.listdir(ref_dir)):
            if fn.lower().endswith((".wav", ".mp3", ".flac")):
                label = os.path.splitext(fn)[0]
                refs.append((label, os.path.join(ref_dir, fn)))
    except OSError:
        pass
    return refs


class SingRequestDialog(QDialog):
    """整合点歌弹窗：歌名/链接 + 全曲/20s 速唱切换 + 音色参考 + 预估耗时。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        initial_query: str = "",
        base_dir: str = "",
    ):
        super().__init__(parent)
        self.setObjectName("SingRequestDialog")
        self.setWindowTitle("🎵 点歌翻唱")
        self.setMinimumWidth(340)
        self.setMaximumWidth(440)
        self._refs = discover_voice_refs(base_dir)
        self._build_ui(initial_query)

    def _build_ui(self, initial_query: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        lbl = QLabel("想听大肥鱼唱哪首歌？", self)
        lbl.setObjectName("SingDialogHeading")
        root.addWidget(lbl)

        self.query_input = QLineEdit(initial_query or "", self)
        self.query_input.setObjectName("SingQueryInput")
        self.query_input.setPlaceholderText("输入歌名、歌手或链接，例如：晴天 周杰伦")
        self.query_input.setFixedHeight(32)
        self.query_input.returnPressed.connect(self._on_submit)
        root.addWidget(self.query_input)

        # 模式选择：全曲 vs 20s 速唱
        mode_row = QHBoxLayout()
        mode_row.setSpacing(12)
        self.mode_group = QButtonGroup(self)
        self.full_radio = QRadioButton("全曲翻唱（~3-4m）", self)
        self.quick_radio = QRadioButton("20s 速唱（~25s）", self)
        self.full_radio.setChecked(True)
        self.mode_group.addButton(self.full_radio, 0)
        self.mode_group.addButton(self.quick_radio, 1)
        self.full_radio.toggled.connect(self._refresh_eta_hint)
        self.quick_radio.toggled.connect(self._refresh_eta_hint)
        mode_row.addWidget(self.full_radio)
        mode_row.addWidget(self.quick_radio)
        mode_row.addStretch(1)
        root.addLayout(mode_row)

        # 音色参考选择
        ref_row = QHBoxLayout()
        ref_row.setSpacing(8)
        ref_row.addWidget(QLabel("音色参考：", self), 0)
        self.ref_combo = QComboBox(self)
        for label, path in self._refs:
            self.ref_combo.addItem(label, path)
        ref_row.addWidget(self.ref_combo, 1)
        root.addLayout(ref_row)

        # 预估耗时与非阻塞提示
        self.eta_label = QLabel("", self)
        self.eta_label.setObjectName("SingEtaHint")
        self.eta_label.setWordWrap(True)
        root.addWidget(self.eta_label)
        self._refresh_eta_hint()

        # 底部按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton("取消", self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_btn)

        self.submit_btn = QPushButton("开始翻唱", self)
        self.submit_btn.setObjectName("SingSubmitBtn")
        self.submit_btn.setDefault(True)
        self.submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.submit_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(self.submit_btn)
        root.addLayout(btn_row)

    def _refresh_eta_hint(self) -> None:
        if self.quick_radio.isChecked():
            self.eta_label.setText(
                "⚡ 20s 副歌高潮速唱：云端 T4 约 25 秒、本地约 1 分钟；后台运行期间可继续聊天。"
            )
        else:
            self.eta_label.setText(
                "🎵 完整版翻唱：云端 T4 约 3–4 分钟；若当前已有翻唱任务，将自动进入 FIFO 队列等待。"
            )

    def _on_submit(self) -> None:
        if not self.query_text():
            self.query_input.setFocus()
            return
        self.accept()

    def query_text(self) -> str:
        return (self.query_input.text() or "").strip()

    def is_quick(self) -> bool:
        return bool(self.quick_radio.isChecked())

    def selected_ref(self) -> str:
        return str(self.ref_combo.currentData() or "")
