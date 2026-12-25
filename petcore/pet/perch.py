# -*- coding: utf-8 -*-
"""perch.py — 趴在窗边（Perch）位置计算、边缘探头与手动拖拽记忆（从 pet/interactions.py 拆出）。"""
import ctypes
import logging
import os
import random
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from petcore.pet.interactions import (
    PERCH_SIDES, _perch_side_caps, compute_perch_pose, detect_perch_snap,
)
from petcore.pet.perch_still import (
    apply_still_perch_visuals, is_still_perch_active, restore_still_perch_opacity,
)

log = logging.getLogger(__name__)

def _save_perch_fields(self, fields: dict):
    """单宠独立持久化趴窗开关/方位/偏移；主宠或无 pet dict 时同步写顶层兼容字段。"""
    try:
        pet_cfg = getattr(self, "pet", None)
        if isinstance(pet_cfg, dict):
            pet_cfg.update(fields)
            if hasattr(self.app, "save_pet_changes") and getattr(self, "pet_id", None):
                self.app.save_pet_changes(self.pet_id, dict(fields))
        if not isinstance(pet_cfg, dict) or getattr(self, "pet_id", "main") == "main":
            for k, v in fields.items():
                self.app.cfg["pet_" + k] = v
            if hasattr(self.app, "save_cfg"):
                self.app.save_cfg()
    except Exception:
        pass

def perch_enabled(self) -> bool:
    try:
        pet_cfg = getattr(self, "pet", None)
        if isinstance(pet_cfg, dict) and isinstance(pet_cfg.get("perch_enabled"), bool):
            return bool(pet_cfg["perch_enabled"])
        return bool(self.app.cfg.get("pet_perch_enabled", False))
    except Exception:
        return False

def perch_side(self) -> str:
    try:
        pet_cfg = getattr(self, "pet", None)
        if isinstance(pet_cfg, dict):
            s = str(pet_cfg.get("perch_side") or "")
            if s in PERCH_SIDES:
                return s
            if getattr(self, "pet_id", "main") != "main":
                return "auto"
        s = str(self.app.cfg.get("pet_perch_side", "auto") or "auto")
        return s if s in PERCH_SIDES else "auto"
    except Exception:
        return "auto"

def perch_ratio(self) -> float:
    try:
        pet_cfg = getattr(self, "pet", None)
        if isinstance(pet_cfg, dict) and pet_cfg.get("perch_ratio") is not None:
            v = float(pet_cfg["perch_ratio"])
            if v >= 0.0 or getattr(self, "pet_id", "main") != "main":
                return v
        return float(self.app.cfg.get("pet_perch_ratio", -1.0))
    except Exception:
        return -1.0

def perch_corner_offset(self):
    try:
        pet_cfg = getattr(self, "pet", None)
        if isinstance(pet_cfg, dict):
            v = pet_cfg.get("perch_corner_offset")
            if isinstance(v, (list, tuple)) and len(v) == 2:
                return (float(v[0]), float(v[1]))
            if getattr(self, "pet_id", "main") != "main":
                return None
        v = self.app.cfg.get("pet_perch_corner_offset")
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return (float(v[0]), float(v[1]))
    except Exception:
        pass
    return None

def set_perch_side(self, side: str, *, reset_ratio: bool = True):
    """切换当前宠物趴窗偏好方位（auto / top / right / left / bottom），自动开启趴窗并平滑归位。"""
    side = side if side in PERCH_SIDES else "auto"
    fields = {"perch_side": side, "perch_enabled": True}
    if reset_ratio:
        fields["perch_ratio"] = -1.0
        fields["perch_corner_offset"] = None
    self._save_perch_fields(fields)
    self._perch_manual_hold_rect = None
    if os.environ.get("DFY_TEST_MODE") != "1" and not self._perch_timer.isActive():
        self._perch_timer.start()
    QTimer.singleShot(50, self._tick_perch)

def reset_perch_position(self):
    """重置趴窗方位为自动，并清除沿边偏移记忆。"""
    self.set_perch_side("auto", reset_ratio=True)

def set_perch_enabled(self, on: bool):
    on = bool(on)
    self._save_perch_fields({"perch_enabled": on})
    if on:
        self._perch_manual_hold_rect = None
        if os.environ.get("DFY_TEST_MODE") != "1":
            self._perch_timer.start()
        self._perch_active = True
        act, clines = self._pick_slot_anim("perch", ("perch_sit", "idle_squat"))
        if act:
            self._play_temp(act, total=self._perch_action_duration(act, default=4.0))
        self.say(random.choice(clines) if clines else "好呀，我趴在你窗口上看你忙～")
        QTimer.singleShot(80, self._tick_perch)
    else:
        self._perch_timer.stop()
        self._perch_active = False
        self._perch_manual_hold_rect = None
        self._perch_target = None
        self._perch_fx = None
        self._perch_fy = None
        restore_still_perch_opacity(self)
        self.say("那我先下来自由活动啦。")

