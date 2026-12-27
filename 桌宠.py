# -*- coding: utf-8 -*-
"""
大肥鱼桌宠 —— 三视图透明桌宠 + DeepSeek AI 对话
左键单击：弹出功能列表（🗨️图标）→ 点击🗨️弹出聊天框
聊天时只禁用移动，呼吸/摇摆/小动作正常
"""
import base64
import copy
import ctypes
import datetime
import html
import io
import logging
import psutil
import json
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
from logging.handlers import RotatingFileHandler

import requests

from petcore.pet import physics as PHYS
from petcore.pet.physics import (SpringFollower, VelocityTracker, PhysicsBody, WobbleSpring,
                     step_body, screen_at, sanitize_physics, DEFAULT_PHYSICS)
from PySide6.QtCore import (Qt, QTimer, QPoint, QPointF, QRect, QRectF, QThread, Signal,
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

# ===== 常量 / 配置 / 工具（已拆分到 petcore.consts）=====
from petcore import consts as _consts  # noqa: E402
from petcore.consts import log  # noqa: E402
from petcore.app.context import build_app_context  # noqa: E402

# 看看屏幕增强模块（场景分类 / OCR / 预处理 / 看屏记忆 / 视觉模型排序）
from petcore.vision import screen_vision as SV  # noqa: E402
from weather_cn import weather_cn, weather_tip  # noqa: E402
from petcore.voice import tts as VOICE  # noqa: E402
VOICE.log = log          # 让 pet_voice 的日志写进本程序的 error.log
from petcore.proactive import engine as PRO  # noqa: E402  主动搭话
from petcore.proactive import screen as PS  # noqa: E402  主动看屏（纯逻辑）
from petcore.proactive.care import CareState      # noqa: E402  主动关心引擎
from petcore.source_launcher import desktop_launch_command, update_autostart  # noqa: E402
from petcore.vision.ocr_service import OcrService  # noqa: E402  独立 Tkinter 取字
from petcore.island import IslandController  # noqa: E402  同进程信息岛
from petcore.weather_service import WeatherService, summary as weather_summary
from petcore.app.state import AppState
from petcore.todo import events as TE
from petcore.memory import diary as DIARY  # noqa: E402  按天沉淀的日记摘要（纯文件 IO）
from petcore.todo.commands import TodoCommands
from petcore.todo.reminder_status import ReminderStatusReader
from petcore.chat.history import ChatHistoryFiles
from petcore.config.transactions import ConfigTransactions
from petcore.balance_coordinator import BalanceCoordinator
from petcore.voice.coordinator import VoiceCoordinator

from petcore.consts import (LOG, APP_DIR, BUNDLE_DIR, SPRITE_DIR,   # noqa: F401
                            CONFIG_PATH, CHAT_PATH, MEMORY_PATH, LOG_PATH,
                            DATA_DIR, DATA_STATE_DIR, DATA_CHAT_DIR,
                            DATA_VOICE_DIR, DATA_MEMORY_DIR, DATA_PERSONA_DIR,
                            DATA_LOGS_DIR, DATA_VISION_DIR,
                            CHAT_IMG_DIR, VOICE_CACHE_DIR, VISION_OUT_DIR,
                            _FRAME_CACHE, _CHAT_THEME, _CHAT_CODE_RE,
                            _LENGTH_LINE_RE, _RECT, _LOG_READY,
                            _coerce_pet, _default_features,
                            _default_pet, _default_remind_extras,
                            _default_reminders, _default_usage,
                            _excepthook, _html_escape_text, _is_number,
                            _merge_remind_extras, _migrate_legacy_features,
                            _setup_logging, _thread_excepthook, _valid_hhmm,
                            _user_data_dir, _extract_bundled_sprites,
                            CARE_KINDS, CARE_STATE_NAME, DEFAULT_REMINDS_MIN,
                            DEFAULT_REMIND_MIN_BY_KIND, FESTIVAL_WINDOW_DEFAULT,
                            PARTICLE_MAX, PET_HIDDEN, PET_STATE_TEXT,
                            PROACTIVE_CHECK_SEC, SEASONAL_ASSETS,
                            SEASONAL_EFFECTS, TEST_MODE, load_config_safe,
                            mask_secrets, is_default_vision_system)


# ===== 宠物窗口（已拆分到 petcore.pet_window）=====
from petcore.pet.window import PetWindow, FoodPanel   # noqa: F401


# 保留原入口，网络线程与错误解释独立于主控制器。
from petcore.balance_worker import BalanceWorker, _safe_float  # noqa: F401
from petcore.api_errors import http_error_message as _http_error_message


class SeasonalEffect:
    """时节特效：纯代码绘制（粒子 + 叠加图形），不依赖图片素材。

    想换成图片素材时，把 SEASONAL_ASSETS[name] 指向 png 即可，
    `_pix` 会优先用图片，否则走代码绘制分支。
    """

    def __init__(self, name, rect, scale=1.0):
        self.name = name
        self.rect = rect
        self.scale = max(0.6, min(2.0, float(scale)))
        self.t = 0.0
        self.duration = float(SEASONAL_EFFECTS.get(name, {}).get("duration", 6.0))
        self.dead = False
        self.particles = []
        self.flashes = []
        self._pix = None
        path = SEASONAL_ASSETS.get(name)
        if path:
            try:
                pix = QPixmap(path)
                if not pix.isNull():
                    self._pix = pix
            except Exception:
                self._pix = None
        self._spawn_all()

    # ---------- 素材接口 ----------
    @property
    def uses_image(self):
        return self._pix is not None

    # ---------- 粒子生成 ----------
    def _rnd(self, a, b):
        return a + (b - a) * random.random()

    def _spawn_all(self):
        w, h = self.rect[2], self.rect[3]
        name = self.name
        if "fireworks" in name:
            # 闪光点：宠物两侧上空（避开头顶正中，别挡脸）
            m = 90
            spots = []
            for _ in range(8):
                side = 1 if random.random() < 0.5 else -1
                cx = w / 2 + side * self._rnd(w * 0.18, w * 0.40)
                spots.append((self._rnd(0.3, 1.6),
                              max(m + 8, min(w - m - 8, cx)),
                              self._rnd(m + 8, m + 130)))
            self.flashes = spots
            return
        if name in ("snow",):
            count = int(PARTICLE_MAX * 0.9)
            for _ in range(count):
                self.particles.append({
                    "x": self._rnd(0, w), "y": self._rnd(0, h),
                    "vx": self._rnd(-12, 12), "vy": self._rnd(26, 64),
                    "r": self._rnd(1.4, 3.2) * self.scale, "phase": self._rnd(0, 6.28),
                })
            return
        if name in ("leaves",):
            count = int(PARTICLE_MAX * 0.7)
            for _ in range(count):
                self.particles.append({
                    "x": self._rnd(0, w), "y": self._rnd(0, h),
                    "vx": self._rnd(-24, 24), "vy": self._rnd(38, 80),
                    "r": self._rnd(4, 9) * self.scale, "phase": self._rnd(0, 6.28),
                    "spin": self._rnd(-2.2, 2.2),
                    "hue": random.choice([28, 34, 18, 42]),
                })
            return
        if name in ("petals",):
            count = int(PARTICLE_MAX * 0.8)
            for _ in range(count):
                self.particles.append({
                    "x": self._rnd(0, w), "y": self._rnd(0, h),
                    "vx": self._rnd(-16, 16), "vy": self._rnd(30, 70),
                    "r": self._rnd(3, 7) * self.scale, "phase": self._rnd(0, 6.28),
                    "spin": self._rnd(-3.0, 3.0),
                    "tint": random.choice([(255, 190, 210), (255, 214, 226), (255, 170, 196)]),
                })
            return
        # moon / pumpkin 是叠加图形，不需要粒子

    # ---------- 推进 ----------
    def step(self, dt):
        self.t += dt
        if self.t >= self.duration:
            self.dead = True
            return
        w, h = self.rect[2], self.rect[3]
        for p in self.particles:
            p["x"] += (p["vx"] + math.sin(self.t * 1.6 + p["phase"]) * 14) * dt
            p["y"] += p["vy"] * dt
            if p.get("spin"):
                p["phase"] += p["spin"] * dt
            if p["y"] > h + 20:
                p["y"] = -20
                p["x"] = self._rnd(0, w)
            if p["x"] < -20:
                p["x"] = w + 10
            elif p["x"] > w + 20:
                p["x"] = -10
        # 烟花：定时补充爆点
        if "fireworks" in self.name and random.random() < 1.8 * dt:
            self.flashes.append((0.0, self._rnd(w * 0.1, w * 0.9),
                                 self._rnd(h * 0.1, h * 0.55)))
        if self.flashes:
            nxt = []
            for f in self.flashes:
                tt = f[0] + dt
                if tt < 1.4:
                    nxt.append((tt, f[1], f[2]))
            self.flashes = nxt

    # ---------- 绘制 ----------
    def paint(self, painter):
        """在 painter 上绘制当前帧（坐标相对特效矩形左上角）。"""
        if self.dead:
            return
        w, h = self.rect[2], self.rect[3]
        fade = 1.0
        remain = self.duration - self.t
        if remain < 1.0:
            fade = max(0.0, remain)
        if self._pix is not None:
            painter.save()
            painter.setOpacity(fade)
            painter.drawPixmap(QRectF(0, 0, w, h), self._pix,
                               QRectF(0, 0, self._pix.width(), self._pix.height()))
            painter.restore()
            return
        if "fireworks" in self.name:
            self._paint_fireworks(painter, w, h, fade)
        elif self.name == "snow":
            self._paint_snow(painter, fade)
        elif self.name == "leaves":
            self._paint_leaves(painter, fade)
        elif self.name == "petals":
            self._paint_petals(painter, fade)
        elif self.name == "moon":
            self._paint_moon(painter, w, h, fade)
        elif self.name == "pumpkin":
            self._paint_pumpkin(painter, w, h, fade)

    def _paint_fireworks(self, p, w, h, fade):
        p.save()
        for t0, cx, cy in self.flashes:
            life = 1.0 - min(1.0, t0 / 1.6)
            if life <= 0:
                continue
            radius = 20 + 110 * (1.0 - life)
            rays = 24
            # 中心闪光
            core = QRadialGradient(QPointF(cx, cy), radius * 0.45)
            core.setColorAt(0.0, QColor(255, 255, 230, int(150 * life * fade)))
            core.setColorAt(1.0, QColor(255, 220, 150, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(core)
            p.drawEllipse(QPointF(cx, cy), radius * 0.45, radius * 0.45)
            palette = [(255, 90, 90), (255, 200, 60), (120, 255, 160),
                       (110, 190, 255), (255, 140, 220), (255, 255, 200)]
            base_col = palette[(int(t0 * 10) + int(cx)) % len(palette)]
            for i in range(rays):
                ang = i * 2 * math.pi / rays + t0
                rr = radius * (0.6 + 0.4 * ((i * 37) % 10) / 10.0)
                x0 = cx + math.cos(ang) * rr * 0.45
                y0 = cy + math.sin(ang) * rr * 0.45
                x1 = cx + math.cos(ang) * rr
                y1 = cy + math.sin(ang) * rr
                col = QColor(base_col[0], base_col[1], base_col[2])
                col.setAlpha(int(255 * life * fade))
                p.setPen(QPen(col, 3.0))
                p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
                # 火花头
                tip = QColor(255, 255, 235, int(255 * life * fade))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tip)
                p.drawEllipse(QPointF(x1, y1), 2.6, 2.6)
        p.restore()

    def _paint_snow(self, p, fade):
        p.save()
        for pt in self.particles:
            r = pt["r"] * 1.7
            p.setPen(QPen(QColor(180, 205, 235, int(150 * fade)), 1.0))
            p.setBrush(QColor(255, 255, 255, int(240 * fade)))
            p.drawEllipse(QPointF(pt["x"], pt["y"]), r, r)
        p.restore()

    def _paint_leaves(self, p, fade):
        p.save()
        for pt in self.particles:
            col = QColor.fromHsv(pt["hue"], 235, 225, int(245 * fade))
            p.setPen(QPen(QColor(120, 70, 20, int(90 * fade)), 1.0))
            p.setBrush(col)
            r = pt["r"] * 1.8
            p.save()
            p.translate(pt["x"], pt["y"])
            p.rotate(math.degrees(pt["phase"]))
            p.drawEllipse(QRectF(-r, -r * 0.55, r * 2, r * 1.1))
            p.restore()
        p.restore()

    def _paint_petals(self, p, fade):
        p.save()
        for pt in self.particles:
            r, g, b = pt["tint"]
            col = QColor(r, g, b, int(245 * fade))
            p.setPen(QPen(QColor(230, 120, 160, int(110 * fade)), 1.0))
            p.setBrush(col)
            rr = pt["r"] * 1.8
            p.save()
            p.translate(pt["x"], pt["y"])
            p.rotate(math.degrees(pt["phase"]))
            p.drawEllipse(QRectF(-rr, -rr * 0.62, rr * 2, rr * 1.24))
            p.restore()
        p.restore()

    def _paint_moon(self, p, w, h, fade):
        p.save()
        # 矩形=窗口+90px 边距 → 窗口内区域是 (90,90)-(w-90,h-90)
        m = 90
        cx, cy = w - m - 22 * self.scale, m + 18 * self.scale
        r = 40 * self.scale
        glow = QRadialGradient(QPointF(cx, cy), r * 2.2)
        glow.setColorAt(0.0, QColor(255, 246, 200, int(90 * fade)))
        glow.setColorAt(0.45, QColor(255, 240, 180, int(36 * fade)))
        glow.setColorAt(1.0, QColor(255, 240, 180, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), r * 2.2, r * 2.2)
        p.setBrush(QColor(255, 249, 214, int(245 * fade)))
        p.drawEllipse(QPointF(cx, cy), r, r)
        # 暗部（环形山）
        p.setBrush(QColor(240, 232, 190, int(160 * fade)))
        p.drawEllipse(QPointF(cx - r * 0.28, cy - r * 0.18), r * 0.18, r * 0.14)
        p.drawEllipse(QPointF(cx + r * 0.3, cy + r * 0.22), r * 0.12, r * 0.1)
        p.restore()

    def _paint_pumpkin(self, p, w, h, fade):
        p.save()
        m = 90
        cx, cy = m + 40 * self.scale, h - m - 24 * self.scale
        r = 36 * self.scale
        p.setPen(Qt.PenStyle.NoPen)
        # 灯笼光晕
        glow = QRadialGradient(QPointF(cx, cy), r * 3.0)
        glow.setColorAt(0.0, QColor(255, 170, 60, int(90 * fade)))
        glow.setColorAt(1.0, QColor(255, 170, 60, 0))
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), r * 3.0, r * 3.0)
        # 南瓜身体
        p.setBrush(QColor(232, 126, 34, int(240 * fade)))
        p.drawEllipse(QPointF(cx, cy), r, r * 0.82)
        p.setBrush(QColor(246, 150, 52, int(240 * fade)))
        p.drawEllipse(QPointF(cx, cy), r * 0.72, r * 0.8)
        # 眼睛与嘴
        p.setBrush(QColor(40, 24, 8, int(240 * fade)))
        p.drawPolygon(QPolygonF([QPointF(cx - r * 0.45, cy - r * 0.28),
                                 QPointF(cx - r * 0.12, cy - r * 0.30),
                                 QPointF(cx - r * 0.28, cy - r * 0.02)]))
        p.drawPolygon(QPolygonF([QPointF(cx + r * 0.45, cy - r * 0.28),
                                 QPointF(cx + r * 0.12, cy - r * 0.30),
                                 QPointF(cx + r * 0.28, cy - r * 0.02)]))
        p.drawPolygon(QPolygonF([QPointF(cx - r * 0.42, cy + r * 0.20),
                                 QPointF(cx - r * 0.14, cy + r * 0.34),
                                 QPointF(cx + r * 0.14, cy + r * 0.20),
                                 QPointF(cx + r * 0.42, cy + r * 0.34),
                                 QPointF(cx + r * 0.14, cy + r * 0.50),
                                 QPointF(cx - r * 0.14, cy + r * 0.50)]))
        p.restore()


