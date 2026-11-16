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

import physics as PHYS
from physics import (SpringFollower, VelocityTracker, PhysicsBody, WobbleSpring,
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
from petcore.consts import *          # noqa: F401,F403
# import * 不会导入下划线开头的名字，这里显式补全
from petcore.consts import mask_secrets, is_default_vision_system  # noqa: F401

# 看看屏幕增强模块（场景分类 / OCR / 预处理 / 看屏记忆 / 视觉模型排序）
import screen_vision as SV   # noqa: E402
from weather_cn import weather_cn, weather_tip  # noqa: E402
import pet_voice as VOICE  # noqa: E402
VOICE.log = log          # 让 pet_voice 的日志写进本程序的 error.log
import proactive as PRO      # noqa: E402  主动搭话
from petcore.care import CareState      # noqa: E402  主动关心引擎
from petcore.source_launcher import desktop_launch_command, update_autostart  # noqa: E402
from petcore.ocr_service import OcrService  # noqa: E402  独立 Tkinter 取字
from petcore.island import IslandController  # noqa: E402  同进程信息岛
from petcore.weather_service import WeatherService, summary as weather_summary
from petcore.app_state import AppState
from petcore import todo_events as TE

from petcore.consts import (log, LOG, APP_DIR, BUNDLE_DIR, SPRITE_DIR,   # noqa: F401
                            CONFIG_PATH, CHAT_PATH, MEMORY_PATH, LOG_PATH,
                            _FRAME_CACHE, _CHAT_THEME, _CHAT_CODE_RE,
                            _LENGTH_LINE_RE, _RECT, _LOG_READY,
                            _coerce_pet, _default_features,
                            _default_pet, _default_remind_extras,
                            _default_reminders, _default_usage,
                            _excepthook, _html_escape_text, _is_number,
                            _merge_remind_extras, _migrate_legacy_features,
                            _setup_logging, _thread_excepthook, _valid_hhmm,
                            _user_data_dir, _extract_bundled_sprites)


# ===== 宠物窗口（已拆分到 petcore.pet_window）=====
from petcore.pet_window import PetWindow, FoodPanel   # noqa: F401


def _safe_float(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default


class BalanceWorker(QThread):
    """后台查询余额：DeepSeek（GET /user/balance）或 智谱（GET /api/biz/account/...）"""
    done = Signal(float, dict)
    failed = Signal(str)

    def __init__(self, api_key, provider="deepseek"):
        super().__init__()
        self.api_key = api_key
        self.provider = (provider or "deepseek").lower()

    # ---------- DeepSeek ----------
    def _query_deepseek(self):
        headers = {"Authorization": "Bearer " + self.api_key,
                   "Accept": "application/json"}
        r = requests.get(BALANCE_URL, headers=headers, timeout=15)
        if r.status_code != 200:
            self.failed.emit(_http_error_message(r.status_code, r.text))
            return
        try:
            data = r.json()
        except Exception:
            self.failed.emit("余额接口返回的不是 JSON，可能是被劫持或代理异常")
            return
        total = None
        infos = data.get("balance_infos")
        if isinstance(infos, list) and infos:
            cur = None
            for info in infos:
                if not isinstance(info, dict):
                    continue
                try:
                    amount = float(info.get("total_balance") or 0)
                except Exception:
                    continue
                sym = str(info.get("currency") or "").upper()
                sign = "¥" if sym in ("CNY", "RMB", "¥", "") else (sym + " ")
                if cur is None or amount > cur[0]:
                    cur = (amount, sign)
            if cur is not None:
                total = cur
        if total is None:
            try:
                total = (float(data.get("total_balance") or 0), "¥")
            except Exception:
                self.failed.emit("余额接口没有返回可用金额")
                return
        self.done.emit(total[0], {"sign": total[1], "provider": "deepseek",
                                  "raw": data})

    # ---------- 智谱 ----------
    def _query_zhipu(self):
        headers = {"Authorization": "Bearer " + self.api_key,
                   "Accept": "application/json"}
        r = requests.get(BALANCE_URL_ZHIPU, headers=headers, timeout=15)
        if r.status_code != 200:
            self.failed.emit(_http_error_message(r.status_code, r.text))
            return
        try:
            data = r.json()
        except Exception:
            self.failed.emit("智谱余额接口返回的不是 JSON")
            return
        # 业务错误：{"code":404,"msg":"...","success":false}
        if isinstance(data, dict) and data.get("success") is False:
            self.failed.emit("智谱余额查询失败：%s" % (data.get("msg") or "未知错误"))
            return
        d = data.get("data") if isinstance(data, dict) else None
        if not isinstance(d, dict):
            self.failed.emit("智谱余额接口没有返回数据")
            return
        # 优先 availableBalance，退回 balance
        amount = None
        for k in ("availableBalance", "balance"):
            try:
                v = d.get(k)
                if v is not None:
                    amount = float(v)
                    break
            except Exception:
                continue
        if amount is None:
            self.failed.emit("智谱余额接口没有返回可用金额")
            return
        meta = {
            "sign": "¥",
            "provider": "zhipu",
            "raw": data,
            "recharge": _safe_float(d.get("rechargeAmount")),
            "give": _safe_float(d.get("giveAmount")),
            "spent": _safe_float(d.get("totalSpendAmount")),
        }
        self.done.emit(amount, meta)

    def run(self):
        try:
            if self.provider == "zhipu":
                self._query_zhipu()
            else:
                self._query_deepseek()
        except requests.exceptions.Timeout:
            self.failed.emit("余额查询超时（网络或接口缓慢），稍后再试")
        except requests.exceptions.RequestException as ex:
            self.failed.emit("余额查询失败（网络不通 / 代理问题）：%s" % str(ex)[:80])
        except Exception as ex:
            self.failed.emit("余额查询出错：%s" % str(ex)[:80])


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


def _http_error_message(status, body, kind="chat"):
    """把 HTTP 错误转成用户可读文案。**所有输出都经过 mask_secrets 脱敏。**

    kind="chat"  → 提示去「设置 → 聊天」（聊天 Key）
    kind="vision"→ 提示去「设置 → 视觉」（视觉 Key）
    """
    msg = ""
    try:
        data = json.loads(body)
        err = data.get("error") or {}
        msg = err.get("message") or data.get("message") or ""
    except Exception:
        msg = (body or "")[:200]
    low = (msg or "").lower()

    def _key_hint():
        if kind == "vision":
            return "请到 设置 →「聊天」→「看屏幕 / 视觉」重新填写视觉 Key。"
        return "请到 设置 →「聊天」→「聊天模型」重新填写聊天 Key。"

    if status == 401 or "authentication" in low or "invalid api key" in low or "api key" in low:
        return "API Key 无效或已失效。" + _key_hint()
    if status == 402 or "insufficient" in low or "balance" in low:
        return "账户余额不足（HTTP 402）。请先充值。"
    if status == 429:
        return "请求太频繁或额度用尽（HTTP 429），稍等一会儿再试。"
    if status and status >= 500:
        return mask_secrets("服务器出错了（HTTP %s）：%s" % (status, msg or "稍后再试"))
    return mask_secrets("请求失败（HTTP %s）：%s" % (status, msg or "未知错误"))


# ===== 聊天（已拆分到 petcore.chat）=====
from petcore.chat import (MemoryStore, ChatWorker, SummaryWorker,   # noqa: F401
                          ChatBubble, ChatWindow, MemoryDialog)

# ===== 设置窗口（已拆分到 petcore.settings）=====
from petcore.settings import SettingsWindow   # noqa: F401


class PetApp(QObject):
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
        self.cfg, migrated = load_config_safe()
        super().__init__()
        self.state = AppState(self)
        # 旧信号暂留给未迁移代码；统一在这里转成分领域只读快照。
        self.reminder_state_changed.connect(self._publish_reminder_domains)
        self.pet_state_changed.connect(self._publish_pet_state)
        self.pets = []
        # 看屏记忆（放用户数据目录，不放项目目录）
        try:
            self._screen_memory = SV.ScreenMemory(
                os.path.join(APP_DIR, "screen_memory.json"), keep=3)
        except Exception as ex:
            log("[看看屏幕] 初始化 ScreenMemory 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            self._screen_memory = None
        # OCR 引擎首次加载很慢，后台预热（不阻塞界面线程）
        try:
            if SV.ocr_available():
                SV.warmup_ocr(blocking=False)
                log("[看看屏幕] OCR 后台预热已启动")
            else:
                log("[看看屏幕] 未安装 rapidocr，OCR 已跳过（功能照常）")
        except Exception as ex:
            log("[看看屏幕] OCR 预热失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

        # 旧配置迁移（一次性写入 chat_base / chat_model，运行时不再回落）
        try:
            self._migrate_chat_cfg()
        except Exception as ex:
            log("[聊天] 迁移失败: %s: %s" % (type(ex).__name__, ex), logging.WARNING)
        # 清除过期的默认规则副本（默认规则变化时自动跟随新版）
        try:
            self._purge_default_vision_system()
        except Exception as ex:
            log("[视觉] 清除默认规则副本失败: %s: %s" % (type(ex).__name__, ex), logging.WARNING)
        # 看看屏幕结果回主线程写聊天（worker 线程只 emit）
        self.look_to_chat.connect(self._on_look_to_chat)
        self._look_event.connect(self._on_look_event)
        self._look_request = None
        self._look_serial = 0
        self._look_status = ""
        self.weather_done.connect(self._on_weather_done)
        self.pro_active_say.connect(self._on_proactive_say)

        # 语音播放器（外部 RVC 服务，未启用时不请求）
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
            self._voice_player = None        # 气泡点击 → 主动搭话反馈（在 PetWindow 里判断是否点中气泡）
        self.main_pet = None
        self.chat_window = None
        self.memory_dialog = None
        # 全局键盘拦截：提醒气泡期间 Enter/Esc 优先给「知道了 / 稍后」
        self._key_filter_installed = False
        self._install_remind_key_filter()
        self._chat_paused = False
        self._capture_hidden = False
        # 主动陪伴状态
        # ---- 主动搭话 ----
        self._pro_tracker = PRO.StateTracker()
        self._pro_inside = False
        self._pro_pending = None
        self._pro_last_info = {}
        self._pro_req_id = 0
        try:
            self._pro_state = PRO.RuntimeState(
                os.path.join(APP_DIR, "proactive_state.json"))
        except Exception as ex:
            log("[主动] 初始化状态失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            self._pro_state = PRO.RuntimeState(os.path.join(APP_DIR, "_pro_tmp.json"))
        # 主动关心引擎（阶段①：冷却/上限/优先级/互斥）
        try:
            self._care = CareState(
                os.path.join(APP_DIR, CARE_STATE_NAME), CARE_KINDS)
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
        # 余额查询 / 时节特效状态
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

        if migrated:
            self.save_cfg()

        # 宠物
        for pet_cfg in self.cfg["pets"]:
            w = PetWindow(self, pet_cfg)
            self.pets.append(w)
        self.main_pet = self.get_pet("main") or self.pets[0]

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

        # 托盘
        # 余额：已移除自动查询与轮询，只在用户点「立即查询」时联网。

        # 时节特效：启动按日期触发一次，之后每 10 分钟看一次（带冷却）
        self._fx_timer = QTimer()
        self._fx_timer.timeout.connect(self._fx_auto_tick)
        if self.is_enabled("seasonal_fx"):
            QTimer.singleShot(1500, self._fx_startup_say)
            self._fx_timer.start(10 * 60 * 1000)

        self.tray = QSystemTrayIcon(self.icon)
        self.tray.setContextMenu(self.build_tray_menu())
        self.tray.activated.connect(self._on_tray_activated)
        if not TEST_MODE:
            self.tray.show()

        # 取字与看看屏幕是两个功能；原工具仍运行时不重复接管热键。
        self._ocr_service = OcrService(APP_DIR, BUNDLE_DIR, self, TEST_MODE)
        QApplication.instance().aboutToQuit.connect(self._ocr_service.stop)
        if not TEST_MODE:
            QTimer.singleShot(1000, self._ocr_service.start)

        self._weather_service = WeatherService(APP_DIR, self, TEST_MODE)
        QApplication.instance().aboutToQuit.connect(self._weather_service.stop)
        self._weather_service.changed.connect(self._publish_weather_state)
        self._publish_pet_state()
        self._publish_reminder_domains()
        self._publish_weather_state()
        self._island = IslandController(self)

    def open_local_ocr(self):
        started = self._ocr_service.start(capture=True)
        if not started and not TEST_MODE and not self._ocr_service.busy:
            self.say_main(self._ocr_service.status)
        return started

    # ---------- 宠物集合 ----------
    def get_pet(self, pet_id):
        for p in self.pets:
            if p.pet_id == pet_id:
                return p
        return None

    def say_main(self, text, inner=False, voice=False):
        """聊天/提醒/节日/系统播报只由 main 显示。

        语音默认**关闭**（日常一律文字气泡）。只有显式 voice=True
        （叫它唱歌/念出来）时才走语音链路。
        """
        if self.main_pet is not None:
            self.main_pet.say(text, inner=inner)
        if voice and not inner:
            try:
                self.speak_voice(text)
            except Exception:
                pass

    # ---------- 配置 ----------
    def _publish_reminder_domains(self):
        """原提醒信号的唯一投影点；不保存、不推进调度。"""
        status = dict(self.reminder_status())
        # 当前时刻本身不是界面状态，避免每秒制造无意义版本。
        status.pop("now", None)
        status["snooze_minutes"] = self.reminder_snooze_minutes()
        dnd = (self.cfg.get("remind_extras") or {}).get("dnd") or DND_DEFAULT
        status["dnd_window"] = {"start": dnd.get("start", DND_DEFAULT["start"]),
                                "end": dnd.get("end", DND_DEFAULT["end"])}
        status["schedule_on"] = self.is_enabled("remind_schedule")
        self.state.publish("reminder", status)
        extras = self.cfg.get("remind_extras") or {}
        self.state.publish("todo", {
            "todos": extras.get("todos") or (),
            "schedules": extras.get("schedules") or (),
            "max": TODO_MAX,
        })

    def _publish_weather_state(self):
        service = getattr(self, "_weather_service", None)
        if service is None:
            return
        city = str(self.cfg.get("city") or "").strip()
        self.state.publish("weather", service.state(city))

    def _publish_pet_state(self, pet_id="", pet_state="", reason=""):
        rows = []
        for config in self.cfg.get("pets") or ():
            pid = config.get("id")
            window = self.get_pet(pid)
            rows.append({
                "id": pid,
                "state": self.get_pet_state(pid) if window is not None else "missing",
                "mode": getattr(window, "mode", config.get("mode", "idle")),
                "configured_visible": bool(config.get("display", True)),
            })
        self.state.publish("pet", {
            "pets": rows,
            "last_changed": {"id": pet_id, "state": pet_state, "reason": reason},
        })

    # ---------- 提醒气泡的全局键盘拦截 ----------
    def _install_remind_key_filter(self):
        """装应用级事件过滤器：提醒气泡出现时 Enter/Esc 优先给提醒。

        不抢焦点（避免打断聊天打字），而是在事件到达任何控件之前拦下来。
        只拦「有提醒气泡」的情况，其余按键原样放行。
        """
        try:
            app = QApplication.instance()
            if app is None:
                return
            app.installEventFilter(self)
            self._key_filter_installed = True
            log("[提醒] 已安装全局键盘过滤器")
        except Exception as ex:
            log("[提醒] 安装键盘过滤器失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _remind_key_active(self):
        """当前是否有正在显示的提醒气泡。"""
        try:
            pet = self.main_pet
            if pet is None:
                return False
            return bool(pet.remind_text) and pet._remind_active()
        except Exception:
            return False

    def eventFilter(self, obj, event):
        """应用级过滤：只在提醒气泡期间截获 Enter / Esc。"""
        try:
            island = getattr(self, "_island", None)
            if island is not None and isinstance(obj, QWidget):
                manager = island.todo_manager
                if ((manager is not None and (obj is manager or manager.isAncestorOf(obj)))
                        or obj is island.window.todos):
                    return False  # 表单保存/草稿保护、岛列表进入编辑，不能误确认/延后宠物气泡。
            if event.type() == QEvent.Type.KeyPress and self._remind_key_active():
                key = event.key()
                # 输入框里的组合键放行（Shift/Ctrl/Alt + Enter 不拦）
                mods = event.modifiers()
                if mods & (Qt.KeyboardModifier.ShiftModifier
                           | Qt.KeyboardModifier.ControlModifier
                           | Qt.KeyboardModifier.AltModifier):
                    return False
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._ack_via_global_key("know")
                    return True          # 吞掉，不再传给聊天输入框
                if key == Qt.Key.Key_Escape:
                    self._ack_via_global_key("snooze")
                    return True
        except Exception as ex:
            log("[提醒] 全局键盘处理失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)
        return False

    def _ack_via_global_key(self, which):
        """全局 Enter/Esc：与点按钮等价。"""
        try:
            pet = self.main_pet
            if pet is None:
                return
            kind = pet.remind_kind
            if not kind:
                return
            if which == "know":
                self.acknowledge_reminder(kind, pet.remind_todo_id,
                                          pet.remind_schedule_id,
                                          todo_delivery=getattr(pet, "remind_todo_delivery", None))
            else:
                self.snooze_reminder(kind, pet.remind_todo_id,
                                     pet.remind_schedule_id,
                                     todo_delivery=getattr(pet, "remind_todo_delivery", None))
        except Exception as ex:
            log("[提醒] 全局键盘确认失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def save_cfg(self, *, capture_positions=True):
        try:
            data = dict(self.cfg)
            # 只改待写副本，失败不能把未保存的坐标混进原配置。
            data["pets"] = [dict(p) for p in self.cfg.get("pets", [])]
            if capture_positions:
                positions = {w.pet_id: (w.x(), w.y()) for w in self.pets if w.isVisible()}
                for pet in data["pets"]:
                    if pet.get("id") in positions:
                        pet["x"], pet["y"] = positions[pet["id"]]
            tmp = CONFIG_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
            os.replace(tmp, CONFIG_PATH)
            for original, saved in zip(self.cfg.get("pets", []), data["pets"]):
                for key in ("x", "y"):
                    if key in saved:
                        original[key] = saved[key]
            return True
        except Exception as ex:
            log("保存配置失败: %s" % mask_secrets(str(ex)), logging.ERROR)
            return False

    def add_usage(self, usage):
        """把本次 usage 累加进 config.json（缓存命中/未命中/回复/合计/次数）"""
        try:
            u = self.cfg.setdefault("usage", _default_usage())
            for k in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
                      "completion_tokens", "total_tokens"):
                u[k] = int(u.get(k, 0)) + int(usage.get(k) or 0)
            u["requests"] = int(u.get("requests", 0)) + 1
            self.save_cfg()
        except Exception as ex:
            log("累计用量失败: %s" % ex, logging.ERROR)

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

    def set_reminder_on(self, kind, on):
        if kind not in REMINDERS:
            return False
        reminders = {k: dict(v) for k, v in self.cfg["reminders"].items()}
        reminders[kind]["on"] = bool(on)
        if not self._save_reminder_changes({"reminders": reminders}):
            return False
        if on:
            self._rem_next[kind] = time.time() + self._rem_minutes(kind) * 60
            self.say_main(f"{REMINDERS[kind]}已打开（每 {self._rem_minutes(kind)} 分钟）")
        else:
            self.say_main(f"{REMINDERS[kind]}已关闭")
        self.reminder_state_changed.emit()
        return True

    def set_reminder_interval(self, mins):
        return self.set_all_reminder_min(mins)

    def _custom_reminder_interval(self):
        cur = self._rem_minutes("water")
        mins, ok = QInputDialog.getInt(self.main_pet, "提醒间隔", "多少分钟提醒一次？", cur, 1, 600, 5)
        if ok:
            self.set_reminder_interval(mins)

    # ---------- 主动搭话（工作时间段内、发呆时主动说一句）----------
    def proactive_cfg(self):
        """读「主动搭话」配置（补齐/夹紧，旧配置也兼容）。"""
        try:
            return PRO.normalize_cfg(self.cfg.get("proactive_ai"))
        except Exception as ex:
            log("[主动] 读配置失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return PRO.default_cfg()

    def save_proactive_cfg(self, patch=None):
        """写「主动搭话」配置（patch 为要合并的字段）。"""
        cur = copy.deepcopy(self.proactive_cfg())
        if isinstance(patch, dict):
            cur.update(copy.deepcopy(patch))
        if not self.save_settings_changes({"proactive_ai": PRO.normalize_cfg(cur)}):
            return False
        return self.cfg["proactive_ai"]

    def _proactive_own_hwnds(self):
        """桌宠自己的窗口句柄集合（这些不算「用户切换窗口」）。"""
        out = []
        try:
            for w in self.pets:
                try:
                    out.append(int(w.winId()))
                except Exception:
                    pass
            for attr in ("settings_window", "chat_window", "memory_dialog"):
                w = getattr(self, attr, None)
                if w is not None:
                    try:
                        out.append(int(w.winId()))
                    except Exception:
                        pass
        except Exception:
            pass
        return tuple(out)

    def _proactive_chat_ready(self):
        """聊天 Key/地址/模型是否可用。返回 (ok, base, key, model)。"""
        try:
            base, key, model = self._chat_cfg()
        except Exception:
            return False, "", "", ""
        ok = bool((key or "").strip() and (base or "").strip()
                  and (model or "").strip())
        return ok, base, key, model

    def _proactive_cooldown_left(self, cfg):
        """冷却剩余秒数。计数以关心引擎为准（不再用 proactive 自己的）。

        引擎未初始化时退化为 0（不阻塞）。
        """
        try:
            if self._care is None:
                return 0.0
            base = max(60, int(float(cfg.get("cooldown_min") or 20) * 60))
            return self._care.cooldown_left("chat", time.time(), base)
        except Exception:
            return 0.0

    def _proactive_used_today(self):
        """今日已搭话次数（引擎为准）。"""
        try:
            if self._care is None:
                return 0
            return self._care.used_today("chat")
        except Exception:
            return 0

    def _proactive_tick(self):
        """定时轮询（只在工作时间段内真正工作，段外直接返回）。"""
        cfg = self.proactive_cfg()
        if not cfg.get("enabled"):
            return
        # ① 时间段门控：段外完全不轮询
        inside, _seg = PRO.in_work_session(cfg)
        if not inside:
            if getattr(self, "_pro_inside", False):
                # 刚离开时间段：进行中的计时作废
                self._pro_inside = False
                if getattr(self, "_pro_tracker", None) is not None:
                    self._pro_tracker.reset()
                log("[主动] 离开工作时间段，计时作废")
            return
        if not getattr(self, "_pro_inside", False):
            # 刚进入时间段：计时清零
            self._pro_inside = True
            if getattr(self, "_pro_tracker", None) is None:
                self._pro_tracker = PRO.StateTracker()
            else:
                self._pro_tracker.reset()
            log("[主动] 进入工作时间段，计时清零")

        # ② 其他暂停条件：统一走 _care_busy（阶段⑤）
        # 但「空闲/离开」不适用——主动搭话正是要捕捉发呆状态，
        # 所以这里只取 busy 的非空闲类原因。
        try:
            _busy, _why = self._care_busy()
            if _busy and _why != "空闲/离开":
                return
        except Exception:
            if self.chat_paused or self._in_dnd():
                return
        pet = self.main_pet
        if pet is None or not pet.isVisible():
            return

        # ③ 更新状态
        tracker = self._pro_tracker
        state, idle_sec, info = tracker.tick(
            cfg["idle_min"], cfg["away_min"], self._proactive_own_hwnds())
        self._pro_last_info = dict(info or {})

        # ④ 回来打招呼
        if (cfg.get("welcome_enabled")
                and state == PRO.ACTIVE
                and tracker.was_away()):
            if self._pro_can_welcome(cfg):
                _, pil = self._pro_grab_fullscreen_jpg()
                self._pro_fire(cfg, info, 0, welcome=True, shot_img=pil)
                return

        if state != PRO.IDLE:
            return
        if not tracker.can_fire():
            return          # 这次发呆已经搭过话

        # ⑤ 本地过滤（命中就不调模型）
        ready, base, key, model = self._proactive_chat_ready()
        st = self._pro_state
        st.roll_day()
        # 计数以引擎为准：把引擎的今日次数传给 local_filter
        reason = PRO.local_filter(
            info, cfg, self._proactive_cooldown_left(cfg),
            self._proactive_used_today(), ready)
        if reason:
            log("[主动] 跳过：%s" % reason)
            return

        # ⑤.5 本地掷骰：决定这次要不要真的问模型（0 token）
        # 借鉴 dsh-speak-up 的做法——先掷骰，不中直接放弃，
        # 避免「每次都请求、模型说 SKIP」白花 token。
        try:
            _p = float(cfg.get("fire_prob", PRO.DEFAULT_FIRE_PROB))
        except Exception:
            _p = PRO.DEFAULT_FIRE_PROB
        _p = max(0.0, min(1.0, _p))
        if _p < 1.0:
            import random as _rnd
            _roll = _rnd.random()
            if _roll >= _p:
                log("[主动] 掷骰未中（%.0f%% < %.0f%%），本轮不请求模型"
                    % (_roll * 100, _p * 100))
                tracker.mark_fired()   # 本次发呆不再重试
                return
            log("[主动] 掷骰命中（%.0f%% < %.0f%%），继续" % (_roll * 100, _p * 100))

        # ⑥ 调模型（先在主线程截全屏，发给视觉模型观察）
        tracker.mark_fired()
        # 计数记入关心引擎（唯一事实来源）
        try:
            if self._care is not None:
                self._care.mark_fired("chat")
        except Exception as ex:
            log("[主动] 引擎计数失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)
        _, pil = self._pro_grab_fullscreen_jpg()
        self._pro_fire(cfg, info, idle_sec, welcome=False, shot_img=pil)

    def _pro_can_welcome(self, cfg):
        """回来打招呼是否允许（每日上限/冷却同样适用，以引擎为准）。"""
        ready, _b, _k, _m = self._proactive_chat_ready()
        if not ready:
            return False
        st = self._pro_state
        st.roll_day()
        if st.used >= int(cfg.get("daily_max") or 0):
            return False
        if self._proactive_cooldown_left(cfg) > 0:
            return False
        return True

    def _pro_fallback_line(self, welcome=False):
        """搭话/回来打招呼的模型请求失败时，从对应兜底池抽一句。

        兜底池同样受人设控制（由「保存人设」时批量生成并缓存），
        运行时 0 token。人设为空或该池未生成时用中性池。
        """
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            name = ("WELCOME_FALLBACK_LINES" if welcome
                    else "PROACTIVE_FALLBACK_LINES")
            lines = PL.get_pool(name, persona_from_cfg(self.cfg), APP_DIR)
            if not lines:
                return ""
            key = "pro_fallback_" + ("welcome" if welcome else "chat")
            return self._pick_line(lines, key, pool_name=name)
        except Exception as ex:
            log("[主动] 兜底池抽取失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return ""

    def _pro_grab_fullscreen_jpg(self):
        """截当前屏幕全屏，返回 (QPixmap, PIL.Image)。失败返回 (None, None)。

        只在内存里，不落盘。截图前桌宠会短暂隐藏，避免拍到宠物自己。
        """
        try:
            screen = self._screen_under_cursor()
            pix, dpr = self._grab_screen_pixmap(screen)
            if pix is None or pix.isNull():
                return None, None
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            pix.save(buf, "PNG")
            raw = bytes(buf.data())
            buf.close()
            from PIL import Image as _PILImage
            img = _PILImage.open(io.BytesIO(raw)).convert("RGB")
            return pix, img
        except Exception as ex:
            log("[主动] 截屏失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return None, None

    def _pro_fire(self, cfg, info, idle_sec, welcome=False, shot_img=None):
        """真正调用模型（后台线程），成功后弹气泡。

        shot_img: PIL.Image（主线程截好的全屏图）。None 则不发截图。
        流程：视觉模型先「看」→ 把观察结果并进聊天消息 → 聊天模型说话。
        """
        ready, base, key, model = self._proactive_chat_ready()
        if not ready:
            return
        st = self._pro_state
        recent = list(getattr(st, "recent", []) or [])
        if welcome:
            system, user = PRO.build_welcome_messages(
                cfg, info, recent, persona=persona_from_cfg(self.cfg))
        else:
            system, user = PRO.build_messages(
                cfg, info, idle_sec, recent,
                persona=persona_from_cfg(self.cfg))

        # 截图观察（聊天场景/黑名单在 _proactive_tick 的本地过滤已拦，
        # 这里再兜底一次：微信/QQ 等聊天进程不发截图）
        observe_msgs = None
        vbase, vkey, vmodel = "", "", ""
        try:
            proc_low = (info.get("proc") or "").lower()
            private_hit = PRO._hit("%s %s" % (info.get("proc") or "",
                                              info.get("title") or ""),
                                   cfg.get("private_words") or [])
            if shot_img is not None and not private_hit and \
                    not any(k in proc_low for k in
                            ("wechat", "weixin", "qq", "telegram",
                             "dingtalk", "feishu", "lark", "discord")):
                _ls = self.cfg.get("look_screen") or {}
                vbase = (vbase or (_ls.get("vision_base") or "")).strip()
                vkey = (vkey or (_ls.get("vision_key") or "")).strip()
                vmodel = (vmodel or (_ls.get("vision_model") or "")).strip()
                if vbase and vkey and vmodel:
                    from petcore.consts import LOOK_SCREEN_QUALITY_DEFAULT
                    data_url = PRO.shrink_for_vision(
                        shot_img, max_side=1024,
                        quality=int(_ls.get("quality")
                                    or LOOK_SCREEN_QUALITY_DEFAULT))
                    observe_msgs = PRO.build_observe_messages(info, data_url)
        except Exception as ex:
            log("[主动] 组装截图观察失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            observe_msgs = None

        timeout = 45
        vtimeout = min(45, int((self.cfg.get("look_screen") or {})
                               .get("timeout") or 30))
        self._pro_req_id = getattr(self, "_pro_req_id", 0) + 1
        rid = self._pro_req_id

        def work():
            observe_text = ""
            if observe_msgs:
                obs, oerr = PRO.call_chat(vbase, vkey, vmodel, "", "",
                                          timeout=vtimeout, max_tokens=200,
                                          temperature=0.2, top_p=1.0,
                                          messages=observe_msgs)
                if obs:
                    observe_text = obs.strip()
                elif oerr:
                    log("[主动] 截图观察失败（降级为无观察继续）：%s" % oerr)
            # 把观察并进聊天 user 消息
            user2 = user
            if observe_text:
                user2 = user + "\n\n【屏幕观察】\n" + observe_text
            text, err = PRO.call_chat(base, key, model, system, user2,
                                      timeout=timeout)
            if err:
                # 请求失败/超时 → 从兜底池抽一句（仍计入次数与冷却，
                # 计数在 _proactive_tick 里已经 mark_fired 了）
                log("[主动] 调用失败，改用兜底池：%s" % err)
                line = self._pro_fallback_line(welcome)
                if line:
                    self.pro_active_say.emit(line, bool(welcome))
                return
            line = PRO.clean_reply(text)
            if not line:
                log("[主动] 模型返回 SKIP（静默）")
                return
            # 防幻觉：书名号里的专有名词若不在观察/窗口信息里，重生成一次
            bad, words = PRO.looks_hallucinated(line, user2)
            if bad:
                log("[主动] 疑似幻觉（%s），重生成一次" % "、".join(words[:3]))
                retry_hint = ("\n\n【重要】上一次你提到了"
                              + "、".join(words[:3])
                              + "，但提供的画面信息里没有这些。"
                              "不要编造作品名/歌名/游戏名，只用上面出现过的内容，"
                              "或者只描述你确实看到的部分。")
                text2, err2 = PRO.call_chat(base, key, model, system,
                                            user2 + retry_hint, timeout=timeout)
                if not err2:
                    line2 = PRO.clean_reply(text2)
                    if line2:
                        bad2, _w2 = PRO.looks_hallucinated(line2, user2)
                        if not bad2:
                            line = line2        # 重试干净就采用
                        else:
                            # 还编：把可疑书名号换成中性词
                            line = PRO.strip_hallucinated(line2, _w2)
                            log("[主动] 重试仍有幻觉，已做中性化处理")
                    else:
                        log("[主动] 重试返回 SKIP，本次不搭话")
                        return
                else:
                    # 重试失败：保留原回复并中性化
                    line = PRO.strip_hallucinated(line, words)
            if not line:
                return
            if rid != getattr(self, "_pro_req_id", 0):
                return
            self.pro_active_say.emit(line, bool(welcome))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _on_proactive_say(self, line, welcome):
        """主线程：显示气泡 + 记录。"""
        pet = self.main_pet
        if pet is None:
            return
        try:
            pet.say(line)
            pet.bubble_until = pet.t * TICK / 1000.0 + 8.0   # 8 秒
            pet.update()
        except Exception as ex:
            log("[主动] 显示失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return
        st = self._pro_state
        st.mark_fire(line)
        self._pro_pending = {"line": line, "info": self._pro_last_info,
                             "ts": time.time(), "welcome": welcome}
        # 写入聊天（与「看看屏幕」一致：聊天窗口开着就实时追加，否则写文件）
        try:
            label = "[主动打招呼]" if welcome else "[主动搭话]"
            pairs = [("user", label), ("assistant", line)]
            cw = self.chat_window
            if cw is not None:
                for role, content in pairs:
                    cw.append_external(role, content)
            else:
                self._append_pairs_to_chat_file(pairs)
        except Exception as ex:
            log("[主动] 写聊天失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
        log("[主动] %s -> %s（今日第 %d 次）"
            % ("打招呼" if welcome else "搭话", line[:30], st.used))

    def _on_proactive_clicked(self):
        """用户点了主动搭话的气泡：进聊天页并带上上下文。"""
        pend = getattr(self, "_pro_pending", None)
        if not pend:
            return False
        try:
            self._pro_state.mark_clicked()
        except Exception:
            pass
        self._pro_pending = None
        # 带进聊天上下文
        try:
            self.open_chat()
            cw = self.chat_window
            if cw is not None:
                info = pend.get("info") or {}
                extra = ""
                if info.get("proc"):
                    extra = "（刚才在看 %s）" % info.get("proc")
                cw.append_external("user", "[宠物主动搭话] " + pend.get("line", ""))
                cw.append_external("assistant", pend.get("line", ""))
                log("[主动] 已带入聊天上下文%s" % extra)
        except Exception as ex:
            log("[主动] 带入聊天失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
        return True

    # ---------- 提醒（第 18 批重做） ----------
    def _rem_extras(self):
        """取 remind_extras（缺失时补默认，保证旧配置也能用）。"""
        ex = self.cfg.get("remind_extras")
        if not isinstance(ex, dict):
            ex = _default_remind_extras()
            self.cfg["remind_extras"] = ex
        return ex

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

    def set_reminder_min(self, kind, mins):
        """设置某一类的独立间隔。"""
        mins = max(1, min(600, int(mins)))
        if kind not in REMINDERS:
            return False
        reminders = {k: dict(v) for k, v in self.cfg["reminders"].items()}
        reminders[kind]["min"] = mins
        if not self._save_reminder_changes({"reminders": reminders}):
            return False
        self._rem_next[kind] = time.time() + mins * 60
        self.say_main("%s 间隔改成 %d 分钟" % (REMINDERS[kind], mins))
        self.reminder_state_changed.emit()
        return True

    def set_all_reminder_min(self, mins):
        """全部统一设置（快捷项）。"""
        mins = max(1, min(600, int(mins)))
        reminders = {k: dict(v) for k, v in self.cfg["reminders"].items()}
        for k in REMINDERS:
            reminders[k]["min"] = mins
        if not self._save_reminder_changes({"reminders": reminders}):
            return False
        self._reset_reminder_clock()
        self.say_main("全部提醒间隔改成 %d 分钟" % mins)
        self.reminder_state_changed.emit()
        return True

    def _save_reminder_changes(self, changes):
        """提醒设置只在落盘成功后生效；失败恢复原配置对象。"""
        return self.save_settings_changes(changes)

    def save_settings_changes(self, changes, *, capture_positions=True):
        """保存替换后的配置字段；调用方须先复制嵌套对象，成功后再应用副作用。"""
        missing = object()
        previous = {key: self.cfg.get(key, missing) for key in changes}
        self.cfg.update(changes)
        try:
            saved = (self.save_cfg() if capture_positions else
                     self.save_cfg(capture_positions=False))
        except Exception as ex:
            log("[设置] 保存失败: %s" % mask_secrets(str(ex)), logging.WARNING)
            saved = False
        if not saved:
            for key, value in previous.items():
                if value is missing:
                    self.cfg.pop(key, None)
                else:
                    self.cfg[key] = value
        elif "city" in changes:
            self._publish_weather_state()
        return bool(saved)

    def _pets_config_snapshot(self):
        pets = [dict(p) for p in self.cfg.get("pets", [])]
        positions = {w.pet_id: (w.x(), w.y()) for w in self.pets if w.isVisible()}
        for pet in pets:
            if pet.get("id") in positions:
                pet["x"], pet["y"] = positions[pet["id"]]
        return pets

    def _save_pets_config(self, pets):
        """宠物列表与窗口引用一起提交，预先计算的坐标不被旧窗口覆盖。"""
        if not self.save_settings_changes({"pets": pets}, capture_positions=False):
            return False
        by_id = {p["id"]: p for p in pets}
        for window in self.pets:
            if window.pet_id in by_id:
                window.pet = by_id[window.pet_id]
        self._publish_pet_state()
        return True

    def save_pet_changes(self, pet_id, changes):
        pets = self._pets_config_snapshot()
        for pet in pets:
            if pet.get("id") == pet_id:
                pet.update(changes)
                return self._save_pets_config(pets)
        return False

    def set_reminder_dnd(self, key, value):
        if key not in ("enabled", "start", "end"):
            return False
        extras = dict(self.cfg.get("remind_extras") or {})
        dnd = dict(extras.get("dnd") or DND_DEFAULT)
        if key in ("start", "end"):
            value = _valid_hhmm(str(value).strip(), "")
            if not value:
                return False
        else:
            value = bool(value)
        dnd[key] = value
        extras["dnd"] = dnd
        changes = {"remind_extras": extras}
        if key == "enabled":
            features = dict(self.cfg.get("features") or {})
            features["remind_dnd"] = value
            changes["features"] = features
        if not self._save_reminder_changes(changes):
            return False
        self.reminder_state_changed.emit()
        return True

    def reminder_status(self):
        """设置和岛共用只读快照，不清零、不保存、不改变调度。"""
        now = time.time()
        pause_reason = self._reminder_pause_reason()
        today = datetime.date.fromtimestamp(now).isoformat()
        extras = self.cfg.get("remind_extras") or {}
        counts = extras.get("done_today") or {}
        dnd = extras.get("dnd") or {}
        care = getattr(self, "_care", None)
        used = care.used if care is not None and care.day == today else {}
        health = {}
        for kind in REMINDERS:
            mins = self._rem_minutes(kind)
            health[kind] = {
                "on": self._rem_on(kind), "minutes": mins,
                "shown": int(used.get(kind) or 0),
                "confirmed": int(counts.get(kind) or 0) if counts.get("date") == today else 0,
                "snoozed_until": float(care.snoozed_until.get(kind) or 0) if care is not None else 0.0,
                # 与 _care_candidates 的动态上限保持同一口径。
                "cap": calc_daily_max(kind, mins, dnd, bool(dnd.get("enabled", True))),
            }
            health[kind]["reason"] = self._health_reminder_reason(kind, health[kind], now, extras, pause_reason)
        return {"health": health, "enabled": self.is_enabled("reminders"),
                "todo_on": self.is_enabled("remind_todo"),
                "now": now,
                "pause_reason": pause_reason,
                "dnd": self.is_enabled("remind_dnd") and bool(dnd.get("enabled", True))}

    def _health_reminder_reason(self, kind, value, now, extras, pause_reason=""):
        """只解释现有规则，不调用决策/跨天写入，也不为界面扫描系统。"""
        if not self.is_enabled("reminders"):
            return "提醒总开关关闭"
        if not value["on"]:
            return "本类提醒关闭"
        dnd = extras.get("dnd") or {}
        if (self.is_enabled("remind_dnd") and dnd.get("enabled", True)
                and self._in_time_window(datetime.datetime.fromtimestamp(now),
                                         dnd.get("start") or "22:00", dnd.get("end") or "08:00")):
            return "免打扰时段中"
        if pause_reason:
            return pause_reason
        care = getattr(self, "_care", None)
        if care is not None:
            if care.global_muted_left(now) > 0:
                return "全局静默中"
            if care.global_left(now) > 0:
                return "等待当前提醒间隔结束"
            if care.startup_grace_left(now) > 0:
                return "启动保护中"
            if care.is_kind_muted_today(kind, now):
                return "本类今日已静默"
            if care.day == datetime.date.fromtimestamp(now).isoformat() and care.is_streak_blocked(kind):
                return "本类今日暂停提醒"
        if value["cap"] > 0 and value["shown"] >= value["cap"]:
            return "今日已达提醒上限"
        if value["snoozed_until"] > now:
            return "本次延后尚未到时"
        if care is not None:
            if care.cooldown_left(kind, now, max(60, value["minutes"] * 60)) > 0:
                return "提醒间隔尚未到时"
            if care.day == datetime.date.fromtimestamp(now).isoformat() and care.defer_left(kind, now) > 0:
                return "等待原队列重试"
        return ""  # 到时还需系统静默、原队列等二次检查，不承诺准确触发时间。

    def test_reminder(self, kind, finished):
        """源码设置的受规则约束预览，确认/稍后都只关闭，不写正式记录。"""
        completed = False
        def result(shown, reason=""):
            nonlocal completed
            if not completed:
                completed = True
                finished(bool(shown), reason)
        if kind not in REMINDERS:
            result(False, "不支持的提醒类型")
            return False
        reason = self.reminder_status()["health"][kind]["reason"]
        if not reason:
            blocked, reason = self._remind_blocked()
            if not blocked:
                reason = "截图期间暂停显示" if self._capture_hidden else ""
        if not reason and (getattr(self, "_remind_firing", False) or self._reminder_spacing_blocked()):
            reason = "已有提醒或提醒之间的缓冲间隔"
        if reason:
            result(False, reason)
            return False
        received = self._fire_reminder(kind, test=True, on_result=result)
        if not received:
            result(False, "当前显示条件不允许，请稍后重试")
        return received

    def reminder_snooze_minutes(self):
        """按钮文案和实际延后共用原配置校验，不维护第二份默认值。"""
        try:
            return max(1, min(120, int((self.cfg.get("remind_extras") or {}).get("snooze_min")
                                     or REMIND_SNOOZE_MIN)))
        except (TypeError, ValueError, OverflowError):
            return REMIND_SNOOZE_MIN

    def reminder_snoozed_until(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """只读实际保存的延后时间，供操作成功后的显示使用。"""
        if kind in REMINDERS:
            care = getattr(self, "_care", None)
            return float(care.snoozed_until.get(kind) or 0) if care is not None else 0.0
        entries = (self.cfg.get("remind_extras") or {}).get(
            "todos" if kind == "todo" else "schedules") or []
        entry_id = todo_id if kind == "todo" else schedule_id
        item = next((item for item in entries if item.get("id") == entry_id), {})
        if TE.is_event(item):
            return TE.snoozed_until(item, todo_delivery)
        return float(item.get("snoozed_until") or 0)

    # ---- 免打扰 ----
    def _in_dnd(self, now=None):
        """当前是否处于免打扰时段（支持跨午夜，如 22:00~08:00）。

        features.remind_dnd 与 remind_extras.dnd.enabled 任一关闭都不启用；
        勾选框（_set_dnd）会同时写两处，保持一致。
        """
        if not self.is_enabled("remind_dnd"):
            return False
        dnd = self._rem_extras().get("dnd") or {}
        if not dnd.get("enabled", True):
            return False
        try:
            cur = now or datetime.datetime.now()
            nowm = cur.hour * 60 + cur.minute
            sh, sm = [int(x) for x in (dnd.get("start") or "22:00").split(":")]
            eh, em = [int(x) for x in (dnd.get("end") or "08:00").split(":")]
            start, end = sh * 60 + sm, eh * 60 + em
        except Exception:
            return False
        if start == end:
            return False
        if start < end:
            return start <= nowm < end
        return nowm >= start or nowm < end      # 跨午夜

    def _notification_paused(self):
        """系统忙碌 / 全屏 / 演示保护独立于用户设置的免打扰时段。"""
        try:
            # QUNS_BUSY(2) / QUNS_RUNNING_D3D_FULL_SCREEN(3) / QUNS_PRESENTATION_MODE(4)
            state = ctypes.c_int(0)
            hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
            if hr == 0 and state.value in (2, 3, 4):
                return True
        except Exception:
            pass
        return False

    def _care_busy(self):
        """复用原忙碌检查，把结果供界面只读；不为显示新增系统扫描。"""
        blocked, reason = self._care_busy_reason()
        previous = getattr(self, "_reminder_busy_snapshot", None)
        self._reminder_busy_snapshot = (time.monotonic(), blocked, reason)
        if previous is None or previous[1:] != (blocked, reason):
            self.reminder_state_changed.emit()
        return blocked, reason

    def _reminder_pause_reason(self):
        """读最近系统检查与即时本地交互；过期结果不冒充当前状态。"""
        if self._capture_hidden:
            return "截图期间暂停显示"
        snapshot = getattr(self, "_reminder_busy_snapshot", None)
        if snapshot is not None and 0 <= time.monotonic() - snapshot[0] <= 2.5:
            if snapshot[1] and snapshot[2] in ("锁屏", "空闲/离开", "全屏/演示模式"):
                return snapshot[2]
        dnd = (self.cfg.get("remind_extras") or {}).get("dnd") or {}
        if (self.is_enabled("remind_dnd") and dnd.get("enabled", True)
                and self._in_time_window(datetime.datetime.fromtimestamp(time.time()),
                                         dnd.get("start") or "22:00", dnd.get("end") or "08:00")):
            return "免打扰时段中"
        blocked, reason = self._reminder_interaction_busy()
        return reason if blocked else ""

    def _care_busy_reason(self):
        """统一静默判断：返回 (是否忙碌, 原因)。只写类型，不写内容。

        顺序：锁屏 → 空闲/离开 → 全屏/游戏/演示 → 勿扰时段
              → 翻唱中 → 语音播放中 → 聊天窗口输入中
        """
        # 1) 锁屏
        try:
            if PRO.screen_locked():
                return True, "锁屏"
        except Exception:
            pass
        # 2) 空闲/离开（用户不活跃时不打扰）
        try:
            idle = PRO.input_idle_seconds()
            cfg = self.proactive_cfg()
            idle_min = max(1, int(cfg.get("idle_min") or 10))
            if idle >= idle_min * 60:
                return True, "空闲/离开"
        except Exception:
            pass
        # 3) 全屏 / 游戏 / 演示模式
        try:
            if self._notification_paused():
                return True, "全屏/演示模式"
        except Exception:
            pass
        # 4) 勿扰时段
        try:
            if self._in_dnd():
                return True, "免打扰时段"
        except Exception:
            pass
        return self._reminder_interaction_busy()

    def _reminder_interaction_busy(self):
        """原本地交互拦截共用一处；不查询系统、不写数据。"""
        # 4.5) 已有提醒气泡在显示 → 本轮直接跳过，不排队重试
        try:
            island = getattr(self, "_island", None)
            if island is not None and island._editing:
                return True, "提醒编辑中"
            if island is not None and island.active:
                return True, "已有提醒显示中"
            pet = self.main_pet
            if pet is not None and getattr(pet, "remind_text", ""):
                return True, "已有提醒显示中"
        except Exception:
            pass
        # 5) 正在翻唱
        try:
            cw = self.chat_window
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return True, "翻唱中"
        except Exception:
            pass
        # 6) 正在播放语音（_voice_player 是属性，不是方法）
        try:
            pl = getattr(self, "_voice_player", None)
            if pl is not None and hasattr(pl, "is_playing"):
                if pl.is_playing():
                    return True, "语音播放中"
        except Exception:
            pass
        # 7) 聊天窗口正在输入
        try:
            cw = self.chat_window
            if cw is not None and cw.isVisible():
                inp = getattr(cw, "input", None)
                if inp is not None and inp.hasFocus():
                    if (inp.toPlainText() or "").strip():
                        return True, "聊天输入中"
        except Exception:
            pass
        return False, ""

    def _remind_blocked(self):
        """返回 (是否阻塞, 原因)。保留签名，内部走统一静默判断。"""
        if not self.is_enabled("reminders"):
            return True, "功能关闭"
        return self._care_busy()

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

    def mute_care_kind(self, kind):
        """「别提这个」：该类当天不再出现；连续多天则提示是否关闭。"""
        self._care_last_acked = True     # 已处理，不算忽略
        try:
            if self._care is None:
                return
            days = self._care.mute_kind_today(kind)
            name = CARE_KINDS.get(kind, {}).get("name") or kind
            self.say_main("好，今天不提%s了。" % name)
            if days >= 3:
                # 连续多天：提示可以永久关闭
                self.say_main("连着 %d 天都不想提%s……"
                              "要不要去设置里把它关掉？" % (days, name))
                log("[关心] %s 连续 %d 天被别提，已提示关闭" % (kind, days))
            # 关掉当前气泡
            if self.main_pet is not None:
                self.main_pet.hide_remind_bubble()
            # 不管哪种回复，都要回原位
            self._return_pet_after_remind()
        except Exception as ex:
            log("[关心] mute 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _clear_care_mute(self):
        """取消全局静默。"""
        try:
            if self._care is not None:
                self._care.clear_mute_all()
            self.say_main("好，那我又可以啰嗦了。")
        except Exception as ex:
            log("[关心] 取消静默失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def mute_care_all(self, hours=4):
        """「别吵我」：全局静默 N 小时。"""
        try:
            if self._care is None:
                return
            self._care.mute_all(hours)
            self.say_main("好，%d 小时内不吵你。" % int(hours))
            if self.main_pet is not None:
                self.main_pet.hide_remind_bubble()
            # 不管哪种回复，都要回原位
            self._return_pet_after_remind()
        except Exception as ex:
            log("[关心] 全局静默失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _care_candidates(self, now_dt=None):
        """构造引擎候选列表：[(kind, cooldown_sec, daily_max)]。

        water/stand/eyes 的冷却沿用用户在设置里配的间隔
        （cfg["reminders"][kind]["min"]），不用新默认值。
        """
        out = []
        # 主动搭话（阶段⑤）：由 proactive 自己判断时段/状态，
        # 这里只提供候选以便引擎统一冷却与上限。
        try:
            if self.proactive_cfg().get("enabled"):
                spec_c = CARE_KINDS.get("chat") or {}
                cd_c = max(60, int(float(self.proactive_cfg().get(
                    "cooldown_min") or 20) * 60))
                out.append(("chat", cd_c, int(spec_c.get("daily_max") or 8)))
        except Exception:
            pass
        for kind in REMINDERS:
            try:
                if not self._rem_on(kind):
                    continue
            except Exception:
                continue
            spec = CARE_KINDS.get(kind) or {}
            try:
                mins = int(self._rem_minutes(kind))
                cd = max(60, mins * 60)
            except Exception:
                mins = DEFAULT_REMIND_MIN_BY_KIND.get(kind, 45)
                cd = mins * 60
            # 方案 B：每日上限按「可用时长 / 间隔」自动算，不再写死
            try:
                ex = self._rem_extras()
                dnd = ex.get("dnd") or {}
                dmax = calc_daily_max(kind, mins, dnd,
                                      bool(dnd.get("enabled", True)))
            except Exception:
                dmax = int(spec.get("daily_max") or 0)
            out.append((kind, cd, int(dmax)))
        return out

    # ---------- 记忆回访（阶段④）----------

    def _care_revisit_tick(self, now=None):
        """检查今天有没有该回访的记忆（事件当天/第二天）。

        模板拼接，不调模型。每条记忆最多回访一次。
        回访消息写进「最近活跃的会话」，不依赖当前显示。
        """
        try:
            if self._care is None or self.memory is None:
                return
            cur = float(now if now is not None else time.time())
            # 每天最多回访 2 次（与 CARE_KINDS 里 memory 的上限一致）
            if self._care.used_today("memory") >= 2:
                return
            # 全局静默 / 冷却 / 互斥
            if self._care.global_muted_left(cur) > 0:
                return
            if self._care.global_left(cur) > 0:
                return
            if self._care.startup_grace_left(cur) > 0:
                return
            if self._care.cooldown_left("memory", cur, 240 * 60) > 0:
                return
            pend = self.memory.pending_revisits()
            if not pend:
                return
            m = pend[0]
            # 判断是当天还是第二天
            import datetime as _dt
            today = _dt.date.today()
            try:
                d = _dt.date.fromisoformat(m.get("event_date") or "")
            except Exception:
                self.memory.mark_revisited(m.get("id"))
                return
            delta = (today - d).days
            pool = (REVISIT_TODAY_LINES if delta == 0
                    else REVISIT_YESTERDAY_LINES)
            what = self._revisit_what(m.get("text") or "")
            if not what:
                # 抽不出像样的事件名：标记跳过，别用占位词硬凑
                self.memory.mark_revisited(m.get("id"))
                log("[记忆] 记忆 #%s 抽不出事件名，跳过回访" % m.get("id"))
                return
            line = self._pick_line(
                pool, "revisit",
                pool_name=("REVISIT_TODAY_LINES" if delta == 0
                           else "REVISIT_YESTERDAY_LINES"),
            ).replace("{what}", what)
            # 写进最近活跃的会话（不依赖当前显示）
            self._care_revisit_say(line, m)
        except Exception as ex:
            log("[记忆] 回访检查失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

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

    def _care_revisit_say(self, line, mem_item):
        """把回访消息写进最近活跃的会话。"""
        try:
            sid = self._most_recent_session_id()
            if not sid:
                return
            # 标记已回访（先标记，避免失败后重复）
            self.memory.mark_revisited(mem_item.get("id"))
            cw = self.chat_window
            if cw is not None:
                cw.append_external_to_session(sid, "assistant", line)
            else:
                # 聊天窗口没开：直接写文件
                self._append_to_session_file(sid, line)
            try:
                self._care.mark_fired("memory")
            except Exception:
                pass
            log("[记忆] 已回访记忆 #%s（会话 %s）"
                % (mem_item.get("id"), sid))
            try:
                self.say_main(self._first_sentence(line))
            except Exception:
                pass
        except Exception as ex:
            log("[记忆] 回访写入失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    @staticmethod
    def _pick_recent_session(sessions):
        """从会话列表挑最近活跃的一个。

        排序键：(updated 时间, 最后一条消息的 ts, 消息数)。
        updated 精度只到秒，同秒创建的两个会话要靠后两个键区分。
        """
        def key(s):
            upd = s.get("updated") or ""
            msgs = s.get("messages") or []
            last_ts = 0.0
            for x in reversed(msgs):
                try:
                    last_ts = float(x.get("ts") or 0)
                    if last_ts > 0:
                        break
                except Exception:
                    continue
            return (upd, last_ts, len(msgs))
        try:
            return max(sessions, key=key) if sessions else None
        except Exception:
            return None

    def _most_recent_session_id(self):
        """找最近活跃的会话 id。"""
        try:
            cw = self.chat_window
            if cw is not None:
                best = self._pick_recent_session(cw.sessions or [])
                if best is not None:
                    return best.get("id")
        except Exception:
            pass
        # 退化为读 chats.json
        try:
            import json as _json
            with open(CHAT_PATH, "r", encoding="utf-8") as f:
                d = _json.load(f)
            best = self._pick_recent_session(d.get("sessions") or [])
            if best is not None:
                return best.get("id")
        except Exception:
            pass
        return None

    def _append_to_session_file(self, sid, line):
        """聊天窗口没开时直接写 chats.json。"""
        try:
            import json as _json
            with open(CHAT_PATH, "r", encoding="utf-8") as f:
                d = _json.load(f)
            for s in (d.get("sessions") or []):
                if s.get("id") == sid:
                    s.setdefault("messages", []).append(
                        {"role": "assistant", "content": line,
                         "ts": time.time()})
                    s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    break
            tmp = CHAT_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                _json.dump(d, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CHAT_PATH)
        except Exception as ex:
            log("[记忆] 直接写会话失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _care_live_line(self, kind):
        """实时生成一句提醒台词。返回句子或空串（空 = 回落固定台词）。

        约束：
          - 开关关闭 → 直接返回空
          - 人设为空 → 直接返回空（无风格可生成）
          - 达到每日上限 → 返回空
          - 3 秒超时 / 请求失败 / 校验不通过 → 返回空
        只替换「说什么」，不影响冷却、上限、静默、启动保护。
        """
        try:
            if not self.is_enabled("care_live_generate"):
                return ""
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg, LIVE_GEN_DAILY_MAX
            p = persona_from_cfg(self.cfg)
            if not p:
                return ""
            if self._care is not None:
                if self._care.live_gen_left(daily_max=LIVE_GEN_DAILY_MAX) <= 0:
                    log("[提醒] 实时生成已达今日上限，回落固定台词")
                    return ""
            _b, _k, _m = self._chat_cfg()
            if not (_b and _k and _m):
                return ""
            okk, line, why = PL.live_generate_one(
                "%s_LINES" % kind.upper(), p, (_b, _k, _m), APP_DIR,
                scene=REMINDERS.get(kind, kind))
            if not okk:
                log("[提醒] 实时生成回落（%s）" % why)
                return ""
            if self._care is not None:
                self._care.note_live_generate()
            log("[提醒] 实时生成成功（今日第 %d 次）"
                % (self._care.live_gen_used_today()
                   if self._care is not None else 0))
            return line
        except Exception as ex:
            log("[提醒] 实时生成异常: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return ""

    def _care_check_ignored(self, now=None):
        """检查上一条关心气泡是否超时未被处理（= 忽略）。

        健康提醒超时只结束本次显示，不参与未点击降频；
        主动搭话与记忆回访保留原降频，待办/日程不算忽略。
        """
        try:
            island = getattr(self, "_island", None)
            if island is not None and island.active:
                return  # 悬停延长时不能把仍显示的岛提醒提前判为忽略。
            kind = getattr(self, "_care_last_kind", None)
            if not kind or kind not in CARE_KINDS:
                return
            if getattr(self, "_care_last_acked", True):
                return
            ts = float(getattr(self, "_care_last_ts", 0) or 0)
            if ts <= 0:
                return
            cur = float(now if now is not None else time.time())
            # 气泡 12 秒后消失，再留 3 秒余量判定
            if cur - ts < REMIND_BUBBLE_HOLD + 3:
                return
            # 已超时未处理 → 记忽略（只记一次）
            self._care_last_acked = True
            self._care_last_kind = None
            if self._care is not None:
                self._care.note_ignored(kind)
        except Exception as ex:
            log("[关心] 忽略检测失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)

    def _care_tick(self, now=None, blocked=False):
        """每个检查周期调用一次：最多挑一条触发。

        计数规则：只有气泡显示成功回调才 mark_fired；
        被拦住时 mark_deferred（不消耗次数、不进入正式冷却）。
        """
        try:
            if getattr(self, "_care", None) is None:
                return
            if self._remind_firing:
                return
            cur = float(now if now is not None else time.time())
            self._care.roll_day(cur)
            # 上一次提醒气泡已超时且未处理 → 记为「忽略」
            self._care_check_ignored(cur)
            # 记忆回访（阶段④）：每天最多 2 次
            self._care_revisit_tick(cur)
            # 时间窗口（sleep/meal）按真实本地时间判断
            now_dt = datetime.datetime.fromtimestamp(cur)
            cands = self._care_candidates(now_dt)
            if not cands:
                return
            kind, why = self._care.pick_next(cur, cands)
            if kind is None:
                return
            # 统一静默判断（引擎外再确认一次，双闸门）
            busy, reason = self._care_busy()
            if busy:
                # 气泡显示中：直接跳过本轮，不算顺延（否则会排队堆积）
                if reason == "已有提醒显示中":
                    return
                log("[关心] %s 顺延（%s）" % (kind, reason))
                self._care.mark_deferred(kind, cur)
                return
            if blocked:
                log("[关心] %s 顺延（提醒总开关阻塞）" % kind)
                self._care.mark_deferred(kind, cur)
                return
            # 真正触发；_fire_reminder 内部还有 _in_dnd 二次判断
            fired = False

            def _on_shown(k=kind):
                shown_at = time.time()
                self._care.mark_fired(k, shown_at)
                # 同步旧的 _rem_next，保持设置界面显示一致。
                self._rem_next[k] = shown_at + self._rem_minutes(k) * 60
                self.reminder_state_changed.emit()

            try:
                fired = bool(self._fire_reminder(kind, on_shown=_on_shown))
            except Exception as ex:
                log("[关心] %s 触发异常: %s: %s"
                    % (kind, type(ex).__name__, ex), logging.WARNING)
            if not fired:
                # 被 _fire_reminder 二次判断拦住：不消耗次数
                log("[关心] %s 被二次判断拦住，顺延（pet=%s remind_text=%r）"
                    % (kind, self.main_pet is not None,
                       getattr(self.main_pet, "remind_text", None)))
                self._care.mark_deferred(kind, cur)
        except Exception as ex:
            log("[关心] 调度异常: %s: %s"
                % (type(ex).__name__, ex), logging.ERROR)

    # ---- 今日计数 ----
    def _done_today(self):
        """取今日计数；跨天自动清零。"""
        ex = self._rem_extras()
        dt = ex.get("done_today")
        if not isinstance(dt, dict):
            dt = {"date": "", "water": 0, "stand": 0, "eyes": 0, "todo": 0}
            ex["done_today"] = dt
        today = datetime.date.today().strftime("%Y-%m-%d")
        if dt.get("date") != today:
            dt["date"] = today
            for k in ("water", "stand", "eyes", "todo"):
                dt[k] = 0
            self.save_cfg()
        return dt

    def _bump_done(self, kind):
        dt = self._done_today()
        key = kind if kind in ("water", "stand", "eyes") else "todo"
        dt[key] = int(dt.get(key, 0)) + 1
        self.save_cfg()

    # ---- 核心：触发一次提醒 ----
    def reminder_sound_enabled(self, kind, todo_id=None):
        """旧记录沿用提示音；每条待办的通知选择不改变原提醒准入规则。"""
        if kind == "todo" and todo_id:
            item = next((row for row in self._rem_extras().get("todos") or []
                         if row.get("id") == todo_id), None)
            return (item or {}).get("notify", "sound") != "text"
        return True

    def _fire_reminder(self, kind, text=None, title=None, icon=None, todo_id=None,
                       schedule_id=None, on_shown=None, test=False, on_result=None,
                       todo_delivery=None, todo_batch=None):
        """开始提醒流程；True 只表示已接收，记账由气泡成功后的 on_shown 完成。"""
        # ===== 诊断：记录调用栈（定位重复触发来源，稳定后移除）=====
        try:
            import traceback as _tb
            _st = _tb.extract_stack()
            # 只取本项目内的帧，跳过 Qt 内部
            _frames = []
            for _f in _st[:-1]:
                if "dafeiyu-pet" in (_f.filename or ""):
                    _frames.append("%s:%d %s" % (
                        os.path.basename(_f.filename), _f.lineno, _f.name))
            log("[诊断] _fire_reminder(%s) 调用栈: %s"
                % (kind, " <- ".join(reversed(_frames[-6:])) or "(空)"))
        except Exception:
            pass
        if not self.is_enabled("reminders"):
            log("[提醒] %s 被跳过（功能关闭）" % kind)
            return False
        if self._in_dnd():
            log("[提醒] %s 被跳过（免打扰时段）" % kind)
            return False
        if self._reminder_spacing_blocked():
            return False
        # 已有提醒气泡在显示，或正在触发流程中 → 不叠加
        # 注意：气泡是延迟 200ms 才显示的（_begin_remind_at_pet 里 _show），
        # 所以必须用独立的「触发中」标志，不能只看 remind_text。
        try:
            pet0 = self.main_pet
            if getattr(self, "_remind_firing", False):
                log("[诊断] %s 被拦：_remind_firing=True" % kind)
                return False
            if pet0 is not None and getattr(pet0, "remind_text", ""):
                log("[诊断] %s 被拦：remind_text=%r"
                    % (kind, pet0.remind_text[:20]))
                return False
        except Exception:
            pass
        self._remind_firing = True
        log("[诊断] %s 通过防叠加检查，_remind_firing 置 True" % kind)

        def _unfire():
            """解除「触发中」标志（所有提前返回路径都要调）。"""
            self._remind_firing = False

        try:
            if text is None:
                # 先试实时生成；失败/超时/超限仍沿用原有固定台词回落。
                text = None if test else self._care_live_line(kind)
                if not text:
                    pool = REMIND_LINES.get(kind) or ["该休息一下了。"]
                    text = self._pick_line(pool, "remind_" + kind,
                                           pool_name="%s_LINES" % kind.upper())
        except Exception as ex:
            _unfire()
            log("[提醒] 台词准备失败: %s" % ex, logging.WARNING)
            return False
        icon = icon or REMIND_ICONS.get(kind, REMIND_ICON_CLOCK)
        log("[提醒] %s -> %s" % (REMINDERS.get(kind, kind), text))

        # 内置岛只承接已选种类；不移动宠物、不同时显示第二份气泡。
        # 仍在原队列里记账，失败不能消耗 due / 冷却 / 每日次数。
        island = getattr(self, "_island", None)
        if island is not None and not TEST_MODE and kind in ("todo", "water", "stand", "eyes"):
            ctx = {"text": text, "icon": icon, "kind": kind,
                   "todo_id": todo_id, "schedule_id": schedule_id,
                   "todo_delivery": todo_delivery,
                   "todo_batch": todo_batch,
                   "sound": self.reminder_sound_enabled(kind, todo_id),
                   "on_shown": on_shown, "test": test, "on_result": on_result}
            self._remind_pending = ctx
            delivered = False
            try:
                blocked, _reason = self._remind_blocked()
                result = False if blocked or not self._event_delivery_valid(todo_batch) else island.deliver(ctx)
                if result is not None:
                    delivered = bool(result)
                    if delivered and not test:
                        self._care_last_kind = kind
                        self._care_last_ts = time.time()
                        self._care_last_acked = False
                        if callable(on_shown):
                            on_shown()
                    self._finish_reminder_delivery(ctx, shown=delivered)
                    return delivered
                # 岛已关闭：解除接收锁，继续下方原宠物气泡流程。
                self._remind_pending = None
            except Exception as ex:
                self._finish_reminder_delivery(ctx, shown=delivered)
                log("[灵动岛] 提醒承接失败: %s" % mask_secrets(str(ex)), logging.WARNING)
                return delivered

        pet = self.main_pet
        if pet is None:
            _unfire()
            return False

        # 全屏 / 演示模式：不移动、不弹气泡，跳过本轮
        if self._notification_paused():
            log("[提醒] %s 全屏/演示模式 → 跳过" % kind)
            _unfire()
            return False

        # ---- 记录回位原点（所有拦截判断之后，被拦时不留残留）----
        # 只在为空时记录：提醒进行中（走动/气泡/回位途中）再触发新提醒，
        # 沿用旧原点，不用当前位置覆盖，否则回位会回到半路。
        try:
            if getattr(pet, "remind_origin", None) is None:
                pet.remind_origin = (pet.x(), pet.y())
                pet.remind_user_moved = False
        except Exception:
            pet.remind_origin = None

        ctx = {"text": text, "icon": icon, "kind": kind,
               "todo_id": todo_id, "schedule_id": schedule_id,
               "todo_delivery": todo_delivery,
               "todo_batch": todo_batch,
               "on_shown": on_shown, "test": test, "on_result": on_result}
        self._remind_pending = ctx
        try:
            # 走动被拖拽打断或隐藏冻结时，不能永久占住触发锁。
            QTimer.singleShot(10000, lambda c=ctx: self._finish_reminder_delivery(c))
            # 被拖拽中：不移动，直接就地提醒
            if getattr(pet, "dragging", False):
                self._begin_remind_at_pet(pet, ctx)
                return True

            # 隐藏中 → 先显示
            try:
                if not pet.isVisible():
                    pet.show()
                    pet.raise_()
            except Exception as ex:
                log("[提醒] 显示宠物失败: %s" % ex, logging.WARNING)

            # 原地提醒，动作照常播；旧配置的中央移动开关不再参与。
            self._begin_remind_at_pet(pet, ctx, animate=True)
            return True
        except Exception as ex:
            self._finish_reminder_delivery(ctx)
            log("[提醒] 触发流程失败: %s" % ex, logging.WARNING)
            return False

    def _finish_reminder_delivery(self, ctx, shown=False):
        """只解除当前这一轮；过期回调不能解除新提醒的触发锁。"""
        if self._remind_pending is not ctx:
            return
        self._remind_pending = None
        self._remind_firing = False
        if shown:
            # 只在实际显示成功后追踪气泡；接收失败不消耗缓冲时间。
            island = getattr(self, "_island", None)
            self._remind_spacing_pet = (island.window if island is not None and island.active
                                       else self.main_pet)
        if not shown:
            try:
                if not ctx.get("test") and self._care is not None and ctx["kind"] in CARE_KINDS:
                    self._care.mark_deferred(ctx["kind"])
                pet = self.main_pet
                if pet is not None:
                    pet.cancel_remind_walk()
                    self._return_pet_after_remind()
            except Exception as ex:
                log("[提醒] 失败流程清理异常: %s" % ex, logging.WARNING)
        callback = ctx.get("on_result")
        if callable(callback):
            callback(shown, "" if shown else "显示前条件改变或窗口暂不可用，请稍后重试")

    def _begin_remind_at_pet(self, pet, ctx, animate=True):
        """宠物已就位：转正面 → 播动作 → 200ms 后弹气泡。

        rest_until 由气泡生命周期控制（见 pet_window 的 _sync_remind_rest），
        不再固定 +5 秒；气泡消失或点按钮并回位完成后才解除。
        """
        if self._remind_pending is not ctx:
            return
        text = ctx["text"]
        icon = ctx["icon"]
        kind = ctx["kind"]
        try:
            pet._interrupt_combo()
            pet.target = None
            pet.raise_()
            # 到达后先转正面
            try:
                pet._set_dir("down")
            except Exception:
                pass
            if animate:
                # 提醒动作：优雅女仆舞，循环播放直到气泡结束（不冷却、不打断）
                if pet._start_frame_anim("idle_maid"):
                    pet._frame_loop = True       # 强制循环，避免播完停住
                    pet._frame_hold = False
                else:
                    pet._play_temp("remind", total=1.6)
        except Exception as ex:
            log("提醒动作失败: %s" % ex, logging.WARNING)

        # 动作先起，200ms 后再弹气泡（让动作先被看见）
        # 防重入：同一份 ctx 只允许显示一次气泡（防止 singleShot 与
        # 立即调用、或走动 on_done 与 singleShot 双触发导致连发多条）
        _shown = {"done": False}

        def _show():
            if self._remind_pending is not ctx:
                return
            if _shown["done"]:
                log("[诊断] %s 重复 _show，已忽略（防重入生效）" % kind)
                return
            _shown["done"] = True
            # 诊断：记录 _show 的调用来源
            try:
                import traceback as _tb
                _st = _tb.extract_stack()
                _fr = ["%s:%d %s" % (os.path.basename(_f.filename),
                                     _f.lineno, _f.name)
                       for _f in _st[:-1]
                       if "dafeiyu-pet" in (_f.filename or "")]
                log("[诊断] %s _show 调用来源: %s"
                    % (kind, " <- ".join(reversed(_fr[-5:])) or "(空)"))
            except Exception:
                pass
            delivered = False
            try:
                # 延迟期间环境可能变化，显示前仍走原来的静默/总开关。
                blocked, _reason = self._remind_blocked()
                if blocked or pet is not self.main_pet or not self._event_delivery_valid(ctx.get("todo_batch")):
                    return
                if ctx.get("test") and (self._capture_hidden or self.reminder_status()["health"][kind]["reason"]):
                    return
                pet.remind_todo_delivery = ctx.get("todo_delivery")
                if self._show_remind_bubble(pet, text, icon, kind,
                                            ctx.get("todo_id"), ctx.get("schedule_id")):
                    delivered = True
                    pet.remind_test = bool(ctx.get("test"))
                    if not ctx.get("test"):
                        self._care_last_kind = kind
                        self._care_last_ts = time.time()
                        self._care_last_acked = False
                        callback = ctx.get("on_shown")
                        if callable(callback):
                            callback()
            except Exception as ex:
                log("提醒气泡失败: %s" % ex, logging.WARNING)
            finally:
                # 气泡已显示（或失败）→ 解除「触发中」标志，
                # 后续由 remind_text 非空继续拦住叠加
                self._finish_reminder_delivery(ctx, shown=delivered)
                log("[诊断] %s 气泡显示完成，_remind_firing 置 False，"
                    "remind_text=%r" % (kind,
                                        getattr(pet, "remind_text", "")[:20]))

        try:
            QTimer.singleShot(200, _show)
        except Exception:
            _show()


    def _bring_pet_visible(self, pet):
        """把宠物挪到屏幕内可见位置并置顶。"""
        try:
            geo = pet._work_area()
            x, y = pet.x(), pet.y()
            nx = max(geo.left() + 8, min(geo.right() - pet.width() - 8, x))
            ny = max(geo.top() + 8, min(geo.bottom() - pet.height() - 8, y))
            if (nx, ny) != (x, y):
                pet.move(int(nx), int(ny))
                pet._body_state()
            pet.show()
            pet.raise_()
        except Exception as ex:
            log("提醒置顶失败: %s" % ex, logging.DEBUG)

    def _show_remind_bubble(self, pet, text, icon, kind, todo_id=None, schedule_id=None):
        """显示加大的提醒气泡（带图标 + 两个按钮），12 秒后自动消失。"""
        try:
            pet.show_remind_bubble(text, icon, kind,
                                   hold=REMIND_BUBBLE_HOLD,
                                   todo_id=todo_id, schedule_id=schedule_id)
            shown = bool(pet.remind_text) and pet._remind_active()
            if shown and not TEST_MODE and self.reminder_sound_enabled(kind, todo_id):
                try:
                    pet._play_remind_sound()
                except Exception:
                    pass  # 声音失败不影响已经成功显示的文字，也不能重复送达。
            return shown
        except Exception as ex:
            log("提醒气泡失败: %s" % ex, logging.WARNING)
            self.say_main(text)
            return False

    def _return_pet_after_remind(self):
        """提醒结束后走回提醒前的位置（用户拖拽过则不回位）。

        回位完成后才解除 rest_until（气泡期间宠物保持休息）。
        """
        pet = self.main_pet
        if pet is None:
            return
        if getattr(pet, "remind_user_moved", False):
            log("[提醒] 用户拖拽过，取消回位")
            pet.remind_origin = None
            try:
                pet._suppress_turn_lines = False
            except Exception:
                pass
            self._release_remind_rest(pet)
            return
        origin = getattr(pet, "remind_origin", None)
        if not origin:
            try:
                pet._suppress_turn_lines = False
            except Exception:
                pass
            self._release_remind_rest(pet)
            return
        try:
            tx, ty = origin
            pet.remind_origin = None
            # 回位期间禁止转身台词，避免盖掉「知道了」的短回话
            pet._suppress_turn_lines = True
            if not pet._anim_enabled():
                pet.move(int(tx), int(ty))
                pet._clamp_into_work_area()
                pet._suppress_turn_lines = False
                self._release_remind_rest(pet)
                return
            # 回位走动完成后解除 rest（用 on_done，而不是立刻清）
            def _arrived(p=pet):
                p._suppress_turn_lines = False
                self._release_remind_rest(p)
            pet.remind_walk_to(int(tx), int(ty), on_done=_arrived)
        except Exception as ex:
            log("[提醒] 回位失败: %s" % ex, logging.WARNING)
            try:
                pet._suppress_turn_lines = False
            except Exception:
                pass
            self._release_remind_rest(pet)

    def _release_remind_rest(self, pet):
        """解除提醒期间的休息锁（回位完成后调用）。"""
        try:
            # 回位完成 → 解除防重入锁，允许下次提醒确认
            self._ack_inflight = False
        except Exception:
            pass
        try:
            if pet is None:
                return
            # 睡觉状态（rest 远大于现在）不要误清
            now_ms = pet.t * TICK
            if getattr(pet, "_idle_stage", "normal") == "sleep":
                return
            if pet.rest_until > now_ms + 30000:
                return
            pet.rest_until = 0
            pet.update()
        except Exception as ex:
            log("[提醒] 解除休息失败: %s" % ex, logging.DEBUG)

    def _remind_reply(self, pool, key):
        """提醒回话：随机取一条，避免连续重复。"""
        try:
            return self._pick_line(pool, "remind_reply_" + key)
        except Exception:
            return pool[0] if pool else ""

    def _say_short(self, text, hold=REMIND_ACK_HOLD):
        """宠物冒一句短气泡（默认 1.5 秒）。"""
        pet = self.main_pet
        if pet is None or not text:
            return
        try:
            pet.bubble_inner = False
            pet.bubble_text = text
            pet.bubble_until = pet.t * TICK / 1000.0 + max(0.6, float(hold))
            pet.last_line = text
            # 锁定这段时间：其他来源（转身/动作链/点击回应）不许覆盖这句
            pet._short_line_lock_until = pet.bubble_until
            pet.update()
        except Exception as ex:
            log("[提醒] 短气泡失败: %s" % ex, logging.DEBUG)

    def _close_test_reminder(self, kind, todo_id=None, schedule_id=None):
        island = getattr(self, "_island", None)
        ctx = island.window.reminder if island is not None else None
        if (ctx and ctx.get("test") and ctx["kind"] == kind
                and ctx.get("todo_id") == todo_id and ctx.get("schedule_id") == schedule_id):
            return True  # 岛由 respond 清理，保持原页面与焦点恢复逻辑。
        pet = self.main_pet
        if (pet is not None and getattr(pet, "remind_test", False)
                and pet.remind_text and pet.remind_kind == kind
                and pet.remind_todo_id == todo_id and pet.remind_schedule_id == schedule_id):
            pet.hide_remind_bubble()
            self._return_pet_after_remind()
            return True
        return False

    def acknowledge_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """点「知道了」：计入今日完成数 + 清零忽略计数 + 播回应动作 + 回位。

        节奏：短回话 → 回应动作（没有素材则轻微蹦跳）→ 动作结束再回位。
        rest_until 在回位完成后才解除（见 _return_pet_after_remind）。

        防重入：同一次提醒的确认只处理一次（防 Enter 自动重复 / 按钮与键盘同时触发）。
        """
        if self._close_test_reminder(kind, todo_id, schedule_id):
            return True
        # 防重入：本轮提醒已确认过就直接返回
        try:
            if getattr(self, "_ack_inflight", False):
                log("[提醒] 忽略重复确认（%s）" % kind)
                return False
            self._ack_inflight = True
        except Exception:
            pass
        try:
            return self._do_acknowledge(kind, todo_id, schedule_id, todo_delivery=todo_delivery)
        except Exception:
            self._ack_inflight = False
            raise

    def _persist_reminder_ack(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """条目确认和今日次数一次保存；失败原对象回滚，允许用户重试。"""
        ex = self._rem_extras()
        previous_counts = ex.get("done_today")
        counts = dict(previous_counts or {})
        today = datetime.date.today().isoformat()
        if counts.get("date") != today:
            counts = {"date": today, "water": 0, "stand": 0, "eyes": 0, "todo": 0}
        key = kind if kind in ("water", "stand", "eyes") else "todo"
        counts[key] = int(counts.get(key, 0)) + 1
        ex["done_today"] = counts
        item = None
        entries = ex.get("todos" if todo_id else "schedules") or []
        entry_id = todo_id or schedule_id
        if entry_id:
            item = next((it for it in entries if it.get("id") == entry_id), None)
        if todo_delivery and item is None:
            if previous_counts is None:
                ex.pop("done_today", None)
            else:
                ex["done_today"] = previous_counts
            self._ack_inflight = False
            return False
        previous_item = copy.deepcopy(item) if item is not None else None
        if item is not None:
            if todo_id and TE.is_event(item):
                if not TE.acknowledge(item, todo_delivery, time.time()):
                    if previous_counts is None:
                        ex.pop("done_today", None)
                    else:
                        ex["done_today"] = previous_counts
                    self._ack_inflight = False
                    return False
            elif todo_id:
                item["done"] = item.get("repeat") == "once"
                item["completed_at"] = time.time()
                item.pop("snoozed_until", None)
            elif item.get("repeat") == "once":
                item["done"] = True
                item.pop("snoozed_until", None)
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if saved:
            return True
        if previous_counts is None:
            ex.pop("done_today", None)
        else:
            ex["done_today"] = previous_counts
        if item is not None:
            item.clear()
            item.update(previous_item)
        self._ack_inflight = False
        return False

    def _do_acknowledge(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """acknowledge_reminder 的实际执行体。"""
        if not self._persist_reminder_ack(kind, todo_id, schedule_id, todo_delivery=todo_delivery):
            return False
        self._care_last_acked = True     # 已处理，不算忽略
        # 关心类：清零连续忽略计数 + 好感 +2（待办/日程不参与）
        try:
            if self._care is not None and kind in CARE_KINDS:
                self._care.note_acknowledged(kind)
                self._care.note_acknowledged_aff()
        except Exception as ex:
            log("[关心] 记录确认失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)
        pet = self.main_pet
        if pet is not None:
            pet.hide_remind_bubble()
        # 1.5 秒短回话
        pool = REMIND_ACK_LINES.get(kind) or REMIND_ACK_LINES["water"]
        self._say_short(self._remind_reply(pool, kind))
        # 回应动作播完再回位；没素材就轻微蹦跳
        self._ack_action_then_return(pet)
        log("[提醒] 已确认 %s" % kind)
        self.reminder_state_changed.emit()
        return True

    def _ack_action_then_return(self, pet):
        """点「知道了」后的回应动作，结束后再回位。

        用户在此期间拖动或再次点击 → 取消回位，以用户操作为准。
        """
        if pet is None:
            self._return_pet_after_remind()
            return
        # 清掉上一轮的计时器，但**不要**置 cancelled（那是打断标记）
        try:
            t = getattr(self, "_ack_return_timer", None)
            if t is not None and t.isActive():
                t.stop()
        except Exception:
            pass
        self._ack_return_cancelled = False   # 新一轮，重置打断标记
        # 先停掉提醒动作（女仆舞循环）
        try:
            pet._stop_frame_anim()
            pet._frame_loop = False
        except Exception:
            pass
        # 回应动作：优先 happy_jump 帧动作，没有就轻微蹦跳
        played = False
        try:
            if pet._start_frame_anim("happy_jump"):
                played = True
                pet._frame_loop = False
                pet._frame_hold = False
        except Exception:
            played = False
        if not played:
            try:
                pet.jump_t = 0.42          # 轻微蹦跳
                pet._play_temp("happy", total=0.42)
            except Exception:
                pass
        # 动作时长：帧动作按帧数/帧率估算，否则 0.45 秒
        delay_ms = 450
        try:
            act = getattr(pet, "_frame_action", None) if played else None
            if act:
                frames = pet._frame_list(act) or []
                spec = action_spec(act) or {}
                fps = float(spec.get("fps") or 12.0)
                if frames:
                    delay_ms = int(min(1200, max(300,
                                                len(frames) / max(1.0, fps) * 1000)))
        except Exception:
            pass

        def _done():
            # 期间被用户打断（拖动/再次点击）→ 不回位
            if getattr(self, "_ack_return_cancelled", False):
                self._ack_return_cancelled = False
                self._release_remind_rest(pet)
                return
            try:
                self._return_pet_after_remind()
            except Exception as ex:
                log("[提醒] 回应动作后回位失败: %s" % ex, logging.WARNING)

        try:
            self._ack_return_timer = QTimer(self)
            self._ack_return_timer.setSingleShot(True)
            self._ack_return_timer.timeout.connect(_done)
            self._ack_return_timer.start(delay_ms)
        except Exception:
            _done()

    def _cancel_pending_return(self):
        """取消还没执行的回位（用户拖动或再次操作时调用）。"""
        try:
            t = getattr(self, "_ack_return_timer", None)
            if t is not None and t.isActive():
                t.stop()
            self._ack_return_cancelled = True
        except Exception:
            pass

    def snooze_reminder(self, kind, todo_id=None, schedule_id=None, *, todo_delivery=None):
        """点「稍后再提醒」：按条目保存本次到期时间，不改原有重复时刻。

        防重入：同一次提醒只处理一次（防 Enter 重复 / 按钮与键盘同时触发）。
        """
        if self._close_test_reminder(kind, todo_id, schedule_id):
            return True
        try:
            if getattr(self, "_ack_inflight", False):
                log("[提醒] 忽略重复延后（%s）" % kind)
                return False
            self._ack_inflight = True
        except Exception:
            pass
        mins = self.reminder_snooze_minutes()
        now = time.time()
        deadline = now + mins * 60
        entries = (self._rem_extras().get("todos") or []) if kind == "todo" else (
            (self._rem_extras().get("schedules") or []) if kind == "schedule" else [])
        entry_id = todo_id if kind == "todo" else schedule_id
        if kind == "todo" and todo_delivery and not any(item.get("id") == entry_id for item in entries):
            self._ack_inflight = False
            return False
        for item in entries:
            if item.get("id") == entry_id:
                previous = copy.deepcopy(item)
                if kind == "todo" and TE.is_event(item):
                    if not TE.snooze(item, todo_delivery, deadline):
                        self._ack_inflight = False
                        return False
                else:
                    item["snoozed_until"] = deadline
                    item["done"] = False
                    if kind == "todo":
                        item["completed_at"] = 0.0
                try:
                    saved = self.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    item.clear()
                    item.update(previous)
                    self._ack_inflight = False
                    return False
                break
        # 关心类：持久化显式延后，不改 last_fire 和每日次数。
        try:
            if self._care is not None and kind in CARE_KINDS:
                if not self._care.snooze_kind(kind, seconds=mins * 60, now=now):
                    self._ack_inflight = False
                    return False
        except Exception as ex:
            log("[关心] 延后记录失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)
            self._ack_inflight = False
            return False
        if kind in self._rem_next:
            self._rem_next[kind] = deadline
        self._care_last_acked = True     # 已处理，不算忽略
        if self.main_pet is not None:
            self.main_pet.hide_remind_bubble()
        self._return_pet_after_remind()
        self._say_short(self._remind_reply(REMIND_SNOOZE_LINES, "snooze"))
        log("[提醒] %s 延后 %d 分钟" % (kind, mins))
        self.reminder_state_changed.emit()
        return True

    def _reset_reminder_clock(self):
        """启动/唤醒后重新计时（错过的提醒不堆叠）。"""
        now = time.time()
        self._prepare_schedule_due(now)
        for kind in REMINDERS:
            snoozed = self._care.snoozed_until.get(kind, 0) if self._care is not None else 0
            self._rem_next[kind] = snoozed or (now + self._rem_minutes(kind) * 60)

    def _reminder_spacing_blocked(self):
        """按真实气泡结束留空档；悬停延长也有效，不依赖系统时钟。"""
        previous_pet = self._remind_spacing_pet
        if previous_pet is not None:
            if getattr(previous_pet, "remind_text", ""):
                return True
            self._remind_spacing_pet = None
            self._remind_gap_until = time.monotonic() + REMIND_QUEUE_GAP_SEC
        return time.monotonic() < self._remind_gap_until

    def _due_reminder_entries(self, now, kinds=("todo", "schedule")):
        """共同排序：实际到期时间、同时间待办优先、同类原列表顺序。"""
        if "schedule" in kinds and self.is_enabled("remind_schedule"):
            self._prepare_schedule_due(now)
        entries = []
        ex = self._rem_extras()
        for priority, kind in enumerate(("todo", "schedule")):
            if kind not in kinds or not self.is_enabled("remind_" + kind):
                continue
            for index, item in enumerate(ex.get(kind + "s") or []):
                if not item.get("enabled", True) or item.get("done"):
                    continue
                field = "due" if kind == "todo" else "next_due"
                due = TE.next_deadline(item) if kind == "todo" and TE.is_event(item) else (
                    item.get("snoozed_until") or item.get(field) or 0)
                if not _is_number(due) or not math.isfinite(due) or due <= 0 or now < due:
                    continue
                entries.append((float(due), priority, index, kind, item))
        return sorted(entries, key=lambda entry: entry[:3])

    def _check_reminders(self):
        """每秒检查：按到期时间取最早的一条，空闲时才调度日常关心。"""
        if not self.is_enabled("reminders"):
            return
        now = time.time()
        blocked, _why = self._remind_blocked()

        # 已到期但被拒绝的约定仍占优先级；不让日常关心抢走空档。
        self._care_check_ignored(now)
        entries = self._due_reminder_entries(now)
        if self._remind_firing or self._reminder_spacing_blocked():
            return
        if entries:
            # 最早条目被拒绝也不越过它；下个检查周期再评估实时队列。
            if entries[0][3] == "todo":
                self._check_todos(blocked, now)
            else:
                self._check_schedules(blocked, now)
            return
        self._care_tick(now, blocked)

    # ---- 待办 ----
    def _event_delivery_valid(self, batch):
        if batch is None:
            return True
        item = next((row for row in self._rem_extras().get("todos") or []
                     if row.get("id") == batch["todo_id"]), None)
        return item is not None and TE.valid_batch(item, batch)

    def _check_todos(self, blocked, now):
        for due, _priority, _index, _kind, t in self._due_reminder_entries(now, ("todo",)):
            if TE.is_event(t):
                if blocked:
                    return True
                batch = TE.prepare(t, now)
                if batch is None:
                    return False

                def event_shown(item=t, expected=batch):
                    if not any(row is item for row in self._rem_extras().get("todos") or []):
                        return
                    previous = copy.deepcopy(item)
                    if not TE.mark_shown(item, expected, time.time()):
                        return
                    try:
                        saved = self.save_cfg()
                    except Exception:
                        saved = False
                    if not saved:
                        item.clear()
                        item.update(previous)
                        log("[提醒] 事件送达记录保存失败，原计划保留", logging.WARNING)
                    self.reminder_state_changed.emit()

                self._fire_reminder("todo", text=TE.reminder_text(t, batch),
                                    icon=REMIND_ICONS["todo"], todo_id=t["id"],
                                    todo_delivery=batch["delivery"], todo_batch=batch,
                                    on_shown=event_shown)
                return True
            snoozed = float(t.get("snoozed_until") or 0)
            if blocked:
                return True
            body = (t.get("text") or "待办时间到").strip()
            # 待办用固定模板 + 内容替换，保证语气统一
            tmpl = self._pick_line(TODO_LINES, "remind_todo",
                                   pool_name="TODO_LINES")

            def _on_shown(item=t, expected_due=due, was_snoozed=bool(snoozed)):
                # 走动/延迟期间删除或修改的条目不能被旧回调写回。
                if not any(x is item for x in (self._rem_extras().get("todos") or [])):
                    return
                current_due = float(item.get("snoozed_until") or item.get("due") or 0)
                if (not item.get("enabled", True) or item.get("done")
                        or current_due != expected_due):
                    return
                item.pop("snoozed_until", None)
                item["notified_at"] = time.time()
                item["completed_at"] = 0.0
                if item.get("repeat") == "once":
                    item["done"] = True
                elif not was_snoozed or float(item.get("due") or 0) <= time.time():
                    item["due"] = self._next_due(item.get("at") or "12:00", item.get("repeat"))
                self.save_cfg()
                self.reminder_state_changed.emit()

            self._fire_reminder("todo", text=tmpl.replace("{content}", body),
                                icon=REMIND_ICONS["todo"], todo_id=t.get("id"),
                                on_shown=_on_shown)
            return True  # 有到期项；只有显示成功回调才消耗，不越过被拒绝项。
        return False

    def _next_due(self, hhmm, repeat, now=None):
        """算下一次到期时间戳（每天/工作日）。"""
        try:
            h, m = [int(x) for x in hhmm.split(":")]
        except Exception:
            h, m = 12, 0
        now = datetime.datetime.fromtimestamp(time.time() if now is None else now)
        cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
        while True:
            if cand <= now:
                cand += datetime.timedelta(days=1)
                continue
            if repeat == "workday" and cand.weekday() >= 5:
                cand += datetime.timedelta(days=1)
                continue
            break
        return cand.timestamp()

    def _todo_mark_done(self, todo_id):
        for t in (self._rem_extras().get("todos") or []):
            if t.get("id") == todo_id:
                if TE.is_event(t):
                    return  # 旧确认入口不能完成整件多提醒事件。
                # 重复待办已在显示成功时推进 due，确认不能终止整个规则。
                t["done"] = t.get("repeat") == "once"
                t["completed_at"] = time.time()
                t.pop("snoozed_until", None)
                self.save_cfg()
                return

    def add_todo(self, text, due_ts, repeat="once", at="12:00", *, notify="sound"):
        """添加待办（最多 TODO_MAX 条）。"""
        if notify not in ("text", "sound"):
            return None
        ex = self._rem_extras()
        todos = ex.get("todos") or []
        if len(todos) >= TODO_MAX:
            return None
        import uuid
        tid = "t" + uuid.uuid4().hex[:20]
        todos.append({"id": tid, "text": (text or "")[:100], "enabled": True,
                      "repeat": repeat, "at": at, "due": float(due_ts),
                      "notify": notify,
                      "done": False, "notified_at": 0.0, "completed_at": 0.0})
        ex["todos"] = todos
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            todos.pop()
            return None
        log("[提醒] 添加待办 %s @ %s" % (tid, at))
        self.reminder_state_changed.emit()
        return tid

    def add_event_todo(self, text, event, alarms, repeat="once", *, notify="sound"):
        """桌宠编辑器的数据入口；无独立定时器，保存成功后加入原队列。"""
        text = (text or "").strip()
        if not text or len(text) > 100 or notify not in ("text", "sound"):
            return None
        fields = TE.build(event, alarms, repeat)
        ex = self._rem_extras()
        previous = ex.get("todos")
        todos = list(previous or [])
        if len(todos) >= TODO_MAX:
            return None
        import uuid
        tid = "t" + uuid.uuid4().hex[:20]
        item = dict(fields, id=tid, text=text, enabled=True, done=False,
                    repeat=repeat, notify=notify, notified_at=0.0, completed_at=0.0,
                    at=datetime.datetime.fromtimestamp(event["start"]).strftime("%H:%M"))
        item["due"] = TE.next_deadline(item)
        todos.append(item)
        ex["todos"] = todos
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            if previous is None:
                ex.pop("todos", None)
            else:
                ex["todos"] = previous
            return None
        self.reminder_state_changed.emit()
        return tid

    def edit_event_todo(self, todo_id, text, *, event=None, alarms=None, repeat=None, notify=None):
        """只改内容不重排；事件移动时相对提醒跟随、独立日期不变。"""
        item = next((row for row in self._rem_extras().get("todos") or []
                     if row.get("id") == todo_id), None)
        text = (text or "").strip()
        if (item is None or not text or len(text) > 100
                or notify is not None and notify not in ("text", "sound")):
            return False
        upgrading = not TE.is_event(item)
        if upgrading and (event is None or alarms is None):
            return False
        previous = copy.deepcopy(item)
        changes = {}
        if event is not None or alarms is not None or repeat is not None:
            if self.todo_is_presenting(todo_id):
                return False
            new_repeat = repeat if repeat is not None else item.get("repeat", "once")
            if upgrading:
                changes = TE.build(event, alarms, new_repeat)
                changes["legacy_todo"] = copy.deepcopy(item)
            else:
                changes = TE.reschedule(item, event if event is not None else item["event"],
                                        alarms if alarms is not None else item["alarms"],
                                        new_repeat, time.time())
            changes.update(repeat=new_repeat)
            if changes["event_revision"] != item.get("event_revision"):
                changes["done"] = False
        item.update(changes, text=text)
        if changes:
            item.pop("event_error", None)
            item.pop("snoozed_until", None)
            due = TE.next_deadline(item)
            item["due"] = due if math.isfinite(due) else 0.0
        if notify is not None:
            item["notify"] = notify
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            item.clear()
            item.update(previous)
            return False
        self.reminder_state_changed.emit()
        return True

    def complete_event_todo(self, todo_id, *, cycle=None):
        """完成事件独立于知道了；重复事件仅结束明确指定的本次。"""
        item = next((row for row in self._rem_extras().get("todos") or []
                     if row.get("id") == todo_id), None)
        if item is None or not TE.is_event(item) or self.todo_is_presenting(todo_id):
            return False
        previous = copy.deepcopy(item)
        try:
            if not TE.complete(item, cycle, time.time()):
                return False
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            item.clear()
            item.update(previous)
            return False
        self.reminder_state_changed.emit()
        return True

    def remove_todo(self, todo_id):
        ex = self._rem_extras()
        previous = ex.get("todos") or []
        ex["todos"] = [t for t in previous if t.get("id") != todo_id]
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            ex["todos"] = previous
            return False
        self.reminder_state_changed.emit()
        return True

    def toggle_todo(self, todo_id, enabled=None):
        for t in (self._rem_extras().get("todos") or []):
            if t.get("id") == todo_id:
                if TE.is_event(t) and t.get("event_error"):
                    return False  # 坏/未知版本只能修复保存，不能直接重新启用。
                previous = t.get("enabled", True)
                t["enabled"] = (not t.get("enabled", True)) if enabled is None else bool(enabled)
                try:
                    saved = self.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    t["enabled"] = previous
                    return False
                self.reminder_state_changed.emit()
                return True
        return False

    def todo_is_presenting(self, todo_id):
        """正在送达/显示的待办不能被重新安排，避免旧提醒确认写入新周期。"""
        pending = getattr(self, "_remind_pending", None)
        if pending and pending.get("todo_id") == todo_id:
            return True
        island = getattr(self, "_island", None)
        if island and island.window.reminder and island.window.reminder.get("todo_id") == todo_id:
            return True
        pet = self.main_pet
        return bool(pet and pet.remind_text and pet.remind_todo_id == todo_id)

    def complete_notified_todo(self, todo_id):
        """补确认已送达的待办，不播放确认动作、不消耗重复待办下一周期。"""
        if self.todo_is_presenting(todo_id):
            return False  # 当前提醒由原确认按钮处理，避免两处重复确认。
        item = next((row for row in self._rem_extras().get("todos") or []
                     if row.get("id") == todo_id), None)
        if item is not None and TE.is_event(item):
            return False  # 新编辑器使用明确的确认实例或完成事件入口。
        if item is None or not item.get("notified_at") or (
                item.get("completed_at", 0) >= item["notified_at"]):
            return False
        if not self._persist_reminder_ack("todo", todo_id=todo_id):
            return False
        self.reminder_state_changed.emit()
        return True

    def edit_todo(self, todo_id, text, *, due_ts=None, repeat=None, at=None, notify=None):
        """内容/通知选择不重排；显式时间才原子重排，不改完成/确认规则。"""
        if notify is not None and notify not in ("text", "sound"):
            return False
        text = (text or "").strip()
        if not text or len(text) > 100:
            return False
        if due_ts is not None:
            try:
                due_ts = float(due_ts)
                if not math.isfinite(due_ts) or due_ts <= 0 or repeat not in ("once", "daily", "workday"):
                    return False
                if not isinstance(at, str) or len(at) != 5:
                    return False
                datetime.datetime.strptime(at, "%H:%M")
            except (TypeError, ValueError, OverflowError):
                return False
            if self.todo_is_presenting(todo_id):
                return False
        for item in self._rem_extras().get("todos") or []:
            if item.get("id") == todo_id:
                if TE.is_event(item) and due_ts is not None:
                    return False  # 原单due表单不能意外覆盖多提醒计划。
                previous = dict(item)
                item["text"] = text
                if notify is not None:
                    item["notify"] = notify
                if due_ts is not None:
                    item.update(due=due_ts, repeat=repeat, at=at, done=False,
                                notified_at=0.0, completed_at=0.0)
                    item.pop("snoozed_until", None)
                try:
                    saved = self.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    item.clear()
                    item.update(previous)
                    return False
                self.reminder_state_changed.emit()
                return True
        return False

    # ---- 自定义定时提醒 ----
    def _prepare_schedule_due(self, now):
        """旧日程首次适配：从当前分钟起安排，不追发此前的历史约定。"""
        changed = False
        minute_start = datetime.datetime.fromtimestamp(now).replace(
            second=0, microsecond=0).timestamp()
        for item in (self._rem_extras().get("schedules") or []):
            if item.get("done") or float(item.get("next_due") or 0) > 0:
                continue
            item["next_due"] = self._next_due(
                item.get("at") or "12:00", item.get("repeat"), now=minute_start - 0.001)
            changed = True
        if changed:
            self.save_cfg()

    def _check_schedules(self, blocked, now):
        for due, _priority, _index, _kind, it in self._due_reminder_entries(now, ("schedule",)):
            snoozed = float(it.get("snoozed_until") or 0)
            if blocked:
                return True
            line = (it.get("line") or "").strip() or ("%s 时间到啦！" % it.get("name", "定时提醒"))

            def _on_shown(item=it, expected_due=due, expected_snooze=snoozed,
                          expected_rule=(it.get("at"), it.get("repeat"))):
                if not any(x is item for x in (self._rem_extras().get("schedules") or [])):
                    return
                if (not item.get("enabled", True) or item.get("done")
                        or float(item.get("snoozed_until") or 0) != expected_snooze
                        or float(item.get("snoozed_until") or item.get("next_due") or 0) != expected_due
                        or (item.get("at"), item.get("repeat")) != expected_rule):
                    return
                item.pop("snoozed_until", None)
                if item.get("repeat") == "once":
                    item["done"] = True
                else:
                    shown_at = time.time()
                    # 错过多天只补一次；稍后重播不消耗尚未到期的下一周期。
                    if not expected_snooze or float(item.get("next_due") or 0) <= shown_at:
                        item["next_due"] = self._next_due(
                            item.get("at") or "12:00", item.get("repeat"), now=shown_at)
                # 每次成功都落盘；重启同一分钟也不会再次播普通日程。
                self.save_cfg()

            self._fire_reminder("schedule", text=line, icon=REMIND_ICON_CLOCK,
                                schedule_id=it.get("id"), on_shown=_on_shown)
            return True
        return False

    def _schedule_mark_done(self, sid):
        for it in (self._rem_extras().get("schedules") or []):
            if it.get("id") == sid and it.get("repeat") == "once":
                it["done"] = True
                it.pop("snoozed_until", None)
                self.save_cfg()
                return

    def schedule_is_presenting(self, sid):
        pending = getattr(self, "_remind_pending", None)
        if pending and pending.get("schedule_id") == sid:
            return True
        pet = self.main_pet
        return bool(pet and pet.remind_text and pet.remind_schedule_id == sid)

    @staticmethod
    def _valid_schedule_edit(name, at, repeat, line, due_ts=None):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            return False
        if not isinstance(line, str) or len(line) > 120:
            return False
        if at is not None:
            try:
                if (repeat not in ("once", "daily", "workday")
                        or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", at)):
                    return False
                datetime.datetime.strptime(at, "%H:%M")
                if due_ts is not None and (not math.isfinite(float(due_ts)) or float(due_ts) <= 0):
                    return False
            except (TypeError, ValueError, OverflowError):
                return False
        return True

    def add_schedule(self, name, at, repeat="daily", line="", *, due_ts=None):
        if at is None or not self._valid_schedule_edit(name, at, repeat, line, due_ts):
            return None
        ex = self._rem_extras()
        previous = ex.get("schedules")
        sch = list(previous or [])
        if len(sch) >= TODO_MAX:
            return None
        import uuid
        sid = "s" + uuid.uuid4().hex[:20]
        sch.append({"id": sid, "name": name.strip(), "enabled": True,
                    "repeat": repeat, "at": at, "line": line, "done": False,
                    "next_due": float(due_ts) if due_ts is not None else self._next_due(at, repeat)})
        ex["schedules"] = sch
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            if previous is None:
                ex.pop("schedules", None)
            else:
                ex["schedules"] = previous
            return None
        self.reminder_state_changed.emit()
        return sid

    def edit_schedule(self, sid, name, line, *, due_ts=None, at=None, repeat=None):
        """共用编辑入口，不迁移日程；仅改名称/台词时保留原周期和稍后。"""
        if (due_ts is None and (at is not None or repeat is not None)) or (
                due_ts is not None and at is None):
            return False
        if not self._valid_schedule_edit(name, at, repeat, line, due_ts):
            return False
        if due_ts is not None and self.schedule_is_presenting(sid):
            return False
        for item in self._rem_extras().get("schedules") or []:
            if item.get("id") != sid:
                continue
            previous = dict(item)
            item.update(name=name.strip(), line=line)
            if due_ts is not None:
                item.update(next_due=float(due_ts), at=at, repeat=repeat, done=False)
                item.pop("snoozed_until", None)
            try:
                saved = self.save_cfg()
            except Exception:
                saved = False
            if not saved:
                item.clear()
                item.update(previous)
                return False
            self.reminder_state_changed.emit()
            return True
        return False

    def remove_schedule(self, sid):
        ex = self._rem_extras()
        previous = ex.get("schedules") or []
        if not any(x.get("id") == sid for x in previous):
            return False
        ex["schedules"] = [x for x in previous if x.get("id") != sid]
        try:
            saved = self.save_cfg()
        except Exception:
            saved = False
        if not saved:
            ex["schedules"] = previous
            return False
        self.reminder_state_changed.emit()
        return True

    def toggle_schedule(self, sid, enabled=None):
        for it in (self._rem_extras().get("schedules") or []):
            if it.get("id") == sid:
                previous = dict(it)
                it["enabled"] = (not it.get("enabled", True)) if enabled is None else bool(enabled)
                try:
                    saved = self.save_cfg()
                except Exception:
                    saved = False
                if not saved:
                    it.clear()
                    it.update(previous)
                    return False
                self.reminder_state_changed.emit()
                return True
        return False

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

    def handle_remind_chat(self, text):
        """聊天发送前调用：命中就加一条待办并回执，返回 True 表示已处理。"""
        if not self.is_enabled("remind_todo"):
            return False
        parsed = self.parse_remind_command(text)
        if not parsed:
            return False
        secs, body = parsed
        due = time.time() + secs
        when = datetime.datetime.fromtimestamp(due)
        tid = self.add_todo(body, due, repeat="once",
                            at=when.strftime("%H:%M"))
        if tid is None:
            return False
        mins = secs // 60
        self.say_main("记下了：%d 分钟后提醒你「%s」" % (mins, body))
        return True

    def _aff_pick(self, kind):
        """按好感度区间取台词池：人设缓存 → 中性池 → 内置傲娇池。"""
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            v = self._care.affection if self._care is not None else 50
            tier = ("cold" if v <= 30 else ("normal" if v <= 60 else "clingy"))
            lines = PL.get_affection_pool(
                kind, persona_from_cfg(self.cfg), tier, APP_DIR)
            if lines:
                return lines
            return affection_lines(kind, v)
        except Exception:
            return affection_lines(kind, 50)

    def _persona_pool(self, pool_name, fallback=None):
        """按池名取当前该用的台词池：人设缓存 → 中性池 → fallback。

        pool_name 为空时直接用 fallback（旧调用方式）。
        """
        if not pool_name:
            return list(fallback or [])
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            lines = PL.get_pool(pool_name, persona_from_cfg(self.cfg), APP_DIR)
            if lines:
                return lines
        except Exception as ex:
            log("[台词] 取池 %s 失败: %s: %s"
                % (pool_name, type(ex).__name__, ex), logging.DEBUG)
        return list(fallback or [])

    def _pick_line(self, pool, key, pool_name=""):
        """随机取台词，避开上一句（气泡显示的上一句 + 同类上一次）。

        pool_name 非空时优先用「人设缓存 → 中性池」的结果，
        pool 作为最终兜底。
        """
        use = pool
        if pool_name:
            alt = self._persona_pool(pool_name, pool)
            if alt:
                use = alt
        if not use:
            return ""
        last = self._last_pick.get(key, "")
        last_line = self.main_pet.last_line if self.main_pet is not None else ""
        cands = [x for x in use if x != last_line and x != last]
        if not cands:
            cands = [x for x in use if x != last_line] or list(use)
        pick = random.choice(cands)
        self._last_pick[key] = pick
        return pick

    # ---------- 动作点播 ----------
    def play_action(self, pet=None, name=None):
        """点播一个动作（菜单「动作」用）；移动类会真实走一段。"""
        pet = pet or self.main_pet
        if pet is None or name not in ACTIONS:
            return
        spec = ACTIONS[name]
        pet.target = None
        pet._start_chain_action(name)
        if spec.get("moves"):
            # 移动类：真实走一段（不受"原地待着"限制，这是用户主动点播）
            pet._pick_move_target()
        log("[动作] 点播 %s（%s）" % (name, spec.get("category")))
        label = ACTION_LABELS.get(name) or name
        pet.say("播放：" + label)

    def _build_action_menu(self, menu, pet):
        """动作 → 分类 → 具体动作；新增动作只要登记 ACTIONS 就自动出现。

        有帧序列的动作会在菜单里标上「帧」，方便调试每个帧动作。
        """
        action_menu = menu.addMenu("动作")
        by_cat = {}
        for name, spec in ACTIONS.items():
            by_cat.setdefault(spec.get("category", "其他"), []).append(name)
        order = [c for c in ACTION_CATEGORY_LABELS if c in by_cat]
        order += [c for c in by_cat if c not in order]
        for cat in order:
            cat_label = ACTION_CATEGORY_LABELS.get(cat, cat)
            sub = action_menu.addMenu(cat_label)
            for name in by_cat[cat]:
                label = ACTION_LABELS.get(name) or name
                if action_has_frames(name):
                    label += "  【帧】"
                a = sub.addAction(label)
                a.triggered.connect(lambda _=False, n=name, p=pet: self.play_action(p, n))
        # 调试项（帧动作计数 / 释放帧缓存）不再进菜单：
        # 功能方法保留（_reload_frames_from_menu 可被代码调用），
        # 只是不出现在右键菜单里。

        # ---- 时节特效并入动作子菜单（启用开关 + 各特效 + 停止）----
        action_menu.addSeparator()
        fc = self._fx_cfg()
        fe = action_menu.addAction("启用时节特效")
        fe.setCheckable(True)
        fe.setChecked(self.is_enabled("seasonal_fx"))
        fe.triggered.connect(lambda on: self.set_feature("seasonal_fx", on))
        fa = action_menu.addAction("按日期自动触发")
        fa.setCheckable(True)
        fa.setChecked(fc["auto"])
        fa.triggered.connect(lambda on: self.set_fx_auto(on))
        fx_sub = action_menu.addMenu("播放特效")
        for fname, fspec in SEASONAL_EFFECTS.items():
            fx_sub.addAction(fspec["label"],
                             lambda _=False, n=fname: self.play_fx(n))
        action_menu.addAction("停止当前特效", self.stop_fx)
        return action_menu

    def _reload_frames_from_menu(self):
        _FRAME_CACHE.clear()
        for w in self.pets:
            w._stop_frame_anim()
        self.say_main("帧缓存已清空，下次播放时重新加载")
        log("[帧动画] 菜单触发：清空缓存")

# ---------- 设置窗口 ----------
    def open_settings(self, page=None):
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self)
        self.settings_window.show_page(page)

    def open_reminder_settings(self, kind):
        self.open_settings("reminder")
        self.settings_window.focus_reminder(kind)

    def open_weather_settings(self):
        """岛的快捷入口只打开桌宠已有城市对话框，不重复实现城市编辑。"""
        if getattr(self, "_weather_settings_open", False):
            return False
        self._weather_settings_open = True
        try:
            self.open_settings("general")
            self.settings_window._open_city_dialog()
            return True
        except Exception as ex:
            log("[天气] 打开城市设置失败: %s" % type(ex).__name__, logging.WARNING)
            self.say_main("无法打开城市设置，请从桌宠设置 → 通用 → 设置城市进入。")
            return False
        finally:
            self._weather_settings_open = False

    def add_pet(self):
        """添加一只新宠物（自动分配 id，错开位置）。"""
        used = {p.get("id") for p in (self.cfg.get("pets") or [])}
        n = 1
        while ("pet%d" % n) in used:
            n += 1
        pid = "pet%d" % n
        base = self.main_pet
        x, y = 300, 300
        if base is not None:
            geo = base._work_area()
            x = min(geo.right() - 260, base.x() + 240)
            y = min(geo.bottom() - 340, base.y() + 80)
            if x < geo.left() + 20:
                x = geo.left() + 20
            if y < geo.top() + 20:
                y = geo.top() + 20
        pet_cfg = {"id": pid, "name": default_pet_name(len(self.cfg.get("pets") or [])),
                   "size": 0.7, "x": int(x), "y": int(y),
                   "mode": "wander", "display": True}
        # 构造时不显示，只有成功落盘才加入正在运行的宠物列表。
        try:
            w = PetWindow(self, pet_cfg, initially_hidden=True)
        except Exception as ex:
            log("[宠物] 创建失败: %s" % mask_secrets(str(ex)), logging.ERROR)
            return False
        pet_cfg["x"], pet_cfg["y"] = w.x(), w.y()
        pets = self._pets_config_snapshot()
        pets.append(pet_cfg)
        if not self._save_pets_config(pets):
            w.set_animation_visible(False)
            w.food_panel.deleteLater()
            w.deleteLater()
            return False
        self.pets.append(w)
        if not TEST_MODE:
            w.show()
        self._publish_pet_state(pid, self.get_pet_state(pid), "add")
        self.say_main("新伙伴 %s 来啦" % pid)
        log("[宠物] 添加 %s" % pid)
        if self.settings_window is not None and self.settings_window.isVisible():
            self.settings_window.reload()
        return w

    def remove_pet(self, pet_id):
        """删除一只宠物；main 不可删，且至少保留一只。"""
        if pet_id == "main":
            return False
        if self.get_pet(pet_id) is self.main_pet:
            return False
        if len(self.cfg.get("pets") or []) <= 1:
            return False
        pets = self._pets_config_snapshot()
        remaining = [p for p in pets if p.get("id") != pet_id]
        if len(remaining) == len(pets) or not self._save_pets_config(remaining):
            return False
        w = self.get_pet(pet_id)
        if w is not None:
            try:
                w.set_animation_visible(False)
                w.hide()
                w.food_panel.deleteLater()
                w.deleteLater()
            except Exception:
                pass
            self.pets = [p for p in self.pets if p is not w]
        self._publish_pet_state(pet_id, "removed", "remove")
        log("[宠物] 删除 %s" % pet_id)
        if self.settings_window is not None and self.settings_window.isVisible():
            self.settings_window.reload()
        return True

    # ---------- 功能开关 ----------
    def is_enabled(self, key):
        """功能是否开启（未登记的 key 视为开启，避免误关新功能）。"""
        if key not in FEATURES:
            return True
        f = self.cfg.get("features")
        if not isinstance(f, dict):
            return bool(FEATURES[key]["default"])
        v = f.get(key)
        if isinstance(v, bool):
            return v
        return bool(FEATURES[key]["default"])

    def set_feature(self, key, on):
        if key not in FEATURES:
            return False
        if key in ("reminders", "remind_todo", "remind_schedule", "remind_dnd"):
            if key == "remind_dnd":
                return self.set_reminder_dnd("enabled", on)
            features = dict(self.cfg.get("features") or {})
            features[key] = bool(on)
            if not self._save_reminder_changes({"features": features}):
                return False
            self._apply_feature_side_effects(key, bool(on))
            self.say_main("%s：%s" % (FEATURES[key]["name"], "开" if on else "关"))
            self.reminder_state_changed.emit()
            return True
        current = self.cfg.get("features")
        f = dict(current) if isinstance(current, dict) else {}
        f[key] = bool(on)
        if not self.save_settings_changes({"features": f}):
            return False
        self._apply_feature_side_effects(key, bool(on))
        # 自动记忆：开启时在聊天窗口提示一次（不入会话历史）
        if key == "auto_memory" and on:
            try:
                if self.chat_window is not None:
                    self.chat_window.notify_auto_memory_enabled()
            except Exception as ex:
                log("[记忆] 开启提示失败: %s: %s"
                    % (type(ex).__name__, ex), logging.DEBUG)
        # 关闭时停掉空闲计时器
        if key == "auto_memory" and not on:
            try:
                if self.chat_window is not None:
                    self.chat_window._mem_stop_idle_timer()
                    self.chat_window._mem_pending = 0
            except Exception as ex:
                log("[记忆] 停止计时器失败: %s: %s"
                    % (type(ex).__name__, ex), logging.DEBUG)
        spec = FEATURES[key]
        msg = "%s：%s" % (spec["name"], "开" if on else "关")
        if spec.get("needs_restart"):
            msg += "（重启生效）"
        self.say_main(msg)
        log("[功能] %s -> %s" % (key, on))
        return True

    def _apply_feature_side_effects(self, key, on):
        """开关变化后立刻做的联动：停/起定时器、恢复显示等。"""
        try:
            if key == "auto_memory":
                # 关闭时立刻停计时器；开启不补历史，只处理新消息
                if not on and self.chat_window is not None:
                    self.chat_window._mem_stop_idle_timer()
                    self.chat_window._mem_pending = 0
                return
            if key == "capture_hide":
                self.apply_capture_exclude()
                if not on and self._capture_hidden:
                    self._capture_hidden = False
                    for w in self.pets:
                        if w.pet.get("display", True):
                            self.set_visible(w.pet_id, True, "capture")
                if not on and getattr(self, "_island", None) is not None:
                    self._island.sync_todo_capture(False)
            elif key == "seasonal_fx":
                if on:
                    if not self._fx_timer.isActive():
                        self._fx_timer.start(10 * 60 * 1000)
                else:
                    self._fx_timer.stop()
                    self.stop_fx()
            elif key == "reminders":
                if on:
                    self._reset_reminder_clock()
                    if not self._rem_timer.isActive():
                        self._rem_timer.start(1000)
                else:
                    self._rem_timer.stop()
            elif key == "festival_lines":
                if on:
                    if not self._festival_timer.isActive():
                        self._festival_timer.start(20000)
                else:
                    self._festival_timer.stop()
            elif key == "capture_hide":
                if on:
                    if not self._capture_timer.isActive():
                        self._capture_timer.start(450)
                else:
                    self._capture_timer.stop()
        except Exception as ex:
            log("应用功能开关失败(%s): %s" % (key, ex), logging.WARNING)

    # ---------- 工作状态联动 ----------
    def _mood_action(self, user_text, reply_text):
        """按聊天内容判断情绪，播一个对应动作（带冷却，不打断工作状态动画）。

        user_text: 用户这轮说的话
        reply_text: 宠物这轮的回复
        返回命中的情绪名或 ""。
        """
        try:
            # 只在「真正在干活」时让路；success/error 是终态，情绪可以覆盖
            if getattr(self, "_work_state", "idle") in ("thinking", "working"):
                return ""
            now = time.time()
            last = getattr(self, "_mood_last", 0.0)
            text = ((user_text or "") + " " + (reply_text or "")).lower()
            if not text.strip():
                return ""
            for name, keys, act, cool in MOOD_ACTIONS:
                if not any(k.lower() in text for k in keys):
                    continue
                # 该情绪自己的冷却
                cd = getattr(self, "_mood_cd", {})
                if now - float(cd.get(name, 0.0)) < cool:
                    return ""
                # 全局冷却
                if now - last < MOOD_COOLDOWN_DEFAULT:
                    return ""
                pet = self.main_pet
                if pet is None or act not in ACTIONS:
                    return ""
                # 停掉 success/error 的回 idle 定时器，避免 2.2s 后把情绪动作打断
                try:
                    self._work_hold_timer.stop()
                except Exception:
                    pass
                self._work_state = "idle"
                pet._start_chain_action(act)
                # 情绪动作要「一眼看出来」：跳过与待机几乎一样的开头帧，
                # 直接从 25% 处起播（害羞的蹲下捂脸、跳舞的抬手都在前中段）
                frames = pet._frame_list(act) or []
                if frames:
                    try:
                        pet._start_frame_anim(act, start_index=len(frames) // 4)
                    except Exception:
                        pass
                # 情绪动作播短一点（6 秒），尽快回到待机，避免拖沓
                pet.chain_dur = min(pet.chain_dur, 6.0)
                cd[name] = now
                self._mood_cd = cd
                self._mood_last = now
                log("[情绪] %s -> %s" % (name, act))
                return name
        except Exception as ex:
            log("[情绪] 判断失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
        return ""

    # ---------- 语音 ----------
    def voice_cfg(self):
        """读语音配置（补齐/夹紧）。"""
        try:
            return VOICE.normalize_voice_cfg(self.cfg.get("voice"))
        except Exception:
            return dict(VOICE.DEFAULT_VOICE_CFG)

    def save_voice_cfg(self, patch=None):
        """写语音配置。"""
        cur = self.voice_cfg()
        if isinstance(patch, dict):
            cur.update(patch)
        if not self.save_settings_changes({"voice": VOICE.normalize_voice_cfg(cur)}):
            return False
        return self.cfg["voice"]

    def make_voice_file(self, text):
        """生成语音文件供聊天里的语音条播放。返回 (path, 秒数, err)。

        与 speak_voice 的区别：不自动播放，只落盘，由用户点语音条播放。
        """
        try:
            cfg = self.voice_cfg()
            if not cfg.get("enabled"):
                return "", 0.0, "语音未启用"
            t = VOICE.strip_actions(text)
            if not t:
                return "", 0.0, "没有可念的内容"

            if len(t) > 2000:
                t = t[:2000]
            # 按引擎合成（voxcpm 很慢，synthesize 内部已放宽超时）
            wav, err = VOICE.synthesize(cfg, t)
            if err or not wav:
                # 服务没启动时自动拉起一次再重试（QQ 式无感体验）
                if ("refused" in (err or "") or "ConnectionError" in (err or "")
                        or "Max retries" in (err or "")):
                    log("[语音] 服务未启动，尝试自动启动…")
                    _eng = cfg.get("engine") or "edge"
                    if _eng == "voxcpm":
                        ok, smsg = VOICE.start_vox_server(
                            cfg.get("vox_url") or "http://127.0.0.1:9881",
                            wait=180)
                    elif _eng == "yin1":
                        ok, smsg = VOICE.start_gpt_server(
                            cfg.get("gpt_url") or "http://127.0.0.1:9882",
                            wait=60)
                    else:
                        ok, smsg = VOICE.start_server(
                            cfg.get("url") or "http://127.0.0.1:9880",
                            wait=45)
                    if ok:
                        wav, err = VOICE.synthesize(cfg, t)
                if err or not wav:
                    return "", 0.0, err or "空音频"
            import os as _os
            d = _os.path.join(APP_DIR, "voice_cache")
            _os.makedirs(d, exist_ok=True)
            fn = time.strftime("%Y%m%d_%H%M%S") + ".wav"
            path = _os.path.join(d, fn)
            with open(path, "wb") as f:
                f.write(wav)
            # 40k / 16bit / 单声道 = 80000 字节每秒（去掉 44 字节头）
            sec = max(1.0, (len(wav) - 44) / 80000.0)
            # 只留最近 40 个
            try:
                files = sorted(
                    (_os.path.join(d, x) for x in _os.listdir(d)
                     if x.lower().endswith(".wav")),
                    key=lambda x: _os.path.getmtime(x))
                for old in files[:-40]:
                    try:
                        _os.remove(old)
                    except Exception:
                        pass
            except Exception:
                pass
            return path, sec, ""
        except Exception as ex:
            log("[语音] 生成文件失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return "", 0.0, str(ex)

    def speak_voice(self, text):
        """让宠物把这句话说出来（语音服务不可用时静默）。"""
        try:
            p = getattr(self, "_voice_player", None)
            if p is None:
                return False
            return p.speak(text)
        except Exception as ex:
            log("[语音] 说话失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return False

    def set_work_state(self, state):
        """切换工作状态（thinking/working/waiting/success/error/idle）。

        照 dsh-pet：状态无变化不重复播（签名比对防刷屏）。
        """
        if state not in WORK_STATES:
            return
        if state == self._work_state:
            return
        self._work_state = state
        act, loop, _msg = WORK_STATES[state]
        log("[工作状态] -> %s%s" % (state, ("（%s）" % act) if act else ""))
        if self.main_pet is None:
            return
        if act is None:
            # 回空闲：停掉状态动画，让动画链继续
            self.main_pet._stop_frame_anim()
            self.main_pet.chain_elapsed = 0.0
            self._work_hold_timer.stop()
            return
        pet = self.main_pet
        if not pet._start_frame_anim(act):
            return
        pet.chain_action = act
        pet.chain_dur = float(ACTIONS.get(act, {}).get("duration", 10.0))
        pet.chain_elapsed = 0.0
        # 终态动画播一会儿后自动回 idle
        self._work_hold_timer.stop()
        if state in ("success", "error"):
            self._work_hold_timer.start(int(WORK_RESULT_HOLD * 1000))

    def _work_hold_timeout(self):
        self.set_work_state("idle")

    # ---------- 余额 ----------
    def _balance_cfg(self):
        """余额配置：只保留查询范围与上次结果（auto / interval_min 已废弃）。"""
        b = self.cfg.get("balance")
        if not isinstance(b, dict):
            b = {}
        prov = str(b.get("provider") or "auto").lower()
        if prov not in ("auto", "deepseek", "zhipu"):
            prov = "auto"
        return {
            "last_value": b.get("last_value"),
            "last_time": b.get("last_time"),
            "provider": prov,
        }

    def _balance_provider(self):
        """决定这次查哪家：显式配置优先，auto 时看哪个 Key 有值。"""
        cfg = self._balance_cfg()
        p = cfg.get("provider") or "auto"
        if p in ("deepseek", "zhipu"):
            return p
        # auto：优先智谱（若配了视觉 Key），否则 DeepSeek
        ls = self.cfg.get("look_screen") or {}
        if (ls.get("vision_key") or "").strip():
            return "zhipu"
        return "deepseek"

    def _balance_key(self, provider):
        """取对应服务商的 Key。"""
        if provider == "zhipu":
            ls = self.cfg.get("look_screen") or {}
            return (ls.get("vision_key") or "").strip()
        return (self.cfg.get("ds_api_key") or "").strip()


    def _save_balance_cfg(self, patch):
        b = self.cfg.get("balance")
        if not isinstance(b, dict):
            b = {}
        b.update(patch)
        self.cfg["balance"] = b
        self.save_cfg()

    def query_balance(self, manual=True, on_done=None):
        """查询余额：按配置范围查 DeepSeek / 智谱，结果通过 on_done 回调。

        只在用户主动触发时调用（托盘菜单 / 设置页「立即查询」），
        启动时不查、不做后台轮询。

        on_done(parts, ok_count, total) 在主线程回调：
          parts     —— 形如 ["DeepSeek ¥18.40", "智谱 未配置"]
          ok_count  —— 成功拿到金额的家数
          total     —— 成功金额合计
        """
        running = [w for w in self.balance_workers if w is not None and w.isRunning()]
        if running:
            if manual:
                self.say_main("正在查余额，稍等一下…")
            if callable(on_done):
                on_done([], 0, 0.0)
            return
        # 收集要查的服务商（有 Key 的才查）
        targets = []
        scope = (self._balance_cfg().get("provider") or "auto")
        if scope == "deepseek":
            order = ("deepseek",)
        elif scope == "zhipu":
            order = ("zhipu",)
        else:
            order = ("deepseek", "zhipu")   # 两家同时查
        # DeepSeek 余额接口只对 api.deepseek.com 有效
        _cb = (self.cfg.get("chat_base") or "").strip().lower()
        _deepseek_ok = ("deepseek" in _cb) if _cb else True
        for prov in order:
            if prov == "deepseek" and not _deepseek_ok:
                continue
            key = self._balance_key(prov)
            if key:
                targets.append((prov, key))

        if not targets:
            if manual:
                if not _deepseek_ok and scope == "deepseek":
                    self.say_main("当前聊天服务商不支持查询余额哦~"
                                  "（只有 DeepSeek 和智谱能查）")
                else:
                    self.say_main("还没设置 API Key：右键桌宠 →「设置…」→"
                                  "「聊天」页的「聊天模型」分组"
                                  "（智谱 Key 在「看屏幕 / 视觉」分组）")
            if callable(on_done):
                on_done([], 0, 0.0)
            return

        self.balance_workers = []
        self._balance_results = {}
        self._balance_pending = len(targets)
        self._balance_on_done = on_done if callable(on_done) else None
        self._balance_scope = scope
        self._balance_deepseek_ok = _deepseek_ok
        for prov, key in targets:
            w = BalanceWorker(key, provider=prov)
            w.done.connect(lambda amt, meta, pv=prov: self._on_one_balance(pv, True, amt, meta))
            w.failed.connect(lambda msg, pv=prov: self._on_one_balance(pv, False, None, msg))
            self.balance_workers.append(w)
            w.start()

    def _on_one_balance(self, provider, ok, amount, payload):
        """单家结果回来：先存着，等全部回来再统一播报。"""
        self._balance_results[provider] = (ok, amount, payload)
        self._balance_pending = max(0, self._balance_pending - 1)
        if self._balance_pending > 0:
            return
        self._report_balances()

    def _report_balances(self):
        """把各家的余额合并成一条播报：只显示「模型 + 金额」。

        档位判断与档位专属动作已移除，这里只做文字播报 + 回调。
        """
        results = self._balance_results or {}
        if not results:
            return
        parts = []
        total = 0.0
        got_any = False
        scope = getattr(self, "_balance_scope", "auto")
        deepseek_ok = getattr(self, "_balance_deepseek_ok", True)
        for prov in ("deepseek", "zhipu"):
            label = "智谱" if prov == "zhipu" else "DeepSeek"
            if prov not in results:
                # 该查没查（没 Key 或范围外）→ 未配置
                if prov == "deepseek" and not deepseek_ok:
                    continue
                if scope in ("auto", prov):
                    parts.append("%s 未配置" % label)
                continue
            ok, amount, payload = results[prov]
            if not ok:
                parts.append("%s 查询失败" % label)
                continue
            got_any = True
            try:
                total += float(amount)
            except Exception as ex:
                log("[%s] %s 失败: %s: %s"
                    % (__name__, "_report_balances", type(ex).__name__, ex),
                    logging.WARNING)
            parts.append("%s ¥%.2f" % (label, amount))

        if got_any:
            self._save_balance_cfg({"last_value": float(total),
                                    "last_time": time.time()})

        cb = getattr(self, "_balance_on_done", None)
        self._balance_on_done = None
        if callable(cb):
            try:
                cb(parts, 1 if got_any else 0, total)
            except Exception as ex:
                log("[余额] 回调失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
            return
        # 无回调（托盘菜单触发）→ 走原来的气泡播报
        if not got_any:
            self.say_main("余额查询失败：" + ("；".join(parts) if parts else "未配置 Key"))
            return
        self.say_main(" / ".join(parts))

    # ---------- 时节特效 ----------
    def _fx_cfg(self):
        f = self.cfg.get("seasonal_fx")
        if not isinstance(f, dict):
            f = {}
        return {"enabled": bool(f.get("enabled", SEASONAL_DEFAULT_ON)),
                "auto": bool(f.get("auto", True))}

    def _save_fx_cfg(self, patch):
        f = self.cfg.get("seasonal_fx")
        if not isinstance(f, dict):
            f = {}
        f.update(patch)
        self.cfg["seasonal_fx"] = f
        self.save_cfg()

    def set_seasonal_fx(self, on):
        self._save_fx_cfg({"enabled": bool(on)})
        if not on:
            self.stop_fx()
        self.say_main("时节特效：" + ("开" if on else "关"))

    def set_fx_auto(self, on):
        self._save_fx_cfg({"auto": bool(on)})
        self.say_main("自动触发时节特效：" + ("开" if on else "关"))

    def stop_fx(self):
        for w in self.pets:
            w.stop_fx()

    def _fx_screens_for_pet(self, pet):
        """特效区域：**宠物窗口周围一圈**（不是整屏）。

        特效是在宠物窗口的 paintEvent 里绘制的，窗口只有 ~220x310，
        若按整屏（1920x1152）撒粒子，落在窗口外的部分全都看不见。
        所以以宠物为中心取一个稍大的局部矩形，保证粒子密集可见。
        """
        try:
            # 矩形原点**相对窗口**：四周各溢出 margin（粒子可飘出窗口边缘，更有氛围）
            # paintEvent 里按 translate(rect[0], rect[1]) 对齐，粒子坐标都是矩形内部坐标
            margin = 90
            w = pet.width() + margin * 2
            h = pet.height() + margin * 2
            return (-margin, -margin, w, h)
        except Exception:
            g = QApplication.primaryScreen().availableGeometry()
            return (g.x(), g.y(), g.width(), g.height())

    def play_fx(self, name, pet=None):
        """播放指定时节特效（几秒后自动结束）。"""
        pet = pet or self.main_pet
        if pet is None or name not in SEASONAL_EFFECTS:
            return
        if not self.is_enabled("seasonal_fx"):
            self.say_main("时节特效已关闭，可在「设置 → 功能开关」里打开")
            return
        rect = self._fx_screens_for_pet(pet)
        scale = 1.0
        try:
            scale = max(0.75, min(2.0, pet.cur_h / 238.0))
        except Exception:
            scale = 1.0
        pet.start_fx(SeasonalEffect(name, rect, scale))
        label = SEASONAL_EFFECTS[name]["label"]
        log("[特效] 播放 %s" % label)
        self._fx_last_auto = name
        # 有对应角色动作就一起播（真实素材，比代码粒子更有节日感）
        act = SEASONAL_ACTIONS.get(name)
        if act and act in ACTIONS:
            pet._start_frame_anim(act)
            # 特效期间循环播放，播完整段（而不是播一次就停）
            pet._frame_loop = True
            pet._frame_hold = False
            pet.chain_action = act
            pet.chain_dur = float(ACTIONS[act].get("duration", 2.1))
            pet.chain_elapsed = 0.0

    def _fx_due_names(self, today=None):
        """今天该触发的特效（按公历区间 / 农历表 / 万圣节等）。"""
        today = today or datetime.date.today()
        md = today.strftime("%m-%d")
        names = []
        for name, spec in SEASONAL_EFFECTS.items():
            trig = spec.get("trigger")
            lunar = spec.get("lunar")
            hit = False
            if trig:
                start, end = trig
                if start <= end:
                    hit = start <= md <= end
                else:                       # 跨年区间，如 12-01 ~ 02-15
                    hit = md >= start or md <= end
            if not hit and lunar:
                table = LUNAR_FESTIVAL_DATES.get(lunar) or {}
                hit = table.get(today.year) == md
            if hit:
                names.append(name)
        return names

    def _fx_auto_tick(self):
        """定时检查：同一天只在冷却后自动播一次。"""
        if not self.is_enabled("seasonal_fx") or not self._fx_cfg()["auto"]:
            return
        if time.time() - self._fx_last_auto_time < SEASONAL_AUTO_COOLDOWN:
            return
        names = self._fx_due_names()
        if not names:
            return
        self.play_fx(names[0])
        self._fx_last_auto_time = time.time()

    def _fx_startup_say(self):
        """启动时按日期触发一次。"""
        if not self.is_enabled("seasonal_fx") or not self._fx_cfg()["auto"]:
            return
        names = self._fx_due_names()
        if not names:
            return
        name = names[0]
        pet = self.main_pet
        if pet is None:
            return
        rect = self._fx_screens_for_pet(pet)
        pet.start_fx(SeasonalEffect(name, rect, 1.0))
        log("[特效] 启动触发 %s" % SEASONAL_EFFECTS[name]["label"])
        self._fx_last_auto_time = time.time()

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

    def _festival_names_today(self, day=None):
        """返回今天命中的节日名列表（支持提前预热 / 持续 / 过后回味三段窗口）。"""
        d = day or datetime.date.today()
        md = d.strftime("%m-%d")
        names = []
        for name, win in FESTIVAL_MD.items():
            if isinstance(win, str):
                win = {"md": win}
            hit, phase = self._in_window(d, win["md"], win)
            if hit:
                names.append(name)
                if phase and phase != "当天":
                    log("[节日] %s（%s）" % (name, phase))
        for name, table in LUNAR_FESTIVAL_DATES.items():
            if table.get(d.year) == md:
                names.append(name)
        bd = (self.cfg.get("birthday") or "").strip()
        if bd:
            try:
                parts = bd.replace("/", "-").replace(".", "-").split("-")
                if len(parts) >= 2 and f"{int(parts[-2]):02d}-{int(parts[-1]):02d}" == md:
                    names.append("生日")
            except Exception:
                pass
        return names

    def _festival_say(self):
        names = self._festival_names_today()
        if not names:
            return False
        name = names[0]
        pool = BIRTHDAY_LINES if name == "生日" else FESTIVAL_LINES.get(name, [])
        if not pool:
            return False
        text = self._pick_line(pool, "festival_" + name)
        log("[节日] %s -> %s" % (name, text))
        if self.main_pet is not None:
            self.main_pet._play_temp("sway", total=1.0)
            self.main_pet.jump_t = 0.6
        self.say_main(text)
        return True

    def _festival_startup_say(self):
        if not self.is_enabled("festival_lines"):
            return
        self._last_festival_hour = datetime.datetime.now().hour
        self._festival_say()

    def _festival_hourly_check(self):
        if not self.is_enabled("festival_lines"):
            return
        now = datetime.datetime.now()
        if now.minute > 2:
            return
        if self._last_festival_hour == now.hour:
            return
        self._last_festival_hour = now.hour
        self._festival_say()

    def _set_birthday_dialog(self):
        """设置生日：打开设置窗口「通用」页的页内编辑区（不再弹窗）。"""
        try:
            self.open_settings("general")
            sw = self.settings_window
            if sw is not None and not sw._birthday_editor.isVisible():
                sw._toggle_birthday_editor()
        except Exception as ex:
            log("[设置] 打开生日编辑失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    # ---------- 截屏自动隐藏 ----------
    def apply_capture_exclude(self, pet=None):
        """截屏时隐藏：让系统截图/录屏 API 直接拍不到窗口；关掉开关则恢复可拍"""
        targets = [pet] if pet is not None else list(self.pets)
        island = getattr(self, "_island", None)
        if pet is None and island is not None:
            targets.append(island.window)
            if island.todo_manager is not None:
                targets.append(island.todo_manager)
        enabled = bool(self.is_enabled("capture_hide"))
        aff = 0x11 if enabled else 0x0  # WDA_EXCLUDEFROMCAPTURE / WDA_NONE
        for w in targets:
            try:
                hwnd = int(w.winId())
                ctypes.windll.kernel32.SetLastError(0)
                ok = bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, aff))
                if ok:
                    log("[截屏] 排除截屏: %s" % ("开" if enabled else "关"))
                else:
                    log("[截屏] 排除截屏设置失败, err=%s" % ctypes.get_last_error(), logging.WARNING)
            except Exception as ex:
                log("[截屏] 排除截屏异常: %s" % ex, logging.ERROR)

    def set_hide_in_capture(self, on):
        current = self.cfg.get("features")
        features = dict(current) if isinstance(current, dict) else {}
        features["capture_hide"] = bool(on)
        if not self.save_settings_changes({"features": features}):
            return False
        self.apply_capture_exclude()
        if on:
            self.say_main("截屏时我会藏起来，拍不到我啦")
        else:
            self._capture_hidden = False
            if getattr(self, "_island", None) is not None:
                self._island.sync_todo_capture(False)
            for w in self.pets:
                if w.pet.get("display", True) and not w.isVisible():
                    w.show()
                    w.raise_()
            self.say_main("现在可以拍到我啦")
        return True

    def set_animation_mode(self, mode):
        """动画效果：auto 跟随系统「显示动画」，on 总开，off 总关（跳过挤压与淡入）"""
        if mode not in ("auto", "on", "off"):
            return False
        if not self.save_settings_changes({"animation_mode": mode}):
            return False
        for w in self.pets:
            w._sys_anim_cache = None
            if not w._anim_enabled():
                w.cross_t = 0.0
                w.squash_t = 0.0
                w._clear_action_transition()
            w.update()
        label = dict((k, l) for l, k in ANIMATION_MODE_CHOICES).get(mode, mode)
        self.say_main("动画效果：" + label)
        return True

    def animation_mode_label(self):
        mode = self.cfg.get("animation_mode", "auto")
        base = dict((k, l) for l, k in ANIMATION_MODE_CHOICES).get(mode, mode)
        if mode == "auto":
            on = any(w._system_animations_on() for w in self.pets) if self.pets else True
            return base + ("（系统已开启）" if on else "（系统已关闭）")
        return base

    def _physics_cfg(self):
        cfg, _bad = sanitize_physics(self.cfg.get("physics"), DEFAULT_PHYSICS)
        return cfg

    def set_physics(self, key, value):
        """修改 physics 字段并落盘（设置页在第 5 批做，先给菜单入口）"""
        ph = self._physics_cfg()
        ph[key] = value
        if not self.save_settings_changes({"physics": ph}):
            return False
        for w in self.pets:
            w._body_state()
            w.update()
        label = {"top_bounce": "顶部反弹", "pet_collision": "宠物互撞"}.get(key, key)
        self.say_main("%s：%s" % (label, "开" if value else "关" if isinstance(value, bool) else value))
        return True

    def _edit_physics_value(self, name, key, lo, hi, step):
        ph = self._physics_cfg()
        cur = ph.get(key, DEFAULT_PHYSICS.get(key, 0))
        if key == "elasticity":
            cur_i = int(round(float(cur) * 100))
            v, ok = QInputDialog.getInt(self.main_pet, "物理效果 - " + name,
                                        "百分比（0-100）:", cur_i, lo, hi, step)
            if ok:
                self.set_physics(key, max(0.0, min(1.0, v / 100.0)))
            return
        if key == "power":
            cur_i = int(round(float(cur) * 100))
            v, ok = QInputDialog.getInt(self.main_pet, "物理效果 - " + name,
                                        "百分比（20-300）:", cur_i, lo, hi, step)
            if ok:
                self.set_physics(key, v / 100.0)
            return
        v, ok = QInputDialog.getInt(self.main_pet, "物理效果 - " + name,
                                    "数值（%d-%d）:" % (lo, hi),
                                    int(round(float(cur))), lo, hi, step)
        if ok:
            self.set_physics(key, float(v))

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

    def _capture_guard_tick(self):
        island = getattr(self, "_island", None)
        if not self.is_enabled("capture_hide"):
            # 关掉「截屏时隐藏」：不做任何隐藏/排除，随便拍
            if self._capture_hidden:
                self._capture_hidden = False
                for w in self.pets:
                    if w.pet.get("display", True):
                        w.show()
                        w.raise_()
            if island is not None:
                island.sync_todo_capture(False)
            return
        try:
            # 聊天窗口打开时不按“全屏覆盖层”隐藏，保证聊天时桌宠一直在
            chat_open = self.chat_window is not None and self.chat_window.isVisible()
            active = self._capture_overlay_active(allow_generic=not chat_open)
        except Exception:
            active = False
        if active:
            if not self._capture_hidden:
                self._capture_hidden = True
                for w in self.pets:
                    w.hide()
        elif self._capture_hidden:
            self._capture_hidden = False
            for w in self.pets:
                if w.pet.get("display", True):
                    w.show()
                    w.raise_()
        if island is not None:
            island.sync_todo_capture(self._capture_hidden)

    def _capture_overlay_active(self, allow_generic=True):
        """检测截图工具/全屏覆盖层：命中时自动隐藏桌宠，免得被拍进图里"""
        user32 = ctypes.windll.user32
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        own = os.getpid()
        found = [False]

        def class_of(h):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(h, buf, 256)
            return buf.value.lower()

        def title_of(h):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(h, buf, 256)
            return buf.value.strip().lower()

        def covers(h):
            r = _RECT()
            if not user32.GetWindowRect(h, ctypes.byref(r)):
                return False
            # 必须是真正铺满整屏（最大化 UWP 窗口会因阴影比屏幕还大一点，用 99% 排除）
            return (r.right - r.left) >= sw * 0.99 and (r.bottom - r.top) >= sh * 0.99

        def big(h):
            r = _RECT()
            if not user32.GetWindowRect(h, ctypes.byref(r)):
                return False
            return (r.right - r.left) >= sw * 0.5 and (r.bottom - r.top) >= sh * 0.5

        def cb(h, lp):
            if not user32.IsWindowVisible(h):
                return True
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == own:
                return True
            cls = class_of(h)
            if cls in SHELL_CLASSES:
                return True
            if cls in SCREENSHOT_CLASSES:
                found[0] = True
                return False
            pname = self._proc_name_of_pid(pid.value)
            if pname in SCREENSHOT_PROCS and big(h):
                found[0] = True
                return False
            title = title_of(h)
            if any(k in title for k in SCREENSHOT_TITLE_HINTS):
                found[0] = True
                return False
            if allow_generic and covers(h):
                if cls in ("applicationframewindow", "windows.ui.core.corewindow"):
                    return True
                ex = user32.GetWindowLongPtrW(h, -20)
                if ex & 0x8:  # WS_EX_TOPMOST：全屏置顶覆盖层（截图/游戏/视频）
                    found[0] = True
                    return False
            return True

        # 先看前台窗口：Windows 自带截图（ms-screenclip:）是 CoreWindow + 标题「屏幕截图」，
        # 盖满整屏但并不带 WS_EX_TOPMOST，所以要单独判一次
        try:
            fg = user32.GetForegroundWindow()
            if fg:
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                if pid.value != own:
                    cls = class_of(fg)
                    if cls not in SHELL_CLASSES:
                        if any(k in title_of(fg) for k in SCREENSHOT_TITLE_HINTS):
                            return True
                        if self._proc_name_of_pid(pid.value) in SCREENSHOT_PROCS and big(fg):
                            return True
                        if allow_generic and covers(fg):
                            return True
        except Exception:
            pass

        try:
            cb_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(cb)
            user32.EnumWindows(cb_t, 0)
        except Exception:
            pass
        return found[0]

    # ---------- 聊天 / 记忆 ----------
    def _open_chat(self):
        if self.chat_window is None:
            self.chat_window = ChatWindow(self)
        self.chat_window.show_window()
        # 打开聊天窗口 = 在等用户说话
        if self._work_state in ("idle", "success", "error"):
            self.set_work_state("waiting")

    def refresh_memory_dialog(self):
        """记忆内容变化后刷新对话框（若已打开）。"""
        try:
            if self.memory_dialog is not None:
                self.memory_dialog.reload()
        except Exception as ex:
            log("[记忆] 刷新对话框失败: %s: %s"
                % (type(ex).__name__, ex), logging.DEBUG)

    def _open_memory(self):
        if self.memory_dialog is None:
            self.memory_dialog = MemoryDialog(self)
        self.memory_dialog.reload()
        self.memory_dialog.show()
        self.memory_dialog.raise_()
        self.memory_dialog.activateWindow()

    def _set_key_dialog(self):
        """设置 Key：跳转到「聊天」页并展开「聊天模型」分组。

        通用页的 Key 按钮已删除（聊天页「聊天模型」组里有完整的
        Key / 地址 / 模型输入），所有入口统一改为跳转过去。
        """
        try:
            self.open_settings("chat")
            sw = self.settings_window
            if sw is not None:
                sec = getattr(sw, "_chat_section", None)
                if sec is not None:
                    sec.set_expanded(True)
                try:
                    sw.chat_key.setFocus(Qt.FocusReason.OtherFocusReason)
                except Exception:
                    pass
        except Exception as ex:
            log("[设置] 跳转聊天页 Key 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    # ---------- 看看屏幕 ----------
    def _foreground_title(self):
        """取前台窗口「程序名 | 标题」，失败返回空串。"""
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            h = user32.GetForegroundWindow()
            if not h:
                return ""
            # 标题
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(h, buf, 512)
            title = (buf.value or "").strip()
            # 进程名
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            name = ""
            try:
                import psutil
                name = psutil.Process(pid.value).name()
            except Exception:
                name = ""
            if name and title:
                return "%s | %s" % (name, title)
            return title or name
        except Exception as ex:
            log("取前台窗口失败: %s" % ex, logging.DEBUG)
            return ""

    # ---------- 看看屏幕：框选截图 ----------
    def _purge_default_vision_system(self):
        """启动时：如果配置里的规则副本等于任一历史默认值，清除它。

        这样默认规则变化时，未自定义过的用户自动跟随新版。
        """
        ls = self.cfg.get("look_screen")
        if not isinstance(ls, dict):
            return
        cur = (ls.get("vision_system") or "").strip()
        if not cur:
            return
        if is_default_vision_system(cur):
            ls["vision_system"] = ""
            self.cfg["look_screen"] = ls
            try:
                self.save_cfg()
                log("[视觉] 已清除过期的默认规则副本，将跟随新版默认")
            except Exception as ex:
                log("[视觉] 清除规则副本后保存失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)


    def _migrate_chat_cfg(self):
        """旧配置迁移：**只做一次**。

        用 chat_migrated 标记保证：迁移后即使手动清空 chat_base，
        重启也不会再根据 ds_api_key 重新写入。
        """
        if self.cfg.get("chat_migrated"):
            return   # 已迁移过，不再动
        key = (self.cfg.get("ds_api_key") or "").strip()
        if not key:
            return   # 没 Key，无需迁移（下次有 Key 时再做）
        self.cfg["chat_base"] = DS_BASE_URL
        self.cfg["chat_model"] = DS_MODEL
        self.cfg["chat_migrated"] = True
        try:
            self.save_cfg()
            log("[聊天] 旧配置迁移完成（chat_migrated=True）")
        except Exception as ex:
            log("[聊天] 迁移保存失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _chat_cfg(self):
        """聊天配置：返回 (base_url, api_key, model)。

        运行时**不回落**：base/model 为空就是空，由调用方判断未配置。
        """
        base = (self.cfg.get("chat_base") or "").strip()
        key = (self.cfg.get("ds_api_key") or "").strip()
        model = (self.cfg.get("chat_model") or "").strip()
        return base, key, model

    def _chat_cfg_raw(self):
        """界面上要显示的值（迁移后应始终有值）。"""
        return self._chat_cfg()


    # ---------- 视觉工具（对应 dsh-vision-toolkit）----------

    def _vision_tool_shot(self, max_age=600):
        """取最近一次截图；没有或太旧就现场截一张。"""
        try:
            pil = getattr(self, "_last_shot_pil", None)
            ts = float(getattr(self, "_last_shot_ts", 0) or 0)
            if pil is not None and (time.time() - ts) <= max_age:
                return pil
        except Exception:
            pass
        try:
            from PySide6.QtWidgets import QApplication
            scr = QApplication.primaryScreen()
            if scr is None:
                return None
            from PIL import Image as _PILImage
            img = scr.grabWindow(0).toImage()
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            raw_png = bytes(buf.data())
            buf.close()
            pil = _PILImage.open(io.BytesIO(raw_png)).convert("RGB")
            self._last_shot_pil = pil.copy()
            self._last_shot_ts = time.time()
            return pil
        except Exception as ex:
            log("[视觉工具] 截图失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return None

    def _vision_tool_call(self):
        """构造一个 vision_call（复用现有视觉配置）。返回 None 表示不可用。"""
        try:
            base, key, model = self._vision_cfg()
            if not (base and key and model):
                return None
            _side, _quality, _timeout = self._vision_limits()
            _suffix, vis_tokens = self._vision_style_cfg()

            def call(messages):
                payload = {"model": model, "messages": messages,
                           "max_tokens": vis_tokens, "temperature": 0.1}
                r = requests.post(
                    vision_join(base, "chat/completions"),
                    headers={"Authorization": "Bearer " + key,
                             "Content-Type": "application/json"},
                    json=payload, timeout=_timeout)
                if r.status_code != 200:
                    raise RuntimeError(
                        _http_error_message(r.status_code, r.text,
                                            kind="vision"))
                d = r.json()
                ch = (d.get("choices") or [{}])[0]
                return ((ch.get("message") or {}).get("content") or "").strip()
            return call
        except Exception as ex:
            log("[视觉工具] 构造 vision_call 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return None

    def run_vision_tool(self, intent, target=""):
        """执行一个视觉工具。返回 (成功, 文字, 附图路径或空)。

        只做计算，UI 交给调用方（可在后台线程调用）。
        """
        try:
            from petcore import vision_tools as VT
            from petcore import vision_locate as VL
        except Exception as ex:
            return False, "视觉工具不可用：%s" % ex, ""

        pil = self._vision_tool_shot()
        if pil is None:
            return False, "拿不到屏幕截图呢……", ""

        out_dir = os.path.join(APP_DIR, "vision_out")
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception:
            out_dir = APP_DIR

        try:
            if intent == "colors":
                cols = VT.dominant_colors(pil, top=8)
                if not cols:
                    return False, "没看出什么颜色。", ""
                lines = ["这块区域的主色："]
                for c in cols[:6]:
                    lines.append("  %s  占 %.0f%%" % (c["hex"],
                                                     c["ratio"] * 100))
                return True, chr(10).join(lines), ""

            if intent == "diff":
                other = getattr(self, "_prev_shot_pil", None)
                if other is None:
                    self._prev_shot_pil = pil.copy()
                    return False, "这是第一张，再截一张我才能对比。", ""
                hp = os.path.join(out_dir, "diff_%d.png" % int(time.time()))
                r = VT.pixel_diff(other, pil, heatmap_path=hp)
                self._prev_shot_pil = pil.copy()
                txt = "两张图有 %.1f%% 的像素不一样。" % (r["ratio"] * 100)
                if r["regions"]:
                    b = r["regions"][0]["box"]
                    txt += (chr(10) + "最明显的区域在 (%d,%d)-(%d,%d)。"
                            % (b[0], b[1], b[2], b[3]))
                return True, txt, (r["heatmap"] or "")

            if intent == "long_ocr":
                r = VT.long_screenshot_ocr(pil, chunk_h=1200, overlap=100)
                if not r["markdown"]:
                    return False, "这张图里没读出文字。", ""
                return True, ("读到了（%d 段）：" % r["count"]) + chr(10) \
                    + r["markdown"][:1500], ""

            if intent == "foreground":
                p = os.path.join(out_dir, "cut_%d.png" % int(time.time()))
                r = VT.extract_foreground(pil, tolerance=40, out_path=p)
                if not r["path"]:
                    return False, "抠图失败了……", ""
                return True, "抠好了，去掉了 %.0f%% 的背景。" % (
                    r["removed_ratio"] * 100), r["path"]

            if intent in ("ground", "detect"):
                vc = self._vision_tool_call()
                if vc is None:
                    return False, "视觉模型没配置好呢……", ""
                if intent == "ground":
                    if not target:
                        return False, "要找什么呀？说清楚点。", ""
                    r = VL.ground_element(pil, target, vc)
                    if not r["found"]:
                        msg = "没找到「%s」。" % target
                        if r["err"]:
                            msg += "（%s）" % r["err"]
                        return False, msg, ""
                    b = r["box"]
                    p = os.path.join(out_dir, "box_%d.png" % int(time.time()))
                    try:
                        VL.draw_boxes(pil, [b]).save(p, "PNG")
                    except Exception:
                        p = ""
                    txt = "找到了「%s」：(%d,%d)-(%d,%d)" % (
                        target, b[0], b[1], b[2], b[3])
                    if r["label"]:
                        txt += chr(10) + "看起来是：%s" % r["label"]
                    return True, txt, p
                r = VL.detect_elements(pil, target or "按钮", vc)
                els = r["elements"]
                if not els:
                    msg = "没找到%s。" % (target or "可点击的元素")
                    if r["err"]:
                        msg += "（%s）" % r["err"]
                    return False, msg, ""
                lines = ["找到 %d 个%s：" % (len(els), target or "元素")]
                for e in els[:12]:
                    b = e["box"]
                    lines.append("  #%d %s (%d,%d)-(%d,%d)" % (
                        e["id"], e["name"] or "未命名",
                        b[0], b[1], b[2], b[3]))
                p = os.path.join(out_dir, "det_%d.png" % int(time.time()))
                try:
                    VL.draw_boxes(pil, els).save(p, "PNG")
                except Exception:
                    p = ""
                return True, chr(10).join(lines), p
        except Exception as ex:
            log("[视觉工具] %s 执行失败: %s: %s"
                % (intent, type(ex).__name__, ex), logging.WARNING)
            return False, "出错了：%s" % str(ex)[:60], ""
        return False, "不认识的视觉任务。", ""

    def _vision_cfg(self):
        """视觉配置（独立于聊天 Key）：返回 (base_url, api_key, model_name)。

        模型名为空时**不做任何回落**，按「未配置」处理
        （由 _vision_ready_check 提示用户去点「测试」）。
        """
        ls = self.cfg.get("look_screen") or {}
        base = (ls.get("vision_base") or "").strip()
        key = (ls.get("vision_key") or "").strip()
        model = (ls.get("vision_model") or "").strip()
        return base, key, model


    def _vision_style_cfg(self):
        """描述风格与单次上限（独立于聊天页）。返回 (后缀句, max_tokens)。"""
        ls = self.cfg.get("look_screen") or {}
        style = ls.get("style") or VISION_STYLE_DEFAULT
        suffix = vision_style_suffix(style)
        try:
            mt = int(ls.get("max_tokens") or VISION_TOKENS_DEFAULT)
        except Exception:
            mt = VISION_TOKENS_DEFAULT
        mt = max(VISION_TOKENS_MIN, min(VISION_TOKENS_MAX, mt))
        return suffix, mt

    def _vision_system_cfg(self):
        """视觉请求的 system 文本。

        结构：识别规则（可编辑）+ 空行 + 描述风格长度句（自动追加）。
        配置里只在用户自定义时才存副本；副本等于历史默认值时视为默认。
        """
        ls = self.cfg.get("look_screen") or {}
        body = (ls.get("vision_system") or "").strip()
        if not body or is_default_vision_system(body):
            body = VISION_SYSTEM_DEFAULT
        suffix = vision_style_suffix(ls.get("style") or VISION_STYLE_DEFAULT)
        if suffix:
            return body + chr(10) + chr(10) + suffix
        return body

    def _vision_limits(self):
        """视觉请求限制：返回 (max_side, quality, timeout)。"""
        ls = self.cfg.get("look_screen") or {}

        def _int(key, lo, hi, dv):
            try:
                v = int(ls.get(key) or dv)
            except Exception:
                v = dv
            return max(lo, min(hi, v))

        side = _int("max_side", LOOK_SCREEN_SIDE_MIN, LOOK_SCREEN_SIDE_MAX,
                    LOOK_SCREEN_SIDE_DEFAULT)
        qual = _int("quality", LOOK_SCREEN_QUALITY_MIN, LOOK_SCREEN_QUALITY_MAX,
                    LOOK_SCREEN_QUALITY_DEFAULT)
        tout = _int("timeout", LOOK_SCREEN_TIMEOUT_MIN, LOOK_SCREEN_TIMEOUT_MAX,
                    LOOK_SCREEN_TIMEOUT_DEFAULT)
        return side, qual, tout


    def _vision_ready_check(self):
        """进入框选前的检查：三项任一为空就不进入。

        返回 (ok, 提示文字)。
        """
        base, key, model = self._vision_cfg()
        if not key:
            return False, ("还没填视觉 Key 呢，笨蛋主人——去"
                           "「设置 → 聊天 → 看屏幕 / 视觉」填一个吧。")
        if not base or not model:
            return False, ("只有 Key 还不行哦，得在"
                           "「设置 → 聊天 → 看屏幕 / 视觉」里"
                           "点一下「测试」，让我认出服务商和模型。")
        return True, ""

    def _screen_under_cursor(self):
        """返回鼠标所在屏幕（没有则用主屏）。"""
        try:
            pos = QCursor.pos()
            sc = QApplication.screenAt(pos)
            if sc is not None:
                return sc
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_screen_under_cursor", type(ex).__name__, ex),
                logging.WARNING)
        return QApplication.primaryScreen()

    def _grab_screen_pixmap(self, screen):
        """截指定屏幕，返回 (QPixmap, 设备像素比)。只在内存里。"""
        try:
            if screen is None:
                return None, 1.0
            geo = screen.geometry()          # 逻辑像素
            dpr = float(screen.devicePixelRatio() or 1.0)
            # 按物理尺寸截，避免高 DPI 模糊
            pw = int(round(geo.width() * dpr))
            ph = int(round(geo.height() * dpr))
            shot = screen.grabWindow(0, 0, 0, pw, ph)
            if shot is None or shot.isNull():
                return None, dpr
            return shot, dpr
        except Exception as ex:
            log("[看看屏幕] 截图失败: %s" % ex, logging.WARNING)
            return None, 1.0

    def _new_look_request(self):
        if self._look_request is not None:
            self.say_main("上次看屏仍在结束，暂不重复发送。" if self._look_request["cancel"].is_set()
                          else "正在看看屏幕；可从原菜单取消。")
            return None
        self._look_serial += 1
        request = {"id": self._look_serial, "cancel": threading.Event(),
                   "running": False, "sent": False}
        self._look_request = request
        return request

    def _look_current(self, request):
        return request is not None and request is self._look_request and not request["cancel"].is_set()

    def _look_phase(self, request, text):
        if self._look_current(request):
            self._look_status = text
            self.say_main(text)

    def cancel_look_screen(self, notify=True):
        request = self._look_request
        if request is None:
            return False
        request["cancel"].set()
        self._release_region_overlay()
        self._restore_after_select()
        if not request["running"]:
            self._look_request = None
        self._look_status = ("已取消看屏；已发出的请求可能仍计费，结果将丢弃。" if request["sent"] else
                             "已取消看屏；不再发送后续请求。")
        if notify:
            self.say_main(self._look_status)
        return True

    def _on_look_event(self, envelope):
        request, event, data = envelope
        if request is not self._look_request:
            return
        if event == "ended":
            self._look_request = None
            return
        if not self._look_current(request):
            return
        if event == "phase":
            self._look_phase(request, data)
        elif event == "error":
            self._look_phase(request, data)
        elif event == "result":
            pil = data.get("pil")
            if pil is not None:
                try:
                    self._last_shot_pil = pil.copy()
                    self._last_shot_ts = time.time()
                except Exception as ex:
                    log("[看看屏幕] 缓存截图失败: %s" % type(ex).__name__, logging.WARNING)
            self._look_phase(request, data["text"])
            if not data.get("fallback"):
                shot_path = ""
                if pil is not None and (self.cfg.get("look_screen") or {}).get("save_shot"):
                    shot_path = self._save_look_shot(pil)
                self._on_look_to_chat("(框选)", data["text"], data.get("desc", "") + "\x00" + shot_path)
                try:
                    self._screen_memory.save(data.get("scene", "general"), data.get("state", ""), data["text"])
                except Exception as ex:
                    log("[看看屏幕] 保存看屏记忆失败: %s" % mask_secrets(str(ex)), logging.WARNING)

    def _begin_region_select(self, pet=None):
        """右键「看看屏幕」入口：记录前台窗口 → 检查 → 隐藏 → 框选 → 后续流程。

        关键：get_fg_info() 必须在框选开始前调用，否则拿到的是截图工具窗口。
        """
        speaker = pet or self.main_pet
        if self._look_request is not None:
            self._new_look_request()  # 忙碌反馈，不重新取前台信息或截图。
            return False

        # ① 先记前台窗口（此刻焦点还在用户的应用上）
        try:
            self._look_fg_info = SV.get_fg_info()
            log("[看看屏幕] 前台窗口: %s / %s"
                % (self._look_fg_info[0] or "无", self._look_fg_info[1] or "无"))
        except Exception as ex:
            self._look_fg_info = ("", "")
            log("[看看屏幕] 取前台窗口失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

        # ② 视觉配置检查
        ok, tip = self._vision_ready_check()
        if not ok:
            self.say_main(tip)
            return False

        # ③ 冷却（防止连点反复弹遮罩）
        now = time.time()
        if now - getattr(self, "_look_last", 0.0) < LOOK_SCREEN_COOLDOWN:
            self.say_main("请等 %d 秒再看屏。" % max(1, math.ceil(LOOK_SCREEN_COOLDOWN - (now - self._look_last))))
            return False
        self._look_last = now
        request = self._new_look_request()
        self._look_phase(request, "准备框选；Esc 或右键可取消。")

        # ④ 记住原本可见的宠物，稍后恢复
        self._look_was_visible = [w for w in self.pets if w.isVisible()]
        for w in self._look_was_visible:
            self.set_visible(w.pet_id, False, "capture")

        # ⑤ 等窗口真正消失后再截底图（否则会拍到桌宠）
        QTimer.singleShot(150, lambda: self._do_region_select(request))
        return True

    def _do_region_select(self, request=None):
        """截底图 → 弹遮罩。"""
        request = request or self._look_request
        if request is None or not self._look_current(request):
            return
        try:
            screen = self._screen_under_cursor()
            pix, dpr = self._grab_screen_pixmap(screen)
            if pix is None or pix.isNull():
                self._restore_after_select()
                self._look_phase(request, "截图失败；请再次看看屏幕。")
                self._look_request = None
                return
            geo = screen.geometry()
            # 底图缩到逻辑尺寸显示，选区坐标即逻辑像素
            disp = pix.scaled(geo.width(), geo.height(),
                              Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
            from petcore.region_select import RegionSelectOverlay
            ov = RegionSelectOverlay(disp, geo)
            ov.selected.connect(lambda r, d=dpr, p=pix, req=request: self._on_region_selected(r, d, p, req))
            ov.cancelled.connect(lambda req=request: self._on_region_cancelled(req))
            # 保留引用，防止被 GC
            self._region_overlay = ov
            ov.showFullScreen()
            ov.activateWindow()
            ov.setFocus()
        except Exception as ex:
            log("[看看屏幕] 打开框选失败: %s" % ex, logging.WARNING)
            self._release_region_overlay()
            self._restore_after_select()
            self._look_phase(request, "框选打开失败；请再次看看屏幕。")
            self._look_request = None

    def _restore_after_select(self):
        """框选结束后恢复桌宠显示。"""
        for w in getattr(self, "_look_was_visible", []) or []:
            try:
                self.set_visible(w.pet_id, True, "capture")
            except Exception as ex:
                log("[%s] %s 失败: %s: %s"
                    % (__name__, "_restore_after_select", type(ex).__name__, ex),
                    logging.WARNING)
        self._look_was_visible = []

    def _release_region_overlay(self):
        """释放遮罩与截图（不落盘）。"""
        ov = getattr(self, "_region_overlay", None)
        if ov is not None:
            try:
                ov._base = None
                ov.hide()
                ov.deleteLater()
            except Exception as ex:
                log("[%s] %s 失败: %s: %s"
                    % (__name__, "_release_region_overlay", type(ex).__name__, ex),
                    logging.WARNING)
        self._region_overlay = None

    def _on_region_cancelled(self, request=None):
        """取消：不发请求，用口吻回一句。"""
        if request is not None and not self._look_current(request):
            return
        if self._look_request is not None:
            self.cancel_look_screen()
            return
        self._release_region_overlay()
        self._restore_after_select()
        pool = ["不看了吗？", "哼，不看就不看。", "……那你叫我看干嘛。",
                "笨蛋主人，耍我玩呢？", "不看啦？那我自己玩去了。"]
        self.say_main(self._pick_line(pool, "look_cancel") or "不看了吗？")

    def _on_region_selected(self, rect, dpr, base_pix, request=None):
        """框选完成：裁剪 → 缩放 → 走视觉 + 聊天两步流程。"""
        request = request or self._look_request
        if request is not None and (not self._look_current(request) or request["running"]):
            return False
        try:
            region = None
            try:
                # 逻辑坐标 × dpr = 物理像素
                x = int(round(rect.x() * dpr))
                y = int(round(rect.y() * dpr))
                w = int(round(rect.width() * dpr))
                h = int(round(rect.height() * dpr))
                if w < LOOK_SCREEN_MIN_SELECTION or h < LOOK_SCREEN_MIN_SELECTION:
                    self._on_region_cancelled()
                    return
                img = base_pix.toImage()
                region = img.copy(QRect(x, y, w, h))
                if region.isNull():
                    self._on_region_cancelled()
                    return
                # 缩放到长边 ≤ 1024
                rw, rh = region.width(), region.height()
                mx = max(rw, rh)
                _side, _q, _t = self._vision_limits()
                if mx > _side:
                    k = _side / float(mx)
                    region = region.scaled(max(1, int(rw * k)), max(1, int(rh * k)),
                                           Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
                log("[看看屏幕] 已准备 %d×%d 选区" % (region.width(), region.height()))
            finally:
                # 无论成功与否，立刻释放底图
                base_pix = None
            self._release_region_overlay()
            self._restore_after_select()
            if region is None or region.isNull():
                self.say_main("选区怪怪的，再试一次吧")
                self._look_request = None
                return False
            self._run_look_screen(region, request)
        except Exception as ex:
            log("[看看屏幕] 处理选区失败: %s" % ex, logging.WARNING)
            self._release_region_overlay()
            self._restore_after_select()
            self.say_main("瞧不清呢……")
            self._look_request = None

    def _save_look_shot(self, pil_img):
        """把这次看屏的截图存到用户数据目录，返回路径（失败返回 ""）。

        只在「把截图原图也存进聊天记录」开启时调用。
        文件名带时间戳，最多保留最近 50 张，避免无限增长。
        """
        try:
            import os as _os
            d = _os.path.join(APP_DIR, "look_shots")
            _os.makedirs(d, exist_ok=True)
            fn = time.strftime("%Y%m%d_%H%M%S") + ".jpg"
            path = _os.path.join(d, fn)
            img = pil_img
            w, h = img.size
            mx = max(w, h)
            if mx > 1600:
                s = 1600.0 / mx
                img = img.resize((max(1, int(w * s)), max(1, int(h * s))))
            img.save(path, "JPEG", quality=85)
            # 只保留最近 50 张
            try:
                files = sorted(
                    (_os.path.join(d, f) for f in _os.listdir(d)
                     if f.lower().endswith((".jpg", ".png"))),
                    key=lambda x: _os.path.getmtime(x))
                for old in files[:-50]:
                    try:
                        _os.remove(old)
                    except Exception:
                        pass
            except Exception:
                pass
            return path
        except Exception as ex:
            log("[看看屏幕] 保存截图失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return ""

    def _run_look_screen(self, image, request=None):
        """两步流程：analyze_screen（视觉+OCR+场景）→ 聊天模型按人设回复。

        analyze_screen 内部会：
          - 按前台窗口/标题分类场景，选对应提示词
          - 预处理图片（小选区放大）
          - 非聊天场景做 OCR，结果作为【参考文字】给视觉模型
          - 组装给聊天模型的消息（含上次看屏 + 避免重复的角度）
        """
        request = request or self._new_look_request()
        if request is None or not self._look_current(request) or request["running"]:
            return False
        request["running"] = True
        base, key, model = self._vision_cfg()
        _side, _quality, _timeout = self._vision_limits()
        _suffix, vis_tokens = self._vision_style_cfg()
        self._look_phase(request, "正在处理选区并识别画面；原菜单可取消。")

        # QImage → PIL.Image（只在内存）
        holder = {"pil": None, "fg": getattr(self, "_look_fg_info", ("", "")),
                  "shot_path": ""}
        try:
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            image.save(buf, "PNG")          # 无损转出，后面由 SV 统一压 JPEG
            raw_png = bytes(buf.data())
            buf.close()
            image = None
            from PIL import Image as _PILImage
            holder["pil"] = _PILImage.open(io.BytesIO(raw_png)).convert("RGB")
            # 缓存与可选截图保存延后到主线程接受结果，取消不能留下本次结果。
        except Exception as ex:
            log("[看看屏幕] 图片转换失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            self.say_main("截图处理失败了呢……")
            self._look_request = None
            return False

        # 用户自定义视觉提示词（空则 None，交给场景提示词）
        _rule = (self.cfg.get("look_screen") or {}).get("vision_system") or ""
        _override = None
        if _rule.strip() and not is_default_vision_system(_rule):
            _override = _rule.strip()

        def vision_call(messages):
            """视觉请求（OpenAI 兼容 messages），返回字符串。temperature=0.2。"""
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            self._look_event.emit((request, "phase", "正在请求视觉识别；原菜单可取消。"))
            payload = {
                "model": model,
                "messages": messages,
                "max_tokens": vis_tokens,
                "temperature": 0.2,
            }
            request["sent"] = True
            r = requests.post(
                vision_join(base, "chat/completions"),
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"},
                json=payload, timeout=_timeout)
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            if r.status_code != 200:
                raise RuntimeError(_http_error_message(r.status_code, r.text,
                                                      kind="vision"))
            d = r.json()
            ch = (d.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            txt = (msg.get("content") or "").strip()
            if not txt and ch.get("finish_reason") == "length":
                # token 不够，加大重试一次
                payload["max_tokens"] = min(VISION_TOKENS_MAX, vis_tokens * 2)
                if request["cancel"].is_set():
                    raise InterruptedError("看屏已取消")
                r2 = requests.post(
                    vision_join(base, "chat/completions"),
                    headers={"Authorization": "Bearer " + key,
                             "Content-Type": "application/json"},
                    json=payload, timeout=_timeout)
                if request["cancel"].is_set():
                    raise InterruptedError("看屏已取消")
                if r2.status_code == 200:
                    m2 = (r2.json().get("choices") or [{}])[0].get("message") or {}
                    txt = (m2.get("content") or "").strip()
            if not txt:
                reason = (msg.get("reasoning_content") or "").strip()
                if reason:
                    txt = reason.split(chr(10))[-1].strip()[:80]
            return txt

        def run():
            try:
                pil = holder["pil"]
                fg = holder["fg"]
                if pil is None:
                    return
                if request["cancel"].is_set():
                    return
                chat_msg, scene, state = SV.analyze_screen(
                    pil, fg, self._screen_memory, vision_call,
                    is_selection=True,
                    vision_system_override=_override)
                if request["cancel"].is_set():
                    return
                log("[看看屏幕] 场景=%s 状态=%s" % (scene, (state or "")[:30]))
                if not chat_msg:
                    self._look_event.emit((request, "error", "未得到画面识别结果；请重新框选。"))
                    return
                self._look_screen_to_chat_desc(
                    chat_msg, scene, state,
                    request=request, pil=pil)
            except Exception as ex:
                if request["cancel"].is_set():
                    return
                log("[看看屏幕] analyze_screen 失败: %s: %s"
                    % (type(ex).__name__, mask_secrets(str(ex))), logging.WARNING)
                self._look_event.emit((request, "error", "画面识别失败；请检查视觉服务后重试。"))
            finally:
                holder["pil"] = None
                self._look_event.emit((request, "ended", None))

        try:
            threading.Thread(target=run, daemon=True).start()
            return True
        except Exception:
            holder["pil"] = None
            self._look_request = None
            self.say_main("看屏任务启动失败；请重试。")
            return False

    def _look_screen_to_chat(self, title, text, ok=True, desc=None,
                             shot_path=""):
        """把「看看屏幕」的结果写进聊天（**线程安全入口**）。

        可能在 worker 线程被调用，因此只 emit 信号；
        真正的 UI/落盘在 _on_look_to_chat 里（主线程执行）。
        """
        try:
            self.look_to_chat.emit(str(title or ""), str(text or ""),
                                   str(desc or "") + "\x00" + str(shot_path or ""))
            return True
        except Exception as ex:
            log("[看看屏幕] 发信号失败: %s" % ex, logging.WARNING)
            return False

    def _on_look_to_chat(self, title, text, desc):
        """主线程：把结果写进聊天窗口/文件。

        默认**不写**「[屏幕解析] …」到历史（只用于本次回复）；
        高级设置里开启「保存屏幕描述到聊天记录」后才写描述；
        开启「把截图原图也存进聊天记录」后，还会带一张截图缩略图。
        """
        try:
            # desc 里可能带 \x00 分隔的截图路径
            shot_path = ""
            if isinstance(desc, str) and "\x00" in desc:
                desc, shot_path = desc.split("\x00", 1)
            user_line = "[看看屏幕] %s" % (title or "框选")
            save_desc = bool((self.cfg.get("look_screen") or {}).get("save_desc", False))
            save_shot = bool((self.cfg.get("look_screen") or {}).get("save_shot", False))
            if not save_shot:
                shot_path = ""
            pairs = []
            if desc and save_desc:
                pairs.append(("user", "[屏幕解析] " + desc))
            pairs.append(("user", user_line))
            pairs.append(("assistant", text))

            cw = self.chat_window
            if cw is not None:
                for role, content in pairs:
                    # 截图挂在第一条 user 消息上
                    img = shot_path if (role == "user"
                                        and content == user_line) else None
                    cw.append_external(role, content, image_path=img)
                log("[看看屏幕] 已同步到聊天（描述%s写入，截图%s）"
                    % ("已" if (desc and save_desc) else "未",
                       "已" if shot_path else "未"))
                return
            if self._append_pairs_to_chat_file(pairs, shot_path=shot_path):
                log("[看看屏幕] 已写入聊天记录（描述%s写入，截图%s）"
                    % ("已" if (desc and save_desc) else "未",
                       "已" if shot_path else "未"))
        except Exception as ex:
            log("[看看屏幕] 写聊天失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)


    def _append_pairs_to_chat_file(self, pairs, shot_path=""):
        """不开聊天窗口，把多条 (role, content) 追加到 chats.json 当前会话。

        文件不存在时自动创建（首次使用也能看到记录）。
        """
        try:
            data = None
            if os.path.exists(CHAT_PATH):
                try:
                    with open(CHAT_PATH, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = None
            if not isinstance(data, dict):
                data = {"sessions": [], "current": None}
            sessions = data.get("sessions")
            if not isinstance(sessions, list):
                sessions = []
                data["sessions"] = sessions
            # 没有会话就建一个
            if not sessions:
                sid = time.strftime("%Y%m%d%H%M%S") + "000"
                sessions.append({
                    "id": sid, "title": "看看屏幕", "messages": [],
                    "summary": "", "summarized_upto": 0,
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                data["current"] = sid
            cur = data.get("current")
            sess = None
            for s in sessions:
                if s.get("id") == cur:
                    sess = s
                    break
            if sess is None:
                sess = max(sessions, key=lambda x: x.get("updated") or "")
                data["current"] = sess.get("id")
            msgs = sess.setdefault("messages", [])
            for role, content in pairs:
                content = (content or "").strip()
                if content:
                    item = {"role": role, "content": content}
                    # 截图挂在第一条 user 消息上
                    if (shot_path and role == "user"
                            and content.startswith("[看看屏幕]")):
                        item["image"] = shot_path
                    msgs.append(item)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            sess["updated"] = stamp
            data["updated"] = stamp
            tmp = CHAT_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CHAT_PATH)
            return True
        except Exception as ex:
            log("[看看屏幕] 写聊天记录失败: %s" % ex, logging.WARNING)
            return False


    def _append_to_chat_file(self, user_text, assistant_text):
        """不开聊天窗口，直接把两条消息追加到 chats.json 的当前会话。"""
        try:
            if not os.path.exists(CHAT_PATH):
                return False
            with open(CHAT_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            sessions = data.get("sessions") or []
            if not sessions:
                return False
            cur = data.get("current")
            sess = None
            for s in sessions:
                if s.get("id") == cur:
                    sess = s
                    break
            if sess is None:
                sess = max(sessions, key=lambda x: x.get("updated") or "")
            msgs = sess.setdefault("messages", [])
            msgs.append({"role": "user", "content": user_text})
            msgs.append({"role": "assistant", "content": assistant_text})
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            sess["updated"] = stamp
            data["updated"] = stamp
            tmp = CHAT_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CHAT_PATH)
            return True
        except Exception as ex:
            log("[看看屏幕] 写聊天记录失败: %s" % ex, logging.WARNING)
            return False


    def _look_screen_to_chat_desc(self, chat_msg, scene="general", state="",
                                  shot_path="", request=None, pil=None):
        """把 analyze_screen 组装好的消息交给聊天模型，用大肥鱼人设回一句。"""
        try:
            self._ask_chat_for_look(chat_msg, chat_msg, scene=scene, state=state,
                                    shot_path=shot_path, request=request, pil=pil)
        except Exception as ex:
            log("[看看屏幕] 交给聊天失败: %s: %s"
                % (type(ex).__name__, mask_secrets(str(ex))), logging.WARNING)
            if request is not None:
                self._look_event.emit((request, "error", "看屏回复处理失败；请重试。"))
            else:
                self.say_main(chat_msg[:80])

    def _ask_chat_for_look(self, line, desc, scene="general", state="",
                           shot_path="", request=None, pil=None):
        """把 [屏幕观察] 交给聊天模型，用大肥鱼人设回一句。

        - system 末尾追加 CHAT_LOOK_RULES（只在看屏路径）
        - temperature 0.9 / top_p 0.95（更活泼，减少模板化）
        - 反套路：新回复开头两字若与最近 3 次相同，重新生成一次（最多重试 1 次）
        - 回复经 postprocess_reply 处理
        - 成功后 mem.save(scene, state, reply)
        聊天 Key 不可用（未配置/失效/网络错误）时降级显示视觉描述。
        """
        key = (self.cfg.get("ds_api_key") or "").strip()
        if not key:
            self._look_fallback(desc, "未配置聊天 Key", request=request, pil=pil)
            return
        if request is not None:
            if request["cancel"].is_set():
                return
            self._look_event.emit((request, "phase", "画面已识别，正在生成回复；原菜单可取消。"))
        persona = persona_from_cfg(self.cfg)
        sys_text = build_system_prompt(persona)
        try:
            sys_text = self.memory.system_content(sys_text)
        except Exception as ex:
            log("[%s] %s 失败: %s: %s"
                % (__name__, "_ask_chat_for_look", type(ex).__name__, ex),
                logging.WARNING)
        # 只在看屏路径追加规则
        sys_text = sys_text + SV.CHAT_LOOK_RULES
        max_tokens = int(self.cfg.get("max_tokens", MAX_TOKENS_DEFAULT))
        base_url, _ck, model = self._chat_cfg()
        mem = self._screen_memory

        # 最近 3 次回复的开头两字（反套路比对用）
        recent_heads = set()
        try:
            for rp in (mem.recent_replies() or [])[-3:]:
                h = SV.reply_head(rp)
                if h:
                    recent_heads.add(h)
        except Exception:
            pass

        def _ask_once(extra_hint=""):
            """发一次聊天请求，返回 (text, why)。"""
            user_msg = line + (("\n" + extra_hint) if extra_hint else "")
            messages = [
                {"role": "system", "content": sys_text},
                {"role": "user", "content": user_msg},
            ]
            try:
                if request is not None and request["cancel"].is_set():
                    return "", "已取消"
                if request is not None:
                    request["sent"] = True
                r = requests.post(
                    base_url.rstrip("/") + "/chat/completions",
                    headers={"Authorization": "Bearer " + key,
                             "Content-Type": "application/json"},
                    json={"model": model, "messages": messages,
                          "max_tokens": max_tokens,
                          "temperature": 0.9,
                          "top_p": 0.95},
                    timeout=120)
                if request is not None and request["cancel"].is_set():
                    return "", "已取消"
                if r.status_code == 200:
                    try:
                        return (r.json()["choices"][0]["message"]["content"] or "").strip(), ""
                    except Exception:
                        return "", ""
                why = "HTTP %s" % r.status_code
                log("[看看屏幕] 聊天模型不可用（%s），降级显示视觉描述" % why)
                return "", why
            except Exception as ex:
                why = type(ex).__name__
                log("[看看屏幕] 聊天请求失败（%s），降级显示视觉描述" % why)
                return "", why

        def run():
            text, why = _ask_once()
            if request is not None and request["cancel"].is_set():
                return
            # 反套路：开头与最近 3 次撞了 → 重生成一次
            if text and recent_heads:
                head = SV.reply_head(text)
                if head and head in recent_heads:
                    log("[看看屏幕] 开头「%s」与最近重复，重新生成一次" % head)
                    hint = ("（上一次你的开头是「%s」，和之前重复了。"
                            "这次换一个完全不同的开头和句式，不要用“哼”“笨蛋主人”"
                            "“才不是”开头，直接说画面里的东西。）" % head)
                    text2, why2 = _ask_once(hint)
                    if text2:
                        head2 = SV.reply_head(text2)
                        # 新回复开头也不撞才采用；仍撞就保留第一次的
                        if head2 and head2 not in recent_heads:
                            text = text2
                        else:
                            log("[看看屏幕] 重试后开头「%s」仍重复，保留原回复" % head2)
                    elif why2:
                        why = why2

            if text:
                text = SV.postprocess_reply(text)
                if request is not None:
                    self._look_event.emit((request, "result", {"text": text, "desc": desc,
                        "scene": scene, "state": state, "pil": pil}))
                    return
                self.say_main(text)
                self._look_screen_to_chat("(框选)", text, ok=True, desc=desc,
                                          shot_path=shot_path)
                try:
                    mem.save(scene, state, text)
                except Exception as ex:
                    log("[看看屏幕] 保存看屏记忆失败: %s: %s"
                        % (type(ex).__name__, ex), logging.WARNING)
            else:
                self._look_fallback(desc, why, request=request, pil=pil)

        if request is not None:
            run()  # 同一个后台任务，两阶段不再另开并行任务。
        else:
            threading.Thread(target=run, daemon=True).start()

    def _look_fallback(self, desc, why="", request=None, pil=None):
        """聊天模型不可用时：把视觉描述用人设口吻显示（不写历史）。"""
        if why:
            log("[看看屏幕] 降级原因：%s" % why)
        text = "唔……我看到了：" + (desc or "（看不清）")
        if len(text) > 120:
            text = text[:118] + "…"
        if request is not None:
            self._look_event.emit((request, "result", {"text": text, "fallback": True, "pil": pil}))
            return
        # 只显示气泡，不写聊天历史
        self.say_main(text)


    def _get_weather(self, pet=None, on_done=None):
        """兼容原文字接口；与岛共享天气服务、缓存和并发请求。"""
        self._weather_req_id = getattr(self, "_weather_req_id", 0) + 1
        rid = self._weather_req_id
        city = str(self.cfg.get("city") or "").strip()
        if not city:
            if callable(on_done):
                on_done("尚未设置城市，请在桌宠设置 → 通用中设置。")
            else:
                self.open_weather_settings()
            return
        def done(snapshot, message):
            if city != str(self.cfg.get("city") or "").strip():
                text = "城市已改变，请重新查询天气。"
                if callable(on_done):
                    on_done(text)
                elif rid == self._weather_req_id:
                    self.say_main(text)
                return
            text = weather_summary(snapshot) if snapshot else message or "暂时查不到天气"
            if snapshot and message:
                text += "（%s）" % message
            if callable(on_done):
                on_done(text)
            elif rid == self._weather_req_id:
                self.say_main(text)
        self._weather_service.request(city, done)

    def _on_weather_done(self, text, rid):
        """主线程：显示天气结果（丢弃过期的旧请求）。"""
        callback = getattr(self, "_weather_callbacks", {}).pop(rid, None)
        if callable(callback):
            callback(text)
            return
        if rid != getattr(self, "_weather_req_id", 0):
            return
        if text:
            self.say_main(text)

    def build_menu(self, pet=None):
        """宠物右键菜单：只保留常用项，其余全部进「设置…」。

        保持：模式 / 聊天 / 动作 / 看看屏幕 / 查看天气 / 查看余额 /
             时节特效 / 设置… / 退出
        """
        pet = pet or self.main_pet
        m = QMenu(pet)

        mode_menu = m.addMenu("模式")
        for label, key in [("自由散步", "wander"), ("跟随鼠标", "follow"), ("原地待着", "still")]:
            a = mode_menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(pet.mode == key)
            a.triggered.connect(lambda _, k=key, p=pet: p.set_mode(k))

        m.addAction("聊天", self._open_chat)
        self._build_action_menu(m, pet)

        if self._look_request is not None:
            action = m.addAction("正在结束看屏…" if self._look_request["cancel"].is_set() else "取消看看屏幕",
                                 lambda: self.cancel_look_screen())
            action.setEnabled(not self._look_request["cancel"].is_set())
            action.setToolTip(self._look_status)
        else:
            m.addAction("看看屏幕", lambda: self._begin_region_select(pet))

        m.addSeparator()
        m.addAction("设置…", lambda: self.open_settings())
        m.addAction("退出", self.quit_app)
        return m

    def build_tray_menu(self):
        """托盘菜单：只保留 显示/隐藏、回到屏幕内、设置…、退出。"""
        pet = self.main_pet
        m = QMenu(pet)
        m.addAction("显示/隐藏", lambda: self.toggle_visible(self.main_pet))
        m.addAction("回到屏幕内", lambda: pet.snap_into_screen())
        m.addSeparator()
        # 「别吵我」：全局静默，不影响待办/日程（那是约定）
        _mute_left = 0
        try:
            if self._care is not None:
                _mute_left = int(self._care.global_muted_left() // 60)
        except Exception:
            pass
        if _mute_left > 0:
            m.addAction("取消静默（还剩 %d 分钟）" % _mute_left,
                         self._clear_care_mute)
        else:
            m.addAction("别吵我（4 小时）", lambda: self.mute_care_all(4))
        m.addSeparator()
        m.addAction("设置…", lambda: self.open_settings())
        # 「重启」：重新加载代码，调试时免去手动开关
        m.addAction("重启", self.restart_app)
        m.addAction("退出", self.quit_app)
        return m

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Context:
            self.tray.setContextMenu(self.build_tray_menu())
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_visible(self.main_pet)

    # ---------- 全局开关 ----------
    def set_passthrough(self, on):
        if not self.save_settings_changes({"passthrough": bool(on)}):
            return False
        for w in self.pets:
            w._apply_passthrough(bool(on))
        if on:
            self.say_main("我隐身了！右键托盘图标解除～")
        return True

    def set_topmost(self, on):
        if not self.save_settings_changes({"topmost": bool(on)}):
            return False
        for w in self.pets:
            w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(on))
            # 只重绘可见的，不改变显示状态
            if w.isVisible():
                w.show()
        return True

    def set_autostart(self, on):
        saved, error = update_autostart(on, APP_DIR,
            lambda: self.save_settings_changes({"autostart": bool(on)}))
        self._autostart_error = error
        if not saved:
            if self.settings_window is not None:
                self.settings_window._setting_feedback(False, error)
            return False
        self.say_main("已开机自启，明天见～" if on else "已取消开机自启")
        return True

    # ---------- 宠物显示状态（唯一事实来源） ----------
    def get_pet_state(self, pet_id):
        """返回该宠物当前状态：VISIBLE / HIDDEN / TEMP_HIDDEN。

        判定顺序（以 PetWindow 真实可见性为准）：
          1. 窗口真实可见 → VISIBLE
          2. 不可见且被截屏守卫临时隐藏 → TEMP_HIDDEN
          3. 其余不可见 → HIDDEN（配置里 display=false）
        """
        w = self.get_pet(pet_id)
        if w is None:
            return PET_HIDDEN
        # 1) 真实可见就是 VISIBLE（无论配置怎么写）
        try:
            if w.isVisible():
                return PET_VISIBLE
        except Exception:
            pass
        # 2) 不可见：区分临时隐藏与手动隐藏
        if self._capture_hidden:
            return PET_TEMP_HIDDEN
        return PET_HIDDEN

    @staticmethod
    def state_text(state):
        """状态 → 中文文字（唯一入口，别处不许自己拼）。"""
        return PET_STATE_TEXT.get(state, PET_STATE_TEXT[PET_HIDDEN])

    def pet_mode_text(self, pet_id):
        """模式 → 中文文字。"""
        w = self.get_pet(pet_id)
        mode = (w.mode if w is not None else
                (self._pet_cfg(pet_id) or {}).get("mode", "wander"))
        return PET_MODE_TEXT.get(mode, PET_MODE_TEXT["wander"])

    def pet_name(self, pet_id):
        """宠物名字（缺省时按序号补）。"""
        cfg = self._pet_cfg(pet_id) or {}
        name = (cfg.get("name") or "").strip()
        if name:
            return name
        ids = [x.get("id") for x in (self.cfg.get("pets") or [])]
        try:
            return default_pet_name(ids.index(pet_id))
        except ValueError:
            return pet_id

    def _pet_cfg(self, pet_id):
        for x in (self.cfg.get("pets") or []):
            if x.get("id") == pet_id:
                return x
        return None

    def set_visible(self, pet_id, visible, reason="manual"):
        """所有显示/隐藏操作的唯一入口。

        visible=True  → 显示（并写入 display=true）
        visible=False → 隐藏；reason 决定是否写配置：
                        manual / tray / settings → 写 display=false（HIDDEN）
                        capture                  → 不写配置（TEMP_HIDDEN）
        """
        w = self.get_pet(pet_id)
        if w is None:
            return False
        temp = reason == "capture"
        if not temp and not self.save_pet_changes(pet_id, {"display": bool(visible)}):
            return False
        # 临时隐藏要打上"当前处于临时隐藏"的标记，get_pet_state 靠它区分
        if temp:
            self._capture_hidden = not visible
        if visible:
            if not TEST_MODE:
                try:
                    w.show()
                    w.raise_()
                except Exception:
                    pass
            w.set_animation_visible(True)
        else:
            try:
                w.hide()
            except Exception:
                pass
            w.set_animation_visible(False)
        state = self.get_pet_state(pet_id)
        log("[显示] %s -> %s（%s）" % (pet_id, state, reason))
        self.pet_state_changed.emit(pet_id, state, reason)
        return True

    def toggle_visible(self, pet=None):
        """按当前状态取反（不改文字、不自己算状态）。"""
        pet = pet or self.main_pet
        if pet is None:
            return
        pid = pet.pet_id
        cur = self.get_pet_state(pid)
        if cur == PET_VISIBLE:
            self.set_visible(pid, False, "tray")
        else:
            # HIDDEN 或 TEMP_HIDDEN 都走"显示"
            self.set_visible(pid, True, "tray")

    def show_all_pets(self, reason="startup"):
        """按配置显示所有该显示的宠物。"""
        for cfg in (self.cfg.get("pets") or []):
            pid = cfg.get("id")
            if cfg.get("display", True):
                self.set_visible(pid, True, reason)

    def restart_app(self):
        """先确认允许退出，再启动新进程并清理旧进程。

        新进程带 --restart 参数，会轮询等待本进程释放单实例 Mutex，
        因此不会因「已有实例」而启动失败。
        源码启动器、直接运行源码和独立打包版均使用各自入口。
        """
        if getattr(self, "_exit_pending", False):
            return False
        self._exit_pending = True
        if not self._can_exit_app():
            self._exit_pending = False
            return False
        try:
            exe, args = desktop_launch_command(restart=True)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen([exe] + args, cwd=APP_DIR, creationflags=flags,
                             close_fds=True)
            log("[重启] 已启动新进程：%s %s" % (exe, " ".join(args)))
            try:
                self.say_main("重启中…")
            except Exception:
                pass
        except Exception as ex:
            self._exit_pending = False
            log("[重启] 启动新进程失败: %s: %s"
                % (type(ex).__name__, mask_secrets(str(ex))), logging.ERROR)
            try:
                if not TEST_MODE:
                    QMessageBox.warning(self.main_pet, "重启失败",
                                        "无法启动新进程。当前桌宠与未保存输入仍保留，请稍后重试。")
            except Exception:
                pass
            return False
        # 新进程已有 --restart 的 Mutex 等待；不再延迟后重复询问草稿，
        # 避免等待期间又发生编辑或再次点击重启。
        self._finish_app_exit()
        return True

    def quit_app(self):
        """退出被取消时不停止任何服务；确认后才进行清理。"""
        if getattr(self, "_exit_pending", False):
            return False
        self._exit_pending = True
        if not self._can_exit_app():
            self._exit_pending = False
            return False
        self._finish_app_exit()
        return True

    def _can_exit_app(self):
        """复用待办草稿确认，不先清空输入、不先停止服务。"""
        island = getattr(self, "_island", None)
        manager = getattr(island, "todo_manager", None)
        try:
            if manager is not None:
                if manager.form.dirty and self._capture_hidden:
                    log("[退出] 截图隐藏中存在待办草稿，本次取消；恢复后保存或确认放弃。")
                    return False
                if not manager.can_leave():
                    log("[退出] 用户保留待办草稿，本次取消；服务仍运行。")
                    return False
            return True
        except Exception as ex:
            log("[退出] 草稿检查失败，本次取消: %s" % mask_secrets(str(ex)), logging.WARNING)
            return False

    def _finish_app_exit(self):
        """仅在退出已批准后调用；保存清理后直接结束事件循环。"""
        log("[退出] 已批准，开始保存与服务清理。")
        self.cancel_look_screen(notify=False)
        island = getattr(self, "_island", None)
        manager = getattr(island, "todo_manager", None)
        if manager is not None:
            manager._quit()  # 保留输入直到进程退出，避免 closeEvent 再次否决。
        for name in ("_island", "_weather_service", "_ocr_service"):
            service = getattr(self, name, None)
            if service is not None:
                try:
                    service.stop()
                except Exception as ex:
                    log("退出服务清理失败: %s: %s" % (name, mask_secrets(str(ex))), logging.WARNING)
        try:
            if self.settings_window is not None:
                self.settings_window.close()
                self.settings_window = None
        except Exception as ex:
            log("退出设置清理失败: %s" % mask_secrets(str(ex)), logging.WARNING)
        try:
            if self.chat_window is not None:
                try:
                    self.chat_window.shutdown()
                finally:
                    self.chat_window.hide()  # 聊天 closeEvent 也会 ignore，退出时先隐藏。
        except Exception as ex:
            log("退出聊天清理失败: %s" % mask_secrets(str(ex)), logging.WARNING)
        self.save_cfg()
        if self.tray is not None:
            self.tray.hide()
        # QApplication.quit() 会再向所有顶层窗口发送 Close 事件；任意
        # ignore() 都能让已停服务的旧实例继续占锁。草稿已在 _can_exit_app
        # 确认，配置/聊天亦已显式保存，不能再次走可否决的关闭流程。
        log("[退出] 保存与服务清理完成，结束事件循环。")
        QApplication.exit(0)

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
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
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
        controller = PetApp()
        result = app.exec()
        log("[退出] 事件循环已结束，释放单实例锁。")
    finally:
        release_single_instance()
    sys.exit(result)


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