def _on_perch_manual_drag_end(self) -> bool:
    """用户在趴窗模式下手动拖动松手：
    - 拖动时桌宠自身会短暂成为前台窗口，因此回落使用 _last_ext_wrect；
    - 靠近普通窗边 ≤120px 自动吸附、记住本宠专属边与比例并赋予同边最高优先权；
    - 全屏/最大化窗口（四边无外侧空间）记住相对偏移并在同窗内免受避让拽走；
    - 普通窗拖远（>120px）暂留桌面且暂停散步，直到切换或移动窗口。
    返回 True 表示已播报明确状态反馈。
    """
    if not self.perch_enabled():
        return False
    import time as _time
    side_cn = {"top": "顶部", "right": "右侧", "left": "左侧", "bottom": "底部"}
    wrect = self._foreground_win_rect() or getattr(self, "_last_ext_wrect", None)
    if wrect:
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        srect = (geo.left(), geo.top(), geo.right(), geo.bottom())
        bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 0
        snapped = detect_perch_snap(
            (self.x(), self.y(), self.width(), self.height()),
            wrect, srect, bubble_h=bh,
        )
        if snapped is not None:
            side, ratio = snapped
            self._save_perch_fields({"perch_side": side, "perch_ratio": ratio})
            self._perch_manual_hold_rect = None
            self._avoid_hold_fg_rect = None
            self._perch_manual_ts = _time.monotonic()
            if hasattr(self, "say"):
                self.say("吸到窗口%s啦～" % side_cn.get(side, "边上"))
            QTimer.singleShot(30, self._tick_perch)
            return True
        # 全屏/最大化窗口（四边外部均放不下）：记住用户微调后的相对位置，并在同窗内保护不被避让拽走
        caps = _perch_side_caps(wrect, self.width(), self.height(), srect, bubble_h=bh)
        if not any(caps.values()):
            ox, oy = float(self.x() - wrect[2]), float(self.y() - wrect[1])
            self._save_perch_fields({"perch_corner_offset": [round(ox, 1), round(oy, 1)]})
            self._perch_manual_hold_rect = None
            self._avoid_hold_fg_rect = tuple(wrect)
            self._perch_manual_ts = _time.monotonic()
            self._perch_target = (self.x(), self.y())
            self._perch_fx, self._perch_fy = float(self.x()), float(self.y())
            if hasattr(self, "say"):
                self.say("记好这个位置啦～")
            return True
    self._perch_manual_hold_rect = wrect or ()
    self._avoid_hold_fg_rect = tuple(wrect) if wrect else None
    self._perch_active = False
    self._perch_target = None
    self._perch_fx = None
    self._perch_fy = None
    if hasattr(self, "say"):
        self.say("先留在这边，切窗再跟过去～")
    return True

# ---- 专用素材贴边探头（不裁切窗口位置，仅切换专用扒边动画） ----
def _maybe_play_edge_peek_anim(self):
    """拖到屏幕左/右边缘松手时，若存在专用扒边素材则切换探头动画（窗口始终完整在屏内）。"""
    if self.perch_enabled():
        return False
    geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
    side = None
    if self.x() <= geo.left() + 12:
        side = "left"
    elif self.x() + self.width() >= geo.right() - 12:
        side = "right"
    if not side:
        return False
    act = "edge_peek_left" if side == "left" else "edge_peek_right"
    if not self._frame_list(act):
        return False
    # 紧贴边界但 100% 完整在屏幕内，绝不截出屏外
    tx = geo.left() if side == "left" else (geo.right() - self.width())
    self.move(tx, self.y())
    self._body_state()
    self._play_temp(act, total=8.0)
    try:
        from petcore import custom_actions as _CA
        lines = _CA.custom_lines(act)
        if lines:
            self.say(random.choice(lines))
    except Exception:
        pass
    return True

_PERCH_IGNORE_CLASSES = frozenset({
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland",
    "Windows.UI.Core.CoreWindow", "Xaml_WindowedPopupClass",
    "#32768", "tooltips_class32", "TaskListThumbnailWnd", "MultitaskingViewFrame",
})

