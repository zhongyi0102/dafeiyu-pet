# -*- coding: utf-8 -*-
"""scroll_theme.py — ChatWindow 主题、头像、空态、几何记忆与滚底粘性（原 chat/ui_mixin.py 拆出）。"""
import logging
import os
import random
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap, QPainterPath
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QPushButton, QDialog, QLabel,
)
from petcore.consts import *  # noqa: F401,F403
from petcore.consts import log, SPRITE_DIR, _CHAT_THEME
from petcore.chat.widgets import ChatBubble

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
    bridge = getattr(self, "_companion_room_bridge", None)
    if bridge is not None and callable(getattr(bridge, "sync_theme", None)):
        try:
            bridge.sync_theme(t)
        except Exception:
            pass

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
    QWidget.resizeEvent(self, e)
    try:
        self._fit_empty_state()
        self._autosize_input()
        self._place_scroll_bottom_btn()
    except Exception:
        pass

def showEvent(self, e):
    QWidget.showEvent(self, e)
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

