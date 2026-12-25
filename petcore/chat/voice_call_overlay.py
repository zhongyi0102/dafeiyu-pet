# -*- coding: utf-8 -*-
"""voice_call_overlay.py — 双形态悬浮语音通话浮窗。"""
from __future__ import annotations

import math
import os

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QGuiApplication,
    QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

STATE_META: dict[str, tuple[str, str]] = {
    "listening": ("#38bdf8", "聆听中 · 直接说话"),
    "hearing": ("#fb7185", "听到你在说…"),
    "thinking": ("#a78bfa", "大肥鱼思考中…"),
    "speaking": ("#2dd4bf", "大肥鱼正在说…"),
    "muted": ("#94a3b8", "麦克风已静音"),
}
_IMM_SZ, _CAP_SZ, _FPS_MS = (280, 330), (230, 46), 33
_ALIGN_C = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.MouseButton.LeftButton
_ELIDE_R = Qt.TextElideMode.ElideRight
_NO_PEN = Qt.PenStyle.NoPen
_AA = QPainter.RenderHint.Antialiasing


def _valid_pix(pix):
    return pix if (pix is not None and not pix.isNull()) else None


def _elide_two_lines(text: str, font: QFont, max_w: int) -> str:
    s = " ".join((text or "").split())
    fm, w = QFontMetrics(font), max(40, int(max_w))
    if not s or fm.horizontalAdvance(s) <= w:
        return s
    for i in range(1, len(s) + 1):
        if fm.horizontalAdvance(s[:i]) > w:
            cut = max(1, i - 1)
            snd = fm.elidedText(s[cut:].lstrip(), _ELIDE_R, w)
            return f"{s[:cut]}\n{snd}" if snd else s[:cut]
    return fm.elidedText(s, _ELIDE_R, w)


def _btn_qss(bg: str, hover: str, r: int, px: int) -> str:
    return (
        f"QPushButton{{background:{bg};color:#f8fafc;border:1px solid rgba(255,255,255,0.15);"
        f"border-radius:{r}px;font-size:{px}px;padding:0;}}"
        f"QPushButton:hover{{background:{hover};}}"
        "QPushButton:pressed{background:rgba(255,255,255,0.30);}"
    )


