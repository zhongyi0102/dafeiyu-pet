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

from PySide6.QtCore import (Qt, QTimer, QPoint, QRectF, QThread, Signal,
                            QEvent, QObject, QBuffer, QIODevice)
from PySide6.QtGui import (QPainter, QPixmap, QFont, QColor, QIcon, QFontMetrics,
                           QPolygonF, QPalette, QPainterPath, QImage,
                           QRadialGradient, QCursor, QLinearGradient, QBrush,
                           QTextDocument)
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
from petcore.chat_voice_card import VoiceCardMixin, WaveBar  # noqa: F401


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


def _fmt_time_with_day(ts):
    """时间分隔线专用：**总是带日期词**。

    _fmt_time 对今天只返回「14:32」，但作为分隔线单独一行时，
    只显示时间会让人不知道是哪天（截图里那条 `13:54` 就是这个情况）。
    这里改成「今天 14:32」，和 lobehub #22556 的 WeChat-style day divider 一致。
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
        return "今天 " + hm
    if d == today - datetime.timedelta(days=1):
        return "昨天 " + hm
    if d == today - datetime.timedelta(days=2):
        return "前天 " + hm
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


class LinesDialog(QDialog):
    """台词查看 / 编辑（按池列出，可手动修改）。

    台词池的 key 来自伙伴层声音层（persona_from_cfg），所以这里编辑的
    就是伙伴配置对应的那套台词，不涉及人设字段。
    """

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle("台词查看 / 编辑")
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

        self._page_lines = self._build_lines_page()
        lay.addWidget(self._page_lines, 1)

    def _build_lines_page(self):
        """台词查看/编辑页（内嵌，不弹新窗口）。"""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        tip = QLabel(
            "这里显示当前伙伴已生成的台词池。某池未生成时，"
            "该池使用中性台词。修改后点「保存修改」写入缓存。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8a8f9c;font-size:11px;")
        v.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._pool_box = QComboBox()
        self._pool_box.currentIndexChanged.connect(self._load_pool)
        row.addWidget(self._pool_box, 1)
        v.addLayout(row)

        self._lines_edit = QTextEdit()
        self._lines_edit.setStyleSheet(
            "QTextEdit{background:#ffffff;border:1px solid #dfe3ec;"
            "border-radius:8px;padding:8px;"
            "font-family:'Microsoft YaHei UI';font-size:12px;}")
        v.addWidget(self._lines_edit, 1)

        brow = QHBoxLayout()
        brow.setSpacing(6)
        b_save = QPushButton("保存修改")
        b_save.clicked.connect(self._save_pool)
        brow.addWidget(b_save)
        b_reset = QPushButton("恢复该池")
        b_reset.setToolTip("删掉该池已生成的台词，回到中性台词")
        b_reset.clicked.connect(self._reset_pool)
        brow.addWidget(b_reset)
        b_regen = QPushButton("重新生成")
        b_regen.setToolTip("按当前伙伴配置重新生成全部台词池")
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
        try:
            sw = getattr(self.app, "settings_window", None)
            if sw is None or not hasattr(sw, "_regen_persona_lines"):
                self._lines_hint.setText("请先在完整设置里生成台词池")
                return
            sw._regen_persona_lines()
            self._lines_hint.setText("已提交重新生成，完成后刷新本窗口")
        except Exception as ex:
            log("[台词] 重新生成失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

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
            return persona_from_cfg(self.app.cfg)
        except Exception:
            return ""

    def _load_pool(self, *a):
        name = (self._pool_box.currentData() or "")
        if not name:
            return
        p = self._cur_persona()
        try:
            from petcore import persona_lines as PL
            pools = PL.get_persona_pools(APP_DIR, p) if p else {}
            got = (pools or {}).get(name)
            if got:
                self._lines_edit.setPlainText("\n".join(got))
                self._lines_hint.setText("该池已生成 %d 句" % len(got))
            else:
                self._lines_edit.setPlainText("")
                self._lines_hint.setText(
                    "（该池尚未生成，当前显示中性台词）")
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
                self, "台词", "伙伴声音层为空，台词固定使用中性池，无需保存。")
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
        except Exception as ex:
            QMessageBox.warning(self, "台词", "恢复失败：%s" % ex)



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

    配色（P1-2）：从 _CHAT_THEME 读取，支持 Light / Dark 双主题。
      常态 = accent、悬停 = accent_hover、按下 = 更深一档、
      禁用 = bg_disabled + fg_disabled。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SendBtn")
        self.setFixedSize(30, 30)
        self._busy = False

    def set_busy(self, busy):
        self._busy = bool(busy)
        self.update()

    @staticmethod
    def _darken(hex_color, factor=0.85):
        """把颜色按比例压暗（用于「按下」态，避免再增一个 token）。"""
        try:
            c = QColor(hex_color)
            return QColor(int(c.red() * factor),
                          int(c.green() * factor),
                          int(c.blue() * factor))
        except Exception:
            return QColor(hex_color)

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter, QPainterPath, QBrush
        from PySide6.QtCore import Qt as _Qt, QRectF
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0, 0, self.width(), self.height())
        cx = self.width() / 2.0
        cy = self.height() / 2.0

        # 主题取色（_CHAT_THEME 由 ChatWindow 初始化时按系统深浅色赋值）
        t = _CHAT_THEME or {}
        accent = t.get("accent", "#5686fe")
        accent_hover = t.get("accent_hover", accent)
        accent_fg = t.get("accent_fg", "#ffffff")
        bg_disabled = t.get("bg_disabled", t.get("secondary_bg", "#f2f4f8"))
        fg_disabled = t.get("fg_disabled", t.get("sub", "#c0c4cc"))

        # 圆形底：四态
        if not self.isEnabled():
            bg = QColor(bg_disabled)
        elif self.isDown():
            bg = self._darken(accent_hover)      # 按下最深
        elif self.underMouse():
            bg = QColor(accent_hover)            # 悬停
        else:
            bg = QColor(accent)                  # 常态
        p.setPen(_Qt.PenStyle.NoPen)
        p.setBrush(QBrush(bg))
        p.drawEllipse(r)

        # 前景色
        fg = QColor(fg_disabled) if not self.isEnabled() else QColor(accent_fg)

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
    """聊天顶部栏：标题 + 在线状态 + 回复形式切换。标题双击可改名。"""

    name_changed = Signal(str)      # 用户改了显示名
    reply_mode_changed = Signal(bool)   # 回复形式切换：True=语音 False=文字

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
        self._sync_mode_btn()

        # 双击时临时替换成输入框
        self._edit = None

    # ---- 回复形式切换 ----
    def set_reply_mode(self, voice: bool):
        """外部（配置加载）设置回复形式，不触发信号。"""
        self._voice_reply = bool(voice)
        self._sync_mode_btn()

    def _toggle_reply_mode(self):
        self._voice_reply = not self._voice_reply
        self._sync_mode_btn()
        self.reply_mode_changed.emit(self._voice_reply)

    def _sync_mode_btn(self):
        try:
            if self._voice_reply:
                self.mode_btn.setText("🗣 语音")
                self.mode_btn.setToolTip(
                    "当前：语音回复（只出语音条）。点击切换为文字回复。")
                self.mode_btn.setProperty("modeVoice", True)
                self.mode_btn.setProperty("modeText", False)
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


# ---------- Markdown 渲染（Qt 原生 QTextDocument.setMarkdown，零依赖） ----------
# 两个必须处理的坑：
#   1) Qt 的 Markdown 解析器把「像 HTML 标签的东西」当标记处理，认不出来就整段
#      丢掉 —— `vector<int>` 只剩 `vector`，`<script>x</script>` 里正文直接消失。
#      所以先转义不认识的标签，只放行常见行内标签。
#   2) setMarkdown 对 ``` 代码块只给等宽字体，没有背景色也没有高亮。代码段因此
#      仍走原来 chat_render_html 的 <pre> 拼接（保住现有观感），只有普通段落
#      交给 setMarkdown。
_MD_BODY_RE = re.compile(r"<body[^>]*>(.*?)</body>", re.S | re.I)
_MD_SAFE_TAGS = frozenset((
    "a", "b", "i", "u", "s", "em", "strong", "code", "br", "p",
    "sub", "sup", "del", "ins", "kbd", "mark",
))
_MD_TAG_RE = re.compile(r"</?\s*([a-zA-Z][a-zA-Z0-9]*)\b[^<>]*>")
# 渲染结果缓存：同样文本 + 同样字体/主题不重复建 QTextDocument。
# 纯 dict（3.7+ 保序），超上限丢最早的一条，不用 lru_cache 以免锁在
# 长文本 key 上反复 hash。
_MD_CACHE = {}
_MD_CACHE_MAX = 256


def _md_escape_unsafe_tags(text):
    """把 Markdown 里不认识的 HTML 标签转成字面量，避免正文被解析器吃掉。"""
    def _repl(m):
        if m.group(1).lower() in _MD_SAFE_TAGS:
            return m.group(0)
        return html.escape(m.group(0), quote=False)
    try:
        return _MD_TAG_RE.sub(_repl, text)
    except Exception:
        return html.escape(text or "", quote=False)


def _md_split_segments(text):
    """按 ``` 切成 [("text", "", 正文)] / [("code", 语言, 代码)] 两种段。"""
    out = []
    pos = 0
    for m in _CHAT_CODE_RE.finditer(text):
        if m.start() > pos:
            out.append(("text", "", text[pos:m.start()]))
        out.append(("code", (m.group(1) or "").strip(), m.group(2)))
        pos = m.end()
    if pos < len(text) or not out:
        out.append(("text", "", text[pos:]))
    return out


def _md_doc_body(text, font=None):
    """一段 Markdown → (body 内联 HTML, idealWidth)。

    只取 <body> 里面的部分：外面那层 Qt 生成的样式表会覆盖 QLabel 的
    QSS 字体，导致气泡文字字号/字族跟主题不一致。
    """
    doc = QTextDocument()
    try:
        doc.setDocumentMargin(0)
    except Exception:
        pass
    if font is not None:
        try:
            doc.setDefaultFont(font)
        except Exception:
            pass
    doc.setMarkdown(text)
    h = doc.toHtml()
    m = _MD_BODY_RE.search(h)
    body = m.group(1) if m else h
    try:
        ideal = float(doc.idealWidth())
    except Exception:
        ideal = 0.0
    return body, ideal


def chat_render_markdown(text, font=None, theme=None):
    """Markdown → 气泡 HTML，返回 (html, idealWidth)。

    代码段沿用 <pre> 原样式，普通段走 setMarkdown；任何一步失败都退回
    chat_render_html 的纯文本形态，宁可少渲染也不能白屏。
    """
    text = text or ""
    t = theme if theme is not None else _CHAT_THEME
    try:
        code_bg = t.get("code_bg") or "#f1f3f9"
    except Exception:
        code_bg = "#f1f3f9"
    try:
        fk = (font.family(), font.pixelSize(), font.weight())
    except Exception:
        fk = None
    key = (text, fk, code_bg)
    hit = _MD_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        parts = []
        width = 0.0
        for kind, _lang, body in _md_split_segments(text):
            if kind == "code":
                parts.append(
                    "<pre style=\"font-family:%s;background:%s;margin:6px 0;"
                    "padding:8px;border-radius:6px;white-space:pre-wrap;\">%s</pre>"
                    % (CHAT_CODE_FONT, code_bg, html.escape(body, quote=False)))
                continue
            if not body.strip():
                continue
            inner, ideal = _md_doc_body(_md_escape_unsafe_tags(body), font)
            parts.append(inner)
            if ideal > width:
                width = ideal
        if not parts:
            return chat_render_html(text), 0.0
        out = "".join(parts)
        if len(_MD_CACHE) >= _MD_CACHE_MAX:
            try:
                _MD_CACHE.pop(next(iter(_MD_CACHE)))
            except Exception:
                _MD_CACHE.clear()
        _MD_CACHE[key] = (out, width)
        return out, width
    except Exception as ex:
        log("[聊天] Markdown 渲染失败，退回纯文本: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)
        return chat_render_html(text), 0.0


class ChatBubble(VoiceCardMixin, QFrame):
    """聊天气泡：用户靠右、宠物靠左（头像在 ChatWindow 里加），支持 ``` 代码块

    宠物/提示气泡的正文按 Markdown 渲染（粗体、列表、表格、行内代码）；
    用户气泡保持字面量——用户打 `**粗体**` 就是想发这串字符。
    """

    def __init__(self, role, text="", image_path=None, voice_path=None,
                 voice_sec=0.0, ts=None, voice_text="", attachments=None):
        super().__init__()
        self.role = role
        self.attachments = list(attachments or [])
        self.setObjectName("Bubble")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*CHAT_BUBBLE_PAD)
        lay.setSpacing(0)
        self._build_head(lay)
        self._build_attachment_strip(lay)
        self._build_image(image_path, lay)
        self._build_voice_card(voice_path, voice_sec, voice_text, lay)
        self._build_text_label(lay)
        self._build_time_label(ts, voice_path, role, lay)
        self._plain = ""
        self._style()
        self.set_text(text)

    def _build_head(self, lay):
        """顶部小灰标签（主动搭话等），默认隐藏。

        P1-1：颜色改由 chat_bubble_qss 的 QLabel#HeadTag 规则提供（随主题）。
        """
        self.head_tag = QLabel("")
        self.head_tag.setObjectName("HeadTag")
        self.head_tag.setSizePolicy(QSizePolicy.Policy.Maximum,
                                    QSizePolicy.Policy.Fixed)
        self.head_tag.hide()
        lay.addWidget(self.head_tag)

    def _build_attachment_strip(self, lay):
        """附件缩略条（图片 2×2 / 文本文件名卡片），在文字上方。"""
        if not self.attachments:
            return
        try:
            self._attachment_box = self._build_attachments()
            lay.addWidget(self._attachment_box)
            lay.addSpacing(6)
        except Exception as ex:
            log("[聊天] 附件渲染失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _build_image(self, image_path, lay):
        """截图缩略图（可选）：放在文字上方，点击放大。"""
        self.image_label = None
        if not image_path:
            return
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
                # P1-1：边框色由主题 input_border 提供（随主题）
                self.image_label.setStyleSheet(
                    "border-radius:%dpx;border:1px solid %s;"
                    % (RADIUS["md"], _CHAT_THEME.get(
                        "input_border", "#dfe3ec")))
                self._full_image_path = image_path
                self.image_label.mousePressEvent = (
                    lambda e, p=image_path: self._show_full_image(p))
                lay.addWidget(self.image_label)
                lay.addSpacing(6)
        except Exception as ex:
            log("[聊天] 气泡图片加载失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _build_voice_card(self, voice_path, voice_sec, voice_text, lay):
        """QQ 风格语音条：单行播放条（▶ + 波形 + 时长）。"""
        self.voice_btn = None   # 兼容别名，指向播放钮
        if not voice_path:
            return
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
            self._build_voice_row(voice_path, sec, QPushButton, lay)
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

    def _build_voice_row(self, voice_path, sec, QPushButton, lay):
        """语音卡片第一行：播放钮 + 波形 + 时间 + 倍速 + 转文字。"""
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
        self.voice_ctrl.setStyleSheet(self._voice_card_qss(_t))
        lay.addWidget(self.voice_ctrl)

    def _voice_card_qss(self, t):
        """语音卡片样式表（配色来自主题令牌）。"""
        return (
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
                "vc_card_bg": t["vc_card_bg"],
                "vc_card_border": t["vc_card_border"],
                "vc_play_bg": t["vc_play_bg"],
                "vc_play_fg": t["vc_play_fg"],
                "vc_time_fg": t["vc_time_fg"],
                "vc_rate_bg": t["vc_rate_bg"],
                "vc_rate_fg": t["vc_rate_fg"],
                "vc_rate_border": t["vc_rate_border"],
            })

    def _build_text_label(self, lay):
        """正文标签：富文本 + 可选中 + 右键菜单。"""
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
        lay.addWidget(self.label)

    def _build_time_label(self, ts, voice_path, role, lay):
        """消息时间戳（语音气泡：置底最右、更淡；普通气泡：右上）。"""
        self.ts = ts
        self.time_label = None
        if not ts:
            return
        try:
            self.time_label = QLabel(_fmt_time(ts))
            self.time_label.setObjectName("BubbleTime")
            if voice_path:
                # 语音气泡的时间戳：底部右对齐，留足右侧内边距
                # （原来只有 2px，贴边看起来像被截断）
                # P1-1：颜色由 chat_bubble_qss 的 QLabel#BubbleTime 提供
                self.time_label.setStyleSheet(
                    "padding:%dpx %dpx 0 0;"
                    % (SPACE[0.5], SPACE[2]))
                self.time_label.setAlignment(
                    Qt.AlignmentFlag.AlignRight)
            else:
                # P1-1：颜色由 chat_bubble_qss 提供，这里只留内边距
                self.time_label.setStyleSheet(
                    "padding:%dpx %dpx 0 0;"
                    % (SPACE[0.5], SPACE[0.5]))
                if role == "user":
                    self.time_label.setAlignment(
                        Qt.AlignmentFlag.AlignRight)
            lay.addWidget(self.time_label)
        except Exception:
            self.time_label = None

    def _style(self, theme=None):
        """应用气泡底色。theme 显式传入时用它（主题切换），
        否则用当前全局主题（新建气泡）。"""
        try:
            t = theme if theme is not None else _CHAT_THEME
            self.setStyleSheet(chat_bubble_qss(self.role, t))
        except Exception as ex:
            log("[聊天] 气泡样式失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)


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

    def _md_enabled(self):
        """是否对这个气泡做 Markdown 渲染。

        用户气泡不渲染（他打的 `**粗体**` 就是字面量）；语音卡片的正文是
        歌名/短句，也没有 Markdown 语义。其余角色都渲染。
        """
        if self.role == "user":
            return False
        if getattr(self, "voice_ctrl", None) is not None:
            return False
        return True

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
            elif self._md_enabled():
                self.label.setTextFormat(Qt.TextFormat.RichText)
                out, ideal = chat_render_markdown(
                    self._plain, self.label.font(), _CHAT_THEME)
                if not out:
                    # Markdown 产出为空（极端输入）→ 退回纯文本，不能白屏
                    out = chat_render_html(self._plain)
                self.label.setText(out)
                w = chat_text_width(self._plain, self.label.font())
                # 气泡宽度上限（与 chat_text_width 内部同一条规则）。
                # 用超长串喂进去必然饱和到上限，等于直接取到那个 cap。
                cap = chat_text_width("W" * 100, self.label.font())
                if ideal > 0:
                    # 表格/列表的真实排版宽度比按字符估算的更准，
                    # 取较大值免得把表格挤成竖条；但绝不能突破气泡上限。
                    w = min(cap, max(w, int(ideal) + 12))
                attachment_box = getattr(self, "_attachment_box", None)
                if attachment_box is not None:
                    # 短正文不能把双列图片或文件卡片锁进80px文字宽度。
                    attachment_width = min(cap, attachment_box.sizeHint().width())
                    w = min(cap, max(w, attachment_width))
                self.label.setFixedWidth(w)
                self.setMaximumWidth(w + 26)
            else:
                # 用户气泡 / 语音卡片以外的纯文本：保留原字面量显示
                self.label.setText(chat_render_html(self._plain))
                w = chat_text_width(self._plain, self.label.font())
                attachment_box = getattr(self, "_attachment_box", None)
                if attachment_box is not None:
                    limit = chat_text_width("W" * 100, self.label.font())
                    attachment_width = min(limit, attachment_box.sizeHint().width())
                    w = max(w, attachment_width)
                self.label.setFixedWidth(w)
                self.setMaximumWidth(w + 26)
        except Exception as ex:
            # 渲染链任何一环炸了都要保证文字还在
            try:
                self.label.setTextFormat(Qt.TextFormat.PlainText)
                self.label.setText(self._plain)
            except Exception:
                pass
            log("[聊天] 气泡渲染失败，退回纯文本: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        # 语音气泡：从正文提取「🎵 歌名」修正歌名行（避免显示路径）
        self._refresh_song_label()

    def show_voice_pending(self, hint="正在生成…"):
        """把气泡显示成「语音生成中」形态（仿 QQ 语音条布局）。

        灰播放钮 + 占位波形 + 00:00 + 「正在生成…」，不可播放。
        纯 UI 过渡态：真实语音完成后由调用方删掉这个气泡换成正式语音条。
        不改任何音频链路。
        """
        try:
            from PySide6.QtWidgets import QPushButton
            self._voice_pending = True
            self._voice_path = None
            self._voice_sec = 0.0
            _t = _CHAT_THEME

            self.voice_ctrl = QWidget()
            self.voice_ctrl.setObjectName("VoiceCard")
            self.voice_ctrl.setMinimumWidth(300)
            _vh = QHBoxLayout(self.voice_ctrl)
            _vh.setContentsMargins(14, 10, 14, 10)
            _vh.setSpacing(9)

            # 播放钮（灰显，不可点）
            self.voice_pause_btn = QPushButton("⋯")
            self.voice_pause_btn.setObjectName("VoicePlayBtn")
            self.voice_pause_btn.setFixedSize(34, 34)
            self.voice_pause_btn.setEnabled(False)
            self.voice_pause_btn.setToolTip("正在生成语音…")
            self.voice_pause_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            _vh.addWidget(self.voice_pause_btn, 0)

            # 波形：空 peaks → 全部画成最低高度，视觉上「还没长出来」
            self.wave_bar = WaveBar(None, 1.0)
            self.wave_bar.setMinimumWidth(110)
            self.wave_bar.setFixedHeight(22)
            self.wave_bar.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.wave_bar.setEnabled(False)
            try:
                # 低矮但有起伏的占位波形（纯装饰，表示「等待中」）
                _ph = [0.12, 0.20, 0.14, 0.26, 0.16, 0.22, 0.11, 0.18,
                       0.24, 0.13, 0.19, 0.15, 0.27, 0.12, 0.21, 0.17,
                       0.14, 0.23, 0.16, 0.20, 0.12, 0.25, 0.15, 0.18,
                       0.22, 0.13, 0.19, 0.24, 0.11, 0.21, 0.16, 0.14]
                self.wave_bar._peaks = _ph
                self.wave_bar.update()
            except Exception:
                pass
            _vh.addWidget(self.wave_bar, 1)

            # 时长
            self.voice_pos_label = QLabel("00:00")
            self.voice_pos_label.setObjectName("VoiceTimeLabel")
            self.voice_pos_label.setStyleSheet(
                "color:%s;font-size:11.5px;background:transparent;"
                % _t.get("sub", "#8a8f9c"))
            _vh.addWidget(self.voice_pos_label, 0)

            # 提示
            self.voice_hint_label = QLabel(hint)
            self.voice_hint_label.setObjectName("VoicePendingHint")
            self.voice_hint_label.setStyleSheet(
                "color:%s;font-size:11.5px;background:transparent;"
                % _t.get("sub", "#8a8f9c"))
            _vh.addWidget(self.voice_hint_label, 0)

            self.layout().addWidget(self.voice_ctrl)
            try:
                self.label.hide()
            except Exception:
                pass
            # 关键：空文本气泡会被 set_text 压成 ~26px 宽（文字宽度 + 26），
            # 必须解除宽度限制，否则语音卡片被挤成一条空白。
            try:
                self.setMinimumWidth(0)
                self.setMaximumWidth(16777215)      # QWIDGETSIZE_MAX
                self.label.setMinimumWidth(0)
                self.label.setMaximumWidth(16777215)
                self.voice_ctrl.show()
                self.voice_ctrl.adjustSize()
                self.layout().activate()
                self.adjustSize()
                self.updateGeometry()
            except Exception:
                pass
            self._refresh_voice_theme()
        except Exception as ex:
            log("[聊天] 生成中卡片渲染失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            try:
                self.set_text("🎵 " + hint)
            except Exception:
                pass

    def mark_error(self):
        if self.role != "error":
            self.role = "error"
            self._style()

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

    def resizeEvent(self, e):
        """窗口尺寸变化时重算卡片宽度（只压波形，不挤按钮）。"""
        try:
            super().resizeEvent(e)
        except Exception:
            pass
        if getattr(self, "voice_ctrl", None) is not None:
            self._apply_voice_card_width()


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
    """时间分隔线：—— 今天 14:32 ——（居中灰字）。

    截图问题：原来的颜色 #a8aebb / #e3e7f0 太淡，几乎看不见。
    改用 objectName + QSS，颜色跟随主题的 sub / border。

    日期前缀（lobehub #22556 的 WeChat-style day dividers）：
    今天/昨天/前天 的日期换成词，更符合中文 IM 习惯。
    """

    def __init__(self, ts):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 10, 0, 10)
        lay.setSpacing(8)
        left = QFrame()
        left.setObjectName("TimeDividerLine")
        left.setFrameShape(QFrame.Shape.HLine)
        right = QFrame()
        right.setObjectName("TimeDividerLine")
        right.setFrameShape(QFrame.Shape.HLine)
        label = QLabel(_fmt_time_with_day(ts))
        label.setObjectName("TimeDividerLabel")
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
        self._bind_signals()
        self.setObjectName("ChatRoot")
        # 窗口标题跟随宠物显示名（顶栏双击改名后同步）
        self.setWindowTitle("%s · 聊天" % pet_name_from_cfg(app.cfg))
        self.setMinimumSize(CHAT_MIN_WIDTH, 460)
        self._init_state()
        _CHAT_THEME = chat_detect_theme()
        self.setStyleSheet(chat_qss(_CHAT_THEME))
        self._avatar_pix = self._load_avatar()
        self._avatar_small = self._round_icon(self._avatar_pix, CHAT_AVATAR_SIZE)
        self._build_layout()
        self._init_timers()
        self._after_build()

    def _bind_signals(self):
        """把跨线程信号接到本窗口的处理函数。"""
        try:
            self._voice_ready.connect(self._on_voice_ready)
            self._cover_ready.connect(self._on_cover_ready)
            self._vision_tool_done.connect(self._on_vision_tool_done)
            self._vision_attach_done.connect(self._on_vision_attach_done)
            self._cover_progress.connect(self._on_cover_progress)
        except Exception:
            pass

    def _init_state(self):
        """运行期状态字段：工作线程 / 记忆 / 会话 / 打字节奏 / 滚动 / 多选。"""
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
        # 打字节奏（见 chat_requests.ChatRequestDomain._pace_*）：默认放行，
        # 每轮请求发出时由 _pace_begin 重新关闭闸门。
        self._pace_timer = None
        self._pace_t0 = None
        self._pace_open = True
        self._pace_deadline = 0.0
        self._pace_pending = ""
        self._pace_deferred = None
        self._stop_seen = False
        self._rebuilding = False
        self._render_limit = 50
        self._render_from = 0
        self._sidebar_collapsed = False
        # 流式渲染节流：chunk 先攒进 _stream_buf，由 _flush_timer 每 60ms
        # 批量刷一次；done/失败/停止时立即 flush，保证不丢字。
        self._stream_buf = ""
        self._flush_timer = None
        # 滚动跟随：显式布尔，不靠 _is_at_bottom 每次现算。
        # 内容变高会让 maximum() 立刻变大，_is_at_bottom() 瞬间变 False，
        # 用它做判断会在流式输出时把读者反复拽回底部。
        self._follow_tail = True
        self._last_scroll_value = 0
        # 多选批量删除模式（Memoh #1305 的做法）
        self._multi_select = False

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
        """左栏中部：会话列表（右键菜单 + 选中联动）。"""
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
        self.msg_layout.setContentsMargins(6, 4, 6, 4)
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
        _sb.rangeChanged.connect(lambda _a, _b: self._update_scroll_btn())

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

    def _init_timers(self):
        """打字点动画定时器。"""
        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(420)
        self._typing_timer.timeout.connect(self._tick_typing)

    def _after_build(self):
        """构造收尾：恢复几何、加载历史、刷新各区块、订阅主题变化。"""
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
    def _refresh_combo(self):
        """把会话按最近更新排序刷进左侧列表（保留方法名，内部已改为 QListWidget）。

        按时间分组（enterprise-ai 的做法）：今天 / 昨天 / 近 7 天 / 更早。
        分组标签是不可选中的标题行，视觉上把会话列表分段。
        """
        try:
            self._rebuilding = True
            self.session_list.blockSignals(True)
            self.session_list.clear()
            ordered = sorted(self.sessions, key=lambda s: s.get("updated") or "", reverse=True)
            cur_row = 0
            # 侧栏可用宽度 → 单行省略号（保留完整标题在 tooltip）
            _avail = max(80, CHAT_LEFT_WIDTH - 34)
            _fm = self.session_list.fontMetrics()
            _last_group = None
            _row = 0
            for s in ordered:
                # 分组标题
                _grp = self._session_group(s.get("updated") or "")
                if _grp != _last_group:
                    _last_group = _grp
                    _hdr = QListWidgetItem(_grp)
                    _hdr.setFlags(Qt.ItemFlag.NoItemFlags)      # 不可选、不可点
                    _hdr.setData(Qt.ItemDataRole.UserRole + 2, "header")
                    _f = _hdr.font()
                    _f.setPointSize(max(8, _f.pointSize() - 1))
                    _hdr.setFont(_f)
                    from PySide6.QtGui import QBrush as _QB, QColor as _QC
                    _hdr.setForeground(_QB(_QC("#9aa0ad")))
                    self.session_list.addItem(_hdr)
                    _row += 1
                _full = s.get("title") or "未命名"
                _shown = _fm.elidedText(_full, Qt.TextElideMode.ElideRight,
                                        _avail)
                item = QListWidgetItem("  " + _shown)
                item.setData(Qt.ItemDataRole.UserRole, s.get("id"))
                item.setData(Qt.ItemDataRole.UserRole + 1, _full)
                item.setToolTip(_full)
                self.session_list.addItem(item)
                if s.get("id") == self.current_id:
                    cur_row = _row
                _row += 1
            if ordered:
                self.session_list.setCurrentRow(cur_row)
            self.session_list.blockSignals(False)
        except Exception as ex:
            log("刷新会话列表失败: %s" % ex, logging.WARNING)
        finally:
            self._rebuilding = False

    @staticmethod
    def _session_group(updated):
        """按 updated 时间戳判断分组标签。无法解析时归「更早」。"""
        try:
            import datetime as _dt
            ts = str(updated or "").strip()
            if not ts:
                return "更早"
            # 支持 ISO 与 "YYYY-MM-DD HH:MM:SS"
            ts2 = ts.replace("T", " ").replace("Z", "")
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    d = _dt.datetime.strptime(ts2[:len(fmt) + 4].strip(), fmt)
                    break
                except Exception:
                    d = None
            if d is None:
                return "更早"
            today = _dt.date.today()
            delta = (today - d.date()).days
            if delta <= 0:
                return "今天"
            if delta == 1:
                return "昨天"
            if delta <= 7:
                return "近 7 天"
            return "更早"
        except Exception:
            return "更早"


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

    def _on_reply_mode_changed(self, voice: bool):
        """顶栏切换回复形式：写进 voice 配置并持久化。"""
        try:
            self.pet.save_voice_cfg({"chat_voice_reply": bool(voice)})
            log("[聊天] 回复形式切换为：%s" % ("语音" if voice else "文字"))
        except Exception as ex:
            log("[聊天] 保存回复形式失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _cfg_with_semantic(self):
        """返回用于记忆的 cfg 视图：语义开关关闭时抹掉 embedding 配置。

        这样 memory_vector.available() 返回 False，自动回落字符串匹配。
        """
        try:
            cfg = self.pet.cfg
            feats = cfg.get("features") or {}
            if feats.get("memory_semantic", True):
                return cfg
            v = dict(cfg)
            v["memory_embed_base"] = ""
            v["memory_embed_key"] = ""
            return v
        except Exception:
            return self.pet.cfg

    def _digest_text(self):
        """取层级摘要（长期印象）。失败返回空串，不影响对话。"""
        try:
            fn = getattr(self.pet, "digest_text", None)
            return fn() if callable(fn) else ""
        except Exception:
            return ""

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

    # ---------- 流式渲染节流 ----------
    # 每个 chunk 都 set_text 会反复重排长文本，长回复时肉眼可见地卡。
    # 这里把 chunk 先攒进 _stream_buf，60ms 批量刷一次；done/失败/停止
    # 立刻 flush，保证不丢字。
    #
    # 与 typing_pace 的关系：节流只作用在「已经通过节奏闸门、要落到屏幕」
    # 的那一段文本上。节奏闸门没开时 chat_requests._on_chunk 会直接 return，
    # 根本不会进到这里的缓冲区，所以节奏的等待时长/截止时刻完全不受影响；
    # 闸门打开后（_pace_open_gate）它自己也直接 set_text 渲染，同样绕过缓冲。
    _STREAM_FLUSH_MS = 60

    def _ensure_flush_timer(self):
        t = self._flush_timer
        if t is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(self._STREAM_FLUSH_MS)
            t.timeout.connect(self._flush_stream)
            self._flush_timer = t
        return t

    def _on_chunk(self, text):
        """节流入口：先攒着，定时器到点再交给原来的渲染逻辑。"""
        try:
            if not self.busy:
                return
            self._stream_buf += (text or "")
            t = self._ensure_flush_timer()
            if not t.isActive():
                t.start()
        except Exception as ex:
            # 节流出问题就退回逐 chunk 直渲染，绝不能把字丢掉
            log("[聊天] 流式节流失败，退回直渲染: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            self._stream_buf = ""
            try:
                ChatRequestDomain._on_chunk(self, text)
            except Exception:
                pass

    def _flush_stream(self):
        """把缓冲的 chunk 一次性交给原渲染逻辑（含打字节奏与滚动跟随）。"""
        try:
            t = self._flush_timer
            if t is not None:
                t.stop()
        except Exception:
            pass
        buf, self._stream_buf = self._stream_buf, ""
        if not buf:
            return
        try:
            ChatRequestDomain._on_chunk(self, buf)
        except Exception as ex:
            log("[聊天] 流式批量渲染失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _stream_throttle_reset(self):
        """停表并清空缓冲（新一轮开始 / 收尾后调用）。"""
        try:
            if self._flush_timer is not None:
                self._flush_timer.stop()
        except Exception:
            pass
        self._stream_buf = ""

    def _on_done(self, full, usage):
        # 收尾必须立即 flush：不能等 60ms，也不能把残留缓冲留给下一轮
        self._flush_stream()
        self._stream_throttle_reset()
        return ChatRequestDomain._on_done(self, full, usage)

    def _on_failed(self, msg):
        self._flush_stream()
        self._stream_throttle_reset()
        return ChatRequestDomain._on_failed(self, msg)

    def _finalize_stop(self):
        # 中断时也要先把攒下的字放出来，否则用户看到的内容比实际少
        self._flush_stream()
        self._stream_throttle_reset()
        return ChatRequestDomain._finalize_stop(self)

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
            # 消息合并：连续同发送者且 5 分钟内，不重复显示头像（占位留白）
            # 参考 workadventure #5682 的 5-minute threshold
            _grouped = self._is_grouped_with_prev(role, ts)
            av = QLabel()
            if not _grouped and self._avatar_small and not self._avatar_small.isNull():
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
        # 记录「上一条是谁发的」，供下一条判断是否合并
        self._last_role = role
        self.msg_layout.insertWidget(self.msg_layout.count() - 1, wrap)
        self._update_empty_state()
        if role == "user":
            # 自己发消息 = 主动行为，强制回到底部并恢复跟随
            self._scroll_bottom_force()
        else:
            self._scroll_bottom_if_follow()
        return b

    def _is_grouped_with_prev(self, role, ts):
        """这条消息是否该与上一条合并（不重复头像）。

        规则（workadventure #5682 的 5 分钟阈值）：
          - 上一条是同角色
          - 且时间差 < 5 分钟
        首条、换角色、超时都算新组。
        """
        try:
            prev_role = getattr(self, "_last_role", None)
            if prev_role != role:
                return False
            prev_ts = getattr(self, "_last_msg_ts", None)
            if ts is None or prev_ts is None:
                return False
            return (float(ts) - float(prev_ts)) < 300.0
        except Exception:
            return False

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
        # 摘要线程的 system 跟当前人设走（不再用 consts 里的静态默认人设）
        from petcore.consts import persona_from_cfg
        _persona = persona_from_cfg(self.pet.cfg)
        self.summary_worker = SummaryWorker(
            self.summary, old, key, base_url=_b2, model=_m2, persona=_persona)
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
            # 命中率只在**真的有缓存命中**时才显示。
            # 0% 也是「没命中」，显示出来没意义（截图里那个「命中 -」就是这个坑）。
            rate = ("%.1f%%" % (hit / denom * 100.0)) if (denom and hit > 0) else ""
            if prompt or comp:
                # 底部状态行：只显示**有值的项**，空值不占位（截图里「命中 -」就是空占位）。
                # 余额单独一段，用不同视觉权重（它和 token 不是一回事）。
                _parts = ["本会话 ¥%.4f" % self._session_cost()]
                if rate:
                    _parts.append("命中 %s" % rate)
                if prompt:
                    _parts.append("输入 %s" % self._fmt_tokens(prompt))
                if hit:
                    _parts.append("缓存 %s" % self._fmt_tokens(hit))
                if comp:
                    _parts.append("输出 %s" % self._fmt_tokens(comp))
                line = " · ".join(_parts)
                _bal = self._balance_short()
                if _bal:
                    line += "　｜　余额 %s" % _bal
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
