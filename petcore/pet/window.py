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
from petcore.pet import input_events, physics_bridge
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
from petcore.pet.frame_turn import PetFrameTurnController
from petcore.pet.renderer import PetRenderer
from petcore.todo.remind_bubble import PetRemindBubbleMixin


class PetWindow(PetRemindBubbleMixin, ActionPlayback, ActionScheduler, PetInteractionMixin, QWidget):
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

        self._renderer = PetRenderer(self)
        self._frame_turn = PetFrameTurnController(self)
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
        self.proactive_unread_count = 0
        self.proactive_unread_preview = ""
        self._unread_badge_rect = None
        # 短回话锁：到点之前其他来源不许覆盖气泡（提醒确认用）
        self._short_line_lock_until = 0.0
        # 回位期间禁止转身台词，避免盖掉短回话
        self._suppress_turn_lines = False

    def mark_proactive_unread(self, preview: str = ""):
        from petcore.pet.unread_badge import mark_proactive_unread as _mark
        _mark(self, preview)

    def clear_proactive_unread(self):
        from petcore.pet.unread_badge import clear_proactive_unread as _clear
        _clear(self)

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
        return physics_bridge._physics_cfg(self)

    def _screen_rects(self):
        return physics_bridge._screen_rects(self)

    def _body_state(self):
        return physics_bridge._body_state(self)

    def _schedule_pos_save(self):
        return physics_bridge._schedule_pos_save(self)

    def _flush_pet_pos(self):
        return physics_bridge._flush_pet_pos(self)

    def _apply_body(self):
        return physics_bridge._apply_body(self)

    def _physics_feature_on(self):
        return physics_bridge._physics_feature_on(self)

    def _begin_drag_spring(self, press_gpos):
        return physics_bridge._begin_drag_spring(self, press_gpos)

    def _drag_to(self, gpos):
        return physics_bridge._drag_to(self, gpos)

    def _step_drag(self, dt):
        return physics_bridge._step_drag(self, dt)

    def _release_drag_physics(self):
        return physics_bridge._release_drag_physics(self)

    def _step_physics(self, dt):
        return physics_bridge._step_physics(self, dt)

    def _trigger_smash_spin(self):
        return physics_bridge._trigger_smash_spin(self)

    def _step_smash_spin(self):
        return physics_bridge._step_smash_spin(self)

    def _resolve_pet_collisions(self):
        return physics_bridge._resolve_pet_collisions(self)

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
            self.update()
            return
        if self.perch_enabled():
            if getattr(self, "_perch_manual_hold_rect", None) is None or self.mode == "wander":
                self.target = None
                self.cur_speed = 0.0
                self.update()
                return
        if (self.mode == "wander"
                and hasattr(self.app, "screen_avoid_enabled")
                and self.app.screen_avoid_enabled()):
            self.target = None
            self.cur_speed = 0.0
            self.update()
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
        return input_events.leaveEvent(self, e)

    def _zone_at(self, pt):
        return input_events._zone_at(self, pt)

    def _role_touch_line(self, kind):
        return input_events._role_touch_line(self, kind)

    def _touch_head(self):
        return input_events._touch_head(self)

    def _touch_poke(self):
        return input_events._touch_poke(self)

    def _start_stroke(self):
        return input_events._start_stroke(self)

    def _update_stroke(self, e):
        return input_events._update_stroke(self, e)

    def _in_bubble_area(self, pt):
        return input_events._in_bubble_area(self, pt)

    def _hit_unread_badge(self, pt):
        return input_events._hit_unread_badge(self, pt)

    def keyPressEvent(self, e):
        return input_events.keyPressEvent(self, e)

    def _ack_via_keyboard(self, which):
        return input_events._ack_via_keyboard(self, which)

    def mousePressEvent(self, e):
        return input_events.mousePressEvent(self, e)

    def _register_face_press(self):
        return input_events._register_face_press(self)

    def mouseMoveEvent(self, e):
        return input_events.mouseMoveEvent(self, e)

    def mouseReleaseEvent(self, e):
        return input_events.mouseReleaseEvent(self, e)

    def mouseDoubleClickEvent(self, e):
        return input_events.mouseDoubleClickEvent(self, e)

    def _on_single_click(self):
        return input_events._on_single_click(self)

    def on_food(self, food):
        return input_events.on_food(self, food)

    def contextMenuEvent(self, e):
        return input_events.contextMenuEvent(self, e)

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
        else:
            from petcore.pet.perch_still import restore_still_perch_opacity
            restore_still_perch_opacity(self)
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

    # ---------- 渲染与帧/转向组合委托 ----------
    def paintEvent(self, e): return self._renderer.paint_event(e)
    def _bubble_scale(self): return self._renderer.bubble_scale()
    def _bubble_area_h(self): return self._renderer.bubble_area_h()
    def apply_bubble_scale(self): return self._renderer.apply_bubble_scale()
    def _sprite_key(self): return self._renderer.sprite_key()
    def _begin_action_transition(self): return self._renderer.begin_action_transition()
    def _clear_action_transition(self): return self._renderer.clear_action_transition()
    def _step_action_transition(self, dt): return self._renderer.step_action_transition(dt)

    def _frame_anim_on(self): return self._frame_turn.frame_anim_on()
    def _frame_list(self, action): return self._frame_turn.frame_list(action)
    def _start_frame_anim(self, action, start_index=0, transition=True): return self._frame_turn.start_frame_anim(action, start_index=start_index, transition=transition)
    def _stop_frame_anim(self, transition=True): return self._frame_turn.stop_frame_anim(transition=transition)
    def _step_frame_anim(self, dt): return self._frame_turn.step_frame_anim(dt)
    def _frame_anim_active(self): return self._frame_turn.frame_anim_active()
    def _action_strength(self): return self._frame_turn.action_strength()
    def _start_turn(self, target_dir, target_facing=None, line_chance=None): return self._frame_turn.start_turn(target_dir, target_facing=target_facing, line_chance=line_chance)
    def _step_turn(self, dt): return self._frame_turn.step_turn(dt)
    def _turn_interrupt(self, transition=True): return self._frame_turn.turn_interrupt(transition=transition)
    def _turn_frame_active(self): return self._frame_turn.turn_frame_active()
    _facing_of_dir = staticmethod(PetFrameTurnController.facing_of_dir)
    def _set_dir(self, d, facing=None, animate=True): return self._frame_turn.set_dir(d, facing=facing, animate=animate)