# ---- 趴活动窗口顶栏 ----
def _foreground_win_rect(self):
    """取前台外部主窗口矩形 (l, t, r, b)；忽略自身、桌面、托盘/菜单浮窗及过小小窗口。"""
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
        if cls.value in self._PERCH_IGNORE_CLASSES:
            return None
        # 忽略 WS_EX_TOOLWINDOW (0x80) 工具浮窗（托盘弹窗/悬浮条等）
        if u32.GetWindowLongW(hwnd, -20) & 0x00000080:
            return None
        rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
        if rect is None:
            import ctypes.wintypes as _wt
            rect = _wt.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        scr = self.screen() or QApplication.primaryScreen()
        dpr = max(1.0, float(scr.devicePixelRatio() if scr is not None else 1.0))
        l = int(round(rect.left / dpr))
        t = int(round(rect.top / dpr))
        r = int(round(rect.right / dpr))
        b = int(round(rect.bottom / dpr))
        # 小弹窗 / 迷你通知窗（宽 < 420 或高 < 280）不参与趴窗
        if (r - l) < 420 or (b - t) < 280:
            return None
        return (l, t, r, b)
    except Exception:
        return None

@staticmethod
def _is_physics_busy(body) -> bool:
    if body is None:
        return False
    if getattr(body, "active", False):
        return True
    if hasattr(body, "asleep"):
        return not bool(body.asleep)
    return False

def _safe_cursor_pos(self):
    if os.environ.get("DFY_TEST_MODE") == "1":
        return getattr(self, "_test_cursor_pos", None)
    try:
        from PySide6.QtGui import QCursor
        pt = QCursor.pos()
        return (int(pt.x()), int(pt.y()))
    except Exception as exc:
        log.debug("读取鼠标位置失败: %s", exc)
        return None

def _apply_still_perch_tick(self, wrect, srect, bh: int, side: str, tx: int, ty: int) -> tuple[int, int]:
    """协同静陪态：更新最大化贴边半透明防挡与鼠标靠近沿边轻让位目标。"""
    if not is_still_perch_active(self):
        if getattr(self, "_still_perch_ghost", False):
            restore_still_perch_opacity(self)
        return tx, ty
    caps = _perch_side_caps(wrect, self.width(), self.height(), srect, bubble_h=bh)
    max_overlap = not any(caps.values())
    self._perch_maximized_overlap = max_overlap
    res = apply_still_perch_visuals(
        self,
        is_maximized_overlap=max_overlap,
        cursor_pos=_safe_cursor_pos(self),
        screen_rect=srect,
        side=side,
        anchor_pos=(tx, ty),
    )
    if res.get("dodging") and res.get("target") is not None:
        return int(res["target"][0]), int(res["target"][1])
    return tx, ty

def _avoid_perch_peer_overlap(self, peers, slot_idx: int, geo, bh: int, side: str, tx: int, ty: int) -> tuple[int, int]:
    """多宠同时趴窗时收集前序占位矩形，沿边错开避免重叠。"""
    taken = []
    for p in peers[:slot_idx]:
        pt = getattr(p, "_perch_target", None)
        px, py = (pt[0], pt[1]) if pt is not None else (p.x(), p.y())
        pbh = int(p._bubble_area_h()) if hasattr(p, "_bubble_area_h") else 0
        taken.append((px, py + pbh, p.width(), max(60, p.height() - pbh)))

    def _hits(cx, cy):
        my_y, my_h = cy + bh, max(60, self.height() - bh)
        for ox, oy, ow, oh in taken:
            if cx < ox + ow + 14 and cx + self.width() + 14 > ox and my_y < oy + oh + 14 and my_y + my_h + 14 > oy:
                return True
        return False

    if not _hits(tx, ty):
        return tx, ty
    if side in ("top", "bottom", "corner"):
        step = self.width() + 18
        for k in range(1, 8):
            for cand in (tx - k * step, tx + k * step):
                cand = max(geo.left(), min(geo.right() - self.width(), cand))
                if not _hits(cand, ty):
                    return cand, ty
    else:
        step = int(getattr(self, "cur_h", max(120, self.height() - bh))) + 18
        for k in range(1, 8):
            for cand in (ty + k * step, ty - k * step):
                cand = max(geo.top() - bh, min(geo.bottom() - self.height(), cand))
                if not _hits(tx, cand):
                    return tx, cand
    return tx, ty