# ===== 聊天（已拆分到 petcore.chat）=====
from petcore.chat import (MemoryStore, ChatWorker, SummaryWorker,   # noqa: F401
                          ChatBubble, ChatWindow, MemoryDialog)

# ===== 设置窗口（已拆分到 petcore.settings）=====
from petcore.settings import SettingsWindow   # noqa: F401


from petcore.proactive.app_proactive import ProactiveDomain
from petcore.todo.app_reminders import ReminderDomain
from petcore.vision.app_vision import VisionDomain
from petcore.proactive.screen_watch import ScreenWatchDomain
from petcore.app.self_reflect import SelfDomain
from petcore.app.dream import DreamDomain
from petcore.app.seasonal import SeasonalDomain
from petcore.app.controls import ControlsDomain

from petcore.app.actions import AppActionDomain

class PetApp(AppActionDomain, ProactiveDomain, ReminderDomain, VisionDomain,
             ScreenWatchDomain, SelfDomain, DreamDomain, SeasonalDomain,
             ControlsDomain, QObject):
    # 宠物显示状态变化（pet_id, state, reason）——设置窗口监听后刷新列表
    pet_state_changed = Signal(str, str, str)
    reminder_state_changed = Signal()

    # 看看屏幕 → 聊天窗口（跨线程安全：worker 线程只 emit）
    look_to_chat = Signal(str, str, str)
    _look_event = Signal(object)

    # 天气查询结果回主线程（worker 线程只 emit）
    weather_done = Signal(str, int)

    # 主动搭话：模型返回结果回主线程（line, 是否回来打招呼）
    pro_active_say = Signal(str, bool)
    """全局唯一的东西：配置、托盘、菜单、聊天、记忆、提醒、节日、截屏守卫、
    用量。持有 1~N 个 PetWindow。"""

    def __init__(self):
        self.ctx = build_app_context(overrides={
            "PetWindow": PetWindow, "ChatWindow": ChatWindow,
            "SettingsWindow": SettingsWindow, "MemoryDialog": MemoryDialog,
            "SeasonalEffect": SeasonalEffect,
            "PRO": PRO, "PS": PS, "SV": SV, "TE": TE, "P": PRO,
            "log": log, "time": time, "TEST_MODE": TEST_MODE,
            "APP_DIR": APP_DIR, "BUNDLE_DIR": BUNDLE_DIR,
            "CONFIG_PATH": CONFIG_PATH, "CHAT_PATH": CHAT_PATH,
            "DATA_STATE_DIR": DATA_STATE_DIR,
        })
        self._app_runtime = self.ctx
        self.cfg, migrated = load_config_safe()
        super().__init__()
        self._init_services()
        self._init_state_domains()
        self._init_screen_memory()
        self._init_migrations()
        self._init_look_signals()
        self._init_voice_player()
        self._init_proactive_state()
        self._init_misc_state()
        self._init_pets(migrated)
        self._init_timers()
        self._init_tray_and_services()
        self._init_island()

    def _init_services(self):
        """持有状态与协作对象（todo / 提醒状态 / 聊天历史 / 配置事务 / 余额 / 语音）。"""
        self.state = AppState(self)
        self._todo_commands = TodoCommands(self)
        self._reminder_status_reader = ReminderStatusReader(self)
        self._chat_history_files = ChatHistoryFiles(CHAT_PATH)
        self._config_transactions = ConfigTransactions(self, CONFIG_PATH)
        self._balance_coordinator = BalanceCoordinator(
            self, lambda *args, **kwargs: BalanceWorker(*args, **kwargs))
        self._voice_coordinator = VoiceCoordinator(self, lambda: VOICE, APP_DIR)
        if not TEST_MODE:
            try:
                QTimer.singleShot(2000, self._voice_coordinator.ensure_voice_service_async)
                QTimer.singleShot(5000, self._bg_prune_voice_cache)
                QTimer.singleShot(12000, self._check_daily_ritual)
                QTimer.singleShot(60000, self._log_runtime_baseline)
                self._ritual_timer = QTimer(self)
                self._ritual_timer.setInterval(600000)
                self._ritual_timer.timeout.connect(self._check_daily_ritual)
                self._ritual_timer.start()
            except Exception:
                pass
        # 城市定位改为设置页按需触发，保留缓存属性兼容旧调用
        self._located_city = None

    def _log_runtime_baseline(self):
        """启动 60 秒后打印一次性能基线日志（RSS / OCR 就绪 / 语音开关）。"""
        try:
            from petcore import health_check as _HC
            rss = _HC.collect_runtime_rss_mb()
            ocr = getattr(self, "_ocr_service", None)
            ocr_ready = bool(getattr(ocr, "ready", False))
            voice_enabled = bool((self.cfg.get("voice") or {}).get("enabled"))
            log("[性能基线] RSS=%.1fMB ocr_ready=%s voice_enabled=%s"
                % (rss, ocr_ready, voice_enabled))
        except Exception:
            pass

    def _bg_prune_voice_cache(self):
        """启动 5 秒后后台低优先级瘦身过期/超限聊天语音缓存（不删最近文件）。"""
        def _job():
            try:
                from petcore import consts as _C, health_check as _HC
                r = _HC.prune_voice_cache(os.path.join(_C.DATA_VOICE_DIR, "cache"))
                if r.get("removed"):
                    log("[维护] 语音缓存自动瘦身：删除 %d 个旧文件，释放 %.1f MB"
                        % (r["removed"], r["freed_bytes"] / 1048576.0))
                rc = _HC.prune_cover_cache(
                    os.path.join(_C.DATA_VOICE_DIR, "cover"),
                    max_mb=500.0, max_age_days=30)
                if rc.get("removed"):
                    log("[维护] 翻唱缓存自动瘦身：删除 %d 个旧文件，释放 %.1f MB"
                        % (rc["removed"], rc["freed_bytes"] / 1048576.0))
            except Exception:
                pass
        threading.Thread(target=_job, daemon=True, name="voice-cache-prune").start()

    def _init_state_domains(self):
        """旧信号转成分领域只读快照。"""
        self.reminder_state_changed.connect(self._publish_reminder_domains)
        self.pet_state_changed.connect(self._publish_pet_state)
        self.pets = []

    def _init_screen_memory(self):
        """看屏记忆（放用户数据目录，不放项目目录）+ OCR 后台预热。"""
        # 看屏记忆（放用户数据目录，不放项目目录）
        try:
            self._screen_memory = SV.ScreenMemory(
                os.path.join(DATA_STATE_DIR, "screen_memory.json"), keep=3)
        except Exception as ex:
            log("[看看屏幕] 初始化 ScreenMemory 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            self._screen_memory = None
        # OCR 默认按需懒加载：仅当配置显式开启 ocr_warmup_on_boot 才启动预热
        try:
            warm = bool((self.cfg.get("vision") or {}).get("ocr_warmup_on_boot", False))
            if warm:
                if SV.ocr_available():
                    SV.warmup_ocr(blocking=False)
                    log("[看看屏幕] OCR 后台预热已启动")
                else:
                    log("[看看屏幕] 未安装 rapidocr，OCR 已跳过（功能照常）")
            else:
                log("[看看屏幕] OCR 按需懒加载（首次看屏自动预热）")
        except Exception as ex:
            log("[看看屏幕] OCR 预热失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _init_migrations(self):
        """旧配置迁移 + 清除过期的默认规则副本。"""
        # 旧配置迁移（一次性写入 chat_base / chat_model，运行时不再回落）
        try:
            self._migrate_chat_cfg()
        except Exception as ex:
            log("[聊天] 迁移失败: %s: %s" % (type(ex).__name__, ex), logging.WARNING)
        # 清除过期的默认规则副本（默认规则变化时自动跟随新版）
        try:
            self._purge_default_vision_system()
        except Exception as ex:
            log("[视觉] 清除默认规则副本失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _init_look_signals(self):
        """看看屏幕结果回主线程写聊天（worker 线程只 emit）。"""
        self.look_to_chat.connect(self._on_look_to_chat)
        self._look_event.connect(self._on_look_event)
        self._look_request = None
        self._look_serial = 0
        self._look_status = ""
        self.weather_done.connect(self._on_weather_done)
        self.pro_active_say.connect(self._on_proactive_say)

    def _init_voice_player(self):
        """语音播放器（外部 RVC 服务，未启用时不请求）+ 后端自检。"""
        try:
            self._voice_player = VOICE.VoicePlayer(self.voice_cfg)
            # 启动自检：QtMultimedia 是否可用、找到哪些后端插件
            # （打包漏收 multimedia 插件时，这里会明确告警，便于排查静默无声）
            try:
                _ok, _desc = VOICE.VoicePlayer.backend_info()
                log("[语音] QtMultimedia %s: %s"
                    % ("可用" if _ok else "不可用", _desc),
                    logging.INFO if _ok else logging.WARNING)
            except Exception as _iex:
                log("[语音] 后端自检异常: %s: %s"
                    % (type(_iex).__name__, _iex), logging.WARNING)
        except Exception as ex:
            log("[语音] 初始化失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            self._voice_player = None

    def _init_proactive_state(self):
        """主动搭话 + 主动关心引擎 + 提醒节流状态。"""
        self.main_pet = None
        self.chat_window = None
        self.memory_dialog = None
        # 全局键盘拦截：提醒气泡期间 Enter/Esc 优先给「知道了 / 稍后」
        self._key_filter_installed = False
        self._install_remind_key_filter()
        self._chat_paused = False
        self._capture_hidden = False
        # ---- 主动搭话 ----
        self._pro_tracker = PRO.StateTracker()
        self._pro_inside = False
        self._pro_pending = None
        self._pro_last_info = {}
        self._pro_req_id = 0
        try:
            self._pro_state = PRO.RuntimeState(
                os.path.join(DATA_STATE_DIR, "proactive_state.json"))
        except Exception as ex:
            log("[主动] 初始化状态失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            self._pro_state = PRO.RuntimeState(
                os.path.join(DATA_STATE_DIR, "_pro_tmp.json"))
        # 主动关心引擎（阶段①：冷却/上限/优先级/互斥）
        try:
            self._care = CareState(
                os.path.join(DATA_STATE_DIR, CARE_STATE_NAME), CARE_KINDS)
            self._care.mark_started()
        except Exception as ex:
            log("[关心] 初始化引擎失败: %s: %s"
                % (type(ex).__name__, ex), logging.ERROR)
            self._care = None
        # 忽略检测用的「上一条关心」状态（默认已处理，避免误判）
        self._care_last_kind = None
        self._care_last_ts = 0.0
        self._care_last_acked = True
        self._proc_last_name = ""
        self._proc_since = time.time()
        self._last_festival_hour = None
        self._proc_name_cache = {}
        self._last_pick = {}
        self._rem_next = {}
        self._remind_pending = None
        self._remind_firing = False
        self._remind_spacing_pet = None
        self._remind_gap_until = 0.0

    def _init_misc_state(self):
        """余额 / 工作态 / 特效 / 托盘图标 / 记忆 / 睡眠整合 / 日记。"""
        self.balance_workers = []      # 同时查询多个服务商
        self._balance_results = {}     # provider -> (ok, amount/meta/err)
        self._balance_pending = 0
        self.settings_window = None
        self._work_state = "idle"
        self._work_hold_timer = QTimer()
        self._work_hold_timer.setSingleShot(True)
        self._work_hold_timer.timeout.connect(self._work_hold_timeout)
        self._fx_last_auto = None
        self._fx_last_auto_time = 0.0
        self.tray = None
        self.icon = QIcon(os.path.join(SPRITE_DIR, "icon.png"))
        self.memory = MemoryStore(MEMORY_PATH)
        # 睡眠整合：启动周期性检查（内部自带开关判断，关闭时不做事）
        self._dream_worker = None
        self._dream_timer = None
        self._dream_last_ts = 0.0
        try:
            QTimer.singleShot(60000, self.start_dream_timer)
        except Exception:
            pass

        # 日记（自动写）：启动补写昨天，跨天写当天；清理每天最多一次。
        # 失败只记日志，不影响启动
        try:
            self._diary = DIARY.Diary(APP_DIR)
        except Exception as _dex:
            log("[日记] 初始化失败（功能关闭）: %s: %s"
                % (type(_dex).__name__, _dex))
            self._diary = None
        self._diary_day = datetime.date.today()
        self._diary_cleanup_day = None
        self._diary_boot = True
        self._diary_timer = QTimer()
        self._diary_timer.timeout.connect(self._diary_tick)
        self._diary_timer.start(30 * 60 * 1000)          # 半小时看一次日期是否变了
        QTimer.singleShot(4000, self._diary_tick)        # 启动补写（挪后 4s，不拖慢启动）

    def _init_pets(self, migrated):
        """配置迁移落盘 + 创建全部宠物窗口 + 选主宠。"""
        if migrated:
            self.save_cfg()

        # 宠物
        for pet_cfg in self.cfg["pets"]:
            w = PetWindow(self, pet_cfg)
            self.pets.append(w)
        self.main_pet = self.get_pet("main") or self.pets[0]
        if len(self.pets) > 1 and hasattr(self, "deoverlap_initial_pets"):
            self.deoverlap_initial_pets()
        if hasattr(self, "_sync_avoid_watcher"):
            self._sync_avoid_watcher()

    def _init_timers(self):
        """提醒 / 主动搭话 / 主动看屏 / 自省 / 节日 / 截屏 / 特效 七组定时器。"""
        # 提醒（功能关闭时定时器不启动，不占资源）
        self._reset_reminder_clock()
        self._rem_timer = QTimer()
        self._rem_timer.timeout.connect(self._check_reminders)
        self._rem_timer.timeout.connect(self._publish_reminder_domains)
        if self.is_enabled("reminders"):
            self._rem_timer.start(1000)

        # 主动陪伴（每 PROACTIVE_CHECK_SEC 检查一次）
        self._proactive_timer = QTimer()
        self._proactive_timer.timeout.connect(self._proactive_tick)
        self._proactive_timer.start(PROACTIVE_CHECK_SEC * 1000)

        # 主动看屏（默认关闭，用户开启后才跑；8 秒检查一次漏斗）
        self._screen_watch_timer = QTimer()
        self._screen_watch_timer.timeout.connect(self._screen_watch_tick)
        try:
            if self.screen_watch_cfg().get("enabled"):
                self._screen_watch_timer.start(8000)
        except Exception as _swex:
            log("[主动看屏] 定时器启动失败（功能关闭）: %s: %s"
                % (type(_swex).__name__, _swex))

        # 自我认知（后台反思，每 N 轮触发一次）
        try:
            self._self_init()
        except Exception as _selfex:
            log("[自省] 初始化失败（功能关闭）: %s: %s"
                % (type(_selfex).__name__, _selfex))

        # 节日台词：启动 3 秒后说一次，之后每个整点说一次
        self._festival_timer = QTimer()
        self._festival_timer.timeout.connect(self._festival_hourly_check)
        if self.is_enabled("festival_lines"):
            QTimer.singleShot(3000, self._festival_startup_say)
            self._festival_timer.start(20000)

        # 截屏时自动隐藏
        self._capture_timer = QTimer()
        self._capture_timer.timeout.connect(self._capture_guard_tick)
        if self.is_enabled("capture_hide"):
            self._capture_timer.start(450)

        # 时节特效：启动按日期触发一次，之后每 10 分钟看一次（带冷却）
        self._fx_timer = QTimer()
        self._fx_timer.timeout.connect(self._fx_auto_tick)
        if self.is_enabled("seasonal_fx"):
            QTimer.singleShot(1500, self._fx_startup_say)
            self._fx_timer.start(10 * 60 * 1000)

    def _init_tray_and_services(self):
        """托盘 + 本地取字服务 + 天气服务。"""
        self.tray = QSystemTrayIcon(self.icon)
        self.tray.setContextMenu(self.build_tray_menu())
        self.tray.activated.connect(self._on_tray_activated)
        if not TEST_MODE:
            self.tray.show()

        # 取字与看看屏幕是两个功能；原工具仍运行时不重复接管热键。
        self._ocr_service = OcrService(APP_DIR, BUNDLE_DIR, self, TEST_MODE)
        QApplication.instance().aboutToQuit.connect(self._ocr_service.stop)
        if not TEST_MODE:
            # 200ms 就拉起：桌宠本身构造约 0.5 秒，这之后按 F2 就该能用。
            # 原先等 1000ms，用户启动后马上按 F2 会没反应（热键还没注册）。
            QTimer.singleShot(200, self._ocr_service.start)

        self._weather_service = WeatherService(APP_DIR, self, TEST_MODE)
        QApplication.instance().aboutToQuit.connect(self._weather_service.stop)
        if hasattr(self, "shutdown_screen_avoid"):
            QApplication.instance().aboutToQuit.connect(self.shutdown_screen_avoid)
        self._weather_service.changed.connect(self._publish_weather_state)
        try:
            from petcore.pet.quick_talk_bridge import attach_quick_talk_bridge
            _qtb = attach_quick_talk_bridge(self)
            QApplication.instance().aboutToQuit.connect(_qtb.shutdown)
        except Exception:
            pass

    def _init_island(self):
        """发布初始状态快照 + 建灵动岛。"""
        self._publish_pet_state()
        self._publish_reminder_domains()
        self._publish_weather_state()
        self._island = IslandController(self)


    # ---------- 宠物集合 ----------


    # ---------- 日记（自动写） ----------

    def _diary_tick(self):
        """定时检查：跨天写当天日记、启动补写昨天、每天清理一次。

        失败只记日志，绝不影响桌宠运行。同步执行——素材是几百条记忆，
        纯文件 IO，毫秒级，不值得为它开线程。
        """
        if getattr(self, "_diary", None) is None:
            return
        try:
            today = datetime.date.today()

            # ① 启动补写：昨天有记忆但没写日记时补上
            if getattr(self, "_diary_boot", False):
                self._diary_boot = False
                yesterday = today - datetime.timedelta(days=1)
                if not self._diary.read_day(yesterday):
                    self._write_diary_day(yesterday)

            # ② 跨天：日期变了 → 先补写昨天整天（跨夜运行时段①已错过），再写当天
            if today != getattr(self, "_diary_day", None):
                self._diary_day = today
                yesterday = today - datetime.timedelta(days=1)
                if not self._diary.read_day(yesterday):        # 昨天没写过才补
                    self._write_diary_day(yesterday)
                self._write_diary_day(today)

            # ③ 清理：每天最多一次
            if today != getattr(self, "_diary_cleanup_day", None):
                self._diary_cleanup_day = today
                try:
                    removed = self._diary.cleanup(30)
                    if removed:
                        log("[日记] 清理旧日记 %d 篇" % removed)
                except Exception as ex:
                    log("[日记] 清理失败: %s: %s"
                        % (type(ex).__name__, ex))
        except Exception as ex:
            log("[日记] 定时任务异常: %s: %s" % (type(ex).__name__, ex))

    def _write_diary_day(self, day):
        """写某天日记（幂等覆盖）。返回写入条数，异常吞掉返回 0。"""
        try:
            path, n = self._diary.write_today(self.memory, now=day)
            if n:
                log("[日记] 写入 %s：%d 条 → %s" % (day.isoformat(), n, path))
            return n
        except Exception as ex:
            log("[日记] 写入 %s 失败: %s: %s"
                % (getattr(day, "isoformat", lambda: day)(),
                   type(ex).__name__, ex))
            return 0


    # ---------- 配置 ----------


    # ---------- 提醒气泡的全局键盘拦截 ----------


    def save_cfg(self, *, capture_positions=True):
        return self._config_transactions.save_cfg(capture_positions=capture_positions)


    # chat_paused 兼容：ChatWindow 直接读写它
    @property
    def chat_paused(self):
        return self._chat_paused

    @chat_paused.setter
    def chat_paused(self, v):
        self._chat_paused = bool(v)

    def say(self, text, inner=False):
        self.say_main(text, inner=inner)

    def _save_cfg(self):
        self.save_cfg()


    def set_reminder_interval(self, mins):
        return self.set_all_reminder_min(mins)


    # ---------- 主动搭话（工作时间段内、发呆时主动说一句）----------


    # ---------- 提醒（第 18 批重做） ----------

    def _rem_minutes(self, kind):
        try:
            return max(1, int(self.cfg["reminders"][kind]["min"]))
        except Exception:
            return DEFAULT_REMIND_MIN_BY_KIND.get(kind, DEFAULT_REMINDS_MIN)

    def _rem_on(self, kind):
        try:
            return bool(self.cfg["reminders"][kind]["on"])
        except Exception:
            return True


    def _save_reminder_changes(self, changes):
        """提醒设置只在落盘成功后生效；失败恢复原配置对象。"""
        return self.save_settings_changes(changes)

    def save_settings_changes(self, changes, *, capture_positions=True):
        return self._config_transactions.save_settings_changes(changes, capture_positions=capture_positions)

    def _pets_config_snapshot(self):
        return self._config_transactions._pets_config_snapshot()

    def _save_pets_config(self, pets):
        return self._config_transactions._save_pets_config(pets)

    def save_pet_changes(self, pet_id, changes):
        return self._config_transactions.save_pet_changes(pet_id, changes)


    def reminder_status(self):
        return self._reminder_status_reader.reminder_status()

    def _health_reminder_reason(self, kind, value, now, extras, pause_reason=""):
        return self._reminder_status_reader._health_reminder_reason(kind, value, now, extras, pause_reason)

    def reminder_snooze_minutes(self):
        return self._reminder_status_reader.reminder_snooze_minutes()

    def reminder_snoozed_until(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        return self._reminder_status_reader.reminder_snoozed_until(kind, todo_id, schedule_id, todo_delivery=todo_delivery)

    # ---- 免打扰 ----


    def _reminder_pause_reason(self):
        return self._reminder_status_reader._reminder_pause_reason()


    @staticmethod
    def _in_time_window(now_dt, start_hm, end_hm):
        """判断当前时间是否落在 [start, end) 窗口内，支持跨午夜。"""
        try:
            sh, sm = [int(x) for x in str(start_hm).split(":")]
            eh, em = [int(x) for x in str(end_hm).split(":")]
            cur = now_dt.hour * 60 + now_dt.minute
            s, e = sh * 60 + sm, eh * 60 + em
            if s <= e:
                return s <= cur < e
            # 跨午夜（如 23:30 → 03:00）
            return cur >= s or cur < e
        except Exception:
            return False


    # ---------- 记忆回访（阶段④）----------


    # 将来时 / 计划类词：抽事件名时要清掉，否则「今天是不是要去出差」不通
    # 注意顺序：长的必须先删（sorted by len desc），否则「将要」会被「将」
    # 先删成「要」，剩下「要去」再删成「去」，最后残留一个「去」字。
    _FUTURE_WORDS = (
        "准备去", "打算去", "计划去", "将要", "即将",
        "要去往", "要去", "会去", "将去",
        "打算", "计划", "准备",
        "要", "将", "会",
    )
    # 单独残留的「去」（如「将要去北京」清完剩「去北京」）
    _LEAD_VERBS = ("去",)
    # 时间状语：模板已经带「今天/昨天」，重复会变「今天今天…」
    _TIME_WORDS = (
        "今天", "明天", "昨天", "后天", "前天", "当天",
        "上午", "下午", "晚上", "中午", "早上", "凌晨",
    )

    @classmethod
    def _revisit_what(cls, text):
        """从记忆文本里抽出「事件名」，给模板填 {what}。

        清洗顺序：
          1. 去「用户/主人」前缀
          2. 去具体日期片段
          3. 去时间状语（今天/明天/晚上…）——模板已有
          4. 去将来时词（要/将/会/打算/计划/准备/要去…）
          5. 去标点、截断
        清洗后为空则返回 ""，调用方跳过该条（不要用占位词硬凑）。
        """
        t = (text or "").strip()
        # 1. 前缀
        for p in ("用户", "主人"):
            if t.startswith(p):
                t = t[len(p):].strip()
        import re as _re
        # 2. 具体日期
        t = _re.sub(r"\d{4}-\d{2}-\d{2}", "", t)
        t = _re.sub(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]", "", t)
        t = _re.sub(r"\d{1,2}\s*[日号]", "", t)
        # 3. 时间状语（长的先删，避免「下午」被「午」截断）
        for w in sorted(cls._TIME_WORDS, key=len, reverse=True):
            t = t.replace(w, "")
        # 4. 将来时词（长的先删；删完可能又露出新的短词，循环两轮）
        for _round in range(2):
            for w in sorted(cls._FUTURE_WORDS, key=len, reverse=True):
                t = t.replace(w, "")
        # 4b. 开头的单独「去」也去掉（「去北京」→「北京」）
        for v in cls._LEAD_VERBS:
            if t.startswith(v) and len(t) > len(v) + 1:
                t = t[len(v):]
                break
        # 5. 清理标点与空白
        t = t.strip(" ，,。.、：:；;！!？?~～…")
        t = _re.sub(r"\s+", "", t)
        if len(t) > 24:
            t = t[:24]
        # 清洗后太短（1 个字）也没意义
        if len(t) < 2:
            return ""
        return t


    @staticmethod
    def _pick_recent_session(sessions):
        return ChatHistoryFiles._pick_recent_session(sessions)


    def _append_to_session_file(self, sid, line):
        return self._chat_history_files._append_to_session_file(sid, line)


    # ---- 今日计数 ----


    # ---- 核心：触发一次提醒 ----


    # ---- 待办 ----


    def _next_due(self, hhmm, repeat, now=None):
        return self._todo_commands._next_due(hhmm, repeat, now)

    def add_todo(self, text, due_ts, repeat="once", at="12:00", *, notify="sound"):
        return self._todo_commands.add_todo(text, due_ts, repeat, at, notify=notify)

    def add_event_todo(self, text, event, alarms, repeat="once", *, notify="sound"):
        return self._todo_commands.add_event_todo(text, event, alarms, repeat, notify=notify)

    def edit_event_todo(self, todo_id, text, *, event=None, alarms=None, repeat=None, notify=None):
        return self._todo_commands.edit_event_todo(todo_id, text, event=event, alarms=alarms, repeat=repeat, notify=notify)

    def complete_event_todo(self, todo_id, *, cycle=None):
        return self._todo_commands.complete_event_todo(todo_id, cycle=cycle)

    def remove_todo(self, todo_id):
        return self._todo_commands.remove_todo(todo_id)

    def toggle_todo(self, todo_id, enabled=None):
        return self._todo_commands.toggle_todo(todo_id, enabled)


    def edit_todo(self, todo_id, text, *, due_ts=None, repeat=None, at=None, notify=None):
        return self._todo_commands.edit_todo(todo_id, text, due_ts=due_ts, repeat=repeat, at=at, notify=notify)

    # ---- 自定义定时提醒 ----



    @staticmethod
    def _valid_schedule_edit(name, at, repeat, line, due_ts=None):
        return TodoCommands._valid_schedule_edit(name, at, repeat, line, due_ts)

    def add_schedule(self, name, at, repeat="daily", line="", *, due_ts=None):
        return self._todo_commands.add_schedule(name, at, repeat, line, due_ts=due_ts)

    def edit_schedule(self, sid, name, line, *, due_ts=None, at=None, repeat=None):
        return self._todo_commands.edit_schedule(sid, name, line, due_ts=due_ts, at=at, repeat=repeat)

    def remove_schedule(self, sid):
        return self._todo_commands.remove_schedule(sid)

    def toggle_schedule(self, sid, enabled=None):
        return self._todo_commands.toggle_schedule(sid, enabled)

    # ---- 聊天里「提醒我 X 分钟后 xxx」 ----
    _REMIND_CHAT_RE = re.compile(
        r"提醒我\s*(\d+)\s*(分钟|分|小时|钟头)\s*(?:后|之后|以后)?\s*([^。！!\n]{0,60})")

    @classmethod
    def parse_remind_command(cls, text):
        """解析聊天里的「提醒我 X 分钟后 xxx」，返回 (秒数, 内容) 或 None。"""
        m = cls._REMIND_CHAT_RE.search(text or "")
        if not m:
            return None
        try:
            n = int(m.group(1))
        except Exception:
            return None
        unit = m.group(2)
        secs = n * 3600 if unit in ("小时", "钟头") else n * 60
        body = (m.group(3) or "").strip(" ，,。")
        return secs, (body or "该做这件事啦")


    # ---------- 动作点播 ----------


# ---------- 设置窗口 ----------


    # ---------- 功能开关 ----------


    # ---------- 工作状态联动 ----------

    # ---------- 语音 ----------
    def voice_cfg(self):
        return self._voice_coordinator.voice_cfg()

    def save_voice_cfg(self, patch=None):
        return self._voice_coordinator.save_voice_cfg(patch)

    def make_voice_file(self, text, emotion="", stream_play=False, instruct="", speed=None, segments=None):
        return self._voice_coordinator.make_voice_file(
            text, emotion=emotion, stream_play=stream_play,
            instruct=instruct, speed=speed, segments=segments)

    def speak_voice(self, text, emotion=""):
        return self._voice_coordinator.speak_voice(text, emotion=emotion)


    # ---------- 余额 ----------
    def _balance_cfg(self):
        return self._balance_coordinator._balance_cfg()

    def _balance_provider(self):
        return self._balance_coordinator._balance_provider()

    def _balance_key(self, provider):
        return self._balance_coordinator._balance_key(provider)


    def _save_balance_cfg(self, patch):
        return self._balance_coordinator._save_balance_cfg(patch)

    def query_balance(self, manual=True, on_done=None):
        return self._balance_coordinator.query_balance(manual, on_done)

    def _on_one_balance(self, provider, ok, amount, payload):
        return self._balance_coordinator._on_one_balance(provider, ok, amount, payload)

    def _report_balances(self):
        return self._balance_coordinator._report_balances()

    # ---------- 时节特效 ----------


    # ---------- 节日 / 生日 ----------
    @staticmethod
    def _in_window(d, md, win):
        """日期 d 是否落在节日 md 的 [ahead 预热, span 持续, after 回味] 窗口内。

        返回 (命中?, 阶段) 阶段 = "预热" / "当天" / "假期中" / "回味" / None
        """
        ahead = int(win.get("ahead", FESTIVAL_WINDOW_DEFAULT["ahead"]))
        span = max(1, int(win.get("span", FESTIVAL_WINDOW_DEFAULT["span"])))
        after = int(win.get("after", FESTIVAL_WINDOW_DEFAULT["after"]))
        try:
            base = datetime.date(d.year, int(md[:2]), int(md[3:5]))
        except Exception:
            return False, None
        # 跨年节日（12-31 除夕）要往前一年找
        cands = [base]
        try:
            cands.append(datetime.date(d.year - 1, base.month, base.day))
            cands.append(datetime.date(d.year + 1, base.month, base.day))
        except Exception:
            pass
        for b in cands:
            delta = (d - b).days
            last_day = span - 1          # 假期最后一天相对首日的偏移
            if -ahead <= delta <= last_day:
                if delta < 0:
                    return True, "预热"
                if delta == 0:
                    return True, "当天"
                return True, "假期中"
            if last_day < delta <= last_day + after:
                return True, "回味"
        return False, None


    # ---------- 截屏自动隐藏 ----------


    def _proc_name_of_pid(self, pid):
        try:
            if pid not in self._proc_name_cache:
                try:
                    name = psutil.Process(pid).name().lower()
                except Exception:
                    name = ""
                self._proc_name_cache[pid] = name
            return self._proc_name_cache[pid]
        except Exception:
            return ""


    # ---------- 聊天 / 记忆 ----------


    # ---------- 看看屏幕 ----------

    # ---------- 看看屏幕：框选截图 ----------


    # ---------- 视觉工具（对应 dsh-vision-toolkit）----------


    def _look_current(self, request):
        return request is not None and request is self._look_request and not request["cancel"].is_set()

    def _look_phase(self, request, text):
        if self._look_current(request):
            self._look_status = text
            self.say_main(text)


    def _append_pairs_to_chat_file(self, pairs, shot_path=""):
        return self._chat_history_files._append_pairs_to_chat_file(pairs, shot_path)


    def _append_to_chat_file(self, user_text, assistant_text):
        return self._chat_history_files._append_to_chat_file(user_text, assistant_text)


    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Context:
            self.tray.setContextMenu(self.build_tray_menu())
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_visible(self.main_pet)

    # ---------- 全局开关 ----------


    # ---------- 宠物显示状态（唯一事实来源） ----------

    @staticmethod
    def state_text(state):
        """状态 → 中文文字（唯一入口，别处不许自己拼）。"""
        return PET_STATE_TEXT.get(state, PET_STATE_TEXT[PET_HIDDEN])


_MUTEX_HANDLE = None
MUTEX_NAME = "DafeiyuPet_SingleInstance_7f3a"


def _is_restart_launch():
    """本次启动是否来自「重启」菜单（带 --restart 参数）。"""
    try:
        return "--restart" in sys.argv[1:]
    except Exception:
        return False


def _single_instance_kernel32():
    """声明 Windows HANDLE 签名，避免 64 位句柄被 ctypes 默认 int 截断。"""
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def release_single_instance():
    """启动失败或事件循环正常结束后释放本进程的单实例句柄。"""
    global _MUTEX_HANDLE
    if _MUTEX_HANDLE is None:
        return
    kernel32 = _single_instance_kernel32()
    if not kernel32.CloseHandle(_MUTEX_HANDLE):
        raise ctypes.WinError(ctypes.get_last_error())
    _MUTEX_HANDLE = None


def acquire_single_instance(wait_restart=False, timeout_sec=15.0):
    """Windows 命名 Mutex：返回 (handle, is_first)。

    wait_restart=True（重启模式）时，如果检测到已有实例，
    说明旧进程还没退干净——轮询等待它释放 Mutex，最多 timeout_sec 秒。
    这样「托盘 → 重启」不会因 Mutex 冲突而启动失败。
    """
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return None, True
    try:
        kernel32 = _single_instance_kernel32()
        deadline = time.monotonic() + max(0.0, float(timeout_sec))
        while True:
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
            err = ctypes.get_last_error()
            if not handle:
                raise ctypes.WinError(err)
            is_first = (err != 183)   # 183 = ERROR_ALREADY_EXISTS
            if is_first:
                _MUTEX_HANDLE = handle
                return handle, True
            # 已有实例：关掉这个 handle 再等
            if not kernel32.CloseHandle(handle):
                raise ctypes.WinError(ctypes.get_last_error())
            if not wait_restart:
                return None, False
            if time.monotonic() >= deadline:
                log("重启等待超时（旧进程未退出）")
                return None, False
            log("重启模式：等待旧进程释放 Mutex…")
            time.sleep(0.3)
    except Exception as ex:
        # 检查失败时不能放行第二个实例，否则两份进程可能写同一份数据。
        log("单实例检查失败，停止启动: %s" % mask_secrets(str(ex)), logging.ERROR)
        raise RuntimeError("无法检查桌宠单实例状态。为保护原数据，本次未启动；请查看 error.log。") from ex


# 系统通知必需的 AppUserModelID（Win10/11 未设置时托盘通知会被静默丢弃）
APP_USER_MODEL_ID = "DaFeiYu.DesktopPet"


def ensure_app_user_model_id(app_id=None):
    """给当前进程设置 AppUserModelID，否则 Windows 会丢弃托盘通知。

    仅 Windows 有效；失败不影响运行。
    """
    if sys.platform != "win32":
        return False
    app_id = app_id or APP_USER_MODEL_ID
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p(app_id))
        log("[通知] AppUserModelID = %s" % app_id)
        return True
    except Exception as ex:
        log("[通知] 设置 AppUserModelID 失败: %s" % ex, logging.WARNING)
        return False


def main():
    ensure_app_user_model_id()
    _t_boot = time.time()          # 启动计时起点（下面各段都记差值）
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    _t_qt = time.time() - _t_boot
    log("---- 启动 ----")
    _restart_mode = _is_restart_launch()
    handle, is_first = acquire_single_instance(wait_restart=_restart_mode)
    if not is_first:
        # 已有实例：立即退出，**不要弹模态框**——弹框会留住进程，
        # 造成任务栏出现多个"桌宠"窗口（历史 bug）
        log("检测到已有实例，本次启动直接退出")
        try:
            app.processEvents()
        except Exception:
            pass
        os._exit(0)
    try:
        _t0 = time.time()
        _app = PetApp()   # 持有引用，防止被 GC 回收
        _t_app = time.time() - _t0
        # 启动耗时：出「启动慢」问题时靠这行定位是哪一段
        log("[启动] 就绪 %.2f 秒（Qt %.2f + 初始化 %.2f）"
            % (_t_qt + _t_app, _t_qt, _t_app))
        result = app.exec()
        log("[退出] 事件循环已结束，释放单实例锁。")
    finally:
        release_single_instance()
    sys.exit(result)


def __getattr__(name: str):
    """PEP 562：兼容外部脚本通过模块属性读取 petcore.consts 符号。"""
    if hasattr(_consts, name):
        return getattr(_consts, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        log("启动失败:\n" + traceback.format_exc(), logging.ERROR)
        try:
            if not TEST_MODE:
                app = QApplication.instance() or QApplication(sys.argv)
                QMessageBox.critical(None, "大肥鱼桌宠出错", str(ex))
        except Exception:
            pass
        raise
