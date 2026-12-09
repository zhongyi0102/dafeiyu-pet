# -*- coding: utf-8 -*-
"""桌宠扩展交互 Mixin：自定义动作槽位选择、分部位触摸、拖文件喂她、贴边探头与趴窗口。"""
import ctypes
import logging
import os
import random

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication


def compute_edge_dock(x: int, width: int, screen_left: int, screen_right: int, margin: int = 12):
    """判断是否贴近屏幕左/右边缘；返回 'left' / 'right' / None。"""
    if x <= screen_left + margin:
        return "left"
    if x + width >= screen_right - margin:
        return "right"
    return None


def compute_edge_target_x(side: str, width: int, screen_left: int, screen_right: int, peeking: bool) -> int:
    """计算贴边半身躲藏（露出约 45%）或探头完整露面的目标 X 坐标。"""
    hide = int(width * 0.55)
    if side == "left":
        return screen_left if peeking else (screen_left - hide)
    if side == "right":
        return (screen_right - width) if peeking else (screen_right - width + hide)
    return screen_left


def compute_perch_target(win_rect, pet_w: int, pet_h: int, screen_rect, foot_pad: int = 18):
    """根据前台窗口 (l, t, r, b) 与屏幕可用区 (sl, st, sr, sb) 计算趴窗目标 (tx, ty)。

    窗口过窄、接近全屏或上方空间不足以落脚时返回 None（自动退避不遮挡内容）。
    """
    wl, wt, wr, wb = win_rect
    sl, st, sr, sb = screen_rect
    w_width = wr - wl
    w_height = wb - wt
    s_width = max(1, sr - sl)
    s_height = max(1, sb - st)
    if w_width < max(220, int(pet_w * 0.9)) or w_height < 140:
        return None
    # 接近最大化/全屏或顶边贴顶无落脚空间 → 自动退避
    if (w_width >= s_width * 0.96 and w_height >= s_height * 0.94) or (wt - st < int(pet_h * 0.35)):
        return None
    tx = max(sl, min(sr - pet_w, wr - pet_w - 48))
    ty = max(st, wt - pet_h + foot_pad)
    if ty + pet_h > sb:
        return None
    return int(tx), int(ty)


