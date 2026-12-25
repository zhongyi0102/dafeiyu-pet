# -*- coding: utf-8 -*-
"""physics_bridge.py — 桌宠拖拽弹簧、甩抛物理与多宠碰撞桥接（从 pet/window.py 拆出）。"""
import time
from PySide6.QtWidgets import QApplication
from petcore.consts import *  # noqa: F401,F403

def _physics_cfg(self):
    raw = self.app.cfg.get("physics")
    cfg, _bad = sanitize_physics(raw, DEFAULT_PHYSICS)
    return cfg

def _screen_rects(self):
    """所有屏幕的可用工作区（已扣任务栏），多屏/DPI 各自独立。"""
    rects = []
    try:
        for s in QApplication.screens():
            g = s.availableGeometry()
            rects.append((g.x(), g.y(), g.width(), g.height()))
    except Exception:
        pass
    if not rects:
        g = QApplication.primaryScreen().availableGeometry()
        rects = [(g.x(), g.y(), g.width(), g.height())]
    return rects

def _body_state(self):
    """把窗口位置同步进物理体（外部 move 后调用）。"""
    self.body.x = float(self.x())
    self.body.y = float(self.y())

# ---------- 位置记忆（防抖保存） ----------
def _schedule_pos_save(self):
    """拖动/甩抛结束后调用：重置 2 秒防抖计时器。"""
    try:
        if self._paused_for_hidden:
            self._hidden_pos_save_ms = POS_SAVE_DEBOUNCE_MS
            return
        self._pos_save_timer.start(POS_SAVE_DEBOUNCE_MS)
    except Exception:
        pass

