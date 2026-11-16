# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 聊天窗口、消息气泡、记忆存储与后台请求线程。

从 桌宠.py 拆分（第 23 批重构）。
"""
import base64
import datetime
import html
import json
import logging
import math
import os
import random
import re
import shutil
import sys
import threading
import time
import traceback

import requests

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
                               QAbstractItemView)

from petcore.consts import *          # noqa: F401,F403
from petcore.wrapped_text import WrappedPlainLabel, WrappedListDelegate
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

# 兼容原导入入口；存储与后台请求不再依赖窗口。
from petcore.memory_store import MemoryStore  # noqa: F401
from petcore.chat_workers import ChatWorker, SummaryWorker  # noqa: F401


def build_sing_hint(song_name=""):
    """唱歌场景的 system 追加指令。

    song_name: 曲库实际会播放的歌名。给了就明确要求模型唱这首——
    保证屏幕上的歌词和语音条里的音频是同一首。
    """
    base = (
        "\n\n【这一轮是唱歌请求——必须遵守】\n"
        "用户要你唱歌。你已经决定唱一首歌，**必须真的输出歌词**，"
        "不能写「我不好意思唱」这类推脱的话。\n"
        "格式：\n"
        "1. 开头一句很短的铺垫（不超过 15 字，不要括号动作，"
        "语气遵循人设）\n"
        "2. 直接输出歌词，每句一行，4~8 行\n"
        "3. 不写括号舞台动作\n"
        "4. 结尾最多一句短评\n")
    if song_name:
        base += (
            "\n【重要】你已经唱的是《%s》——输出**这首歌的歌词**"
            "（4~8 行），不要唱别的歌。\n" % song_name)
    return base


def _wav_duration(path):
    """从 WAV 头读精确时长（秒）。失败返回 0.0。"""
    try:
        import wave
        with wave.open(path, "rb") as w:
            fr = w.getframerate() or 1
            return w.getnframes() / float(fr)
    except Exception:
        return 0.0


def _fmt_time(ts):
    """时间戳 → 显示文本（三档）。

    今天 → 「14:32」
    昨天 → 「昨天 14:32」
    更早 → 「10月20日 14:32」
    """
    import datetime
    try:
        dt = datetime.datetime.fromtimestamp(float(ts))
    except Exception:
        return ""
    now = datetime.datetime.now()
    hm = dt.strftime("%H:%M")
    d = dt.date()
    today = now.date()
    if d == today:
        return hm
    if d == today - datetime.timedelta(days=1):
        return "昨天 " + hm
    return "%d月%d日 %s" % (dt.month, dt.day, hm)


# 相邻两条消息间隔超过这个秒数才插时间分隔线
TIME_GAP_SEC = 300

# 主动搭话占位符（历史里保留，界面不渲染为用户气泡）
PROACTIVE_PLACEHOLDERS = ("[主动搭话]", "[主动打招呼]",
                          "[宠物主动搭话]")


def _is_proactive_placeholder(text):
    """该用户消息是否是主动搭话占位符。"""
    t = (text or "").strip()
    return t in PROACTIVE_PLACEHOLDERS


def _proactive_label_text(text):
    """占位符 → 气泡上的小灰标签文字。"""
    t = (text or "").strip()
    if t == "[主动打招呼]":
        return "主动打招呼"
    return "主动搭话"


def _fmt_size(n):
    """字节数 → 人类可读。"""
    try:
        n = float(n or 0)
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.0f %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f GB" % n


def _needs_time_divider(prev_ts, cur_ts):
    """两条消息之间是否要插时间线（间隔 > 5 分钟或跨天）。"""
    try:
        a, b = float(prev_ts), float(cur_ts)
    except Exception:
        return True
    if b - a < 0 or b - a >= TIME_GAP_SEC:
        return True
    import datetime
    try:
        return (datetime.datetime.fromtimestamp(a).date()
                != datetime.datetime.fromtimestamp(b).date())
    except Exception:
        return False


class PersonaDialog(QDialog):
    """人设编辑弹窗。

    为了不重复实现 20 多个方法，直接复用 SettingsWindow 里已有的
    人设控件与逻辑：把 self.persona_edit 等控件临时接到本对话框显示，
    关闭时还原回父窗口。
    """

    def __init__(self, parent, settings_win):
        super().__init__(parent)
        self.sw = settings_win
        self.setWindowTitle("人设")
        self.setModal(True)
        self.setMinimumWidth(520)
        try:
            from PySide6.QtGui import QShortcut, QKeySequence
            _sc = QShortcut(QKeySequence("Esc"), self)
            _sc.activated.connect(self.accept)
        except Exception:
            pass

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        # 说明（复用设置页那条，带可点击 i）
        head = QHBoxLayout()
        lb = QLabel("人设内容")
        lb.setStyleSheet("font-size:12.5px;color:#2c3040;")
        head.addWidget(lb)
        head.addStretch(1)
        head.addWidget(settings_win._info_btn(
            "人设",
            "这段是桌宠风格的唯一来源：作为 system 开头发给模型，"
            "也决定固定台词的语气。留空 = 无风格。\n"
            "回复的详细程度也由这里决定——想限制长度就写"
            "「每次回复控制在 80 字以内」，不写则不限制。\n"
            "固定不变才有利于前缀缓存；改完缓存会失效一次，建议新开一个对话。"))
        lay.addLayout(head)

        # 人设页容器（和台词页二选一显示）
        self._page_persona = QWidget()
        _pl = QVBoxLayout(self._page_persona)
        _pl.setContentsMargins(0, 0, 0, 0)
        _pl.setSpacing(8)

        # 把人设输入框临时搬进来
        self._edit = settings_win.persona_edit
        _pl.addWidget(self._edit, 1)

        # 按钮行
        row = QHBoxLayout()
        row.setSpacing(6)
        b_save = QPushButton("保存人设")
        b_save.clicked.connect(settings_win._save_persona)
        row.addWidget(b_save)
        b_import = QPushButton("导入文件")
        b_import.setToolTip(
            "从 .md / .txt 等文本文件读入人设（追加到现有内容后面）")
        b_import.clicked.connect(self._import_persona_file)
        row.addWidget(b_import)
        self._btn_lines = QPushButton("查看/编辑台词")
        self._btn_lines.setCheckable(True)
        self._btn_lines.setToolTip("在同一窗口内切换到台词编辑")
        self._btn_lines.clicked.connect(self._toggle_lines_page)
        row.addWidget(self._btn_lines)
        row.addStretch(1)
        _pl.addLayout(row)

        # 导入结果提示（人设页专用）
        self._import_hint = QLabel("")
        self._import_hint.setWordWrap(True)
        self._import_hint.setStyleSheet("color:#d08a00;font-size:11px;")
        self._import_hint.hide()
        _pl.addWidget(self._import_hint)

        # 状态行
        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet("color:#8a8f9c;font-size:11px;")
        _pl.addWidget(self._status)
        lay.addWidget(self._page_persona, 1)

        # ---- 台词页（默认隐藏，点按钮切换）----
        self._page_lines = self._build_lines_page()
        self._page_lines.hide()
        lay.addWidget(self._page_lines, 1)

        self.resize(620, 440)
        self._refresh_status()

    def _import_persona_file(self):
        """导入人设：支持文本 / JSON 角色卡 / PNG 内嵌角色卡。"""
        try:
            from PySide6.QtWidgets import QFileDialog
            from petcore import chat_attach as CA
            from petcore import card_reader as CR
            exts = " ".join("*" + e for e in CA.TEXT_EXTS)
            path, _ = QFileDialog.getOpenFileName(
                self, "导入人设文件", "",
                "人设卡 (*.json *.png);;"
                "文本文件 (%s);;"
                "所有文件 (*)" % exts)
            if not path:
                return

            ok, text, name, greeting, note = CR.read_card(
                path, text_reader=CA.read_text_file)
            if not ok:
                QMessageBox.warning(self, "导入失败", note or "无法识别该文件")
                return

            text = (text or "").strip()
            if not text:
                QMessageBox.information(self, "导入", "文件里没有人设内容。")
                return

            # 追加到现有内容后面（不覆盖，避免误丢已写好的）
            cur = self._edit.toPlainText().rstrip()
            if cur:
                merged = cur + "\n\n" + text
                msg = "已追加 %d 字（原 %d 字，合计 %d 字）· %s" % (
                    len(text), len(cur), len(merged), note)
            else:
                merged = text
                msg = "已导入 %d 字 · %s" % (len(text), note)
            if name:
                msg += " · 角色名「%s」" % name
            if greeting:
                msg += " · 已保存开场白"
                self.sw.app.cfg["persona_greeting"] = greeting[:500]
                self.sw.app.save_cfg()
            self._import_hint.setText(msg)
            self._import_hint.show()
            self._edit.setPlainText(merged)
            self._refresh_status()
        except Exception as ex:
            log("[人设] 导入失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            QMessageBox.warning(self, "导入失败", str(ex))

    def _build_lines_page(self):
        """台词查看/编辑页（内嵌，不弹新窗口）。"""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        tip = QLabel(
            "这里显示当前人设已生成的台词池。人设为空或某池未生成时，"
            "该池使用中性台词。修改后点「保存修改」写入缓存。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8a8f9c;font-size:11px;")
        v.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("台词池"))
        self._pool_box = QComboBox()
        self._pool_box.currentIndexChanged.connect(self._load_pool)
        row.addWidget(self._pool_box, 1)
        v.addLayout(row)

        self._lines_edit = QTextEdit()
        self._lines_edit.setStyleSheet(
            "QTextEdit{background:#ffffff;border:1px solid #dfe3ec;"
            "border-radius:8px;padding:8px;font-size:12px;}")
        v.addWidget(self._lines_edit, 1)

        brow = QHBoxLayout()
        brow.setSpacing(6)
        b_save = QPushButton("保存修改")
        b_save.clicked.connect(self._save_pool)
        brow.addWidget(b_save)
        b_reset = QPushButton("该池恢复中性")
        b_reset.clicked.connect(self._reset_pool)
        brow.addWidget(b_reset)
        brow.addSpacing(12)
        b_regen = QPushButton("重新生成台词")
        b_regen.setToolTip("按当前人设重新生成全部台词池（耗 token）")
        b_regen.clicked.connect(self._regen_all)
        brow.addWidget(b_regen)
        brow.addStretch(1)
        v.addLayout(brow)

        self._lines_hint = QLabel("")
        self._lines_hint.setWordWrap(True)
        self._lines_hint.setStyleSheet("color:#8a8f9c;font-size:11px;")
        v.addWidget(self._lines_hint)

        self._fill_pools()
        return w

    def _regen_all(self):
        """按当前人设重新生成全部台词池，完成后刷新本页。"""
        try:
            self.sw._regen_persona_lines()
            self._lines_hint.setText("已发起生成，完成后会自动写入缓存")
            # 延迟一下再刷新，给后台线程留时间
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1500, self._fill_pools)
            QTimer.singleShot(1500, self._refresh_status)
        except Exception as ex:
            log("[台词] 重新生成失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _toggle_lines_page(self, on):
        """人设页 ↔ 台词页 切换。"""
        self._page_persona.setVisible(not on)
        self._page_lines.setVisible(bool(on))
        self._btn_lines.setText("返回人设" if on else "查看/编辑台词")
        if on:
            self._fill_pools()

    def _fill_pools(self):
        try:
            from petcore import persona_lines as PL
            cur = self._pool_box.currentData()
            self._pool_box.blockSignals(True)
            self._pool_box.clear()
            names = sorted(PL.POOL_SPECS.keys())
            for n in names:
                hint = PL.POOL_HINTS.get(n, n)
                self._pool_box.addItem(hint, n)     # 显示中文，data 存英文名
            if cur:
                for i in range(self._pool_box.count()):
                    if self._pool_box.itemData(i) == cur:
                        self._pool_box.setCurrentIndex(i)
                        break
            self._pool_box.blockSignals(False)
            self._load_pool()
        except Exception as ex:
            log("[台词] 载入池列表失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _cur_persona(self):
        try:
            from petcore.consts import persona_from_cfg
            return persona_from_cfg(self.sw.app.cfg)
        except Exception:
            return ""

    def _load_pool(self, *a):
        name = (self._pool_box.currentData()
                if hasattr(self, "_pool_box") else "") or ""
        if not name:
            return
        try:
            from petcore import persona_lines as PL
            from petcore.consts import neutral_pool
            p = self._cur_persona()
            pools = PL.get_persona_pools(APP_DIR, p) if p else {}
            lines = pools.get(name)
            if not isinstance(lines, list) or not lines:
                lines = neutral_pool(name)
                self._lines_hint.setText("该池尚未按人设生成，当前显示中性台词")
            else:
                self._lines_hint.setText("该池已按人设生成 %d 句" % len(lines))
            self._lines_edit.setPlainText("\n".join(lines))
        except Exception as ex:
            log("[台词] 载入池失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _save_pool(self):
        name = self._pool_box.currentData() or ""
        p = self._cur_persona()
        if not name:
            return
        if not p:
            QMessageBox.information(
                self, "台词", "人设为空，台词固定使用中性池，无需保存。")
            return
        try:
            from petcore import persona_lines as PL
            raw_lines = (self._lines_edit.toPlainText() or "").split("\n")
            okk, why, clean = PL.validate_pool(name, raw_lines, min_count=1)
            if not clean:
                QMessageBox.warning(self, "台词", "没有合格台词：%s" % why)
                return
            pools = PL.get_persona_pools(APP_DIR, p)
            pools[name] = clean
            PL.save_persona_pools(APP_DIR, p, pools)
            self._lines_hint.setText("已保存 %d 句" % len(clean))
            self._refresh_status()
        except Exception as ex:
            QMessageBox.warning(self, "台词", "保存失败：%s" % ex)

    def _reset_pool(self):
        name = self._pool_box.currentData() or ""
        p = self._cur_persona()
        if not name or not p:
            return
        try:
            from petcore import persona_lines as PL
            pools = PL.get_persona_pools(APP_DIR, p)
            pools.pop(name, None)
            PL.save_persona_pools(APP_DIR, p, pools)
            self._load_pool()
            self._lines_hint.setText("已恢复该池为中性台词")
            self._refresh_status()
        except Exception as ex:
            QMessageBox.warning(self, "台词", "恢复失败：%s" % ex)

    def _refresh_status(self):
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            p = persona_from_cfg(self.sw.app.cfg)
            if not p:
                self._status.setText("当前：无风格（台词用中性池）")
                return
            pools = PL.get_persona_pools(APP_DIR, p) if p else {}
            n = len(pools or {})
            if n:
                self._status.setText(
                    "当前人设 %d 字 · 台词池 %d 个" % (len(p), n))
            else:
                self._status.setText(
                    "当前人设 %d 字 · 尚未生成台词池（用中性池）" % len(p))
        except Exception:
            pass

    def _detach_edit(self):
        """把输入框从本对话框摘出来，归还给设置窗口。

        控件原本就没有父布局（只是预建未加入布局），
        所以要 setParent 回设置窗口，否则本对话框销毁时会连带删除它。
        """
        try:
            self._edit.setParent(self.sw)
            self._edit.hide()
        except Exception:
            pass

    def accept(self):
        self._detach_edit()
        super().accept()

    def reject(self):
        self._detach_edit()
        super().reject()


class DialogParamsDialog(QDialog):
    """对话参数弹窗：上下文条数 / 温度 / Top P / 流式输出。

    从聊天窗口的「设置」菜单进入，改完立即写配置生效。
    """

    def __init__(self, parent, pet):
        super().__init__(parent)
        self.pet = pet
        self.setWindowTitle("对话参数")
        self.setModal(True)
        self.setMinimumWidth(420)
        # Esc 关闭
        try:
            from PySide6.QtGui import QShortcut, QKeySequence
            _sc = QShortcut(QKeySequence("Esc"), self)
            _sc.activated.connect(self.accept)
        except Exception:
            pass
        self.setStyleSheet("""
            QDialog { background: #ffffff; }
            QLabel#DlgLabel {
                font-size: 12.5px; color: #2c3040; background: transparent;
            }
            QLabel#DlgHint {
                font-size: 11px; color: #8a8f9c; background: transparent;
            }
            QSpinBox, QDoubleSpinBox {
                background: #ffffff; border: 1px solid #dfe4ee;
                border-radius: 8px; padding: 4px 6px;
                min-height: 22px; font-size: 12.5px; color: #2c3040;
            }
            QSpinBox:focus, QDoubleSpinBox:focus {
                border: 1px solid #5686fe;
            }
            QSpinBox::up-button, QDoubleSpinBox::up-button,
            QSpinBox::down-button, QDoubleSpinBox::down-button {
                width: 16px; border: none; background: transparent;
            }
            QSlider::groove:horizontal {
                height: 4px; background: #e8ecf3; border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #5686fe; border-radius: 2px;
            }
            QSlider::handle:horizontal {
                width: 14px; height: 14px; margin: -5px 0;
                background: #5686fe; border-radius: 7px;
            }
            QSlider::handle:horizontal:hover { background: #3f6fe8; }
            QPushButton#DialogInfoBtn {
                background: #e3e8f0; color: #5a6376;
                border: 1px solid #d3dae6; border-radius: 9px;
                font-size: 12px; font-weight: 700; padding: 0 0 1px 0;
                font-family: 'Segoe UI', 'Microsoft YaHei UI';
            }
            QPushButton#DialogInfoBtn:hover {
                background: #5686fe; color: #ffffff;
                border-color: #5686fe;
            }
            QPushButton#DialogInfoBtn:pressed {
                background: #3f6fe8; border-color: #3f6fe8;
            }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(4)

        def _row(label, tip, widget):
            bar = QHBoxLayout()
            bar.setContentsMargins(0, 6, 0, 6)
            bar.setSpacing(6)
            lb = QLabel(label)
            lb.setObjectName("DlgLabel")
            bar.addWidget(lb)
            if tip:
                ic = QPushButton("i")
                ic.setObjectName("DialogInfoBtn")
                ic.setFixedSize(18, 18)
                ic.setCursor(Qt.CursorShape.PointingHandCursor)
                ic.setToolTip(tip)
                ic.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                ic.clicked.connect(
                    lambda _=False, t=tip, n=label:
                    QMessageBox.information(self, n, t))
                bar.addWidget(ic)
            bar.addStretch(1)
            bar.addWidget(widget, 0)
            lay.addLayout(bar)

        # 1) 上下文条数
        self.history_spin = QSpinBox()
        self.history_spin.setRange(HISTORY_MSG_MIN, HISTORY_MSG_MAX)
        self.history_spin.setValue(int(self.pet.cfg.get(
            "history_msg_limit", HISTORY_MSG_LIMIT) or HISTORY_MSG_LIMIT))
        self.history_spin.setFixedWidth(92)
        self.history_spin.setAlignment(Qt.AlignmentFlag.AlignRight
                                       | Qt.AlignmentFlag.AlignVCenter)
        self.history_spin.valueChanged.connect(self._set_history)
        _row("上下文的消息数量上限", "每次请求最多携带多少条历史消息",
             self.history_spin)

        self.history_slider = QSlider(Qt.Orientation.Horizontal)
        self.history_slider.setRange(HISTORY_MSG_MIN, HISTORY_MSG_MAX)
        self.history_slider.setValue(self.history_spin.value())
        self.history_slider.valueChanged.connect(self.history_spin.setValue)
        self.history_spin.valueChanged.connect(self.history_slider.setValue)
        _sl = QHBoxLayout()
        _sl.setContentsMargins(0, 0, 0, 6)
        _sl.addWidget(self.history_slider, 1)
        lay.addLayout(_sl)

        # 2) 温度
        self.temp_spin = QDoubleSpinBox()
        self.temp_spin.setRange(-1.0, 2.0)
        self.temp_spin.setDecimals(1)
        self.temp_spin.setSingleStep(0.1)
        self.temp_spin.setSpecialValueText("未设置")
        self.temp_spin.setFixedWidth(92)
        self.temp_spin.setAlignment(Qt.AlignmentFlag.AlignRight
                                    | Qt.AlignmentFlag.AlignVCenter)
        _ct = self.pet.cfg.get("temperature")
        self.temp_spin.setValue(-1.0 if _ct is None else float(_ct))
        self.temp_spin.valueChanged.connect(self._set_temp)
        _row("温度", "越高越随机，越低越稳定。不设置则用 API 默认",
             self.temp_spin)

        # 3) Top P
        self.topp_spin = QDoubleSpinBox()
        self.topp_spin.setRange(-1.0, 1.0)
        self.topp_spin.setDecimals(2)
        self.topp_spin.setSingleStep(0.05)
        self.topp_spin.setSpecialValueText("未设置")
        self.topp_spin.setFixedWidth(92)
        self.topp_spin.setAlignment(Qt.AlignmentFlag.AlignRight
                                    | Qt.AlignmentFlag.AlignVCenter)
        _cp = self.pet.cfg.get("top_p")
        self.topp_spin.setValue(-1.0 if _cp is None else float(_cp))
        self.topp_spin.valueChanged.connect(self._set_topp)
        _row("Top P", "核采样。不设置则用 API 默认", self.topp_spin)

        # 4) 流式输出
        self.stream_sw = QCheckBox()
        self.stream_sw.setChecked(bool(self.pet.cfg.get("stream_output", True)))
        self.stream_sw.toggled.connect(self._set_stream)
        _row("流式输出", "关闭后要等整段回复生成完才显示", self.stream_sw)

        # 关闭用窗口右上角 × 或 Esc，不再放底部按钮

    def _set_history(self, v):
        try:
            v = max(HISTORY_MSG_MIN, min(HISTORY_MSG_MAX, int(v)))
            self.pet.cfg["history_msg_limit"] = v
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存上下文条数失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_temp(self, v):
        try:
            v = float(v)
            self.pet.cfg["temperature"] = None if v < 0 else round(v, 2)
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存温度失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_topp(self, v):
        try:
            v = float(v)
            self.pet.cfg["top_p"] = None if v < 0 else round(v, 3)
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存 Top P 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_stream(self, on):
        try:
            self.pet.cfg["stream_output"] = bool(on)
            self.pet.save_cfg()
        except Exception as ex:
            log("[聊天] 保存流式开关失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


class SendButton(QPushButton):
    """发送按钮：圆形底 + 手绘几何箭头。

    用 QPainter 画箭头而不是「↑」字符，原因是字符笔画太细
    且受字体影响；几何图形可以精确控制粗细和大小。
    busy 状态画一个实心方块（停止生成）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SendBtn")
        self.setFixedSize(30, 30)
        self._busy = False

    def set_busy(self, busy):
        self._busy = bool(busy)
        self.update()

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter, QPainterPath, QPen, QBrush
        from PySide6.QtCore import Qt as _Qt, QRectF, QPointF
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0, 0, self.width(), self.height())
        cx = self.width() / 2.0
        cy = self.height() / 2.0

        # 圆形底
        if not self.isEnabled():
            bg = QColor("#eef0f3")
        elif self.isDown():
            bg = QColor("#8aaaf0")
        elif self.underMouse():
            bg = QColor("#9db8f0")
        else:
            bg = QColor("#b3c8f5")
        p.setPen(_Qt.PenStyle.NoPen)
        p.setBrush(QBrush(bg))
        p.drawEllipse(r)

        # 前景色
        fg = QColor("#c2c7cf") if not self.isEnabled() else QColor("#ffffff")

        if self._busy:
            # 停止：实心圆角方块
            s = 7.0
            box = QRectF(cx - s / 2, cy - s / 2, s, s)
            p.setBrush(QBrush(fg))
            p.drawRoundedRect(box, 1.5, 1.5)
        else:
            # 发送：锥形箭头（实心填充，比线条更粗更有力）
            p.setPen(_Qt.PenStyle.NoPen)
            p.setBrush(QBrush(fg))
            top = cy - 6.5
            bottom = cy + 6.5
            head_h = 6.0          # 箭头三角高度
            head_w = 5.2          # 箭头三角半宽
            shaft_w = 1.5         # 竖杆半宽
            head_bottom = top + head_h

            tri = QPainterPath()
            tri.moveTo(cx, top)
            tri.lineTo(cx + head_w, head_bottom)
            tri.lineTo(cx - head_w, head_bottom)
            tri.closeSubpath()
            p.drawPath(tri)

            shaft = QPainterPath()
            shaft.moveTo(cx - shaft_w, head_bottom - 0.8)
            shaft.lineTo(cx + shaft_w, head_bottom - 0.8)
            shaft.lineTo(cx + shaft_w, bottom)
            shaft.lineTo(cx - shaft_w, bottom)
            shaft.closeSubpath()
            p.drawPath(shaft)
        p.end()


class SidebarDragHandle(QWidget):
    """侧栏右边缘拖拽条：拖动调整侧栏宽度。

    - hover 时变蓝，提示可拖
    - 拖动范围 CHAT_LEFT_MIN ~ CHAT_LEFT_MAX
    - 松手回调 on_release(新宽度)，由调用方持久化
    """
    WIDTH = 4

    def __init__(self, target, on_release, parent=None):
        super().__init__(parent)
        self.setFixedWidth(self.WIDTH)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setObjectName("SidebarDragHandle")
        self.setToolTip("拖动调整侧栏宽度")
        self._target = target
        self._on_release = on_release
        self._dragging = False
        self._start_x = 0
        self._start_w = 0

    def _repolish(self):
        try:
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()
        except Exception:
            pass

    def enterEvent(self, e):
        if not self._dragging:
            self.setObjectName("SidebarDragHandleHover")
            self._repolish()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if not self._dragging:
            self.setObjectName("SidebarDragHandle")
            self._repolish()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._start_x = e.globalPosition().x()
            self._start_w = self._target.width()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if not self._dragging:
            return
        dx = e.globalPosition().x() - self._start_x
        w = int(self._start_w + dx)
        w = max(CHAT_LEFT_MIN, min(CHAT_LEFT_MAX, w))
        self._target.setFixedWidth(w)
        e.accept()

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            self.setObjectName("SidebarDragHandle")
            self._repolish()
            try:
                self._on_release(self._target.width())
            except Exception as ex:
                log("[聊天] 保存侧栏宽度失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
            e.accept()
            return
        super().mouseReleaseEvent(e)


class ChatTopBar(QWidget):
    """聊天顶部栏：标题 + 在线状态。标题双击可改名。"""

    name_changed = Signal(str)      # 用户改了显示名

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
        lay.addWidget(self.sub)
        lay.addStretch(1)

        # 双击时临时替换成输入框
        self._edit = None

    # ---- 改名 ----
    def set_name(self, name):
        try:
            self.title.setText((name or "").strip() or PET_NAME_DEFAULT)
        except Exception:
            pass

    def eventFilter(self, obj, event):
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


class ChatBubble(QFrame):
    """聊天气泡：用户靠右、宠物靠左（头像在 ChatWindow 里加），支持 ``` 代码块"""

    def __init__(self, role, text="", image_path=None, voice_path=None,
                 voice_sec=0.0, ts=None, voice_text="", attachments=None):
        super().__init__()
        self.role = role
        self.attachments = list(attachments or [])
        self.setObjectName("Bubble")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        self.label = QLabel()
        self.label.setObjectName("BubbleText")
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # 右键菜单挂在 label 上（事件发生在 label，QFrame 的
        # contextMenuEvent 收不到）；系统默认菜单只有 Copy/Select All
        self.label.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.label.customContextMenuRequested.connect(self._label_menu)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*CHAT_BUBBLE_PAD)
        lay.setSpacing(0)
        # 顶部小灰标签（主动搭话等），默认隐藏
        self.head_tag = QLabel("")
        self.head_tag.setStyleSheet(
            "color:#a8aebb;font-size:10px;background:#f2f4f8;"
            "border-radius:4px;padding:1px 6px;")
        self.head_tag.setSizePolicy(QSizePolicy.Policy.Maximum,
                                    QSizePolicy.Policy.Fixed)
        self.head_tag.hide()
        lay.addWidget(self.head_tag)
        # 附件缩略条（图片 2×2 / 文本文件名卡片），在文字上方
        if self.attachments:
            try:
                self._attachment_box = self._build_attachments()
                lay.addWidget(self._attachment_box)
                lay.addSpacing(6)
            except Exception as ex:
                log("[聊天] 附件渲染失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
        # 截图缩略图（可选）：放在文字上方，点击放大
        self.image_label = None
        if image_path:
            try:
                pm = QPixmap(image_path)
                if not pm.isNull():
                    thumb = pm.scaled(260, 180,
                                      Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
                    self.image_label = QLabel()
                    self.image_label.setPixmap(thumb)
                    self.image_label.setCursor(Qt.CursorShape.PointingHandCursor)
                    self.image_label.setToolTip("点击查看大图")
                    self.image_label.setStyleSheet(
                        "border-radius:6px;border:1px solid #dfe3ec;")
                    self._full_image_path = image_path
                    self.image_label.mousePressEvent = (
                        lambda e, p=image_path: self._show_full_image(p))
                    lay.addWidget(self.image_label)
                    lay.addSpacing(6)
            except Exception as ex:
                log("[聊天] 气泡图片加载失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
        # QQ 风格语音条：单行播放条（▶ + 波形 + 时长）
        self.voice_btn = None   # 兼容别名，指向播放钮
        if voice_path:
            try:
                from PySide6.QtWidgets import QPushButton
                import os as _os
                self._voice_path = voice_path
                self._voice_text = voice_text or ""
                # 诊断：卡片创建时记录路径与文件状态
                try:
                    log("[语音] 卡片创建: path=%r exists=%s sec=%s"
                        % (voice_path, os.path.exists(voice_path or ""),
                           voice_sec))
                except Exception:
                    pass
                sec = float(voice_sec or 0.0)
                # 优先从 WAV 头读精确时长（估算公式对补齐/采样率会偏差）
                exact = _wav_duration(voice_path)
                if exact > 0.05:
                    sec = exact
                elif sec <= 0:
                    try:
                        sec = max(1.0, _os.path.getsize(voice_path) / 80000.0)
                    except Exception:
                        sec = 1.0
                self._voice_sec = sec
                # ===== 音乐卡片：第一行 [▶] [波形] [00:12 / 03:58] [1.0x] [📝]
                #      第二行 [歌名]；整卡固定宽 min(340, 可用宽)
                _t = _CHAT_THEME
                self.voice_ctrl = QWidget()
                self.voice_ctrl.setObjectName("VoiceCard")
                _vh = QHBoxLayout(self.voice_ctrl)
                _vh.setContentsMargins(16, 12, 16, 12)
                _vh.setSpacing(10)
                # 播放/暂停圆钮：32×32 圆形，固定尺寸不被压缩
                self.voice_pause_btn = QPushButton("▶")
                self.voice_pause_btn.setObjectName("VoicePlayBtn")
                # 36x36：比设计稿稍大，点击更容易命中
                self.voice_pause_btn.setFixedSize(36, 36)
                self.voice_pause_btn.setSizePolicy(
                    QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                self.voice_pause_btn.setCursor(
                    Qt.CursorShape.PointingHandCursor)
                self.voice_pause_btn.setToolTip("播放 / 暂停")
                self.voice_pause_btn.setFocusPolicy(
                    Qt.FocusPolicy.NoFocus)
                # 必须连 _play_voice（三态）：连错成只处理暂停/继续的函数时，
                # 从未播放状态下点击无响应
                self.voice_pause_btn.clicked.connect(self._play_voice)
                _vh.addWidget(self.voice_pause_btn, 0)
                # 波形进度条：可伸缩，占满剩余空间（min-width 0）
                self.wave_bar = WaveBar(voice_path, sec)
                self.wave_bar.setMinimumWidth(0)
                self.wave_bar.setFixedHeight(24)
                self.wave_bar.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                self.wave_bar.seekRequested.connect(self._seek_voice)
                _vh.addWidget(self.wave_bar, 1)
                # 时间：当前进度 / 总时长，固定不压缩
                self.voice_time = QLabel(self._fmt_pos(0, sec))
                self.voice_time.setObjectName("VoiceTime")
                self.voice_time.setSizePolicy(
                    QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                _vh.addWidget(self.voice_time, 0)
                # 倍速（循环切换），固定不压缩
                self._voice_rates = (1.0, 1.25, 1.5, 2.0, 0.75)
                self._voice_rate_i = 0
                self.voice_rate_btn = QPushButton("1.0x")
                self.voice_rate_btn.setObjectName("VoiceRateBtn")
                self.voice_rate_btn.setFixedHeight(24)
                self.voice_rate_btn.setMinimumWidth(40)
                self.voice_rate_btn.setSizePolicy(
                    QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                self.voice_rate_btn.setCursor(
                    Qt.CursorShape.PointingHandCursor)
                self.voice_rate_btn.setToolTip("播放倍速")
                self.voice_rate_btn.setFocusPolicy(
                    Qt.FocusPolicy.NoFocus)
                self.voice_rate_btn.clicked.connect(self._cycle_voice_rate)
                _vh.addWidget(self.voice_rate_btn, 0)
                # 转文字：24×24，固定不压缩
                self.voice_text_btn = QPushButton("Aa")
                self.voice_text_btn.setObjectName("VoiceTextBtn")
                self.voice_text_btn.setFixedSize(26, 24)
                self.voice_text_btn.setSizePolicy(
                    QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                self.voice_text_btn.setCursor(
                    Qt.CursorShape.PointingHandCursor)
                self.voice_text_btn.setToolTip("显示文字内容")
                self.voice_text_btn.setFocusPolicy(
                    Qt.FocusPolicy.NoFocus)
                self.voice_text_btn.clicked.connect(self._toggle_voice_text)
                _vh.addWidget(self.voice_text_btn, 0)
                # 展开区：转文字内容（默认隐藏）
                self.voice_text_area = None
                self.voice_btn = self.voice_pause_btn  # 兼容别名
                # 卡片样式（浅/深色由 _CHAT_THEME 决定）
                self.voice_ctrl.setStyleSheet(
                    "QWidget#VoiceCard{"
                    "background:%(vc_card_bg)s;"
                    "border:1px solid %(vc_card_border)s;"
                    "border-radius:4px 16px 16px 16px;}"
                    "QPushButton#VoicePlayBtn{"
                    "background:%(vc_play_bg)s;color:%(vc_play_fg)s;"
                    "border:none;border-radius:16px;font-size:13px;}"
                    "QPushButton#VoicePlayBtn:hover{background:%(vc_play_bg)s;}"
                    "QLabel#VoiceTime{color:%(vc_time_fg)s;font-size:12px;}"
                    "QPushButton#VoiceRateBtn{"
                    "background:%(vc_rate_bg)s;color:%(vc_rate_fg)s;"
                    "border:1px solid %(vc_rate_border)s;"
                    "border-radius:12px;padding:0 8px;font-size:12px;}"
                    "QPushButton#VoiceRateBtn:hover{"
                    "background:%(vc_rate_bg)s;}"
                    "QPushButton#VoiceTextBtn{"
                    "background:%(vc_rate_bg)s;color:%(vc_rate_fg)s;"
                    "border:1px solid %(vc_rate_border)s;"
                    "border-radius:12px;font-size:10px;font-weight:bold;"
                    "padding:0;}"
                    "QPushButton#VoiceTextBtn:hover{"
                    "background:%(vc_rate_bg)s;}" % {
                        "vc_card_bg": _t["vc_card_bg"],
                        "vc_card_border": _t["vc_card_border"],
                        "vc_play_bg": _t["vc_play_bg"],
                        "vc_play_fg": _t["vc_play_fg"],
                        "vc_time_fg": _t["vc_time_fg"],
                        "vc_rate_bg": _t["vc_rate_bg"],
                        "vc_rate_fg": _t["vc_rate_fg"],
                        "vc_rate_border": _t["vc_rate_border"],
                    })
                lay.addWidget(self.voice_ctrl)
                # ===== 第二行：歌名（13px，单行省略号，悬停看全名）=====
                self.voice_song_label = None
                self._song_line_src = self._voice_text
                self._playing_now = False
                self._paused_now = False
                # 卡片固定宽 min(340, 可用宽)：由 _apply_voice_card_width 控制
                self._voice_card_max = 340
                self._apply_voice_card_width()
            except Exception as ex:
                log("[聊天] 语音条创建失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
        lay.addWidget(self.label)
        # 消息时间戳（语音气泡：置底最右、更淡；普通气泡：右上）
        self.ts = ts
        self.time_label = None
        if ts:
            try:
                self.time_label = QLabel(_fmt_time(ts))
                self.time_label.setObjectName("BubbleTime")
                if voice_path:
                    # 语音气泡的时间戳：底部右对齐，留足右侧内边距
                    # （原来只有 2px，贴边看起来像被截断）
                    self.time_label.setStyleSheet(
                        "color:#c3c8d2;font-size:10px;"
                        "padding:2px 8px 0 0;")
                    self.time_label.setAlignment(
                        Qt.AlignmentFlag.AlignRight)
                else:
                    self.time_label.setStyleSheet(
                        "color:#a8aebb;font-size:10px;padding:2px 2px 0 0;")
                    if role == "user":
                        self.time_label.setAlignment(
                            Qt.AlignmentFlag.AlignRight)
                lay.addWidget(self.time_label)
            except Exception:
                self.time_label = None
        self._plain = ""
        self._style()
        self.set_text(text)

    def _style(self, theme=None):
        """应用气泡底色。theme 显式传入时用它（主题切换），
        否则用当前全局主题（新建气泡）。"""
        try:
            t = theme if theme is not None else _CHAT_THEME
            self.setStyleSheet(chat_bubble_qss(self.role, t))
        except Exception as ex:
            log("[聊天] 气泡样式失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _refresh_voice_theme(self, theme=None):
        """主题切换后刷新语音卡片的内联样式与波形配色。"""
        try:
            vc = getattr(self, "voice_ctrl", None)
            if vc is None:
                return
            _t = theme if theme is not None else _CHAT_THEME
            vc.setStyleSheet(
                "QWidget#VoiceCard{"
                "background:%(vc_card_bg)s;"
                "border:1px solid %(vc_card_border)s;"
                "border-radius:4px 16px 16px 16px;}"
                "QPushButton#VoicePlayBtn{"
                "background:%(vc_play_bg)s;color:%(vc_play_fg)s;"
                "border:none;border-radius:16px;font-size:13px;}"
                "QLabel#VoiceTime{color:%(vc_time_fg)s;font-size:12px;}"
                "QPushButton#VoiceRateBtn{"
                "background:%(vc_rate_bg)s;color:%(vc_rate_fg)s;"
                "border:1px solid %(vc_rate_border)s;"
                "border-radius:12px;padding:0 8px;font-size:12px;}"
                "QPushButton#VoiceTextBtn{"
                "background:%(vc_rate_bg)s;color:%(vc_rate_fg)s;"
                "border:1px solid %(vc_rate_border)s;"
                "border-radius:12px;font-size:10px;font-weight:bold;"
                "padding:0;}" % {
                    "vc_card_bg": _t["vc_card_bg"],
                    "vc_card_border": _t["vc_card_border"],
                    "vc_play_bg": _t["vc_play_bg"],
                    "vc_play_fg": _t["vc_play_fg"],
                    "vc_time_fg": _t["vc_time_fg"],
                    "vc_rate_bg": _t["vc_rate_bg"],
                    "vc_rate_fg": _t["vc_rate_fg"],
                    "vc_rate_border": _t["vc_rate_border"],
                })
            lab = getattr(self, "voice_song_label", None)
            if lab is not None:
                # 错误提示态保留红字，不覆盖成歌名色
                if getattr(self, "_voice_error", None):
                    lab.setStyleSheet(
                        "QLabel#VoiceSong{color:%s;font-size:12px;"
                        "background:transparent;padding:2px 0 0 2px;}"
                        % _t.get("vc_error_fg", "#c42b31"))
                else:
                    lab.setStyleSheet(
                        "QLabel#VoiceSong{color:%s;font-size:13px;"
                        "background:transparent;padding:0;}"
                        % _t["vc_song_fg"])
            wb = getattr(self, "wave_bar", None)
            if wb is not None:
                wb.update()
        except Exception as ex:
            log("[聊天] 语音卡片主题刷新失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _build_attachments(self):
        """附件区：图片 2×2 排布（最多 4 张）+ 文本文件名卡片。"""
        from PySide6.QtWidgets import QGridLayout
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        imgs = [a for a in self.attachments if a.get("kind") == "image"]
        files = [a for a in self.attachments if a.get("kind") == "text"]

        if imgs:
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(4)
            for i, a in enumerate(imgs[:4]):
                p = a.get("thumb") or a.get("path") or ""
                cell = QLabel()
                pm = QPixmap(p) if p else QPixmap()
                if not pm.isNull():
                    cell.setPixmap(pm.scaled(
                        120, 120, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation))
                else:
                    cell.setText("图片")
                    cell.setStyleSheet("color:#a8aebb;font-size:11px;")
                cell.setCursor(Qt.CursorShape.PointingHandCursor)
                cell.setToolTip("点击查看大图")
                cell.setStyleSheet(
                    "border-radius:6px;border:1px solid #dfe3ec;padding:2px;")
                full = a.get("path") or p
                cell.mousePressEvent = (
                    lambda e, fp=full: self._show_full_image(fp))
                grid.addWidget(cell, i // 2, i % 2)
            v.addLayout(grid)

        for a in files:
            name = a.get("name") or "文件"
            size = int(a.get("size") or 0)
            card = WrappedPlainLabel("📄 %s　%s" % (name, _fmt_size(size)))
            card.setTextFormat(Qt.TextFormat.PlainText)
            card.setWordWrap(True)
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            card.setStyleSheet(
                "color:#5a6070;font-size:11px;background:#f5f7fb;"
                "border-radius:6px;")
            card.setContentsMargins(8, 6, 8, 6)
            card.setToolTip(name)
            v.addWidget(card)
        return box

    def _show_full_image(self, path):
        """弹出大图预览（由 ChatWindow 实现；这里兜底）。"""
        try:
            w = self.window()
            if hasattr(w, "_show_full_image"):
                w._show_full_image(path)
        except Exception:
            pass

    def set_head_tag(self, text):
        """在气泡顶部显示一个小灰标签（如「主动搭话」）。"""
        try:
            t = (text or "").strip()
            if t:
                self.head_tag.setText(t)
                self.head_tag.show()
            else:
                self.head_tag.setText("")
                self.head_tag.hide()
        except Exception:
            pass

    def set_text(self, text):
        self._plain = text or ""
        try:
            if getattr(self, "voice_ctrl", None) is not None:
                # 语音卡片：宽度由卡片自己决定，绝不能用文字宽度卡死
                # （否则右侧倍速/图标会被挤掉）
                self.label.setMaximumWidth(self._voice_card_max)
                self.setMinimumWidth(0)
                self.setMaximumWidth(16777215)   # QWIDGETSIZE_MAX
                # 正文就是「🎵 歌名」时不再重复显示（歌名行已有）
                if self._plain.strip().startswith("🎵"):
                    self.label.setText("")
                    self.label.hide()
                else:
                    self.label.setText(chat_render_html(self._plain))
                    self.label.show()
            else:
                self.label.setText(chat_render_html(self._plain))
                w = chat_text_width(self._plain, self.label.font())
                attachment_box = getattr(self, "_attachment_box", None)
                if attachment_box is not None:
                    # 短正文不能把双列图片或文件卡片锁进80px文字宽度。
                    limit = chat_text_width("W" * 100, self.label.font())
                    attachment_width = min(limit, attachment_box.sizeHint().width())
                    w = max(w, attachment_width)
                self.label.setFixedWidth(w)
                self.setMaximumWidth(w + 26)
        except Exception:
            pass
        # 语音气泡：从正文提取「🎵 歌名」修正歌名行（避免显示路径）
        self._refresh_song_label()

    def mark_error(self):
        if self.role != "error":
            self.role = "error"
            self._style()

    def _find_pet(self):
        owner = self
        while owner is not None and not hasattr(owner, "pet"):
            owner = owner.parent()
        return owner if owner is not None else self

    def _label_menu(self, pos):
        """气泡文字右键菜单：复制选中/复制全文/播放语音。"""
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QGuiApplication, QCursor
        menu = QMenu(self)
        sel = ""
        try:
            sel = self.label.selectedText()
        except Exception:
            pass
        if sel and sel != self._plain:
            menu.addAction("复制选中",
                           lambda: QGuiApplication.clipboard().setText(sel))
        if self._plain:
            menu.addAction("复制这条消息",
                           lambda: QGuiApplication.clipboard().setText(
                               self._plain))
        if getattr(self, "_voice_path", None):
            menu.addSeparator()
            menu.addAction("播放 / 暂停", self._play_voice)
            menu.addAction("停止", self._stop_voice)
            menu.addAction("显示文字内容", self._toggle_voice_text)
        if menu.actions():
            menu.exec(QCursor.pos())

    def plain_text(self):
        return self._plain

    def _reset_other_voice_bubbles(self):
        """复位除自己外、处于播放中/暂停中的其他语音气泡。

        播放器是全局单例，同一时刻只有一条语音在播；
        新播放开始前必须让旧卡片停下并复位 UI，否则多张卡片
        同时显示暂停图标、共享同一进度，界面错乱。
        """
        try:
            owner = self
            while owner is not None and not hasattr(owner, "pet"):
                owner = owner.parent()
            if owner is None:
                return
            from petcore.chat import ChatBubble as _B
            reset = 0
            for b in owner.findChildren(_B):
                if b is self:
                    continue
                if not (getattr(b, "_playing_now", False)
                        or getattr(b, "_paused_now", False)):
                    continue
                b._playing_now = False
                b._paused_now = False
                try:
                    w = getattr(b, "_voice_watch", None)
                    if w is not None:
                        w.stop()
                except Exception:
                    pass
                try:
                    b.voice_time.setText(
                        b._fmt_pos(0, b._voice_sec))
                    if getattr(b, "wave_bar", None) is not None:
                        b.wave_bar.set_progress(0.0)
                    # 直接设 ▶：该卡片已停止播放。
                    # 不能调 _sync_pause_btn()——那看的是全局
                    # 播放器状态（此刻正在播新的音源），
                    # 会错误地把这张已停的卡片也显示成暂停图标。
                    b.voice_pause_btn.setText("▶")
                    b.voice_pause_btn.setToolTip("播放")
                except Exception:
                    pass
                reset += 1
            if reset:
                log("[语音] 已复位 %d 张其他卡片的播放状态" % reset)
        except Exception as ex:
            log("[语音] 复位其他卡片失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)

    def _voice_player(self):
        """找到全局 VoicePlayer（气泡本身没有 pet，往上找 ChatWindow）。"""
        try:
            owner = self
            while owner is not None and not hasattr(owner, "pet"):
                owner = owner.parent()
            pet = getattr(owner, "pet", None) if owner is not None else None
            return getattr(pet, "_voice_player", None) if pet else None
        except Exception:
            return None

    def _apply_voice_card_width(self):
        """卡片宽度 = min(340, 可用宽度)，窗口变窄时只压缩波形。"""
        try:
            cap = getattr(self, "_voice_card_max", 340)
            avail = 16777215
            # 可用宽度：父滚动区视口宽 - 两侧留白
            p = self.parent()
            while p is not None:
                vp = getattr(p, "viewport", None)
                if callable(vp):
                    avail = max(180, vp().width() - 24)
                    break
                p = p.parent()
            target = min(cap, avail)
            if getattr(self, "voice_ctrl", None) is not None:
                vc = self.voice_ctrl
                vc.setSizePolicy(QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Fixed)
                vc.setMinimumWidth(target)
                vc.setMaximumWidth(target)
                vc.resize(target, vc.height())
                # 让波形吃掉剩余宽度（按钮都是 Fixed，只有它 Expanding）
                try:
                    vc.layout().activate()
                    vc.updateGeometry()
                except Exception:
                    pass
            # 歌名行同步宽度（省略号按新宽度重算）
            if getattr(self, "voice_song_label", None) is not None:
                self.voice_song_label.setMaximumWidth(target)
                self._refresh_song_label()
        except Exception:
            pass

    def _show_voice_error(self, msg, disable_play=True):
        """在卡片歌名行位置显示一行红色提示；播放键置灰。

        纯文字，不用 emoji/符号。转文字按钮保持可点。
        """
        try:
            if disable_play and getattr(self, "voice_pause_btn", None):
                self.voice_pause_btn.setEnabled(False)
                self.voice_pause_btn.setToolTip(msg)
                self.voice_pause_btn.setStyleSheet(
                    "QPushButton#VoicePlayBtn{"
                    "background:#c9ccd6;color:#ffffff;border:none;"
                    "border-radius:16px;font-size:13px;}")
            lab = getattr(self, "voice_song_label", None)
            if lab is None:
                from PySide6.QtWidgets import QLabel as _QL
                self.voice_song_label = _QL()
                self.voice_song_label.setObjectName("VoiceSong")
                self.voice_song_label.setWordWrap(False)
                self.voice_song_label.setMinimumWidth(0)
                self.voice_song_label.setSizePolicy(
                    QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                try:
                    lay = self.layout()
                    lay.insertWidget(lay.indexOf(self.voice_ctrl) + 1,
                                     self.voice_song_label)
                    lay.setSpacing(0)
                except Exception:
                    self.layout().addWidget(self.voice_song_label)
                lab = self.voice_song_label
            _t = _CHAT_THEME
            lab.setText(msg)
            lab.setToolTip(msg)
            lab.setStyleSheet(
                "QLabel#VoiceSong{color:%s;font-size:12px;"
                "background:transparent;padding:2px 0 0 2px;}"
                % _t.get("vc_error_fg", "#c42b31"))
            lab.show()
            self._voice_error = msg
        except Exception as ex:
            log("[聊天] 语音错误提示失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _fmt_pos(self, pos_s, dur_s):
        """播放进度显示：00:12 / 03:58"""
        try:
            pos_s = max(0.0, float(pos_s or 0.0))
            dur_s = max(0.0, float(dur_s or 0.0))
            m1, s1 = divmod(int(pos_s), 60)
            m2, s2 = divmod(int(round(dur_s)), 60)
            return "%02d:%02d / %02d:%02d" % (m1, s1, m2, s2)
        except Exception:
            return "00:00 / 00:00"

    def resizeEvent(self, e):
        """窗口尺寸变化时重算卡片宽度（只压波形，不挤按钮）。"""
        try:
            super().resizeEvent(e)
        except Exception:
            pass
        if getattr(self, "voice_ctrl", None) is not None:
            self._apply_voice_card_width()

    def _refresh_song_label(self):
        """用正文里的「🎵 歌名」更新歌名小字行；没有就隐藏。"""
        lab = getattr(self, "voice_song_label", None)
        if lab is None:
            # 首次：根据来源创建（正文优先，其次歌词首行）
            if not getattr(self, "_song_line_src", ""):
                return
            from PySide6.QtWidgets import QLabel as _QL
            _t = _CHAT_THEME
            self.voice_song_label = _QL()
            self.voice_song_label.setObjectName("VoiceSong")
            self.voice_song_label.setStyleSheet(
                "QLabel#VoiceSong{color:%(vc_song_fg)s;font-size:13px;"
                "background:transparent;padding:0;}"
                % {"vc_song_fg": _t["vc_song_fg"]})
            # 单行 + 超长省略号（任何长度都不换行、不裁切）
            self.voice_song_label.setWordWrap(False)
            self.voice_song_label.setMinimumWidth(0)
            self.voice_song_label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.voice_song_label.setCursor(
                Qt.CursorShape.PointingHandCursor)
            self.voice_song_label.mousePressEvent = (
                lambda e: self._toggle_voice_text())
            try:
                lay = self.layout()
                lay.insertWidget(lay.indexOf(self.voice_ctrl) + 1,
                                 self.voice_song_label)
                lay.setSpacing(0)
            except Exception:
                self.layout().addWidget(self.voice_song_label)
            lab = self.voice_song_label
        # 提取歌名：正文「🎵 XXX - YYY」优先
        import re as _re
        name = ""
        try:
            m = _re.search(r"🎵\s*([^\n]+?)\s*$",
                           (self._plain or "").strip(),
                           _re.MULTILINE)
            if m:
                name = m.group(1).strip()
        except Exception:
            pass
        if not name:
            # 退化：歌词首行（不是路径）
            src = (getattr(self, "_song_line_src", "") or "").strip()
            first = src.splitlines()[0].strip() if src else ""
            if first and ":" not in first and ":" not in first \
                    and "/" not in first and "\\" not in first:
                name = first
        if name:
            full = "🎵 %s" % name
            # 单行省略：按卡片宽度用 QFontMetrics 截断
            try:
                from PySide6.QtGui import QFontMetrics as _FM
                cap = max(80, getattr(self, "_voice_card_max", 340) - 32)
                fm = _FM(lab.font())
                shown = fm.elidedText(full, Qt.TextElideMode.ElideRight, cap)
            except Exception:
                shown = full
            lab.setText(shown)
            lab.setToolTip(full)          # 悬停显示完整歌名
            lab.show()
        else:
            lab.hide()

    def _play_voice(self):
        """播放这条语音。三态：未播 → 播放；播放中 → 暂停；暂停中 → 继续。"""
        try:
            # 诊断日志：确认点击真的进来了（排查「点了没反应」用）
            try:
                log("[语音] 点击播放: path=%r exists=%s player=%s"
                    % (getattr(self, "_voice_path", ""),
                       os.path.exists(getattr(self, "_voice_path", "") or ""),
                       type(self._voice_player()).__name__
                       if self._voice_player() is not None else None))
            except Exception:
                pass
            player = self._voice_player()
            if player is None:
                self._show_voice_error("播放组件缺失，暂时无法播放")
                return
            # 播放器是全局单例：同一时间只有一条语音真正在播。
            # 若别的气泡处于「播放中/暂停中」，先复位它们，
            # 否则两张卡片会同时显示暂停图标、抢同一个进度，
            # 出现「进度超过自身总时长」这类错乱。
            self._reset_other_voice_bubbles()
            # 播放器存在但后端不可用（_player 为 False）
            if getattr(player, "_player", None) is False:
                self._show_voice_error("播放组件缺失，暂时无法播放")
                return

            # 正在播这条 → 暂停
            if getattr(self, "_playing_now", False) and player.is_playing():
                if player.pause():
                    self._playing_now = False
                    self._paused_now = True
                    self._sync_pause_btn()
                return

            # 暂停中 → 继续
            if getattr(self, "_paused_now", False) and player.is_paused():
                if player.resume():
                    self._playing_now = True
                    self._paused_now = False
                    self._sync_pause_btn()
                    self._start_voice_watch()
                return

            # 全新播放
            p = getattr(self, "_voice_path", "")
            if not p or not os.path.exists(p):
                self._show_voice_error("音频文件已丢失")
                return
            with open(p, "rb") as f:
                data = f.read()
            # 临时置零冷却，允许连点重播
            old_cd = getattr(player, "_cooldown", 0.0)
            old_ts = getattr(player, "_last_ok_ts", 0.0)
            player._cooldown = 0.0
            player._last_ok_ts = 0.0
            try:
                player._play_bytes(data, player._cfg_getter().get("volume", 80))
            finally:
                player._cooldown = old_cd
                player._last_ok_ts = old_ts
            self._playing_now = True
            self._paused_now = False
            if getattr(self, "wave_bar", None) is not None:
                self.wave_bar.set_progress(0.0)
            self._sync_pause_btn()
            self._start_voice_watch()
        except Exception as ex:
            log("[聊天] 语音播放失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            self._show_voice_error("播放失败")

    def _seek_voice(self, ms):
        """波形条拖动定位。"""
        log("[语音] 点击波形条 seek -> %d ms" % ms)
        player = self._voice_player()
        if player is None:
            return
        player.seek_ms(ms)

    def _cycle_voice_rate(self):
        """循环切换倍速。"""
        try:
            log("[语音] 点击倍速按钮（不是播放键）")
            self._voice_rate_i = (self._voice_rate_i + 1) % len(
                self._voice_rates)
            rate = self._voice_rates[self._voice_rate_i]
            # 0.75x / 1.25x 两位小数；1.0x / 1.5x / 2.0x 一位
            self.voice_rate_btn.setText(
                ("%.2fx" % rate) if abs(rate * 10 - int(rate * 10)) > 0.01
                else ("%.1fx" % rate))
            player = self._voice_player()
            if player is not None:
                try:
                    from PySide6.QtCore import QTimer as _QT
                    _QT.singleShot(0, lambda: self._apply_rate(rate))
                except Exception:
                    pass
        except Exception as ex:
            log("[聊天] 倍速切换失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _apply_rate(self, rate):
        """把倍速应用到播放器。"""
        player = self._voice_player()
        if player is None:
            return
        try:
            player.set_rate(rate)
        except Exception as ex:
            log("[聊天] 应用倍速失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _toggle_voice_text(self):
        """展开 / 收起文字内容。"""
        try:
            if getattr(self, "voice_text_area", None) is not None:
                vis = self.voice_text_area.isVisible()
                self.voice_text_area.setVisible(not vis)
                return
            # 首次展开：创建
            text = ""
            # 优先用气泡自带的原文（TTS 念的内容 / 歌词）
            text = getattr(self, "_voice_text", "") or ""
            if not text:
                # 兜底：从消息列表里找
                try:
                    owner = self
                    while owner is not None and not hasattr(owner, "pet"):
                        owner = owner.parent()
                    cw = owner
                except Exception:
                    cw = None
                if cw is not None and hasattr(cw, "messages"):
                    vp = getattr(self, "_voice_path", "")
                    msgs = cw.messages
                    for idx in range(len(msgs) - 1, -1, -1):
                        if msgs[idx].get("voice") == vp:
                            for j in range(idx + 1, min(idx + 3, len(msgs))):
                                if (msgs[j].get("role") == "assistant"
                                        and not msgs[j].get("voice")):
                                    text = msgs[j].get("content") or ""
                                    break
                            if text:
                                break
            if not text:
                text = "（这条语音没有保存文字内容）"
            from PySide6.QtWidgets import QLabel
            self.voice_text_area = QLabel(text)
            self.voice_text_area.setWordWrap(True)
            self.voice_text_area.setTextFormat(Qt.TextFormat.PlainText)
            self.voice_text_area.setStyleSheet(
                "background:#f7f8fb;border:1px solid #e3e7f0;"
                "border-radius:8px;padding:8px;color:#2f3542;font-size:12px;")
            self.voice_text_area.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse)
            # 插到控制条后面
            lay = self.layout()
            lay.insertWidget(lay.indexOf(self.voice_ctrl) + 1,
                             self.voice_text_area)
            self.voice_text_area.show()
        except Exception as ex:
            log("[聊天] 转文字失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    def _sync_pause_btn(self):
        """播放钮图标跟随状态：待播/播放中=⏸（可暂停），暂停中=▶。"""
        b = getattr(self, "voice_pause_btn", None)
        if b is None:
            return
        player = self._voice_player()
        playing = bool(player is not None and player.is_playing())
        b.setText("⏸" if playing else "▶")
        b.setToolTip("暂停" if playing else "播放")

    def _stop_voice(self):
        """停止播放并复位 UI。"""
        player = self._voice_player()
        if player is not None:
            player.stop()
        self._playing_now = False
        self._paused_now = False
        try:
            self.voice_time.setText(self._fmt_pos(0, self._voice_sec))
            if getattr(self, "wave_bar", None) is not None:
                self.wave_bar.set_progress(0.0)
            self._sync_pause_btn()
        except Exception:
            pass

    def _start_voice_watch(self):
        """播放期间每 500ms 同步一次 UI，播完自动复位。"""
        from PySide6.QtCore import QTimer as _QT
        t = getattr(self, "_voice_watch", None)
        if t is None:
            t = _QT(self)
            t.timeout.connect(self._on_voice_watch)
            self._voice_watch = t
        t.start(500)

    def _on_voice_watch(self):
        player = self._voice_player()
        if player is None:
            return
        st = player.state()
        # 实时刷新进度和时间
        try:
            pos = max(0, player.position_ms())
            dur = max(0.2, float(getattr(self, "_voice_sec", 1.0)))
            if getattr(self, "wave_bar", None) is not None:
                self.wave_bar.set_progress(min(1.0, pos / (dur * 1000.0)))
            if getattr(self, "voice_time", None) is not None:
                self.voice_time.setText(
                    self._fmt_pos(pos / 1000.0, dur))
        except Exception:
            pass
        if st == "stopped":
            # 播完了：复位
            try:
                self._voice_watch.stop()
            except Exception:
                pass
            self._playing_now = False
            self._paused_now = False
            try:
                self.voice_time.setText(
                    self._fmt_pos(0, self._voice_sec))
                if getattr(self, "wave_bar", None) is not None:
                    self.wave_bar.set_progress(0.0)
                self._sync_pause_btn()
            except Exception:
                pass
        else:
            self._sync_pause_btn()


class WaveBar(QWidget):
    """QQ 风格波形图：播放进度用亮色竖条表示，可点击/拖动定位。"""

    seekRequested = Signal(int)   # 请求跳到毫秒

    def __init__(self, wav_path=None, duration=1.0, parent=None):
        super().__init__(parent)
        self._peaks = self._sample_peaks(wav_path)
        self._duration = max(0.2, float(duration or 1.0))
        self._progress = 0.0          # 0~1
        self._dragging = False
        self.setMinimumHeight(24)
        self.setMaximumHeight(24)
        # 最小宽度 0：窗口变窄时只让波形收缩，不挤掉两侧按钮
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ---- 采样：读 WAV 转 N 个峰值 ----
    def _sample_peaks(self, path, bars=36):
        try:
            import wave as _w
            import struct as _s
            with _w.open(path, "rb") as w:
                sr = w.getframerate() or 22050
                n = w.getnframes()
                raw = w.readframes(n)
            width = w.getsampwidth()
            ch = w.getnchannels() or 1
            if width != 2 or n <= 0:
                return [0.2] * bars
            step = max(1, n // (bars * 8))
            samples = _s.unpack("<%dh" % (len(raw) // 2),
                                raw[:len(raw) // 2 * 2])
            if ch > 1:
                samples = samples[::ch]
            peaks = []
            per = max(1, len(samples) // bars)
            for i in range(bars):
                seg = samples[i * per:(i + 1) * per:step]
                if not seg:
                    peaks.append(0.1)
                    continue
                peak = max(abs(x) for x in seg) / 32768.0
                peaks.append(max(0.08, min(1.0, peak)))
            mx = max(peaks) or 1.0
            return [p / mx for p in peaks]
        except Exception:
            return [0.3] * bars

    def set_progress(self, ratio):
        self._progress = max(0.0, min(1.0, ratio))
        self.update()

    def set_duration(self, sec):
        self._duration = max(0.2, float(sec or 1.0))

    # ---- 交互 ----
    def mousePressEvent(self, e):
        self._dragging = True
        self._seek_to(e.position().x())

    def mouseMoveEvent(self, e):
        if self._dragging:
            self._seek_to(e.position().x())

    def mouseReleaseEvent(self, e):
        self._dragging = False

    def _seek_to(self, x):
        w = max(1, self.width())
        ratio = max(0.0, min(1.0, x / w))
        self._progress = ratio
        self.update()
        self.seekRequested.emit(int(ratio * self._duration * 1000))

    # ---- 绘制 ----
    def paintEvent(self, _):
        from PySide6.QtGui import QPainter, QColor
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if w <= 2:
            p.end()
            return
        mid = h / 2
        n = len(self._peaks)
        # 条宽 + 固定 2px 间距；宽度不足时自动减少条数（绝不溢出裁切）
        gap = 2
        bw = max(1, (w - 2 - gap * (n - 1)) // max(1, n))
        if bw < 2:
            n = max(1, (w - 2 + gap) // (2 + gap))
            bw = 2
            peaks = self._peaks[:n]
        else:
            peaks = self._peaks
        total = bw * len(peaks) + gap * max(0, len(peaks) - 1)
        x = max(0, (w - total) // 2)
        played = self._progress
        on = QColor(_CHAT_THEME["vc_wave_on"])
        off = QColor(_CHAT_THEME["vc_wave_off"])
        p.setPen(Qt.PenStyle.NoPen)
        for i, pk in enumerate(peaks):
            bh = max(3, int(pk * (h - 4)))
            p.setBrush(on if (i + 1) / len(peaks) <= played + 1e-9 else off)
            p.drawRoundedRect(QRectF(x, mid - bh / 2, bw, bh), 1.0, 1.0)
            x += bw + gap
        p.end()


class ColorSwatchRow(QWidget):
    """主色卡片的一行：色块 + 色号 + 占比横条 + 百分比。点击复制色号。"""

    def __init__(self, hex_color, ratio, parent=None):
        super().__init__(parent)
        self._hex = hex_color or "#000000"
        self._copied = False
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(8)

        sw = QLabel()
        sw.setFixedSize(22, 22)
        sw.setStyleSheet(
            "background:%s;border-radius:4px;border:1px solid #dfe3ec;"
            % self._hex)
        h.addWidget(sw)

        self.code = QLabel(self._hex.upper())
        self.code.setFixedWidth(80)
        self.code.setStyleSheet(
            "color:#2f3542;font-size:11px;font-family:Consolas,monospace;")
        h.addWidget(self.code)

        bar = QWidget()
        bar.setFixedHeight(8)
        bar.setMinimumWidth(120)
        pct = max(0.0, min(1.0, float(ratio or 0)))
        bar.setStyleSheet(
            "background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            "stop:0 %s,stop:%.4f %s,stop:%.4f #eef0f5,stop:1 #eef0f5);"
            "border-radius:4px;" % (self._hex, pct, self._hex, pct))
        h.addWidget(bar, 1)

        self.pct = QLabel("%.0f%%" % (pct * 100))
        self.pct.setFixedWidth(44)
        self.pct.setAlignment(Qt.AlignmentFlag.AlignRight
                              | Qt.AlignmentFlag.AlignVCenter)
        self.pct.setStyleSheet("color:#8a8f9c;font-size:11px;")
        h.addWidget(self.pct)

        for w in (sw, self.code):
            w.setCursor(Qt.CursorShape.PointingHandCursor)
            w.setToolTip("点击复制色号")
            w.mousePressEvent = lambda e: self._copy()

    def _copy(self):
        try:
            QApplication.clipboard().setText(self._hex.upper())
            self._show_copied()
        except Exception:
            pass

    def _show_copied(self):
        """复制后该行显示「已复制」1 秒。"""
        try:
            if self._copied:
                return
            self._copied = True
            old = self.code.text()
            self.code.setText("已复制")
            self.code.setStyleSheet(
                "color:#1a7f37;font-size:11px;")

            def _restore():
                try:
                    self.code.setText(old)
                    self.code.setStyleSheet(
                        "color:#2f3542;font-size:11px;"
                        "font-family:Consolas,monospace;")
                    self._copied = False
                except Exception:
                    pass

            QTimer.singleShot(1000, _restore)
        except Exception:
            pass


class ColorCard(QWidget):
    """主色提取结果卡片：标题 + 每行一个色块。"""

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        title = QLabel("页面主色")
        title.setStyleSheet(
            "color:#2f3542;font-size:12px;font-weight:bold;")
        v.addWidget(title)
        for c in (colors or [])[:8]:
            try:
                v.addWidget(ColorSwatchRow(c.get("hex"), c.get("ratio")))
            except Exception:
                continue


class TimeDivider(QWidget):
    """时间分隔线：—— 今天 14:32 ——（居中灰字）。"""

    def __init__(self, ts):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 10, 0, 10)
        lay.setSpacing(8)
        left = QFrame()
        left.setFrameShape(QFrame.Shape.HLine)
        left.setStyleSheet("color:#e3e7f0;")
        right = QFrame()
        right.setFrameShape(QFrame.Shape.HLine)
        right.setStyleSheet("color:#e3e7f0;")
        label = QLabel(_fmt_time(ts))
        label.setStyleSheet("color:#a8aebb;font-size:11px;")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(left, 1)
        lay.addWidget(label, 0)
        lay.addWidget(right, 1)


from petcore.chat_memory import ChatMemoryDomain
from petcore.chat_sessions import ChatSessionDomain
from petcore.chat_requests import ChatRequestDomain
from petcore.chat_attachments import ChatAttachmentDomain
from petcore.chat_audio import ChatAudioDomain

class ChatWindow(ChatMemoryDomain, ChatSessionDomain, ChatRequestDomain, ChatAttachmentDomain, ChatAudioDomain, QWidget):
    _voice_ready = Signal(str, float, str, object)   # 语音文件就绪: path, 秒, 原文, 消息
    _cover_ready = Signal(str, str, str, str)        # 翻唱完成: 路径, 歌名, 歌手, 错误
    _vision_tool_done = Signal(bool, str, str)         # 视觉工具完成: 成功, 文字, 附图路径
    _cover_progress = Signal(str)                    # 翻唱进度文本
    _vision_attach_done = Signal()                   # 附件图片视觉描述完成
    """聊天窗口：多会话（sessions）+ 气泡列表 + 流式回复；请求/摘要/缓存逻辑沿用原实现。

    self.pet 指向 PetApp（全局控制器），不是单只宠物。"""


    def __init__(self, app):
        self._chat_runtime = globals()
        super().__init__(None)
        global _CHAT_THEME
        self.pet = app
        try:
            self._voice_ready.connect(self._on_voice_ready)
            self._cover_ready.connect(self._on_cover_ready)
            self._vision_tool_done.connect(self._on_vision_tool_done)
            self._vision_attach_done.connect(self._on_vision_attach_done)
            self._cover_progress.connect(self._on_cover_progress)
        except Exception:
            pass
        self.setObjectName("ChatRoot")
        # 窗口标题跟随宠物显示名（顶栏双击改名后同步）
        self.setWindowTitle("%s · 聊天" % pet_name_from_cfg(app.cfg))
        self.setMinimumSize(CHAT_MIN_WIDTH, 460)
        self.worker = None
        self.summary_worker = None

        # 自动记忆：已提取位置 / 待处理计数 / 提取线程
        self._mem_extracted_upto = 0
        self._mem_pending = 0
        self._mem_worker = None
        self._mem_worker_sid = None
        self._mem_worker_upto = 0
        self.busy = False
        self.sessions = []
        self.current_id = None
        self.messages = []
        self.summary = ""
        self.summarized_upto = 0
        self.current_bubble = None
        self.current_text = ""
        self._turn_user_bubble = None
        self._turn_user_text = ""
        self._typing_bubble = None
        self._typing_dots = 0
        self._stop_seen = False
        self._rebuilding = False
        self._render_limit = 50
        self._render_from = 0
        self._sidebar_collapsed = False

        _CHAT_THEME = chat_detect_theme()
        self.setStyleSheet(chat_qss(_CHAT_THEME))

        self._avatar_pix = self._load_avatar()
        self._avatar_small = self._round_icon(self._avatar_pix, CHAT_AVATAR_SIZE)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ===== 左栏：新对话 + 会话列表 + 底部小按钮 =====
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

        self.session_list = QListWidget(self.sidebar)
        self.session_list.setObjectName("SessionList")
        self.session_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.session_list.customContextMenuRequested.connect(self._session_context_menu)
        self.session_list.currentRowChanged.connect(self._on_session_row_changed)
        self.session_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.session_list, 1)

        # 底部：一个「设置」文字按钮，菜单里含记忆入口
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
        # 菜单项顺序：记忆 → ─── → Key → 重命名 → 清空 → ─── → 删除 → 完整设置
        # 文字在 aboutToShow 时刷新（每次打开菜单都重新读 Key 状态）
        # 菜单：长期记忆 + 对话参数 + 完整设置
        self.memory_action = self.settings_menu.addAction(
            "长期记忆…", lambda: self.pet._open_memory())
        self.settings_menu.addAction("人设…", self._open_persona_dlg)
        self.settings_menu.addSeparator()
        self.settings_menu.addAction("对话参数…", self._open_dialog_params)
        self.settings_menu.addSeparator()
        self.settings_menu.addAction("打开完整设置…",
                                     lambda: self.pet.open_settings())
        # 菜单阴影（QSS 不支持 box-shadow，用 QGraphicsDropShadowEffect）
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
        root.addWidget(self.sidebar)

        # 侧栏右边缘拖拽条：拖动调整宽度
        self.drag_handle = SidebarDragHandle(
            self.sidebar, self._save_sidebar_width)
        root.addWidget(self.drag_handle)

        # 收起后的窄条（只留一个展开按钮）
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

        # ===== 右栏：消息区 + 输入区 =====
        right = QWidget(self)
        right.setObjectName("ChatRoot")
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 8)
        rlay.setSpacing(0)

        # 顶部栏：标题 + 在线状态（标题双击可改名）
        self.top_bar = ChatTopBar(right)
        self.top_bar.set_name(pet_name_from_cfg(app.cfg))
        self.top_bar.name_changed.connect(self._on_pet_name_changed)
        rlay.addWidget(self.top_bar)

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
        self.msg_layout.setContentsMargins(6, 4, 6, 4)
        self.msg_layout.setSpacing(CHAT_BUBBLE_GAP)
        self.msg_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        _bd.addWidget(self.scroll, 1)
        rlay.addWidget(_body, 1)

        # 右下角浮动「回到底部」按钮（父级是消息区容器，绝对定位）
        self._follow_bottom = True
        self._msg_body = _body          # resizeEvent 里定位按钮用
        self._build_scroll_bottom_btn(_body)
        _sb = self.scroll.verticalScrollBar()
        _sb.valueChanged.connect(lambda _v: self._update_scroll_btn())
        _sb.rangeChanged.connect(lambda _a, _b: self._update_scroll_btn())

        self._build_empty_state()

        self.load_more_btn = QPushButton("加载更早消息")
        self.load_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_more_btn.clicked.connect(self._load_earlier)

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
        _inrow = QHBoxLayout()
        _inrow.setSpacing(0)
        _inrow.setContentsMargins(2, 0, 2, 0)
        _inrow.addWidget(self.input, 1)

        # ---- 第二行：加号 + 模型名 + 发送（DSH 工具行）----
        _botrow = QHBoxLayout()
        _botrow.setSpacing(8)
        _botrow.setContentsMargins(0, 0, 0, 0)
        _botrow.addWidget(self.attach_btn, 0)
        _botrow.addStretch(1)
        # 模型信息按钮：点击弹菜单切换模型 / 推理等级
        self.model_btn = QPushButton("")
        self.model_btn.setObjectName("ModelBtn")
        self.model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.model_btn.setFlat(True)
        self.model_btn.clicked.connect(self._show_model_menu)
        _botrow.addWidget(self.model_btn, 0)
        _botrow.addWidget(self.send_btn, 0)

        self.input_card = QFrame()
        self.input_card.setObjectName("InputCard")
        self.input_card.setProperty("focused", "false")   # 默认灰边，聚焦才蓝
        _card = QVBoxLayout(self.input_card)
        _card.setContentsMargins(12, 8, 10, 6)
        _card.setSpacing(4)
        _card.addWidget(self.attach_bar)
        _card.addLayout(_inrow)
        _card.addLayout(_botrow)
        rlay.addWidget(self.input_card)
        self._refresh_model_label()

        # 允许拖拽文件进窗口
        self.setAcceptDrops(True)

        # 底部行：用量文字（独立一行，参考图样式）
        self.token_label = QLabel("")
        self.token_label.setObjectName("UsageLabel")
        self.token_label.setToolTip(self._usage_tooltip())
        self.token_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                       QSizePolicy.Policy.Preferred)
        self.token_label.setAlignment(Qt.AlignmentFlag.AlignRight
                                      | Qt.AlignmentFlag.AlignVCenter)
        self.token_label.setVisible(False)   # 没有用量数据时整行隐藏
        rlay.addWidget(self.token_label)

        # 兼容旧代码里的"生成中禁用"引用（清空按钮已移到设置菜单，这里用动作代替）
        self.clear_btn = None
        root.addWidget(right, 1)

        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(420)
        self._typing_timer.timeout.connect(self._tick_typing)

        self._restore_geometry()
        self.load_history()
        self._after_load_cleanup()
        self._refresh_combo()
        self._render_current_session()
        self._update_busy_ui()
        self._autosize_input()
        try:
            QApplication.instance().paletteChanged.connect(self._apply_theme)
        except Exception:
            pass

    # ---------- 会话数据 ----------
    def _new_id(self):
        base = time.strftime("%Y%m%d%H%M%S")
        existing = {s.get("id") for s in self.sessions}
        for i in range(1000):
            sid = "%s%03d" % (base, i)
            if sid not in existing:
                return sid
        return base + str(random.randint(0, 999999))


    def _next_default_title(self):
        used = set()
        for s in self.sessions:
            m = re.match(r"^新对话\s*(\d+)$", (s.get("title") or "").strip())
            if m:
                used.add(int(m.group(1)))
        n = 1
        while n in used:
            n += 1
        return "新对话 %d" % n


    # 消息里要保留的附加字段（voice/图片/原文/时间戳等）
    _MSG_KEEP_FIELDS = ("voice", "voice_sec", "voice_text", "image", "ts")


    def _backup_chats(self, reason=""):
        try:
            if os.path.exists(CHAT_PATH):
                shutil.copy2(CHAT_PATH, CHAT_PATH + ".bak")
                log("chats.json 已备份（%s）：%s.bak" % (reason, CHAT_PATH), logging.WARNING)
        except Exception as ex:
            log("备份 chats.json 失败: %s" % ex, logging.ERROR)


    def _after_load_cleanup(self):
        """启动加载完历史后清理多余空会话（只保留最近一个）。"""
        try:
            if self._trim_empty_sessions():
                self._write_sessions()
                self._refresh_combo()
        except Exception as ex:
            log("清理空会话失败: %s" % ex, logging.WARNING)

    # ---------- 历史持久化（新格式 + 旧格式迁移） ----------


    # ---------- 会话栏 ----------
    # ---------- 左栏：会话列表 ----------
    def _refresh_model_label_safe(self):
        try:
            self._refresh_model_label()
        except Exception:
            pass

    def _refresh_combo(self):
        """把会话按最近更新排序刷进左侧列表（保留方法名，内部已改为 QListWidget）。"""
        try:
            self._rebuilding = True
            self.session_list.blockSignals(True)
            self.session_list.clear()
            ordered = sorted(self.sessions, key=lambda s: s.get("updated") or "", reverse=True)
            cur_row = 0
            # 侧栏可用宽度 → 单行省略号（保留完整标题在 tooltip）
            _avail = max(80, CHAT_LEFT_WIDTH - 34)
            _fm = self.session_list.fontMetrics()
            for i, s in enumerate(ordered):
                _full = s.get("title") or "未命名"
                _shown = _fm.elidedText(_full, Qt.TextElideMode.ElideRight,
                                        _avail)
                item = QListWidgetItem(_shown)
                item.setData(Qt.ItemDataRole.UserRole, s.get("id"))
                item.setData(Qt.ItemDataRole.UserRole + 1, _full)
                item.setToolTip(_full)
                self.session_list.addItem(item)
                if s.get("id") == self.current_id:
                    cur_row = i
            if ordered:
                self.session_list.setCurrentRow(cur_row)
            self.session_list.blockSignals(False)
        except Exception as ex:
            log("刷新会话列表失败: %s" % ex, logging.WARNING)
        finally:
            self._rebuilding = False


    def _on_pet_name_changed(self, name):
        """顶栏双击改名：写配置 + 同步窗口标题。"""
        try:
            n = (name or "").strip()[:20]
            if not n:
                return
            self.pet.cfg["pet_name"] = n
            self.pet.save_cfg()
            self.setWindowTitle("%s · 聊天" % n)
            log("[聊天] 显示名改为：%s" % n)
        except Exception as ex:
            log("[聊天] 保存显示名失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _current_user_query(self):
        """本轮用于记忆相关性匹配的用户问题（最近一条 user 消息）。"""
        try:
            for m in reversed(self.messages or []):
                if m.get("role") == "user":
                    t = (m.get("content") or "").strip()
                    if t and not _is_proactive_placeholder(t):
                        return t[:500]
            return ""
        except Exception:
            return ""


    @staticmethod
    def _session_is_empty(sess):
        """该会话是否一条消息都没有。"""
        return not (sess and (sess.get("messages") or []))


    def _inject_greeting(self, sess):
        """新会话开头插入一条宠物开场白（来自导入的角色卡）。

        只在新会话为空时插入，避免重复或覆盖已有内容。
        """
        try:
            greet = (self.pet.cfg.get("persona_greeting") or "").strip()
            if not greet:
                return
            if not self._session_is_empty(sess):
                return
            msg = {
                "role": "assistant",
                "content": greet,
                "ts": time.time(),
            }
            msgs = sess.setdefault("messages", [])
            msgs.append(msg)
            self.messages = msgs
            log("[聊天] 已插入开场白（%d 字）" % len(greet))
        except Exception as ex:
            log("[聊天] 插入开场白失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    def _rename_current(self):
        self._rename_session(self.current_id)


    # ---------- 左栏收起/展开 ----------
    def _save_sidebar_width(self, w):
        """拖拽结束后保存侧栏宽度。"""
        try:
            w = int(max(CHAT_LEFT_MIN, min(CHAT_LEFT_MAX, int(w))))
            self.pet.cfg["chat_sidebar_width"] = w
            self.pet.save_cfg()
            log("[聊天] 侧栏宽度 -> %d" % w)
        except Exception as ex:
            log("[聊天] 保存侧栏宽度失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_sidebar_collapsed(self, collapsed):
        self._sidebar_collapsed = bool(collapsed)
        try:
            self.sidebar.setVisible(not collapsed)
            self.sidebar_mini.setVisible(bool(collapsed))
            if hasattr(self, "drag_handle"):
                self.drag_handle.setVisible(not collapsed)
            self.pet.cfg["chat_sidebar_collapsed"] = bool(collapsed)
            self.pet._save_cfg()
        except Exception as ex:
            log("切换会话栏失败: %s" % ex, logging.WARNING)

    def _set_sidebar_collapsed_quiet(self, collapsed):
        """只改界面不落盘（恢复几何时用）。"""
        self._sidebar_collapsed = bool(collapsed)
        try:
            self.sidebar.setVisible(not collapsed)
            self.sidebar_mini.setVisible(bool(collapsed))
            if hasattr(self, "drag_handle"):
                self.drag_handle.setVisible(not collapsed)
        except Exception:
            pass

    # ---------- 输入框自动增高 ----------
    def _exec_menu_in_window(self, menu, anchor_widget):
        """在窗口内弹出菜单，自动避开窗口边界。

        优先显示在 anchor 下方；下方放不下就翻到上方；
        左右也做夹紧，保证菜单不会溢出聊天窗口。
        """
        from PySide6.QtCore import QPoint
        win = self.geometry()          # 聊天窗口的屏幕矩形
        size = menu.sizeHint()
        mw, mh = size.width(), size.height()

        # anchor 左下角的全局坐标
        r = anchor_widget.rect()
        below = anchor_widget.mapToGlobal(QPoint(r.left(), r.bottom() + 2))
        above = anchor_widget.mapToGlobal(QPoint(r.left(), r.top() - mh - 2))

        # 垂直：优先下方，放不下就上方
        y = below.y()
        if y + mh > win.bottom():
            y = above.y()
            if y < win.top():
                y = max(win.top(), win.bottom() - mh)

        # 水平：夹在窗口内
        x = below.x()
        if x + mw > win.right():
            x = win.right() - mw
        x = max(win.left(), x)

        menu.exec(QPoint(int(x), int(y)))

    def _open_persona_dlg(self):
        """人设编辑弹窗（复用设置窗口的人设控件与逻辑）。"""
        try:
            sw = self.pet.settings_window
            if sw is None:
                # 没开过设置窗口：临时建一个（不显示），用完销毁
                from petcore.settings import SettingsWindow
                sw = SettingsWindow(self.pet)
                self.pet.settings_window = sw
            dlg = PersonaDialog(self, sw)
            dlg.exec()
            self._refresh_model_label()
        except Exception as ex:
            log("[聊天] 打开人设失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _open_dialog_params(self):
        """对话参数弹窗：上下文条数 / 温度 / Top P / 流式输出。"""
        try:
            dlg = DialogParamsDialog(self, self.pet)
            dlg.exec()
            self._refresh_model_label()
        except Exception as ex:
            log("[聊天] 打开对话参数失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _known_models(self):
        """收集可选模型：用过的历史 + 设置页识别过的 + 当前生效的 + 内置。"""
        out = []
        seen = set()

        def _add(n):
            n = (n or "").strip()
            if n and n not in seen:
                seen.add(n)
                out.append(n)

        # 1) 用过的模型（最近在前）
        try:
            for n in (self.pet.cfg.get("model_history") or []):
                _add(n)
        except Exception:
            pass
        # 2) 当前生效的
        _add(self.pet.cfg.get("chat_model") or "")
        # 3) 设置页识别过的
        try:
            sw = getattr(self.pet, "settings_window", None)
            cb = getattr(sw, "chat_model", None) if sw is not None else None
            if cb is not None:
                for i in range(cb.count()):
                    _add(cb.itemText(i))
        except Exception:
            pass
        # 4) 内置兜底
        for n in ("deepseek-chat", "deepseek-reasoner"):
            _add(n)
        return out

    def _show_model_menu(self):
        """模型按钮菜单：模型 › / 推理等级 ›"""
        m = QMenu(self)
        m.setObjectName("ModelMenu")

        # ---- 模型二级菜单 ----
        mm = m.addMenu("模型")
        cur_model = (self.pet.cfg.get("chat_model") or "").strip()
        for name in self._known_models():
            act = mm.addAction(name)
            act.setCheckable(True)
            act.setChecked(name == cur_model)
            act.triggered.connect(
                lambda _=False, n=name: self._set_model(n))

        # ---- 推理等级二级菜单 ----
        rm = m.addMenu("推理等级")
        cur_lv = (self.pet.cfg.get("reasoning_effort") or "").strip()
        for key, label in REASONING_LEVELS:
            act = rm.addAction(label)
            act.setCheckable(True)
            act.setChecked(key == cur_lv)
            act.triggered.connect(
                lambda _=False, k=key: self._set_reasoning(k))

        self._exec_menu_in_window(m, self.model_btn)

    def _set_model(self, name):
        try:
            name = (name or "").strip()
            if not name:
                return
            old = (self.pet.cfg.get("chat_model") or "").strip()
            self.pet.cfg["chat_model"] = name
            # 记进历史：新模型排最前，旧模型也要留下（首次切换时它还没进过历史）
            hist = []
            for n in [name, old] + list(self.pet.cfg.get("model_history") or []):
                if isinstance(n, str) and n and n not in hist:
                    hist.append(n)
            self.pet.cfg["model_history"] = hist[:10]
            self.pet.save_cfg()
            self._refresh_model_label()
            log("[聊天] 模型 -> %s（历史 %d 个）"
                % (name, len(hist[:10])))
        except Exception as ex:
            log("[聊天] 切换模型失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _set_reasoning(self, key):
        try:
            key = (key or "").strip()
            self.pet.cfg["reasoning_effort"] = key
            self.pet.save_cfg()
            self._refresh_model_label()
            log("[聊天] 推理等级 -> %r" % key)
        except Exception as ex:
            log("[聊天] 设置推理等级失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _refresh_model_label(self):
        """刷新底部工具行的模型按钮文字（模型名 · 推理等级）。"""
        try:
            name = (self.pet.cfg.get("chat_model") or "").strip()
            name = name or "未配置模型"
            if len(name) > 22:
                name = name[:20] + "…"
            lv = (self.pet.cfg.get("reasoning_effort") or "").strip()
            if lv:
                label = dict((k, v) for k, v in REASONING_LEVELS).get(lv, lv)
                name = "%s · %s" % (name, label)
            _btn = getattr(self, "model_btn", None)
            if _btn is not None:
                _btn.setText(name + "  ⌄")
                _btn.setToolTip("点击切换模型 / 推理等级")
        except Exception:
            pass

    def _autosize_input(self):
        """默认 1 行，随内容增高，最多 6 行。"""
        try:
            fm = QFontMetrics(self.input.font())
            line_h = max(15, fm.lineSpacing())
            doc = self.input.document()
            doc.setTextWidth(max(80, self.input.viewport().width()))
            lines = max(2, min(CHAT_INPUT_MAX_LINES,
                               doc.size().height() / max(1.0, line_h)))
            h = int(lines * line_h + 12)
            h = max(CHAT_INPUT_MIN_H, h)
            if abs(self.input.height() - h) > 1:
                self.input.setFixedHeight(h)
        except Exception:
            pass

    def _maybe_auto_title(self, text):
        """新对话发第一条消息后自动命名（默认名才生效）。

        - 取第一条真实用户消息的前 12 个字（跳过主动搭话等占位符）
        - 第一条是纯图片 → 「图片对话」
        - 全是宠物主动消息 → 「主动搭话」
        - 已有标题保持不变
        """
        s = self._current_session()
        if s is None:
            return
        if not re.match(r"^新对话\s*\d*$", (s.get("title") or "").strip()):
            return
        msgs = s.get("messages") or []
        # 找第一条真实用户消息（跳过占位符）
        first_user = None
        for m in msgs:
            if m.get("role") != "user":
                continue
            if _is_proactive_placeholder(m.get("content")):
                continue
            first_user = m
            break
        if first_user is None:
            # 没有真实用户消息：有宠物消息就是主动搭话
            if any(m.get("role") == "assistant" for m in msgs):
                s["title"] = "主动搭话"
                s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self._refresh_combo()
            return
        raw = " ".join((first_user.get("content") or "").split())
        # 去掉附件标记，只看用户真正打的字
        raw = re.sub(r"【附件[:：][^】]*】", "", raw).strip()
        raw = re.sub(r"【用户发送了图片[:：][^】]*】", "", raw).strip()
        has_img = bool(first_user.get("attachments")) or bool(
            first_user.get("image"))
        if not raw:
            if has_img:
                s["title"] = "图片对话"
                s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self._refresh_combo()
            return
        title = raw[:12].strip()
        if not title:
            return
        s["title"] = title
        s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._refresh_combo()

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
        global _CHAT_THEME
        _CHAT_THEME = chat_detect_theme()
        t = _CHAT_THEME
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

    def _scroll_bottom_if_follow(self):
        """只有原本就在底部时才跟随到底；用户翻看历史时不打扰。"""
        if getattr(self, "_follow_bottom", True):
            self._scroll_bottom()

    def _update_scroll_btn(self):
        """按当前滚动位置显示/隐藏「回到底部」按钮。"""
        try:
            btn = getattr(self, "scroll_bottom_btn", None)
            if btn is None:
                return
            at_bottom = self._is_at_bottom()
            # 在底部时记住「跟随」状态，离开底部则取消跟随
            self._follow_bottom = at_bottom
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
        self._follow_bottom = True
        self._scroll_bottom()
        self._update_scroll_btn()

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

    def _add_bubble(self, role, text, image_path=None, voice_path=None,
                    voice_sec=0.0, ts=None, voice_text="", attachments=None):
        b = ChatBubble(role, text, image_path=image_path,
                       voice_path=voice_path, voice_sec=voice_sec, ts=ts,
                       voice_text=voice_text, attachments=attachments)
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        if role == "user":
            h.addStretch(1)
            h.addWidget(b)
        elif role == "assistant":
            av = QLabel()
            if self._avatar_small and not self._avatar_small.isNull():
                av.setPixmap(self._avatar_small)
            av.setFixedSize(CHAT_AVATAR_SIZE, CHAT_AVATAR_SIZE)
            av.setAlignment(Qt.AlignmentFlag.AlignTop)
            h.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)
            h.addWidget(b)
            h.addStretch(1)
        else:
            h.addSpacing(CHAT_AVATAR_SIZE + 8)
            h.addWidget(b)
            h.addStretch(1)
        b._wrap = wrap
        # 实时消息：与上一条间隔超过 5 分钟就插时间分隔线
        prev = getattr(self, "_last_msg_ts", None)
        if ts and (prev is None or _needs_time_divider(prev, ts)):
            self.msg_layout.insertWidget(
                self.msg_layout.count() - 1, TimeDivider(ts))
        if ts:
            self._last_msg_ts = ts
        self.msg_layout.insertWidget(self.msg_layout.count() - 1, wrap)
        self._update_empty_state()
        self._scroll_bottom_if_follow()
        return b

    def _remove_bubble(self, b):
        if b is None:
            return
        try:
            # 会话切换重渲染可能已把 C++ 对象删掉，此时无需再删
            import shiboken6 as _sb
            if not _sb.isValid(b):
                return
            wrap = getattr(b, "_wrap", None)
            if wrap is not None:
                if _sb.isValid(wrap):
                    self.msg_layout.removeWidget(wrap)
                    wrap.deleteLater()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_remove_bubble", type(ex).__name__, ex),
                logging.WARNING)

    def render_message(self, role, text, image_path=None, voice_path=None,
                       voice_sec=0.0, ts=None, voice_text="", attachments=None):
        return self._add_bubble(role, text, image_path=image_path,
                                voice_path=voice_path, voice_sec=voice_sec,
                                ts=ts, voice_text=voice_text,
                                attachments=attachments)


    def append_external(self, role, text, notice=None, image_path=None,
                        voice_path=None, voice_sec=0.0, ts=None,
                        voice_text=""):
        """外部功能（如「看看屏幕」）把消息追加到当前会话。

        作用：
          - 写入 self.messages 并落盘 → 下次打开还在，可继续追问
          - 立刻在界面上显示气泡
          - 可选在消息前插一条 notice（提示气泡，不入会话历史）
          - image_path: 本地图片路径，给了就在气泡里显示缩略图（点击放大）
          - voice_text: 语音对应的原文（TTS 念的内容 / 歌词），供转文字用

        返回写入的消息对象；无当前会话时返回 None。
        """
        sess = self._current_session()
        if sess is None:
            return None
        text = (text or "").strip()
        if not text:
            return None
        if ts is None:
            ts = time.time()
        msg = {"role": role, "content": text, "ts": float(ts)}
        if image_path:
            msg["image"] = str(image_path)
        if voice_path:
            msg["voice"] = str(voice_path)
            msg["voice_sec"] = float(voice_sec or 0.0)
            if voice_text:
                msg["voice_text"] = str(voice_text)
        self.messages.append(msg)
        if notice:
            self._add_bubble("note", notice)
        self._add_bubble(role, text, image_path=image_path,
                         voice_path=voice_path, voice_sec=voice_sec, ts=ts,
                         voice_text=voice_text)
        self.save_history()
        self._update_empty_state()
        return msg


    def _clear_bubbles(self):
        # 重建气泡前，先放弃对「正在翻唱」状态气泡的引用：
        # 它马上会被 deleteLater 销毁，留着就是悬空引用，
        # 后续 _close_cover_status/_update_cover_status 操作它会静默失效，
        # 导致切回会话时残留一个永不消失的「正在翻唱」气泡。
        self._cover_status_bubble = None
        for i in range(self.msg_layout.count() - 1, -1, -1):
            item = self.msg_layout.itemAt(i)
            w = item.widget() if item is not None else None
            if w is None:
                continue
            self.msg_layout.takeAt(i)
            if w is self.load_more_btn:
                w.setParent(None)
            else:
                w.deleteLater()
        self._update_empty_state()

    def _empty_greetings(self):
        """空聊天问候语：按人设缓存 → 中性池 → 内置。"""
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            lines = PL.get_pool(
                "CHAT_EMPTY_GREETINGS",
                persona_from_cfg(self.pet.cfg), APP_DIR)
            if lines:
                return lines
        except Exception:
            pass
        return list(CHAT_EMPTY_GREETINGS)


    # ---------- 窗口 ----------
    def show_window(self):
        self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()
        self._refresh_combo()
        self._update_empty_state()
        QTimer.singleShot(50, self._scroll_bottom)

    def closeEvent(self, e):
        # 关闭只是隐藏，内容和历史都保留
        self._save_geometry()
        self._sync_session(touch=False)
        self._write_sessions()
        e.ignore()
        self.hide()

    def shutdown(self):
        """退出前调用：保存会话与窗口位置、停掉后台请求线程"""
        try:
            self._sync_session(touch=False)
            self._write_sessions()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "shutdown", type(ex).__name__, ex),
                logging.WARNING)
        self._save_geometry()
        for w in (self.worker, self.summary_worker):
            if w is None:
                continue
            try:
                if hasattr(w, "request_stop"):
                    w.request_stop()
                if w.isRunning():
                    w.wait(1500)
                if w.isRunning():
                    w.terminate()
                    w.wait(500)
            except Exception as ex:
                log("终止聊天线程失败: %s" % ex, logging.WARNING)
        self.worker = None
        self.summary_worker = None

    def eventFilter(self, obj, event):
        et = event.type()
        # 输入框聚焦/失焦 → 输入卡片边框高亮
        if obj is self.input and et in (QEvent.Type.FocusIn,
                                        QEvent.Type.FocusOut):
            try:
                focused = (et == QEvent.Type.FocusIn)
                self.input_card.setProperty("focused",
                                            "true" if focused else "false")
                self.input_card.style().unpolish(self.input_card)
                self.input_card.style().polish(self.input_card)
            except Exception:
                pass
        if obj is self.input and et == QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    return False  # Shift+Enter 换行，交给 QTextEdit
                self._on_send_clicked()
                return True
            # Ctrl+V：剪贴板里有图片就先加附件，不把图片当文本粘贴
            if key == Qt.Key.Key_V and (mods & Qt.KeyboardModifier.ControlModifier):
                if self._paste_image_from_clipboard():
                    return True
        return super().eventFilter(obj, event)

    # ---------- 发送 / 停止 ----------


    @staticmethod
    def _extract_memory(text):
        """识别「记住:xxx」「记住 xxx」这种指令，返回要记住的内容"""
        t = (text or "").strip()
        for prefix in ("记住：", "记住:", "记住 "):
            if t.startswith(prefix):
                return t[len(prefix):].strip()
        if t.startswith("记住") and len(t) > 2:
            return t[2:].strip(" :：,，。")
        return ""

    def _add_notice(self, text):
        return self._add_bubble("note", text)


    def _on_send_clicked(self):
        if self.busy:
            self.stop_stream()
        else:
            self.send_message()

    def _update_send_button(self):
        """圆形按钮：空闲时上箭头，生成中变成停止方块。"""
        try:
            self.send_btn.set_busy(bool(self.busy))
            self.send_btn.setToolTip("停止生成" if self.busy else "发送")
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_update_send_button", type(ex).__name__, ex),
                logging.WARNING)

    def _usage_placeholder(self):
        return "输入 - · 输出 - · 缓存命中 -"

    # ---------- 附件：添加 / 移除 / 渲染缩略条 ----------


    def dragEnterEvent(self, e):
        try:
            if e.mimeData().hasUrls():
                e.acceptProposedAction()
                return
        except Exception:
            pass
        super().dragEnterEvent(e)

    def dropEvent(self, e):
        """拖拽文件到聊天窗口。"""
        try:
            urls = e.mimeData().urls()
            for u in (urls or []):
                p = u.toLocalFile()
                if p:
                    self._add_attachment_path(p)
            e.acceptProposedAction()
        except Exception as ex:
            log("[附件] 拖拽处理失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    def _set_usage_label(self, line):
        """用量行：没有数据时整行隐藏，有过带用量的回复后再显示。"""
        try:
            if not line:
                self.token_label.setText("")
                self.token_label.setVisible(False)
                return
            self.token_label.setText(line)
            self.token_label.setToolTip(self._usage_tooltip())
            self.token_label.setVisible(True)
        except Exception:
            pass


    # ---------- 生成中提示 ----------
    def _show_typing(self):
        self._hide_typing()
        self._typing_dots = 0
        self._typing_bubble = self._add_bubble("note", "正在想…")
        self._typing_timer.start()

    def _tick_typing(self):
        if self._typing_bubble is None:
            return
        self._typing_dots = (self._typing_dots % 5) + 1
        self._typing_bubble.set_text("正在想" + "…" * self._typing_dots)

    def _hide_typing(self):
        try:
            self._typing_timer.stop()
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_hide_typing", type(ex).__name__, ex),
                logging.WARNING)
        if self._typing_bubble is not None:
            self._remove_bubble(self._typing_bubble)
            self._typing_bubble = None

    # ---------- 请求（保持原逻辑，只使用当前会话数据） ----------


    # ---------- 自动记忆（遗忘曲线 + 提取） ----------


    MEM_TRIGGER_COUNT = 8        # 累计多少条用户消息触发
    MEM_IDLE_MS = 10 * 60 * 1000  # 空闲多久触发（10 分钟）


    @staticmethod
    def _mem_is_sing_text(text):
        """点歌 / 翻唱类消息不计数、不送提取。"""
        try:
            import pet_voice as _V
            return bool(_V.is_sing_request(text or ""))
        except Exception:
            return False


    def _summarize_then_chat(self):
        key = (self.pet.cfg.get("ds_api_key") or "").strip()
        cut = max(0, len(self.messages) - KEEP_RECENT_MESSAGES)
        old = self.messages[self.summarized_upto:cut]
        if cut <= self.summarized_upto:
            self._start_chat_stream()
            return
        self._set_usage_label("正在整理前情摘要…")
        _b2, _k3, _m2 = self.pet._chat_cfg()
        self.summary_worker = SummaryWorker(
            self.summary, old, key, base_url=_b2, model=_m2)
        self.summary_worker.done.connect(lambda text, c=cut: self._on_summary_done(text, c))
        self.summary_worker.failed.connect(self._on_summary_failed)
        self.summary_worker.start()


    # ---------- 用量 ----------
    def _usage_tooltip(self):
        u = self.pet.cfg.get("usage") or {}
        try:
            hit = int(u.get("prompt_cache_hit_tokens", 0) or 0)
            miss = int(u.get("prompt_cache_miss_tokens", 0) or 0)
            comp = int(u.get("completion_tokens", 0) or 0)
            tot = int(u.get("total_tokens", 0) or 0)
            req = int(u.get("requests", 0) or 0)
        except Exception:
            hit = miss = comp = tot = req = 0
        denom = hit + miss
        rate = "%.0f%%" % (hit / denom * 100.0) if denom else "-"
        return ("累计：输入 %d · 输出 %d · 合计 %d tokens · 缓存命中率 %s · 共 %d 次"
                % (hit + miss, comp, tot, rate, req))

    @staticmethod
    def _fmt_tokens(n):
        """token 数 → 4.2K / 5.4M 这种缩写。"""
        try:
            n = int(n or 0)
        except Exception:
            return "0"
        if n >= 1_000_000:
            return "%.1fM" % (n / 1_000_000.0)
        if n >= 1_000:
            return "%.1fK" % (n / 1_000.0)
        return str(n)

    def _update_usage(self, usage, text=None):
        usage = usage or {}
        try:
            hit = int(usage.get("prompt_cache_hit_tokens") or 0)
            miss = int(usage.get("prompt_cache_miss_tokens") or 0)
            comp = int(usage.get("completion_tokens") or 0)
            prompt = int(usage.get("prompt_tokens") or (hit + miss))
        except Exception:
            hit = miss = comp = prompt = 0
        if usage:
            self.pet.add_usage(usage)
            denom = hit + miss
            rate = ("%.1f%%" % (hit / denom * 100.0)) if denom else "-"
            if prompt or comp:
                # 参考图样式：本会话 ¥金额 · 命中 x% · 输入 · 缓存 · 输出
                # 余额（若已查询过）也并进来，避免侧栏与用量行两套账
                _bal = self._balance_short()
                _parts = ["本会话 ¥%.4f" % self._session_cost(),
                          "命中 %s" % rate,
                          "输入 %s" % self._fmt_tokens(prompt),
                          "缓存 %s" % self._fmt_tokens(hit),
                          "输出 %s" % self._fmt_tokens(comp)]
                if _bal:
                    _parts.append("余额 %s" % _bal)
                line = " · ".join(_parts)
            else:
                line = ""
        else:
            line = ""
        self._set_usage_label(line)


    def _balance_short(self):
        """账户余额（上次查询结果），没有则返回空串。"""
        try:
            b = self.pet.cfg.get("balance") or {}
            v = b.get("last_value")
            if v is None:
                return ""
            return "≈¥%.2f" % float(v)
        except Exception:
            return ""

    @staticmethod
    def _first_sentence(text):
        for i, ch in enumerate(text):
            if ch in "。！？!?\n":
                s = text[:i + 1].strip()
                return s if s else ""
        return text.strip()[:60]

    # ---------- 清空（只清当前会话内容，标题保留） ----------
    def clear_chat(self):
        if self.busy:
            return
        ret = QMessageBox.question(self, "清空对话", "确定清空当前对话吗？（只清空这个会话的消息）",
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        s = self._current_session()
        if s is None:
            return
        self.messages = []
        self.summary = ""
        self.summarized_upto = 0
        # 清空后消息重新从 0 开始，自动记忆的已提取位置也要归零，
        # 否则索引会指向不存在的消息、或漏掉重新发的消息。
        self._mem_extracted_upto = 0
        s["mem_extracted_upto"] = 0
        self._mem_pending = 0
        self.current_bubble = None
        self._turn_user_bubble = None
        self._turn_user_text = ""
        self._hide_typing()
        self.save_history()
        self._render_current_session()
        self._set_usage_label("")
        self.input.clear()

class MemoryDialog(QDialog):
    """记忆管理：查看 / 添加 / 编辑 / 删除长期记忆（全局唯一，归属 PetApp）"""

    def __init__(self, app):
        super().__init__(app.main_pet)
        self.app = app
        self.setWindowTitle("记忆管理")
        # 恢复上次位置/尺寸
        restore_window_geometry(app.cfg, "win_memory", self, 480, 440,
                                min_w=380, min_h=320)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "这些记忆会拼在系统提示词末尾；只有新增或修改记忆时，"
            "前缀缓存才会失效一次。\n"
            "标记 [自动] 的记忆由模型从对话中提取，会随时间淡化；"
            "[手动] 记忆永不淡化。\n"
            "标为 ★核心 的记忆每轮都会带上，不看相关性、不淡化。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#777;font-size:11px;")
        lay.addWidget(tip)
        self.list = QListWidget(self)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setUniformItemSizes(False)
        self.list.setItemDelegate(WrappedListDelegate(self.list))
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for label, fn in (("添加记忆", self.add_item), ("编辑", self.edit_item),
                          ("★ 核心", self.toggle_pin), ("删除", self.delete_item)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.hide)
        row.addWidget(close)
        lay.addLayout(row)
        self.reload()

    def closeEvent(self, e):
        """关闭时记住窗口位置/尺寸。"""
        self._remember_geometry()
        super().closeEvent(e)

    def hideEvent(self, e):
        """隐藏也记住（close() 在已隐藏时不触发 closeEvent）。"""
        self._remember_geometry()
        super().hideEvent(e)

    def _remember_geometry(self):
        try:
            save_window_geometry(self.app.cfg, "win_memory", self)
            self.app.save_cfg()
        except Exception:
            pass

    def reload(self):
        """刷新列表：显示 [手动]/[自动]/[★核心] 标记与「淡化中」状态。"""
        self.list.clear()
        mem = self.app.memory
        now = time.localtime()
        for m in mem.sorted_items():
            is_pinned = bool(m.get("pinned"))
            if is_pinned:
                src = "[★核心]"
            elif m.get("source") != "auto":
                src = "[手动]"
            else:
                src = "[自动]"
            text = m.get("text") or ""
            tag = ""
            if m.get("source") == "auto" and not is_pinned:
                try:
                    r = mem.retention(m, now)
                    if r < mem.DECAY_THRESHOLD:
                        tag = "    (淡化中 %d%%)" % int(round(r * 100))
                except Exception:
                    pass
            item = QListWidgetItem("#%s  %s  %s%s"
                                   % (m["id"], src, text, tag))
            item.setToolTip(text)
            if is_pinned:
                item.setForeground(QColor("#b8860b"))     # 核心：金色
            elif m.get("source") == "auto" and tag:
                item.setForeground(QColor("#999999"))
            elif m.get("source") == "auto":
                item.setForeground(QColor("#2f6fb0"))
            self.list.addItem(item)

    def _current(self):
        row = self.list.currentRow()
        items = self.app.memory.sorted_items()
        if row < 0 or row >= len(items):
            return None
        return items[row]

    def toggle_pin(self):
        """切换「核心记忆」标记。"""
        m = self._current()
        if not m:
            QMessageBox.information(self, "核心记忆", "先在列表里选中一条记忆")
            return
        new = not bool(m.get("pinned"))
        self.app.memory.set_pinned(m["id"], new)
        self.reload()
        # 保持选中同一行
        try:
            items = self.app.memory.sorted_items()
            for i, x in enumerate(items):
                if x.get("id") == m["id"]:
                    self.list.setCurrentRow(i)
                    break
        except Exception:
            pass

    def add_item(self):
        text, ok = QInputDialog.getText(self, "添加记忆", "要记住的内容：")
        if ok and text.strip():
            self.app.memory.add(text.strip())
            self.reload()

    def edit_item(self):
        m = self._current()
        if not m:
            QMessageBox.information(self, "编辑记忆", "先在列表里选中一条记忆")
            return
        text, ok = QInputDialog.getText(self, "编辑记忆", "内容：",
                                        QLineEdit.EchoMode.Normal, m["text"])
        if ok and text.strip():
            self.app.memory.update(m["id"], text.strip())
            self.reload()

    def delete_item(self):
        m = self._current()
        if not m:
            QMessageBox.information(self, "删除记忆", "先在列表里选中一条记忆")
            return
        ret = QMessageBox.question(self, "删除记忆",
                                   "确定删除这条记忆吗？\n\n" + m["text"][:80],
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        if ret == QMessageBox.StandardButton.Yes:
            self.app.memory.remove(m["id"])
            self.reload()