class PetInteractionMixin:
    """挂接在 PetWindow 上的轻量交互域，保持 pet_window.py 体积可控。"""

    def _init_desktop_behaviors(self):
        """初始化贴边探头与趴窗口状态及低频定时器。"""
        self._edge_dock = None
        self._edge_peeking = False
        self._perch_active = False
        self._edge_retract_timer = QTimer(self)
        self._edge_retract_timer.setSingleShot(True)
        self._edge_retract_timer.setInterval(1100)
        self._edge_retract_timer.timeout.connect(self._retract_edge_dock)

        self._perch_timer = QTimer(self)
        self._perch_timer.setInterval(350)
        self._perch_timer.timeout.connect(self._tick_perch)
        if self.perch_enabled() and os.environ.get("DFY_TEST_MODE") != "1":
            self._perch_timer.start()

    def perch_enabled(self) -> bool:
        try:
            return bool(self.app.cfg.get("pet_perch_enabled", False))
        except Exception:
            return False

    def edge_peek_enabled(self) -> bool:
        try:
            return bool(self.app.cfg.get("pet_edge_peek_enabled", True))
        except Exception:
            return True

    def set_perch_enabled(self, on: bool):
        on = bool(on)
        try:
            self.app.cfg["pet_perch_enabled"] = on
            if hasattr(self.app, "save_cfg"):
                self.app.save_cfg()
        except Exception:
            pass
        if on:
            self._cancel_edge_dock()
            if os.environ.get("DFY_TEST_MODE") != "1":
                self._perch_timer.start()
            self.say("好呀，我趴在你窗口上看你忙～")
        else:
            self._perch_timer.stop()
            self._perch_active = False
            self.say("那我先下来自由活动啦。")

    def set_edge_peek_enabled(self, on: bool):
        on = bool(on)
        try:
            self.app.cfg["pet_edge_peek_enabled"] = on
            if hasattr(self.app, "save_cfg"):
                self.app.save_cfg()
        except Exception:
            pass
        if not on:
            self._cancel_edge_dock(restore=True)

    # ---- 贴边半身探头 ----
    def _cancel_edge_dock(self, restore: bool = False):
        if hasattr(self, "_edge_retract_timer"):
            self._edge_retract_timer.stop()
        side = getattr(self, "_edge_dock", None)
        self._edge_dock = None
        self._edge_peeking = False
        if restore and side:
            self.snap_into_screen()

    def _maybe_dock_edge(self):
        if not self.edge_peek_enabled() or self.perch_enabled():
            return
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        side = compute_edge_dock(self.x(), self.width(), geo.left(), geo.right())
        if not side:
            self._edge_dock = None
            return
        self._edge_dock = side
        self._edge_peeking = False
        tx = compute_edge_target_x(side, self.width(), geo.left(), geo.right(), peeking=False)
        self.move(tx, self.y())
        self._body_state()
        act, clines = self._pick_slot_anim("edge_peek", ("idle_look",))
        if act:
            self._play_temp(act, total=2.5)
        self.say(random.choice(clines) if clines else "躲边边偷看你，不挡屏幕～")

    def enterEvent(self, e):
        if getattr(self, "_edge_dock", None) and not getattr(self, "dragging", False):
            self._edge_retract_timer.stop()
            if not self._edge_peeking:
                self._edge_peeking = True
                geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
                tx = compute_edge_target_x(
                    self._edge_dock, self.width(), geo.left(), geo.right(), peeking=True)
                self.move(tx, self.y())
                self._body_state()
        super().enterEvent(e)

    def _on_leave_edge_peek(self):
        if getattr(self, "_edge_dock", None) and getattr(self, "_edge_peeking", False):
            self._edge_retract_timer.start()

    def _retract_edge_dock(self):
        if not getattr(self, "_edge_dock", None) or getattr(self, "dragging", False):
            return
        self._edge_peeking = False
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        tx = compute_edge_target_x(
            self._edge_dock, self.width(), geo.left(), geo.right(), peeking=False)
        self.move(tx, self.y())
        self._body_state()

    # ---- 趴活动窗口顶栏 ----
    def _foreground_win_rect(self):
        """取前台外部窗口矩形 (l, t, r, b)；忽略自身进程和桌面窗口。"""
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetForegroundWindow()
            if not hwnd or not u32.IsWindowVisible(hwnd):
                return None
            pid = ctypes.c_ulong(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return None
            cls = ctypes.create_unicode_buffer(64)
            u32.GetClassNameW(hwnd, cls, 64)
            if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                return None
            rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
            if rect is None:
                import ctypes.wintypes as _wt
                rect = _wt.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            return (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            return None

    def _tick_perch(self):
        if not self.perch_enabled() or getattr(self, "dragging", False) or not self.isVisible():
            return
        wrect = self._foreground_win_rect()
        if not wrect:
            self._perch_active = False
            return
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        target = compute_perch_target(
            wrect, self.width(), self.height(),
            (geo.left(), geo.top(), geo.right(), geo.bottom()),
        )
        if target is None:
            self._perch_active = False
            return
        tx, ty = target
        cx, cy = self.x(), self.y()
        if abs(tx - cx) > 3 or abs(ty - cy) > 3:
            nx = int(cx + (tx - cx) * 0.45)
            ny = int(cy + (ty - cy) * 0.45)
            if abs(tx - nx) <= 3:
                nx = tx
            if abs(ty - ny) <= 3:
                ny = ty
            self.target = None
            self.move(nx, ny)
            self._body_state()
        if not self._perch_active:
            self._perch_active = True
            act, _cl = self._pick_slot_anim("perch", ("idle_squat",))
            if act:
                self._play_temp(act, total=4.0)

    # ---- 分部位槽位与拖文件 ----
    def _pick_slot_anim(self, slot, fallback):
        """从自定义槽位优先挑一个有帧序列的动作；返回 (action_name, custom_lines)。"""
        try:
            from petcore import custom_actions as _CA
            cands = _CA.slot_actions(slot, fallback)
            avail = [a for a in cands if self._frame_list(a)]
            if avail:
                chosen = random.choice(avail)
                return chosen, _CA.custom_lines(chosen)
        except Exception:
            pass
        return "", []

    def _try_belly_click(self):
        """腹部点击优先触发挠痒痒 / 傲娇槽位（支持 custom_actions.json 扩展）。"""
        if getattr(self, "_last_click_zone", None) != "body":
            return False
        b_act, b_lines = self._pick_slot_anim("poke_belly", ("tickle", "tsundere"))
        if not b_act:
            return False
        self.last_click_action = b_act
        cr = self._pet_runtime.get("CLICK_RESPONSES") or {}
        dur = float((cr.get(b_act) or {}).get("duration", 3.2))
        self._play_temp(b_act, total=dur, squash=True)
        lines = b_lines or (cr.get(b_act) or {}).get("lines") or ["好痒呀，别戳肚子啦！"]
        self.say(random.choice(lines))
        self.app.chat_paused = False
        return True

    def dragEnterEvent(self, e):
        """支持把桌面图片/文件直接拖到桌宠身上，转交聊天窗口看图/解读。"""
        md = e.mimeData()
        if md is not None and md.hasUrls():
            if any(u.isLocalFile() and os.path.isfile(u.toLocalFile()) for u in md.urls()):
                e.acceptProposedAction()
                return
        e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        if md is None or not md.hasUrls():
            e.ignore()
            return
        paths = [
            u.toLocalFile() for u in md.urls()
            if u.isLocalFile() and os.path.isfile(u.toLocalFile())
        ][:5]
        if not paths:
            e.ignore()
            return
        e.acceptProposedAction()
        self._handle_dropped_files(paths)

    def _handle_dropped_files(self, paths):
        """把拖到桌宠身上的文件交给聊天窗口附件区，并给一句可爱反馈。"""
        self.mark_interact()
        self._play_temp("happy_jump", total=2.2, squash=True)
        self.say("让我看看你拖了什么过来～")
        try:
            self.app._open_chat()
            cw = getattr(self.app, "chat_window", None)
            if cw is not None and hasattr(cw, "_add_attachment_path"):
                for p in paths:
                    cw._add_attachment_path(p)
                if hasattr(cw, "input"):
                    cw.input.setFocus()
            self._pet_runtime["log"]("[交互] 拖文件到桌宠：%d 个" % len(paths))
        except Exception as ex:
            self._pet_runtime["log"](
                "[交互] 处理拖入文件失败: %s" % ex, logging.WARNING)