def _flush_pet_pos(self):
    """防抖到期：把当前位置写进 pet 配置并落盘。"""
    try:
        if not self.isVisible():
            return          # 不可见时不记（可能是临时隐藏/提醒中）
        if not self.app.save_pet_changes(self.pet_id, {"x": self.x(), "y": self.y()}):
            log("[位置] 未保存；当前位置保留，下次移动可重试", logging.WARNING)
    except Exception as ex:
        log("[位置] 保存失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def _apply_body(self):
    """把物理体位置写回窗口。"""
    self.move(int(round(self.body.x)), int(round(self.body.y)))

def _physics_feature_on(self):
    return self.app.is_enabled("physics")

def _begin_drag_spring(self, press_gpos):
    """进入拖拽：用**按下那一刻**的鼠标位置算抓取偏移。

    这里必须用按下点而不是当前点，否则偏移 = 0，弹簧目标恒等于当前位置，
    宠物会完全跟不上鼠标（拖不动）。
    """
    ph = self._physics_cfg()
    self.body.asleep = True
    self.body.vx = 0.0
    self.body.vy = 0.0
    self._body_state()
    px, py = press_gpos.x(), press_gpos.y()
    self._drag_origin_xy = (self.x(), self.y())
    self._drag_offset = (px - self.x(), py - self.y())
    self.spring = SpringFollower(ph["spring_stiffness"], ph["spring_damping"])
    self.spring.start((self.x(), self.y()), (self.x(), self.y()))
    self.tracker.clear()
    self.tracker.add(self.x(), self.y(), time.time())
    self._dragging_physics = True

def _drag_to(self, gpos):
    """拖拽时用阻尼弹簧追随鼠标目标位置。"""
    if not self._dragging_physics:
        return
    tx = gpos.x() - self._drag_offset[0]
    ty = gpos.y() - self._drag_offset[1]
    self.spring.set_target((tx, ty))
    self.tracker.add(self.x(), self.y(), time.time())

def _step_drag(self, dt):
    if not self._dragging_physics:
        return
    nx, ny = self.spring.step(dt)
    self.body.x, self.body.y = float(nx), float(ny)
    self._apply_body()
    self._body_state()

def _release_drag_physics(self):
    """松手：按最近 100ms 速度抛出；速度太小则原地放下。

    速度必须在同步 body 之前采样，否则会把窗口位置覆盖掉。
    """
    self._dragging_physics = False
    ph = self._physics_cfg()
    vx, vy = self.tracker.velocity(time.time())
    self.tracker.clear()
    # 先把弹簧落点搬回窗口，再同步进物理体（避免丢掉最后一帧位移）
    try:
        nx, ny = self.spring.pos
        self.move(int(round(nx)), int(round(ny)))
    except Exception:
        pass
    self._body_state()
    speed = (vx * vx + vy * vy) ** 0.5
    ox, oy = getattr(self, "_drag_origin_xy", (self.x(), self.y()))
    drag_dist = math.hypot(self.x() - ox, self.y() - oy)
    perched = bool(getattr(self, "perch_enabled", lambda: False)())
    near_perch_edge = False
    if perched:
        try:
            from petcore.pet.interactions import detect_perch_snap
            wr = self._foreground_win_rect() or getattr(self, "_last_ext_wrect", None)
            if wr:
                geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
                bh = int(self._bubble_area_h()) if hasattr(self, "_bubble_area_h") else 0
                near_perch_edge = detect_perch_snap(
                    (self.x(), self.y(), self.width(), self.height()),
                    wr, (geo.left(), geo.top(), geo.right(), geo.bottom()), bubble_h=bh,
                ) is not None
        except Exception:
            pass
    min_throw_speed = 760.0 if perched else 420.0
    min_throw_dist = 140.0 if perched else 80.0
    if near_perch_edge or speed < min_throw_speed or drag_dist < min_throw_dist:
        # 轻放微调或靠近趴窗边：原地稳停在当前高度，清空速度并休眠，绝不从高处摔落
        self.body.place(float(self.x()), float(self.y()))
        self._clamp_into_work_area()
        self._body_state()
        from petcore.pet import tactile_feedback as _TF
        _TF.apply_physics_feel(self, "land", speed=float(speed))
        return False
    self.body.throw(vx, vy, power=ph.get("power", 1.0))
    return True

def _step_physics(self, dt):
    """甩抛中的一帧物理（重力/反弹/摩擦/跨屏）。返回是否刚落地。"""
    ph = self._physics_cfg()
    rects = self._screen_rects()
    info = step_body(self.body, dt, self.width(), self.height(), rects, ph)
    self._apply_body()
    landed = False
    if info["moved"] or info["landed"]:
        # 高速时朝向跟随水平速度
        if abs(self.body.vx) > 120:
            self._set_dir("left" if self.body.vx < 0 else "right",
                          1 if self.body.vx < 0 else -1, animate=False)
        elif abs(self.body.vy) > 400:
            self._set_dir("down")
    if info["impact"] > PHYS.LAND_SQUASH_SPEED and self._anim_enabled():
        self.wobble.kick(min(1.0, info["impact"] / 2600.0))
        try:
            if (self.app.cfg.get("smash_spin", True)
                    and info["impact"] > SMASH_SPIN_MIN_SPEED):
                self._trigger_smash_spin()
        except Exception:
            pass
    if info.get("bounced_x") or (info.get("bounced_y") and not info.get("landed")):
        from petcore.pet import tactile_feedback as _TF
        _TF.apply_physics_feel(self, "wall_hit", speed=float(info.get("impact", 0.0)))
    if info["landed"]:
        landed = True
        from petcore.pet import tactile_feedback as _TF
        _TF.apply_physics_feel(self, "land", speed=float(info.get("impact", 0.0)))
        self.body.last_impact = 0.0
    return landed

def _trigger_smash_spin(self):
    """撞飞彩蛋：按速度方向给头部一个旋转角，停稳后回正。"""
    try:
        vx, vy = float(self.body.vx), float(self.body.vy)
    except Exception:
        return
    if abs(vx) > 120:
        ang = SMASH_SPIN_MAX_DEG if vx > 0 else -SMASH_SPIN_MAX_DEG
    elif abs(vy) > 400:
        ang = SMASH_SPIN_MAX_DEG * 0.6 if vy > 0 else -SMASH_SPIN_MAX_DEG * 0.6
    else:
        return
    self._smash_spin = ang
    self._smash_until = self.t * TICK / 1000.0 + SMASH_SETTLE_SEC
    log("[撞飞] 头部旋转 %.0f°" % ang)

def _step_smash_spin(self):
    """推进：停稳 SMASH_SETTLE_SEC 秒后平滑回正。"""
    if not getattr(self, "_smash_spin", 0.0):
        return
    if self.t * TICK / 1000.0 >= getattr(self, "_smash_until", 0.0):
        self._smash_spin *= 0.85
        if abs(self._smash_spin) < 0.4:
            self._smash_spin = 0.0

def _resolve_pet_collisions(self):
    """宠物互撞（仅多开且开关打开时生效）。"""
    ph = self._physics_cfg()
    if not ph.get("pet_collision", False):
        return
    others = [w for w in self.app.pets if w is not self and w.pet.get("display", True)]
    if not others:
        return
    for other in others:
        if abs(other.x() - self.x()) > self.width() or abs(other.y() - self.y()) > self.height():
            continue
        a = {"x": self.body.x, "y": self.body.y, "vx": self.body.vx,
             "vy": self.body.vy, "asleep": self.body.asleep,
             "_idle": getattr(self.body, "_idle", 0)}
        ob = getattr(other, "body", None)
        if ob is None:
            continue
        b = {"x": ob.x, "y": ob.y, "vx": ob.vx, "vy": ob.vy,
             "asleep": ob.asleep, "_idle": getattr(ob, "_idle", 0)}
        if PHYS.resolve_pair(a, b, self.width(), self.height(),
                             elasticity=ph.get("elasticity", 0.6)):
            self.body.x, self.body.y = a["x"], a["y"]
            self.body.vx, self.body.vy = a["vx"], a["vy"]
            self.body.asleep = a.get("asleep", False)
            ob.x, ob.y = b["x"], b["y"]
            ob.vx, ob.vy = b["vx"], b["vy"]
            ob.asleep = b.get("asleep", False)
            self._apply_body()
            other._apply_body()
            if self._anim_enabled():
                self.wobble.kick(0.5)
                other.wobble.kick(0.5)
            log("[物理] 宠物互撞 %s <-> %s" % (self.pet_id, other.pet_id))
            if hasattr(self.app, "notify_pet_bumped"):
                self.app.notify_pet_bumped(self, other)