def _tick_perch(self):
    if not self.perch_enabled() or getattr(self, "dragging", False) or not self.isVisible():
        return
    # 甩抛/互撞物理运动期间绝不抢坐标，避免与重力/反弹拉扯抽搐
    if self._is_physics_busy(getattr(self, "body", None)):
        return
    wrect = self._foreground_win_rect()
    if not wrect:
        # 焦点短暂落到桌宠或自身设置窗/桌面时原地稳稳待着不动，并清除最大化半透明残留
        if is_still_perch_active(self):
            self._perch_maximized_overlap = False
            apply_still_perch_visuals(self, is_maximized_overlap=False)
        return
    self._last_ext_wrect = wrect
    hold = getattr(self, "_perch_manual_hold_rect", None)
    if hold is not None:
        if len(hold) == 4 and all(abs(wrect[i] - hold[i]) <= 8 for i in range(4)):
            return
        self._perch_manual_hold_rect = None
    geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
    bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 0
    slot_idx, slot_total, peers = self._perch_slot_info()
    pose = compute_perch_pose(
        wrect, self.width(), self.height(),
        (geo.left(), geo.top(), geo.right(), geo.bottom()),
        bubble_h=bh,
        prefer_side=self.perch_side(),
        ratio=self.perch_ratio(),
        corner_offset=self.perch_corner_offset(),
        slot_idx=slot_idx,
    )
    if pose is None:
        self._perch_active = False
        self._perch_target = None
        return
    tx, ty, side = pose
    # 全屏/最大化窗口无外侧趴边 (corner) 且同时开启「看屏自动避让」时，让权给避让找空白区，杜绝双引擎互抢坐标
    if (side == "corner"
            and hasattr(self.app, "screen_avoid_enabled")
            and self.app.screen_avoid_enabled()):
        restore_still_perch_opacity(self)
        self._perch_active = False
        self._perch_target = None
        return
    if slot_total > 1 and slot_idx > 0:
        tx, ty = _avoid_perch_peer_overlap(self, peers, slot_idx, geo, bh, side, tx, ty)
    srect = (geo.left(), geo.top(), geo.right(), geo.bottom())
    tx, ty = _apply_still_perch_tick(self, wrect, srect, bh, side, tx, ty)
    prev_side = getattr(self, "_perch_side", None)
    prev_target = getattr(self, "_perch_target", None)
    self._perch_side = side
    if prev_target is None or abs(tx - prev_target[0]) > 2 or abs(ty - prev_target[1]) > 2:
        self._perch_target = (tx, ty)
        self._step_perch_motion(0.032)

    just_entered = not self._perch_active
    side_changed = (prev_side is not None and prev_side != side)
    self._perch_active = True

    # 动作完全交给原生 ActionScheduler 自然轮播（绝不定格/锁死）；
    # 仅在刚贴到窗口左/右侧外面时，按真实时长轻播一次扒窗探头彩蛋。
    busy = bool(getattr(self, "action", None)) or (getattr(self, "_combo", None) is not None)
    sleeping = getattr(self, "_idle_stage", "normal") == "sleep"
    if (just_entered or side_changed) and side in ("left", "right") and not busy and not sleeping:
        peek_act = self._perch_side_peek_action(side)
        if peek_act:
            self._play_temp(peek_act, total=self._perch_action_duration(peek_act, default=4.0))

def _perch_slot_info(self) -> tuple[int, int, list]:
    """返回 (本宠序号, 趴窗宠物总数, 趴窗宠物列表)；最近手动摆好的宠物优先占优不被推走。"""
    raw = [
        p for p in (getattr(self.app, "pets", None) or [])
        if p is not None and p.isVisible() and getattr(p, "perch_enabled", lambda: False)()
    ]
    peers = [
        p for _ts, _idx, p in sorted(
            ((-float(getattr(p, "_perch_manual_ts", 0.0)), i, p) for i, p in enumerate(raw)),
            key=lambda item: (item[0], item[1]),
        )
    ]
    if self in peers:
        return peers.index(self), len(peers), peers
    return 0, 1, peers

def _perch_side_peek_action(self, side: str) -> str:
    """返回贴在左/右侧窗外时的专属扒窗探头动作（本机无帧则跳过）。"""
    act = "edge_peek_right" if side == "left" else ("edge_peek_left" if side == "right" else "")
    has_frames = getattr(self, "_frame_list", None)
    if act and callable(has_frames) and has_frames(act):
        return act
    return ""

@staticmethod
def _perch_action_duration(act: str, default: float = 4.0) -> float:
    """按动作真实配置时长（夹取 2.5~5.0s），避免短动作在末帧定格僵住。"""
    try:
        from petcore import consts as _C
        raw = (_C.ACTIONS.get(act) or {}).get("duration", default)
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            raw = (float(raw[0]) + float(raw[1])) * 0.5
        return max(2.5, min(5.0, float(raw)))
    except Exception:
        return default

