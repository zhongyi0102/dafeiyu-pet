# -*- coding: utf-8 -*-
"""聊天窗口可复用控件：发送键 / 气泡 / 色卡 / 时间分割线（从 chat.py 拆出）。"""
import logging
import os
import time
from PySide6.QtCore import (
    QEvent, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QPixmap, QColor,
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QFrame, QLabel, QSizePolicy,
)
from petcore import ui_style
from petcore.consts import *  # noqa: F401,F403
from petcore.consts import (
    log, _CHAT_THEME,
)
from petcore.wrapped_text import WrappedPlainLabel
from petcore.chat.voice_card import VoiceCardMixin, WaveBar
from petcore.chat.format import (
    _wav_duration, _fmt_time, _fmt_time_with_day,
    _fmt_size,
    chat_render_markdown,
)


class SendButton(QPushButton):
    """发送/停止按钮：32px 品牌蓝实心圆 + 白色 Lucide 线性 SVG 图标。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        from petcore.chat.ui_tokens import BTN_SEND
        self.setObjectName("SendBtn")
        self.setFixedSize(BTN_SEND, BTN_SEND)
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
        from PySide6.QtGui import QPainter, QBrush
        from PySide6.QtCore import Qt as _Qt, QRectF
        from petcore.chat.svg_icons import render_svg_icon
        from petcore.chat.ui_tokens import (
            ACCENT, ACCENT_HOVER, ICON_ON_ACCENT, ICON_SEND, ICON_STOP,
        )
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        r = QRectF(0, 0, self.width(), self.height())

        t = _CHAT_THEME or {}
        accent = ACCENT
        accent_hover = ACCENT_HOVER
        bg_disabled = t.get("bg_disabled", t.get("secondary_bg", "#e2e8f0"))
        fg_disabled = t.get("fg_disabled", t.get("sub", "#94a3b8"))

        if not self.isEnabled():
            bg = QColor(bg_disabled)
        elif self.isDown():
            bg = self._darken(accent_hover)
        elif self.underMouse():
            bg = QColor(accent_hover)
        else:
            bg = QColor(accent)
        p.setPen(_Qt.PenStyle.NoPen)
        p.setBrush(QBrush(bg))
        p.drawEllipse(r)

        icon_color = fg_disabled if not self.isEnabled() else ICON_ON_ACCENT
        icon_name = "square" if self._busy else "arrow-up"
        icon_sz = ICON_STOP if self._busy else ICON_SEND
        pm = render_svg_icon(icon_name, color=icon_color, size=icon_sz).pixmap(icon_sz, icon_sz)
        x = (self.width() - icon_sz) // 2
        y = (self.height() - icon_sz) // 2
        p.drawPixmap(x, y, pm)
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


from petcore.chat.topbar import ChatTopBar  # noqa: F401


# ---------- Markdown 渲染（Qt 原生 QTextDocument.setMarkdown，零依赖） ----------
# 实现已移到 petcore/chat_format.py；这里的说明保留给读 chat.py 的人。
# 两个必须处理的坑：
#   1) Qt 的 Markdown 解析器把「像 HTML 标签的东西」当标记处理，认不出来就整段
#      丢掉 —— `vector<int>` 只剩 `vector`，`<script>x</script>` 里正文直接消失。
#      所以先转义不认识的标签，只放行常见行内标签。
#   2) setMarkdown 对 ``` 代码块只给等宽字体，没有背景色也没有高亮。代码段因此
#      仍走原来 chat_render_html 的 <pre> 拼接（保住现有观感），只有普通段落
#      交给 setMarkdown。
class ChatBubble(VoiceCardMixin, QFrame):
    """聊天气泡：用户靠右、宠物靠左（头像在 ChatWindow 里加），支持 ``` 代码块

    宠物/提示气泡的正文按 Markdown 渲染（粗体、列表、表格、行内代码）；
    用户气泡保持字面量——用户打 `**粗体**` 就是想发这串字符。
    """

    quote_requested = Signal()

    def __init__(self, role, text="", image_path=None, voice_path=None,
                 voice_sec=0.0, ts=None, voice_text="", attachments=None):
        super().__init__()
        self.role = role
        self._raw_text = text or ""
        self._last_dbl_quote_ts = 0.0
        self.attachments = list(attachments or [])
        self.setObjectName("Bubble")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*CHAT_BUBBLE_PAD)
        lay.setSpacing(0)
        self._build_head(lay)
        from petcore.chat.quote_reply_bar import BubbleQuoteBlock
        self.quote_block = BubbleQuoteBlock(None, self)
        lay.addWidget(self.quote_block)
        from petcore.chat.tool_trace_pill import ToolTracePill
        self.trace_pill = ToolTracePill([], self)
        lay.addWidget(self.trace_pill)
        from petcore.chat.quick_chips_bar import StickerBubbleWidget
        self.sticker_widget = StickerBubbleWidget("", parent=self)
        lay.addWidget(self.sticker_widget)
        self._build_attachment_strip(lay)
        self._build_image(image_path, lay)
        self._build_voice_card(voice_path, voice_sec, voice_text, lay)
        self._build_text_label(lay)
        self._build_time_label(ts, voice_path, role, lay)
        self._plain = ""
        self._style()
        self.set_text(text)
        from petcore.chat.bubble_actions import attach_bubble_controls
        attach_bubble_controls(self)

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
            self.music_card = None
            from petcore.chat.music_player import is_cover_audio_message
            self._voice_card_max = 340
            if is_cover_audio_message(self._raw_text, voice_path, sec):
                from petcore.chat.music_card import MusicCardWidget
                self.music_card = MusicCardWidget(
                    voice_path, title=self._raw_text,
                    duration_sec=sec, lyrics=self._voice_text, parent=self,
                )
                self.voice_btn = self.music_card.play_btn
                self.voice_ctrl = self.music_card
                self._playing_now = False
                self._paused_now = False
                lay.addWidget(self.music_card)
                return
            self._build_voice_row(voice_path, sec, QPushButton, lay)
            # ===== 第二行：歌名（仅真正的音乐/翻唱条显示，普通对话语音条不填歌名槽位）=====
            self.voice_song_label = None
            self._is_music_voice = bool("🎵" in (self._raw_text or ""))
            self._song_line_src = self._voice_text if self._is_music_voice else ""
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
        _vh.setContentsMargins(4, 2, 4, 2)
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
            "background:transparent;"
            "border:none;}"
            "QPushButton#VoicePlayBtn{"
            "background:%(vc_play_bg)s;color:%(vc_play_fg)s;"
            "border:none;border-radius:18px;font-size:13px;}"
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
        self.label.installEventFilter(self)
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
            from petcore.cards.bubble_host import refresh_bubble_cards_theme
            refresh_bubble_cards_theme(self, t)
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
            # 主动搭话要像真人直接发微信，不顶机械标签头
            if t in ("主动搭话", "主动打招呼"):
                self.head_tag.setText("")
                self.head_tag.hide()
            elif t:
                self.head_tag.setText(t)
                self.head_tag.show()
            else:
                self.head_tag.setText("")
                self.head_tag.hide()
        except Exception:
            pass

    def set_tool_traces(self, traces):
        if getattr(self, "trace_pill", None) is not None:
            self.trace_pill.set_traces(traces)

    def set_quote_block(self, quote):
        if getattr(self, "quote_block", None) is not None:
            self.quote_block.set_quote(quote)

    def set_sticker(self, sticker_key, assets_dir=""):
        if getattr(self, "sticker_widget", None) is not None:
            self.sticker_widget.set_sticker(sticker_key, assets_dir=assets_dir)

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
                self.label.setMaximumWidth(getattr(self, "_voice_card_max", 340))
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
                cap = chat_text_width("W" * 100, self.label.font())
                from petcore.cards.bubble_host import render_bubble_with_live_cards
                if render_bubble_with_live_cards(self, self._plain, _CHAT_THEME, cap):
                    self._refresh_song_label()
                    return
                out, ideal = chat_render_markdown(
                    self._plain, self.label.font(), _CHAT_THEME)
                if not out:
                    out = chat_render_html(self._plain)
                self.label.setText(out)
                w = chat_text_width(self._plain, self.label.font())
                from petcore.chat.code_block_widget import render_bubble_with_code_blocks
                if render_bubble_with_code_blocks(self, self._plain, _CHAT_THEME, cap):
                    self._refresh_song_label()
                    return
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
                self.setMaximumWidth(w + 30)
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
                self.setMaximumWidth(w + 30)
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
        from petcore.chat.bubble_actions import populate_bubble_context_menu
        populate_bubble_context_menu(self, menu)
        if menu.actions():
            menu.exec(QCursor.pos())

    def _trigger_quote_reply(self) -> bool:
        """双击气泡时快捷触发引用回复（80ms 防抖，避免 label 与 frame 重复触发）。"""
        if self.role not in ("user", "assistant"):
            return False
        if not (self._plain or "").strip():
            return False
        now = time.monotonic()
        if now - getattr(self, "_last_dbl_quote_ts", 0.0) < 0.08:
            return False
        self._last_dbl_quote_ts = now
        self.quote_requested.emit()
        bar = getattr(self, "action_bar", None)
        if bar is not None and hasattr(bar, "quote_requested"):
            bar.quote_requested.emit()
        return True

    def eventFilter(self, obj, ev):
        """在正文 QLabel 上支持双击快捷引用，同时保留拖拽选字、链接与右键菜单。"""
        if (
            obj is getattr(self, "label", None)
            and ev.type() == QEvent.Type.MouseButtonDblClick
            and ev.button() == Qt.MouseButton.LeftButton
        ):
            self._trigger_quote_reply()
        return super().eventFilter(obj, ev)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._trigger_quote_reply()
        super().mouseDoubleClickEvent(e)

    def plain_text(self):
        return self._plain

    # ---------- 气泡整体右键菜单（含语音文件复制） ----------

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
        self.pct.setStyleSheet(ui_style.HINT)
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

