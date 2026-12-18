# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 宠物窗口（PetWindow）+ 喂食面板（FoodPanel）。

从 桌宠.py 拆分（第 23 批重构）。本模块依赖 petcore.consts，
并通过 `self.app`（PetApp 实例）访问应用级功能，**不反向 import 桌宠.py**。
"""
import ctypes
import datetime
import json
import logging
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

import requests

from petcore.pet import physics as PHYS
from petcore.pet.physics import (SpringFollower, VelocityTracker, PhysicsBody, WobbleSpring,
                     step_body, screen_at, sanitize_physics, DEFAULT_PHYSICS)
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
from petcore.text_layout import wrap_plain_text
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

class FoodPanel(QWidget):
    """双击弹出的喂食面板"""

    def __init__(self, on_pick):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(310, 64)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        for f in FOODS:
            b = QToolButton()
            b.setText(f)
            b.setFont(QFont("Segoe UI Emoji", 20))
            b.setFixedSize(44, 44)
            b.setStyleSheet(
                "QToolButton{background:rgba(255,255,255,235);border:2px solid #ffb3c8;"
                "border-radius:22px;} QToolButton:hover{background:#ffe3ec;border-color:#ff7fa8;}")
            b.clicked.connect(lambda _, x=f: on_pick(x))
            lay.addWidget(b)
        close = QToolButton()
        close.setText("✕")
        close.setFont(QFont("Microsoft YaHei UI", 12))
        close.setFixedSize(26, 26)
        close.setStyleSheet("QToolButton{background:rgba(255,255,255,200);border:none;border-radius:13px;color:#666;}"
                            "QToolButton:hover{background:#ff7fa8;color:#fff;}")
        close.clicked.connect(self.hide)
        lay.addWidget(close)
        self.setStyleSheet("FoodPanel{background:rgba(40,40,60,190);border-radius:14px;}")

    def popup_at(self, x, y):
        self.move(int(x - self.width() / 2), int(y - self.height() - 10))
        self.show()
        self.raise_()


from petcore.pet.action_scheduler import ActionScheduler

from petcore.pet.action_playback import ActionPlayback

from petcore.pet.interactions import PetInteractionMixin
from petcore.pet.render_mixin import PetRenderMixin
from petcore.todo.remind_bubble import PetRemindBubbleMixin


class PetWindow(PetRenderMixin, PetRemindBubbleMixin, ActionPlayback, ActionScheduler, PetInteractionMixin, QWidget):
    """单只宠物：精灵、位置、移动与动画、绘制、鼠标交互、气泡。

    全局唯一的东西（托盘/菜单/聊天/记忆/提醒/节日/截屏/监控/游戏/用量/配置）
    都在 PetApp 里，通过 self.app 访问。"""

    def __init__(self, app, pet_cfg, *, initially_hidden=False):
        self._pet_runtime = globals()
        self.app = app
        self.pet = pet_cfg
        self.pet_id = str(pet_cfg.get("id") or "main")

        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if app.cfg.get("topmost", True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # 提醒气泡期间需要接键盘（Enter = 知道了），因此允许获取焦点
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.setWindowTitle("大肥鱼桌宠" if self.pet_id == "main"
                            else "大肥鱼桌宠-%s" % self.pet_id)

        self._load_sprites()
        self._init_anim_state()
        self._init_physics_state()
        self._init_frame_state()
        self._init_turn_state()
        self._init_schedule_state()
        self._init_fx_and_bubble_state()
        self._init_remind_state()
        self._init_interaction_state()
        self._init_timers()
        self._place_initial(initially_hidden)

    def _outfit_height(self, mult: float) -> int:
        from petcore.pet import outfits as _OF
        return _OF.outfit_height_for(SPRITE_DIR, self.current_outfit_id(), mult, base_px=340)

    def _load_sprites(self):
        """按尺寸档位与当前衣橱套装加载三视图精灵，并算窗口尺寸。"""
        from petcore.pet import outfits as _OF
        oid = self.current_outfit_id()
        self.sprites = {}
        for label, mult in SIZE_LEVELS.items():
            h = self._outfit_height(mult)
            for name in ["正面", "侧面", "背面"]:
                p = _OF.resolve_sprite_path(SPRITE_DIR, oid, name, h)
                pix = QPixmap(p)
                if not pix.isNull() and pix.height() != h:
                    pix = pix.scaledToHeight(h, Qt.TransformationMode.SmoothTransformation)
                self.sprites[(name, h)] = pix

        self.cur_h = self._outfit_height(self.pet["size"])
        self.win_mx = int(self.cur_h * 0.062) + 6
        self.win_w = max(p.width() for k, p in self.sprites.items()
                         if k[1] == self.cur_h) + self.win_mx * 2
        self.setFixedSize(self.win_w, self.cur_h + self._bubble_area_h()
                          + MARGIN * 2 + 10)

    def _init_anim_state(self):
        """移动 / 朝向 / 动作 / 动画链状态。"""
        self.mode = self.pet["mode"] if self.pet["mode"] in VALID_MODES else "wander"
        self.dir = "down"
        self.facing = 1
        self.target = None
        self.rest_until = 0
        self.cur_speed = 0.0
        self.prev_key = None
        self.cross_t = 0.0
        self.action = None
        self.action_t = 0.0
        self.action_total = 1.0
        # 动画链状态（每只宠物独立运行）
        self.chain_action = "idle_breath"
        self.chain_dur = ACTIONS["idle_breath"]["duration"]
        self.chain_elapsed = 0.0
        self.prev_action_key = None
        self._action_fade = 0.0
        self._action_outgoing = None
        self._temp_resume_frame = None
        self.squash_t = 0.0
        self._squash_pending = False
        self._sys_anim_cache = None
        self.last_click_action = None

    def _init_physics_state(self):
        """物理状态：拖拽弹簧 / 甩抛体 / 速度采样 / 形变弹簧 / 撞飞。"""
        self.body = PhysicsBody(0, 0)
        self.spring = SpringFollower()
        self.tracker = VelocityTracker()
        self.wobble = WobbleSpring()
        self._dragging_physics = False
        self._drag_offset = (0, 0)
        # 撞飞彩蛋：头部跟随速度方向旋转
        self._smash_spin = 0.0
        self._smash_until = 0.0

    def _init_frame_state(self):
        """帧序列动画状态。"""
        self._frame_action = None
        self._frame_index = 0
        self._frame_elapsed = 0.0
        self._frame_fps = FRAME_ANIM_FPS_DEFAULT
        self._frame_loop = True
        self._frame_hold = True
        self._camera_fix = True      # 镜头推近补偿（素材带特写时按比例缩小）

    def _init_turn_state(self):
        """转身过程状态。"""
        self._turn_t = 0.0
        self._turn_total = 0.0
        self._turn_target_dir = self.dir if hasattr(self, "dir") else "down"
        self._turn_target_facing = None
        self._turn_swapped = False
        self._turn_w_comp = 1.0
        self._turn_frame_action = None
        self._turn_frame_mirror = False

    def _init_schedule_state(self):
        """待机调度状态：tier / 动作历史 / 连招。"""
        self._tier_last = {}          # tier -> 上次出现的时间(秒)
        self._action_last = {}        # 动作 -> 上次播放时间(秒)
        self._action_history = []     # 最近播放的动作（调试用，最多 20 条）
        self.last_interact = time.time()   # 最近互动时间
        self._idle_stage = "normal"   # normal / bored / sit / sleep
        self._combo = None            # 正在播放的连招
        self._combo_step = 0
        self._combo_t = 0.0

    def _init_fx_and_bubble_state(self):
        """时节特效 + 普通气泡 + 短回话锁。"""
        self._fx = None
        self.bubble_text = ""
        self.bubble_until = 0
        # 短回话锁：到点之前其他来源不许覆盖气泡（提醒确认用）
        self._short_line_lock_until = 0.0
        # 回位期间禁止转身台词，避免盖掉短回话
        self._suppress_turn_lines = False

    def _init_remind_state(self):
        """提醒气泡 + 提醒走动 + 出现/淡出动画状态。"""
        self.remind_text = ""
        self.remind_icon = ""
        self.remind_kind = ""
        self.remind_test = False
        self.remind_until = 0.0
        self.remind_hold = 0.0
        self.remind_hover = False
        self._remind_last_tick = None    # 悬停暂停用：上一 tick 的时刻
        self.remind_todo_id = None
        self.remind_todo_delivery = None
        self.remind_schedule_id = None
        self._remind_btn_rects = {}     # name -> QRectF（点击命中用）
        # 提醒走动状态（走到屏幕中间 / 走回原位）
        self.remind_walk = None         # {"fx","fy","tx","ty","t0","dur","on_done","return_to"}
        self.remind_origin = None       # 提醒前的位置 (x, y)，回位用
        self.remind_user_moved = False  # 提醒中被用户拖拽 → 取消回位
        # 气泡出现 / 淡出动画
        self._remind_pop_t0 = 0.0       # 出现动画起点（0 = 无动画）
        self._remind_pop_dur = 0.15
        self._remind_fade = 1.0         # 当前不透明度
        self._remind_fade_t0 = 0.0      # 淡出起点（0 = 未在淡出）
        # 气泡显示时临时扩宽窗口（0 = 未扩宽）
        self._remind_widen_orig = 0
        self._remind_widen_h = 0

    def _init_interaction_state(self):
        """气泡文本 / 拖拽 / 触摸手势状态。"""
        self.bubble_inner = False
        self.last_speak_tick = 0
        self.t = 0
        self.jump_t = 0
        self.dragging = False
        self.drag_offset = None
        self.drag_start_pos = None
        self.last_line = ""
        self.last_press_pos = None

        # 触摸手势状态
        self._press_zone = None
        self._stroke = None
        self._dbl_guard = 0.0
        self._face_clicks = []
        self._poke_pending = False
        self._touch_cd = 0.0

    def _init_timers(self):
        """面板 + 四个定时器 + 字体。"""
        self.food_panel = FoodPanel(self.on_food)
        # 单击延迟判定（等双击）：单击=回嘴，双击=喂食
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._on_single_click)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        # 初始窗口尚未显示，不依赖 hideEvent（从未 show 的窗口不会收到它）。
        self._paused_for_hidden = True
        self._hidden_pos_save_ms = 0

        # 位置防抖保存：拖动/甩抛结束后延迟 2 秒写盘，避免频繁 IO
        self._pos_save_timer = QTimer(self)
        self._pos_save_timer.setSingleShot(True)
        self._pos_save_timer.setInterval(POS_SAVE_DEBOUNCE_MS)
        self._pos_save_timer.timeout.connect(self._flush_pet_pos)

        self.bubble_font = QFont("Microsoft YaHei UI", 11)
        # 提醒气泡字体：比普通气泡大约 1.3 倍
        self.remind_font = QFont("Microsoft YaHei UI", 0)
        self.remind_font.setPixelSize(int(15 * REMIND_BUBBLE_SCALE))
        self._init_desktop_behaviors()

    def _place_initial(self, initially_hidden):
        """首次定位 + 按配置显示 + 吸附屏内 + 穿透。"""
        x, y = self.pet.get("x"), self.pet.get("y")
        if x is None or y is None:
            screen = QApplication.primaryScreen().availableGeometry()
            x = screen.right() - self.width() - 80
            y = screen.bottom() - self.height() - 60
        self.move(int(x), int(y))
        if self.pet.get("display", True) and not TEST_MODE and not initially_hidden:
            self.show()
        self.snap_into_screen()
        if self.app.cfg.get("passthrough", False):
            self._apply_passthrough(True)

    # ---------- 时节特效 ----------
    def start_fx(self, effect):
        if effect is None:
            return
        self._fx = effect
        self.update()

    def stop_fx(self):
        self._fx = None
        self.update()

    def _step_fx(self, dt):
        fx = self._fx
        if fx is None:
            return
        fx.step(dt)
        if fx.dead:
            self._fx = None
        self.update()

    # ---------- 物理 / 多屏 ----------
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
        if info["landed"]:
            landed = True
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

# ---------- 帧序列动画 ----------
    # ---------- 动画链 ----------

# ---------- 待机调度（tier / 冷却 / 时段 / 久无互动） ----------


    # ---------- 连招 COMBOS ----------


    # ---------- 移动探测 ----------
    def _work_area(self):
        """按宠物当前所在显示器算可用工作区"""
        try:
            screen = self.screen() or QApplication.primaryScreen()
            return screen.availableGeometry()
        except Exception:
            return QApplication.primaryScreen().availableGeometry()

    def _probe_distance(self, dx, dy):
        """前方到工作区边界还剩多少像素（正数表示余量）"""
        geo = self._work_area()
        cx = self.x() + self.width() / 2
        cy = self.y() + self.height() / 2
        left_room = cx - self.width() / 2 - geo.left()
        right_room = geo.right() - (cx + self.width() / 2)
        top_room = cy - self.height() / 2 - geo.top()
        bottom_room = geo.bottom() - (cy + self.height() / 2)
        if abs(dx) >= abs(dy):
            return right_room if dx > 0 else left_room
        return bottom_room if dy > 0 else top_room

    def _clamp_into_work_area(self):
        geo = self._work_area()
        x = max(geo.left(), min(geo.right() - self.width(), self.x()))
        y = max(geo.top(), min(geo.bottom() - self.height(), self.y()))
        if x != self.x() or y != self.y():
            self.move(x, y)

    def _steer_or_pick(self, dx, dy):
        """前方空间不够就转向并缩短步长，不走出屏幕。返回 (方向, 是否移动)"""
        margin = 18
        room = self._probe_distance(dx, dy)
        if abs(dx) > abs(dy) * 1.15:
            want = ("left", -1) if dx < 0 else ("right", 1)
        else:
            want = (("up", None) if dy < 0 else ("down", None))
        if room > margin:
            return want, True
        # 空间不足：放弃目标、转向，并缩短步长（避免贴边）
        self.target = None
        self.rest_until = self.t * TICK + random.randint(1500, 4000)
        # 直接切朝向（不走动作链，因为转向不再是可播动作）
        back_dir = {"up": "down", "down": "up",
                    "left": "right", "right": "left"}.get(want[0])
        if back_dir:
            self._set_dir(back_dir, animate=True)
        return None, False

    # ---------- 逻辑 ----------
    def tick(self):
        """每帧主循环：计时 → 提醒走动 → 动作/动画推进 → 物理/移动。

        拆成六段，各段之间用「提前 return」保持原语义：
          ① _tick_timers          各类计时器递减
          ② _tick_remind_bubble   提醒气泡倒计时/淡出
          ③ 物理（拖拽 / 甩抛）优先级最高，命中即 return
          ④ _tick_anim_chain      动画链推进
          ⑤ _tick_move            跟随/散步移动
        """
        # 隐藏时暂停：连 t 都不推进（行为完全冻结，省 CPU）
        if getattr(self, "_paused_for_hidden", False):
            return
        self.t += 1
        dt = TICK / 1000.0
        self._step_action_transition(dt)

        # 提醒走动优先：期间不做普通散步/跟随
        if self._step_remind_walk():
            self._step_frame_anim(dt)
            self.update()
            return

        self._tick_timers(dt)
        self._tick_remind_bubble()
        # 时节特效与情绪粒子推进（不受 chat_paused 影响）
        self._step_fx(dt)
        self._step_emotion_particles(dt)
        if hasattr(self, "_step_proc_action"):
            self._step_proc_action(dt)
        self._tick_wobble(dt)

        # 拖拽 / 甩抛：物理优先于动画链，命中即结束本帧
        if self._tick_physics(dt):
            return

        # 趴在窗口上 / 看屏平滑让位：60 FPS 指数缓动平滑追随目标
        self._step_perch_motion(dt)
        if hasattr(self, "_step_glide_motion"):
            self._step_glide_motion(dt)

        # 动画链推进；命中说明本帧已处理完（可能起了连招）
        if self._tick_anim_chain(dt):
            self.update()
            return

        if self.app.chat_paused:
            self.update()
            return
        if self.dragging:
            self.update()
            return
        if self.action_t > 0:
            self.update()
            return

        self._tick_move()

    def _tick_timers(self, dt):
        """① 各类计时器递减：撞飞旋转 / 跳跃 / 交叉淡入 / 挤压 / 动作倒计时。"""
        self._step_smash_spin()
        if self.jump_t > 0:
            self.jump_t = max(0.0, self.jump_t - 0.06)
        if self.cross_t > 0:
            self.cross_t = max(0.0, self.cross_t - dt * 1000.0 / ANIM_CROSS_FADE_MS)
        if self.squash_t > 0:
            self.squash_t = max(0.0, self.squash_t - dt * 2.2)

        # 临时动作倒计时（受播放速率影响）
        if self.action_t > 0:
            try:
                _rate = max(0.25, min(8.0, float(self.app.cfg.get("anim_rate", 1.0))))
            except Exception:
                _rate = 1.0
            if self.action_t <= dt * _rate:
                self._finish_temp_action()
                # 动作播完时的 Q 弹挤压（减少动效时跳过）
                if self._squash_pending:
                    self._squash_pending = False
                    if self._anim_enabled():
                        self.squash_t = SQUASH_UNITS
            else:
                self.action_t -= dt * _rate

        # 转身过程推进（350ms，最窄处换图）
        self._step_turn(dt)

        # 帧序列动画推进（非阻塞，按 fps 切帧）
        self._step_frame_anim(dt)

        # 连招推进 / 久无互动升级
        if self.action_t <= 0 and not self.dragging and not self._turn_frame_active() and self._turn_t <= 0:
            self._step_combo(dt)
        self._update_idle_stage()

    def _tick_remind_bubble(self):
        """② 提醒气泡：悬停时冻结剩余时间，移开后继续倒计时。"""
        if not self.remind_text:
            return
        now_s = self.t * TICK / 1000.0
        # 淡出中：只推进透明度，不再处理倒计时
        if self._remind_fade_t0 > 0:
            self._step_remind_fade(now_s)
        elif self.remind_hover:
            # 每 tick 把截止时间整体后移，等效"暂停"（剩余时间不变）
            if self._remind_last_tick is not None:
                self.remind_until += max(0.0, now_s - self._remind_last_tick)
            self._remind_last_tick = now_s
        else:
            self._remind_last_tick = None
            if now_s >= self.remind_until:
                # 先 150ms 淡出，淡出结束才回位
                self._remind_fade_out()
                try:
                    self.app._return_pet_after_remind()
                except Exception:
                    pass

    def _tick_wobble(self, dt):
        """物理形变弹簧（落地/互撞的挤压）。"""
        if self._anim_enabled():
            self.wobble.step(dt)
        else:
            self.wobble.reset()

    def _tick_physics(self, dt):
        """③ 拖拽 / 甩抛。返回 True 表示本帧已处理完，调用方应直接结束。"""
        # 拖拽：阻尼弹簧追随鼠标
        if self._dragging_physics:
            self._step_drag(dt)
            self.update()
            return True

        # 甩抛中：重力/反弹/摩擦/跨屏，物理优先于动画链
        if not self.body.asleep:
            self._stop_frame_anim()
            self._step_physics(dt)
            self._resolve_pet_collisions()
            self.update()
            # 甩抛落地（物理体刚睡着）→ 重新开始位置保存防抖
            if self.body.asleep:
                self._schedule_pos_save()
            return True
        return False

    def _tick_anim_chain(self, dt):
        """④ 动画链推进。返回 True 表示本帧已处理完（起了连招）。"""
        # 提醒气泡显示期间：冻结动画链，让提醒动作完整播完且不进冷却
        if self.remind_text and self._remind_active():
            self.chain_elapsed = 0.0      # 不推进 → 不会切到别的动作
            return False
        # 动作播完按权重选下一个（先看要不要放连招）
        if (self.action_t <= 0 and not self.dragging and not self._turn_frame_active()
                and self._turn_t <= 0 and self._combo is None and self.chain_action is not None):
            self.chain_elapsed += dt
            if self.chain_elapsed >= self.chain_dur:
                combo = self._pick_combo()
                if combo and self._start_combo(combo):
                    return True
                self._start_chain_action(self._pick_next_action())
        return False

    def _tick_move(self):
        """⑤ 跟随 / 散步移动 + 速度平滑。"""
        # 位置已锁定、趴窗中、或开启看屏自动避让下的自由散步：保持在安全停靠位原地动作，不乱走回屏幕正文
        if hasattr(self, "pos_locked") and self.pos_locked():
            self.target = None
            self.cur_speed = 0.0
            return
        if self.perch_enabled():
            if getattr(self, "_perch_manual_hold_rect", None) is None or self.mode == "wander":
                self.target = None
                self.cur_speed = 0.0
                return
        if (self.mode == "wander"
                and hasattr(self.app, "screen_avoid_enabled")
                and self.app.screen_avoid_enabled()):
            self.target = None
            self.cur_speed = 0.0
            return
        if self.mode == "follow":
            cursor = self.cursor().pos()
            screen = QApplication.screenAt(cursor) or self.screen() or QApplication.primaryScreen()
            geo = screen.availableGeometry()
            near = (self.x() - 100 <= cursor.x() <= self.x() + self.width() + 100 and
                    self.y() - 100 <= cursor.y() <= self.y() + self.height() + 100)
            if near:
                self.target = None
            else:
                half_w = self.width() / 2.0
                half_h = self.height() / 2.0
                tx = max(geo.left() + half_w,
                         min(geo.right() - half_w, cursor.x()))
                ty = max(geo.top() + half_h,
                         min(geo.bottom() - half_h, cursor.y() - 90 + half_h))
                self.target = (tx, ty)
        elif self.mode == "wander":
            if self.target is None and ACTIONS.get(self.chain_action or "", {}).get("moves"):
                self._pick_move_target()

        if self.target is not None:
            cx, cy = self.x() + self.width() / 2, self.y() + self.height() / 2
            dx, dy = self.target[0] - cx, self.target[1] - cy
            dist = (dx * dx + dy * dy) ** 0.5
            if dist < 12:
                self.target = None
                self.rest_until = self.t * TICK + random.randint(8000, 18000)
                self._set_dir("down")
            else:
                want, moving = self._steer_or_pick(dx, dy)
                if moving:
                    step = self.cur_speed * TICK / 1000.0
                    room = self._probe_distance(dx, dy)
                    step = max(0.0, min(step, room - 2))
                    nx, cy2 = cx + dx / dist * step, cy + dy / dist * step
                    self.move(int(round(nx - self.width() / 2)), int(round(cy2 - self.height() / 2)))
                    self._clamp_into_work_area()
                    self._set_dir(want[0], want[1], animate=False)
            if random.random() < 0.002 and self.jump_t == 0:
                self.jump_t = 0.5
        target_speed = SPEED if self.target is not None else 0.0
        self.cur_speed += (target_speed - self.cur_speed) * 0.3
        self.update()

    def _pick_move_target(self):
        """在**当前显示器**工作区内随机挑一个目标点。

        注意：target 存的是**窗口中心**坐标，与 tick 里的 cx/cy 口径一致，
        否则窗口会朝目标左上角偏移、最终被顶到屏幕边缘。
        """
        geo = self._work_area()
        half_w = self.width() / 2.0
        half_h = self.height() / 2.0
        min_x = geo.left() + half_w + 24
        max_x = geo.right() - half_w - 24
        min_y = geo.top() + half_h + 24
        max_y = geo.bottom() - half_h - 24
        if max_x <= min_x or max_y <= min_y:
            self.target = None
            return
        self.target = (random.randint(int(min_x), int(max_x)),
                       random.randint(int(min_y), int(max_y)))

    # ---------- 触摸区域 ----------
    def leaveEvent(self, e):
        if self.remind_hover:
            self.remind_hover = False
        super().leaveEvent(e)

    def _zone_at(self, pt):
        left = self.win_mx
        right = self.width() - self.win_mx
        if pt.x() < left or pt.x() > right:
            return "none"
        top = BUBBLE_H + MARGIN
        if pt.y() < top or pt.y() > top + self.cur_h:
            return "none"
        rel = (pt.y() - top) / max(1, self.cur_h)
        if rel < 0.32:
            return "head"
        if rel < 0.55:
            return "face"
        return "body"

    def _role_touch_line(self, kind: str):
        from petcore.pet import outfits as _OF
        from petcore.pet import social as _PS
        return _PS.pick_role_touch_line(_OF.outfit_role(self.current_outfit_id()), kind)

    def _touch_head(self):
        log("[触摸] 摸头")
        self.mark_interact()
        act, clines = self._pick_slot_anim("head_pat", ("shy", "happy_jump"))
        self._play_temp(act, total=3.2, squash=True) if act else self._play_temp("pat", total=1.5)
        self.emit_emotion_particles("heart", count=4)
        self.jump_t = 0.0
        self.app.chat_paused = False
        rline = self._role_touch_line("head_pat")
        self.say(rline if rline else (random.choice(clines) if clines else self.app._pick_line(
            PAT_LINES, "pat", pool_name="PAT_LINES")))
        if hasattr(self.app, "notify_pet_pampered"):
            self.app.notify_pet_pampered(self)

    def _touch_poke(self):
        log("[触摸] 戳脸")
        self.mark_interact()
        self.food_panel.hide()
        self._play_temp("poke", total=1.2)
        self.jump_t = 0.0
        self.app.chat_paused = False
        rline = self._role_touch_line("poke")
        if rline:
            self.say(rline)
        else:
            _pool = self.app._aff_pick("poke") or POKE_LINES
            self.say(self.app._pick_line(_pool, "poke", pool_name="POKE_LINES"))

    def _start_stroke(self):
        log("[触摸] 抚摸")
        self.mark_interact()
        self._play_temp("stroke", total=1.6)
        self.jump_t = 0.0
        now = time.time()
        if now - self._touch_cd >= 1.8:
            self._touch_cd = now
            _pool = self.app._aff_pick("stroke") or STROKE_LINES
        self.say(self.app._pick_line(_pool, "stroke",
                                     pool_name="STROKE_LINES"))

    def _update_stroke(self, e):
        """在鱼身上按住轻微来回移动 = 抚摸（不拖动窗口）。返回 True 表示正在抚摸。"""
        st = self._stroke
        if st is None:
            return False
        if st["active"]:
            self._play_temp("stroke", total=1.6)
            self.update()
            return True
        if self._press_zone != "body":
            return False
        x = e.globalPosition().toPoint().x()
        dx = x - st["last_x"]
        st["last_x"] = x
        if abs(dx) < 1.2:
            return False
        st["travel"] += abs(dx)
        d = 1 if dx > 0 else -1
        if st["dir"] != 0 and d != st["dir"]:
            st["rev"] += 1
            if st["rev"] >= STROKE_REVERSALS and st["travel"] <= STROKE_MAX_TRAVEL:
                st["active"] = True
                self._start_stroke()
                self.update()
                return True
        st["dir"] = d
        return False

    # ---------- 鼠标事件 ----------
    def _in_bubble_area(self, pt):
        """只命中实际绘制的气泡，不把顶部空白或缩放后的下半部算错。"""
        try:
            return bool(self.bubble_text and self.t * TICK / 1000.0 < self.bubble_until
                        and getattr(self, "_speech_rect", QRectF()).contains(QPointF(pt)))
        except Exception:
            return False

    def keyPressEvent(self, e):
        """提醒气泡期间的键盘操作：Enter = 知道了，Esc = 稍后。"""
        try:
            if self.remind_text:
                k = e.key()
                if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._ack_via_keyboard("know")
                    return
                if k == Qt.Key.Key_Escape:
                    self._ack_via_keyboard("snooze")
                    return
        except Exception as ex:
            log("[提醒] 键盘处理失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)
        super().keyPressEvent(e)

    def _ack_via_keyboard(self, which):
        """键盘触发与点按钮完全等价（共用 acknowledge/snooze 逻辑）。"""
        try:
            kind = self.remind_kind
            if not kind:
                return
            if which == "know":
                self.app.acknowledge_reminder(
                    kind, self.remind_todo_id, self.remind_schedule_id,
                    todo_delivery=self.remind_todo_delivery)
            else:
                self.app.snooze_reminder(
                    kind, self.remind_todo_id, self.remind_schedule_id,
                    todo_delivery=self.remind_todo_delivery)
        except Exception as ex:
            log("[提醒] 键盘确认失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def mousePressEvent(self, e):
        # 主动搭话气泡：点一下 → 进聊天页并把这句话带进上下文
        if (e.button() == Qt.MouseButton.LeftButton
                and self._in_bubble_area(e.position().toPoint())):
            try:
                if self.app._on_proactive_clicked():
                    return      # 已处理，不再触发拖拽/戳脸
            except Exception:
                pass
        # 提醒中被拖拽 → 取消回位，以用户拖到的位置为准
        if self.remind_origin is not None and e.button() == Qt.MouseButton.LeftButton:
            self.remind_user_moved = True
            self.cancel_remind_walk()
        # 回应动作播放期间被拖/点 → 打断，取消待回位
        if e.button() == Qt.MouseButton.LeftButton:
            try:
                if hasattr(self.app, "_cancel_pending_return"):
                    self.app._cancel_pending_return()
                    self.remind_user_moved = True
            except Exception:
                pass
        # 提醒气泡按钮优先（点按钮不触发宠物交互）
        if e.button() == Qt.MouseButton.LeftButton and self.remind_text:
            hit = self._hit_remind_button(e.position().toPoint())
            if hit == "know":
                self.app.acknowledge_reminder(self.remind_kind,
                                              self.remind_todo_id,
                                              self.remind_schedule_id,
                                              todo_delivery=self.remind_todo_delivery)
                return
            if hit == "snooze":
                self.app.snooze_reminder(self.remind_kind,
                                         self.remind_todo_id,
                                         self.remind_schedule_id,
                                         todo_delivery=self.remind_todo_delivery)
                return
            if hit == "mute":
                self.app.mute_care_kind(self.remind_kind)
                return
        if e.button() == Qt.MouseButton.LeftButton:
            self.last_press_pos = e.globalPosition().toPoint()
            self.dragging = False
            self.drag_start_pos = e.globalPosition().toPoint()
            self._press_gpos = e.globalPosition().toPoint()
            self.app.chat_paused = True
            # 触摸手势
            self._press_zone = self._zone_at(e.position().toPoint())
            gx = e.globalPosition().toPoint().x()
            self._stroke = {"active": False, "last_x": gx, "dir": 0, "rev": 0, "travel": 0}
            self._register_face_press()

    def _register_face_press(self):
        """脸上快速连点计数（第 3 下起算戳脸；双击也计一次）"""
        now = time.time()
        self._face_clicks = [t for t in self._face_clicks if now - t < 1.2]
        if self._press_zone != "face":
            self._poke_pending = False
            return
        self._face_clicks.append(now)
        self._poke_pending = len(self._face_clicks) >= 3

    def mouseMoveEvent(self, e):
        # 提醒气泡悬停检测（暂停倒计时）
        if self.remind_text:
            try:
                hover = self._hit_remind_button(e.position().toPoint()) is not None
                if not hover:
                    bubble = self._remind_rects()[0]
                    hover = bubble.contains(QPointF(e.position().toPoint()))
                self.remind_hover = bool(hover)
            except Exception:
                self.remind_hover = False
        if e.buttons() & Qt.MouseButton.LeftButton and self.drag_start_pos is not None:
            delta = e.globalPosition().toPoint() - self.drag_start_pos
            # 在身上轻微来回移动 = 抚摸，不拖窗口
            if not self.dragging and self._update_stroke(e):
                return
            if not self.dragging and delta.manhattanLength() > DRAG_THRESHOLD:
                self._begin_action_transition()
                self.dragging = True
                # 被打断：停止连招/转身，切到「被抓起」姿势
                self._interrupt_combo()
                self._turn_interrupt(transition=False)
                self.mark_interact()
                self.action = None
                self.action_t = 0.0
                self._temp_resume_frame = None
                self._squash_pending = False
                # 有「被抓起」素材就播它（循环），没有则保持原样
                if not self._start_frame_anim("drag", transition=False):
                    self._stop_frame_anim(transition=False)
                self.drag_offset = e.globalPosition().toPoint() - QPoint(self.x(), self.y())
                if self._physics_feature_on():
                    # 进入拖拽：用「按下点」算抓取偏移，之后由 tick 里的弹簧平滑追随
                    press = self._press_gpos or self.drag_start_pos or e.globalPosition().toPoint()
                    self._begin_drag_spring(press)
            if self.dragging:
                if self._dragging_physics:
                    self._drag_to(e.globalPosition().toPoint())
                elif self.drag_offset is not None:
                    # 物理已关闭：退回原始硬贴拖动
                    self.move(e.globalPosition().toPoint() - self.drag_offset)
                if abs(delta.x()) > 10:
                    self._set_dir("left" if delta.x() < 0 else "right", 1 if delta.x() < 0 else -1)
                self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if self.dragging:
                self._begin_action_transition()
                self.dragging = False
                self.drag_offset = None
                self.drag_start_pos = None
                self.target = None
                self._turn_interrupt(transition=False)
                self.chain_elapsed = 0.0
                if not self._start_frame_anim(self.chain_action, transition=False):
                    self._stop_frame_anim(transition=False)
                self.rest_until = self.t * TICK + random.randint(6000, 14000)
                # 甩抛：最近 100ms 速度决定初速度；速度太小原地放下
                if self._dragging_physics:
                    thrown = self._release_drag_physics()
                else:
                    self._body_state()
                    thrown = False
                if not thrown:
                    self._set_dir("down", 1)
                    self._maybe_play_edge_peek_anim()
                perch_spoken = False
                if hasattr(self, "_on_perch_manual_drag_end"):
                    perch_spoken = bool(self._on_perch_manual_drag_end())
                if not perch_spoken and random.random() < 0.5:
                    self.say(random.choice(DRAG_LINES))
                self.app.chat_paused = False
                self._stroke = None
                # 位置记忆：松手后 2 秒写盘（甩抛的落点会在物理 tick 里更新，
                # 防抖期间再动会重置计时，最终记的是稳定后的位置）
                self._schedule_pos_save()
                if hasattr(self, "mark_manual_placed"):
                    self.mark_manual_placed(20.0)
                if not thrown and hasattr(self.app, "trigger_pet_social"):
                    self.app.trigger_pet_social(self, manual=True)
            elif self._stroke is not None and self._stroke.get("active"):
                # 抚摸结束
                self._stroke = None
                self.app.chat_paused = False
                self._play_temp("stroke", total=0.7)
            elif self._poke_pending:
                # 脸部快速连点（第 3 下起）→ 戳脸；即使这一下同时被算作双击也优先戳脸
                self._click_timer.stop()
                self._face_clicks = []
                self._poke_pending = False
                self._stroke = None
                self._touch_poke()
            elif time.time() - self._dbl_guard < 0.15:
                # 双击（喂食）的第二下抬起，不再当单击处理
                self._stroke = None
                self.app.chat_paused = False
            else:
                zone = self._press_zone
                self._last_click_zone = zone
                self._stroke = None
                if zone == "head":
                    self._click_timer.stop()
                    self._touch_head()
                else:
                    self._click_timer.start(280)  # 等双击判定；单击则回嘴
            self.last_press_pos = None
            self.drag_start_pos = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._dbl_guard = time.time()
            self._register_face_press()
            if self._poke_pending:
                # 已经是快速连点 → 这次算戳脸，不弹喂食
                return
            log("[触摸] 双击喂食")
            self.food_panel.popup_at(self.x() + self.width() / 2, self.y() + BUBBLE_H)

    def _on_single_click(self):
        """单击：随机一个回应动作（代码变换 + 专属台词），不连续重复，结束时 Q 弹挤压"""
        log("[触摸] 单击")
        self.mark_interact()
        self._interrupt_combo()
        self._turn_interrupt()
        if not self.app.is_enabled("click_response"):
            # 关闭点击回应：只轻轻蹦一下，不播动作和台词
            self.jump_t = 1.0
            self.app.chat_paused = False
            return
        if self._try_belly_click():
            return
        names = [n for n in CLICK_RESPONSES if n != self.last_click_action]
        if not names:
            names = list(CLICK_RESPONSES)
        name = random.choice(names)
        self.last_click_action = name
        spec = CLICK_RESPONSES[name]
        self._play_temp(name, total=spec["duration"], squash=True)
        rline = self._role_touch_line("click")
        self.say(rline if rline else random.choice(spec["lines"]))
        self.app.chat_paused = False

    def on_food(self, food):
        self.food_panel.hide()
        self.jump_t = 0.6
        self.emit_emotion_particles("heart", count=5)
        lines = FOOD_LINES.get(food, ["好吃！"])
        self.say(random.choice(lines))
        # 播对应的吃饭动画（画师原画）
        act = FOOD_ANIM.get(food)
        if act and self._frame_list(act):
            duration = float(ACTIONS.get(act, {}).get("duration", 10.0))
            self._play_temp(act, total=duration)
        self.mark_interact()
        if hasattr(self.app, "notify_pet_fed"):
            self.app.notify_pet_fed(self, food)
        if hasattr(self.app, "notify_pet_pampered"):
            self.app.notify_pet_pampered(self)

    def contextMenuEvent(self, e):
        self.app.build_menu(self).exec(e.globalPos())

    # ---------- 单只宠物的功能 ----------
    def set_mode(self, mode):
        if mode not in VALID_MODES or not self.app.save_pet_changes(self.pet_id, {"mode": mode}):
            return False
        self.mode = mode
        self.target = None
        if mode == "still":
            # 原地待着只用正面：复位朝向，避免残留侧身淡入
            self.dir = "down"
            self.facing = 1
            self.prev_key = None
            self.cross_t = 0.0
            if ACTIONS.get(self.chain_action or "", {}).get("category") == "turn":
                self._start_chain_action("idle_breath")
        self.update()
        return True

    def set_size(self, mult):
        if mult not in SIZE_LEVELS.values():
            return False
        height = self._outfit_height(mult)
        margin_x = int(height * 0.062) + 6
        width = max(p.width() for k, p in self.sprites.items() if k[1] == height) + margin_x * 2
        full_height = height + self._bubble_area_h() + MARGIN * 2 + 10
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        x = max(geo.left(), min(geo.right() - width, self.x()))
        y = max(geo.top(), min(geo.bottom() - full_height, self.y()))
        if not self.app.save_pet_changes(self.pet_id, {"size": mult, "x": x, "y": y}):
            return False
        self._clear_action_transition()
        self.cur_h = height
        self.cross_t = 0.0
        self.prev_key = None
        self.win_mx = margin_x
        self.win_w = width
        self.setFixedSize(width, full_height)
        self.move(x, y)
        self._body_state()
        return True

    def set_position(self, x, y):
        # 坐标可以指向另一块屏，不能在移动前夹回当前屏。
        screen = QApplication.screenAt(QPoint(int(x), int(y))) or self.screen() or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = max(geo.left(), min(geo.right() - self.width(), int(x)))
        y = max(geo.top(), min(geo.bottom() - self.height(), int(y)))
        if not self.app.save_pet_changes(self.pet_id, {"x": x, "y": y}):
            return False
        self.move(x, y)
        self._body_state()
        return True

    def snap_into_screen(self):
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        x = max(geo.left(), min(geo.right() - self.width(), self.x()))
        y = max(geo.top(), min(geo.bottom() - self.height(), self.y()))
        self.move(x, y)
        # 同步物理体，避免下一次物理步进把窗口拉回旧位置
        self._body_state()

    def _apply_passthrough(self, on):
        hwnd = int(self.winId())
        GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x80000, 0x20
        style = ctypes.windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        style = style | WS_EX_LAYERED
        if on:
            style |= WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        ctypes.windll.user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)

    def set_animation_visible(self, visible):
        """只暂停该宠物的高频任务；保留帧进度，不影响应用级提醒调度。"""
        if visible:
            self._paused_for_hidden = False
            if not self.timer.isActive():
                self.timer.start(TICK)
            if self._hidden_pos_save_ms:
                self._pos_save_timer.start(self._hidden_pos_save_ms)
                self._hidden_pos_save_ms = 0
            return

        self._paused_for_hidden = True
        self.timer.stop()
        pending_click = self._click_timer.isActive()
        self._click_timer.stop()
        self.food_panel.hide()
        if self._pos_save_timer.isActive():
            self._hidden_pos_save_ms = max(1, self._pos_save_timer.remainingTime())
            self._pos_save_timer.stop()
        # 隐藏可能让鼠标释放事件丢失：取消手势，不在恢复时继续追鼠标或甩抛。
        had_gesture = (self.dragging or self._dragging_physics
                       or self._stroke is not None or pending_click)
        if had_gesture:
            self.dragging = False
            self._dragging_physics = False
            self.drag_offset = None
            self.drag_start_pos = None
            self.last_press_pos = None
            self._press_gpos = None
            self._press_zone = None
            self._stroke = None
            self._poke_pending = False
            self.tracker.clear()
            self.body.place(float(self.x()), float(self.y()))
            if self._frame_action == "drag":
                self._stop_frame_anim()
                self.chain_elapsed = 0.0
            self._schedule_pos_save()
            # 聊天窗口或另一只仍在交互时，不能解除它们的移动锁。
            chat = getattr(self.app, "chat_window", None)
            chat_open = chat is not None and chat.isVisible()
            other_gesture = any(
                pet is not self and (pet.dragging or pet._stroke is not None)
                for pet in getattr(self.app, "pets", []))
            if not chat_open and not other_gesture:
                self.app.chat_paused = False
        self.remind_hover = False

    def hideEvent(self, e):
        """隐藏时停止 tick 和帧推进；旧 pause_when_hidden 配置不再影响它。"""
        super().hideEvent(e)
        self.set_animation_visible(False)

    def showEvent(self, e):
        super().showEvent(e)
        self.app.apply_capture_exclude(self)
        self.set_animation_visible(True)