def _round_btn(text, tip, size=38, bg="rgba(255,255,255,0.12)", hover="rgba(255,255,255,0.22)") -> QPushButton:
    b = QPushButton(text)
    b.setFixedSize(size, size)
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet(_btn_qss(bg, hover, size // 2, max(12, size // 2 - 4)))
    return b


class _AnimWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._color, self._phase = QColor(STATE_META["listening"][0]), 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(_FPS_MS)
        self._timer.timeout.connect(self._tick)

    color = property(lambda s: QColor(s._color))

    def set_color(self, hex_color):
        c = QColor(hex_color)
        if c.isValid():
            self._color = c
            self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)


class BreathingHaloWidget(_AnimWidget):
    """三层呼吸光环 + 圆形宠物头像。"""

    double_clicked = Signal()

    def __init__(self, parent=None, avatar=None):
        super().__init__(parent)
        self.setFixedSize(164, 164)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._avatar = _valid_pix(avatar)
        self._tgt = self._lvl = 0.0

    level = property(lambda s: s._lvl)
    target_level = property(lambda s: s._tgt)

    def set_avatar(self, pixmap):
        self._avatar = _valid_pix(pixmap)
        self.update()

    def set_level(self, level):
        lvl = max(0.0, min(1.0, float(level)))
        self._tgt, self._lvl = lvl, self._lvl * 0.55 + lvl * 0.45
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.10) % math.tau
        self._lvl += (self._tgt - self._lvl) * 0.25
        self._tgt *= 0.90
        self.update()

    def mouseDoubleClickEvent(self, e):
        if e.button() == _LEFT:
            self.double_clicked.emit()
            return e.accept()
        super().mouseDoubleClickEvent(e)

    def _draw_rings(self, p, cx, cy, base_r):
        p.setPen(_NO_PEN)
        for i in range(3):
            w = 0.5 + 0.5 * math.sin(self._phase - i * 0.85)
            r = base_r + 10 + i * 12 + w * (5 + i * 1.5) + self._lvl * (10 + i * 5)
            a0 = max(14, min(175, int(92 - i * 24 + self._lvl * (72 - i * 16) + w * 20)))
            grad = QRadialGradient(cx, cy, r)
            for pos, a in ((0.55, int(a0 * 0.45)), (0.84, a0), (1.0, 0)):
                c = QColor(self._color)
                c.setAlpha(a)
                grad.setColorAt(pos, c)
            p.setBrush(QBrush(grad))
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

    def _draw_avatar(self, p, cx, cy, r):
        rect, clip = QRectF(cx - r, cy - r, r * 2, r * 2), QPainterPath()
        clip.addEllipse(rect)
        p.save()
        p.setClipPath(clip)
        if self._avatar:
            d = int(r * 2)
            sc = self._avatar.scaled(d, d, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(rect, sc, QRectF((sc.width() - d) / 2, (sc.height() - d) / 2, d, d))
        else:
            orb = QLinearGradient(cx - r, cy - r, cx + r, cy + r)
            orb.setColorAt(0, self._color.lighter(125))
            orb.setColorAt(1, self._color.darker(155))
            p.setPen(_NO_PEN)
            p.setBrush(QBrush(orb))
            p.drawEllipse(rect)
            p.setPen(QColor("#f8fafc"))
            f = QFont(self.font())
            f.setPointSize(22)
            f.setBold(True)
            p.setFont(f)
            p.drawText(rect, _ALIGN_C, "鱼")
        p.restore()
        p.setPen(QPen(self._color.lighter(120), 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(_AA, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        self._draw_rings(p, cx, cy, 36.0)
        self._draw_avatar(p, cx, cy, 36.0)
        p.end()


class _MiniWaveWidget(_AnimWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 22)
        self._bars = [0.22, 0.35, 0.28, 0.20]

    def set_level(self, level):
        lvl = max(0.0, min(1.0, float(level)))
        self._bars = [max(0.18, min(1.0, 0.18 + lvl * w)) for w in (0.65, 1.0, 0.85, 0.55)]
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.18) % math.tau
        self._bars = [max(0.16, b * 0.92) for b in self._bars]
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(_AA, True)
        p.setPen(_NO_PEN)
        cy = self.height() / 2.0
        g = QColor(self._color)
        g.setAlpha(85)
        p.setBrush(g)
        p.drawEllipse(QRectF(1.0, cy - 6.0, 12.0, 12.0))
        p.setBrush(self._color)
        p.drawEllipse(QRectF(3.5, cy - 3.5, 7.0, 7.0))
        for i, val in enumerate(self._bars):
            h = max(4.0, min(16.0, (val + 0.08 * math.sin(self._phase + i * 1.1)) * 16.0))
            p.drawRoundedRect(QRectF(17.0 + i * 5.5, cy - h / 2.0, 3.2, h), 1.6, 1.6)
        p.end()


class VoiceCallOverlay(QWidget):


    mute_toggled = Signal(bool)
    screen_toggled = Signal(bool)
    captions_toggled = Signal(bool)
    barge_in_clicked = Signal()
    hangup_clicked = Signal()
    compact_changed = Signal(bool)

    def __init__(self, parent=None, avatar: QPixmap | None = None):
        super().__init__(parent)
        self.setObjectName("VoiceCallOverlay")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._compact = self._muted = self._screen_on = False
        self._captions_on = True
        self._state, self._accent = "listening", QColor(STATE_META["listening"][0])
        self._sub, self._drag = "随时说话或插嘴打断", None
        self._partner = "大肥鱼"
        self._bg_top, self._bg_bot = QColor(18, 24, 38, 232), QColor(12, 16, 28, 240)
        self._stack = QStackedWidget(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)
        self._imm_pg, self._cap_pg = self._build_immersive(avatar), self._build_capsule()
        self._stack.addWidget(self._imm_pg)
        self._stack.addWidget(self._cap_pg)
        self.setFixedSize(*_IMM_SZ)
        self._refresh_toggles()
        self.set_call_state("listening")
        self.set_subtitle(self._sub)

    def _lbl(self, parent, text, qss, align=None, h=0):
        lb = QLabel(text, parent)
        lb.setStyleSheet(qss + "background:transparent;")
        if align is not None:
            lb.setAlignment(align)
        if h:
            lb.setWordWrap(True)
            lb.setFixedHeight(h)
        return lb

    def _build_immersive(self, avatar: QPixmap | None) -> QWidget:
        page, lay = QWidget(self), QVBoxLayout()
        page.setLayout(lay)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(4)
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)
        self._screen_badge = self._lbl(
            page, "",
            "color:rgba(125,211,252,0.92);font-size:11px;font-weight:500;",
        )
        self._screen_badge.setFixedHeight(20)
        self._screen_badge.hide()
        self.caption_btn = _round_btn("字", "显示/隐藏实时字幕", 24)
        self.caption_btn.clicked.connect(lambda: self.set_captions_enabled(not self._captions_on, emit=True))
        top_row.addWidget(self._screen_badge, 1)
        top_row.addStretch(0)
        top_row.addWidget(self.caption_btn, 0, Qt.AlignmentFlag.AlignRight)
        lay.addLayout(top_row)
        self.halo = BreathingHaloWidget(page, avatar=avatar)
        self.halo.double_clicked.connect(self.toggle_compact)
        lay.addWidget(self.halo, 0, Qt.AlignmentFlag.AlignHCenter)
        self.state_label = self._lbl(page, STATE_META["listening"][1], "color:#f8fafc;font-size:14px;font-weight:600;", _ALIGN_C)
        self.subtitle_label = self._lbl(page, "", "color:rgba(226,232,240,0.82);font-size:12px;", _ALIGN_C, 36)
        lay.addWidget(self.state_label)
        lay.addWidget(self.subtitle_label)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.setAlignment(_ALIGN_C)
        red = {"bg": "#ef4444", "hover": "#dc2626"}
        for attr, txt, tip, kw, cb in (
            ("screen_btn", "🖥", "看屏", {}, lambda: self.set_screen_enabled(not self._screen_on, emit=True)),
            ("mute_btn", "🎙", "静音", {}, lambda: self.set_muted(not self._muted, emit=True)),
            ("barge_in_btn", "✋", "打断", {}, self.barge_in_clicked.emit),
            ("collapse_btn", "⇄", "胶囊", {}, self.toggle_compact),
            ("hangup_btn", "📞", "挂断", red, self.hangup_clicked.emit),
        ):
            btn = _round_btn(txt, tip, **kw)
            btn.clicked.connect(cb)
            setattr(self, attr, btn)
            row.addWidget(btn)
        lay.addLayout(row)
        return page

    def _build_capsule(self) -> QWidget:
        page, row = QWidget(self), QHBoxLayout()
        page.setLayout(row)
        row.setContentsMargins(10, 6, 8, 6)
        row.setSpacing(6)
        self.mini_wave = _MiniWaveWidget(page)
        self.capsule_label = self._lbl(page, STATE_META["listening"][1], "color:#f8fafc;font-size:12px;font-weight:500;")
        self.expand_btn = _round_btn("⤢", "展开", 26)
        self.expand_btn.clicked.connect(lambda: self.set_compact(False))
        self.capsule_hangup_btn = _round_btn("×", "挂断", 26, "#ef4444", "#dc2626")
        self.capsule_hangup_btn.clicked.connect(self.hangup_clicked.emit)
        for w, st in ((self.mini_wave, 0), (self.capsule_label, 1), (self.expand_btn, 0), (self.capsule_hangup_btn, 0)):
            row.addWidget(w, st)
        return page

    is_compact = property(lambda s: s._compact)
    call_state = property(lambda s: s._state)
    muted = property(lambda s: s._muted)
    screen_enabled = property(lambda s: s._screen_on)
    captions_enabled = property(lambda s: s._captions_on)

    def set_avatar(self, pixmap):
        self.halo.set_avatar(pixmap)

    def set_compact(self, compact: bool):
        flag = bool(compact)
        if flag == self._compact:
            return
        cx, y = self.x() + self.width() // 2, self.y()
        self._compact = flag
        self._stack.setCurrentWidget(self._cap_pg if flag else self._imm_pg)
        w, h = _CAP_SZ if flag else _IMM_SZ
        self.setFixedSize(w, h)
        self._move_clamped(QPoint(cx - w // 2, y))
        self.compact_changed.emit(flag)
        self.update()

    def toggle_compact(self):
        self.set_compact(not self._compact)

    def set_call_state(self, state: str, label: str = ""):
        st = (state or "listening").strip()
        hex_c, def_lbl = STATE_META.get(st, ("#38bdf8", label or st))
        self._state, self._accent = st, QColor(hex_c)
        self.halo.set_color(hex_c)
        self.mini_wave.set_color(hex_c)
        self.state_label.setText((label or def_lbl).strip())
        self._refresh_cap_text()
        self.update()

    def set_level(self, level: float):
        lvl = max(0.0, min(1.0, float(level)))
        self.halo.set_level(lvl)
        self.mini_wave.set_level(lvl)

    def set_subtitle(self, text: str):
        self._sub = (text or "").strip()
        self.subtitle_label.setText(_elide_two_lines(self._sub, self.subtitle_label.font(), 240))
        self._refresh_cap_text()

    def set_assistant_subtitle(self, text: str):
        clean = " ".join((text or "").split()).strip()
        if not clean:
            return
        tail = ("…" + clean[-47:]) if len(clean) > 48 else clean
        self.set_subtitle(f"{self._partner}：" + tail)

    def set_custom_header(self, name: str = "", subtitle: str = "") -> None:
        """自定义通话浮窗的伙伴名与状态副标题。"""
        self._partner = (name or "").strip() or "大肥鱼"
        if subtitle and subtitle.strip():
            self.set_subtitle(subtitle)
        self.update()

    def apply_theme_colors(self, bg: str = "", accent: str = "", text: str = "") -> None:
        """更新底色、强调色与文字色并重绘（空串保持原样）。"""
        c_bg = QColor(bg)
        if bg and c_bg.isValid():
            self._bg_top, self._bg_bot = c_bg, c_bg.darker(116)
        if accent and QColor(accent).isValid():
            self._accent = QColor(accent)
            self.halo.set_color(accent)
            self.mini_wave.set_color(accent)
        if text and QColor(text).isValid():
            self.state_label.setStyleSheet(f"color:{text};font-size:14px;font-weight:600;background:transparent;")
            self.capsule_label.setStyleSheet(f"color:{text};font-size:12px;font-weight:500;background:transparent;")
        self.update()

    def set_screen_presence(self, text: str):
        msg = (text or "").strip()
        if msg:
            self._screen_badge.setText(msg)
            self._screen_badge.show()
        else:
            self._screen_badge.setText("")
            self._screen_badge.hide()

    def _refresh_cap_text(self):
        src = self._sub or self.state_label.text()
        self.capsule_label.setText(QFontMetrics(self.capsule_label.font()).elidedText(src, _ELIDE_R, 112))

    def _refresh_toggles(self):
        self.mute_btn.setText("🔇" if self._muted else "🎙")
        m_bg = "rgba(148,163,184,0.38)" if self._muted else "rgba(255,255,255,0.12)"
        s_bg = "rgba(56,189,248,0.36)" if self._screen_on else "rgba(255,255,255,0.12)"
        c_bg = "rgba(56,189,248,0.34)" if self._captions_on else "rgba(255,255,255,0.10)"
        self.mute_btn.setStyleSheet(_btn_qss(m_bg, "rgba(255,255,255,0.24)", 19, 15))
        self.screen_btn.setStyleSheet(_btn_qss(s_bg, "rgba(56,189,248,0.48)", 19, 15))
        self.caption_btn.setStyleSheet(_btn_qss(c_bg, "rgba(56,189,248,0.48)", 12, 11))
        self.subtitle_label.setVisible(self._captions_on)

    def _set_flag(self, attr, val, sig, emit):
        v = bool(val)
        if v != getattr(self, attr):
            setattr(self, attr, v)
            self._refresh_toggles()
            if emit:
                sig.emit(v)

    def set_muted(self, muted: bool, *, emit: bool = False):
        self._set_flag("_muted", muted, self.mute_toggled, emit)

    def set_screen_enabled(self, enabled: bool, *, emit: bool = False):
        self._set_flag("_screen_on", enabled, self.screen_toggled, emit)
        if not self._screen_on:
            self.set_screen_presence("")

    def set_captions_enabled(self, enabled: bool, *, emit: bool = False):
        self._set_flag("_captions_on", enabled, self.captions_toggled, emit)

    def reset_ui(self):
        self._muted = self._screen_on = False
        self._captions_on = True
        self._refresh_toggles()
        self.set_screen_presence("")
        self.set_call_state("listening")
        self.set_subtitle("随时说话或插嘴打断")
        self.set_level(0.0)

    def position_near_screen_edge(self):
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(max(g.left(), g.right() - self.width() - 24), max(g.top(), g.top() + 56))

    def _move_clamped(self, target: QPoint):
        scr = QGuiApplication.screenAt(target) or QGuiApplication.primaryScreen()
        if scr is None:
            return self.move(target)
        g = scr.availableGeometry()
        self.move(max(g.left(), min(target.x(), g.right() - self.width() + 1)), max(g.top(), min(target.y(), g.bottom() - self.height() + 1)))

    def mousePressEvent(self, e):
        if e.button() == _LEFT:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            return e.accept()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & _LEFT):
            self._move_clamped(e.globalPosition().toPoint() - self._drag)
            return e.accept()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == _LEFT:
            self._drag = None
            return e.accept()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(_AA, True)
        bg = QLinearGradient(0, 0, 0, self.height())
        bg.setColorAt(0, self._bg_top)
        bg.setColorAt(1, self._bg_bot)
        bd = QColor(self._accent)
        bd.setAlpha(115)
        p.setBrush(QBrush(bg))
        p.setPen(QPen(bd, 1.25))
        r = 22.0 if self._compact else 24.0
        p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), r, r)
        p.end()


def _call_if(obj, name, *args):
    fn = getattr(obj, name, None)
    if callable(fn):
        fn(*args)


def _connect_if(obj, sig_name, slot):
    sig = getattr(obj, sig_name, None)
    if hasattr(sig, "connect"):
        sig.connect(slot)


def _sync_panel(panel, *, muted=None, screen_on=None):
    if panel is None:
        return
    if muted is not None:
        if hasattr(panel, "_muted"):
            panel._muted = bool(muted)
        _call_if(getattr(panel, "_mute_btn", None), "setText", "🔇 已静音" if muted else "🎙 静音")
    if screen_on is not None:
        if hasattr(panel, "_screen_on"):
            panel._screen_on = bool(screen_on)
        _call_if(panel, "_refresh_screen_btn")


def bind_overlay_to_call(win, eng, panel=None) -> VoiceCallOverlay:
    """绑定悬浮通话窗与引擎/面板并双向同步。"""
    ov = VoiceCallOverlay(avatar=getattr(win, "_avatar_pix", None))
    ov.position_near_screen_edge()
    if win is not None:
        win.call_overlay = ov

    def _on_state(st, lbl):
        if st == "idle" or getattr(eng, "state", None) == "idle":
            return ov.hide()
        ov.set_call_state(st, lbl)
        if not ov.isVisible():
            ov.show()

    def _on_hangup():
        _call_if(eng, "stop")
        ov.hide()
        _call_if(panel, "hide")
        _call_if(getattr(win, "top_bar", None), "set_call_active", False)

    eng.state_changed.connect(_on_state)
    eng.level_changed.connect(ov.set_level)
    eng.barge_in_triggered.connect(lambda: ov.set_subtitle("已打断，请直接说…"))
    _connect_if(eng, "utterance_ready", lambda t, _h="": ov.set_subtitle("你说：" + str(t)))
    ov.mute_toggled.connect(lambda m: (_call_if(eng, "set_muted", m), _sync_panel(panel, muted=m)))
    ov.screen_toggled.connect(lambda on: _sync_panel(panel, screen_on=on))
    if hasattr(eng, "trigger_manual_barge_in"):
        ov.barge_in_clicked.connect(eng.trigger_manual_barge_in)
    ov.hangup_clicked.connect(_on_hangup)
    _connect_if(panel, "mute_toggled", lambda m: ov.set_muted(m, emit=False))
    _connect_if(panel, "screen_toggled", lambda s: ov.set_screen_enabled(s, emit=False))
    if getattr(eng, "state", "idle") == "idle":
        ov.hide()
    return ov


CALL_STYLE_HINT = (
    "[实时语音通话：请用自然口语1-3句简短回答，像坐在桌边聊天一样直接说重点，"
    "不要念编号清单，也不要说“我看到你的截图里”]"
)


def attach_call_screen_views(win, panel, text: str, mem, fallback_fn=None) -> None:
    try:
        from petcore.vision.call_screen import (
            capture_dual_view, get_screen_presence_text, is_screen_intent,
        )
        screen_on = bool(panel is not None and getattr(panel, "screen_enabled", False))
        want = screen_on or is_screen_intent(text)
        if not want:
            return
        ov = getattr(win, "call_overlay", None)
        if ov is not None and screen_on:
            try:
                ov.set_screen_presence(get_screen_presence_text())
            except Exception:
                pass
        prior = list(mem.recent_paths(limit=3)) if mem is not None else []
        shots = capture_dual_view()
        if not shots and screen_on and callable(fallback_fn):
            fb = fallback_fn()
            if fb:
                shots = [fb]
        if not shots:
            return
        for p in shots:
            if mem is not None:
                try:
                    mem.push_frame(p, p)
                except Exception:
                    pass
        seen = {os.path.normcase(os.path.abspath(p)) for p in shots if p}
        extra = [p for p in reversed(prior) if p and os.path.normcase(os.path.abspath(p)) not in seen][:1]
        # 仅写后台隐式多模态队列，界面保持干净
        win._pending_call_screen_images = list(shots) + extra
    except Exception:
        pass


def _attach_screen_heartbeat(win, eng, panel, overlay, mem) -> QTimer:
    hb = QTimer(win if isinstance(win, QWidget) else None)
    hb.setInterval(4000)

    def _refresh_badge():
        if overlay is None:
            return
        screen_on = bool(panel is not None and getattr(panel, "screen_enabled", False))
        if not screen_on:
            overlay.set_screen_presence("")
            return
        try:
            from petcore.vision.call_screen import get_screen_presence_text
            overlay.set_screen_presence(get_screen_presence_text())
        except Exception:
            pass

    def _tick():
        if os.environ.get("DFY_TEST_MODE") == "1" or not getattr(eng, "active", False):
            return
        screen_on = bool(panel is not None and getattr(panel, "screen_enabled", False))
        if not screen_on:
            if overlay is not None:
                overlay.set_screen_presence("")
            return
        try:
            from petcore.vision.call_screen import capture_heartbeat_frame
            badge, _ = capture_heartbeat_frame(mem)
            if overlay is not None:
                overlay.set_screen_presence(badge)
        except Exception:
            pass

    def _on_state(st, _lbl=""):
        if st == "idle" or not getattr(eng, "active", False):
            hb.stop()
        elif os.environ.get("DFY_TEST_MODE") != "1" and not hb.isActive():
            hb.start()

    hb.timeout.connect(_tick)
    _connect_if(eng, "state_changed", _on_state)
    _connect_if(overlay, "screen_toggled", lambda _on: _refresh_badge())
    _connect_if(panel, "screen_toggled", lambda _on: _refresh_badge())
    _connect_if(overlay, "hangup_clicked", hb.stop)
    if win is not None:
        win._call_screen_hb_timer = hb
    return hb


def wire_call_companions(win, eng, panel):
    """挂载通话浮窗及配套组件。"""
    overlay = None
    try:
        overlay = bind_overlay_to_call(win, eng, panel)
        win.call_overlay = overlay
    except Exception:
        pass
    try:
        from petcore.pet.voice_motion import attach_pet_motion_sync
        win._voice_motion_sync = attach_pet_motion_sync(getattr(win, "pet", None), eng)
    except Exception:
        pass
    try:
        from petcore.vision.call_screen import RollingScreenMemory
        mem = RollingScreenMemory()
    except Exception:
        mem = None
    try:
        _attach_screen_heartbeat(win, eng, panel, overlay, mem)
    except Exception:
        pass
    return overlay, mem
