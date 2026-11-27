# -*- coding: utf-8 -*-
"""proactive_screen.py — 主动看屏

让她自己决定「看一眼你的屏幕」，不需要你点。

设计原则（来自 7 个开源项目的共识）
------------------------------------
**默认关闭。** beilu-eye / peeky / P5 / whale-sense 全部默认关，理由一致：
自动看屏会花 token，而且打扰人。用户显式开启后才存在。

四层漏斗（每层都在省钱和防打扰）
--------------------------------
    L1 桌宠守卫    isVisible + 不在 DND/睡眠/全屏
    L2 窗口白名单  进程名/标题 fnmatch（空名单 = 不限制）
    L3 停留门限    同一窗口连续 >= dwell_sec（切窗口太频繁不看）
    L4 闲置守卫    input_idle >= min_idle_sec（你打字时别打扰）
         ↓
    截图（必须在后台线程：全屏抓取 50-200ms，主线程会卡动画）
         ↓
    变化检测（复用 screen_dedup 的指纹）
         ↓
    频控（全局冷却 / 每日上限 / 最小间隔）
         ↓
    交给 analyze_screen（is_selection=False）

三种感知模式（来自 beilu-eye）
------------------------------
    passive  被动：截图存着，不自动触发（默认）
    active   主动：检测到变化就自动看
    quiet    安静：完全不看，只记录到历史

纯逻辑 + 一个状态对象，不依赖 Qt、不发网络。
"""

import fnmatch
import logging
import time

_log = logging.getLogger(__name__)

# ── 默认配置 ────────────────────────────────────────────────────────
DEFAULT_CFG = {
    "enabled": False,              # 默认关闭
    "mode": "passive",             # passive / active / quiet
    "dwell_sec": 60,               # 同一窗口停留多久才看
    "min_idle_sec": 30,            # 输入闲置多久才看
    "cooldown_sec": 300,           # 全局冷却 5 分钟
    "daily_cap": 15,               # 每日上限
    "min_interval_sec": 60,        # 两次之间最小间隔
    "whitelist": [],               # 空 = 不限制；["code.exe", "*bilibili*"]
    "blacklist": ["银行", "密码", "payment", "password", "网银", "支付宝"],
    "change_threshold": 8,         # dHash 汉明距离阈值（0-64）
    "pending_ttl_sec": 60,         # pending 截图过期时间
}

VALID_MODES = ("passive", "active", "quiet")


def normalize_cfg(raw):
    """把配置补齐/夹紧，返回可直接用的 dict（不修改入参）。"""
    d = dict(DEFAULT_CFG)
    if not isinstance(raw, dict):
        return d
    out = {}
    for k, dv in DEFAULT_CFG.items():
        v = raw.get(k, dv)
        if k == "enabled":
            out[k] = bool(v)
        elif k == "mode":
            s = str(v or "passive").strip().lower()
            out[k] = s if s in VALID_MODES else "passive"
        elif k in ("dwell_sec", "min_idle_sec", "cooldown_sec", "daily_cap",
                   "min_interval_sec", "change_threshold", "pending_ttl_sec"):
            try:
                n = int(v)
            except Exception:
                n = dv
            lo = 0 if k == "change_threshold" else 1
            hi = 64 if k == "change_threshold" else 86400
            out[k] = max(lo, min(hi, n))
        elif k in ("whitelist", "blacklist"):
            if isinstance(v, (list, tuple)):
                out[k] = [str(x).strip() for x in v if str(x).strip()]
            else:
                out[k] = list(dv)
        else:
            out[k] = v
    return out


def match_window(patterns, proc, title):
    """窗口是否命中模式列表。

    patterns 里每项可以是：
      "code.exe"        —— 精确匹配进程名（不区分大小写）
      "*bilibili*"      —— 通配符（有 * 或 ? 时走 fnmatch）
      "标题:某文档*"     —— 显式匹配标题
      "银行"            —— **纯文字按「包含」匹配**（标题或进程名里出现即命中）

    为什么纯文字用包含而不是 fnmatch 全等：
    黑名单写的是关键词（"银行"、"密码"），要能命中「招商银行 - 登录」这种标题。
    用 fnmatch("银行", "招商银行 - 登录") 会返回 False —— 那黑名单就完全失效了。
    含 * 或 ? 的项才当通配符，避免误伤。

    不区分大小写。空列表返回 False。
    """
    if not patterns:
        return False
    p = (proc or "").lower()
    t = (title or "").lower()
    for pat in patterns:
        s = str(pat or "").strip().lower()
        if not s:
            continue
        target_t, target_p = t, p
        if s.startswith("标题:"):
            target_t = t
            target_p = ""
            s = s[3:].strip()
            if not s:
                continue
        if "*" in s or "?" in s:
            if fnmatch.fnmatch(target_p, s) or fnmatch.fnmatch(target_t, s):
                return True
        else:
            # 纯文字：包含即命中
            if s in target_p or s in target_t:
                return True
    return False


def image_dhash(img, size=8):
    """算 dHash（差分哈希），返回整数。

    img 是 PIL.Image。缩到 (size+1) x size 灰度，比较相邻像素。
    纯函数，不依赖 Qt。
    """
    try:
        small = img.convert("L").resize((size + 1, size))
        px = list(small.getdata())
        bits = 0
        idx = 0
        for row in range(size):
            base = row * (size + 1)
            for col in range(size):
                left = px[base + col]
                right = px[base + col + 1]
                if left > right:
                    bits |= (1 << idx)
                idx += 1
        return bits
    except Exception:
        return 0


def hamming(a, b):
    """两个哈希的汉明距离。"""
    try:
        return bin(int(a) ^ int(b)).count("1")
    except Exception:
        return 64


class ScreenWatchState:
    """主动看屏的运行状态：频控、停留计时、pending 截图。

    纯逻辑，不碰文件系统（持久化由调用方负责）。
    """

    def __init__(self, cfg=None, now=None):
        self.cfg = normalize_cfg(cfg)
        cur = float(now if now is not None else time.time())
        self.day = time.strftime("%Y-%m-%d", time.localtime(cur))
        self.used_today = 0
        self.last_at = 0.0
        self.last_proc = ""
        self.same_since = 0.0
        self.last_hash = None
        self.pending = None          # (pil, fg, ts)
        self.skipped = 0
        self.watched = 0

    # ── 日期滚动 ──────────────────────────────────────────────
    def roll_day(self, now=None):
        cur = float(now if now is not None else time.time())
        d = time.strftime("%Y-%m-%d", time.localtime(cur))
        if d != self.day:
            self.day = d
            self.used_today = 0
            return True
        return False

    # ── 漏斗 ──────────────────────────────────────────────────
    def gate(self, visible, proc, title, idle_sec, dnd=False,
             sleeping=False, fullscreen=False, now=None):
        """L1~L4 四层守卫。返回 (ok, reason)。

        ok=True 表示「可以往下走去截图」。
        """
        cur = float(now if now is not None else time.time())
        self.roll_day(cur)
        c = self.cfg

        if not c.get("enabled"):
            return False, "未启用"
        if c.get("mode") == "quiet":
            return False, "安静模式"

        # L1 桌宠守卫
        if not visible:
            return False, "桌宠不可见"
        if dnd:
            return False, "免打扰时段"
        if sleeping:
            return False, "她正在睡觉"
        if fullscreen:
            return False, "全屏程序运行中"

        # L2 窗口黑白名单（黑名单优先）
        if match_window(c.get("blacklist"), proc, title):
            return False, "窗口命中黑名单"
        wl = c.get("whitelist")
        if wl and not match_window(wl, proc, title):
            return False, "窗口不在白名单"

        # L3 停留门限：同一窗口连续够久才看
        if proc != self.last_proc:
            self.last_proc = proc
            self.same_since = cur
            return False, "刚切换窗口"
        if self.same_since <= 0:
            self.same_since = cur
            return False, "开始计时"
        if cur - self.same_since < c.get("dwell_sec", 60):
            return False, "停留不足 %d 秒" % c.get("dwell_sec", 60)

        # L4 闲置守卫
        try:
            idle = float(idle_sec or 0)
        except Exception:
            idle = 0.0
        if idle < c.get("min_idle_sec", 30):
            return False, "输入活跃中"

        # 频控
        ok, why = self.can_fire(cur)
        if not ok:
            return False, why

        return True, ""

    def can_fire(self, now=None):
        """频控三项：冷却 / 每日上限 / 最小间隔。"""
        cur = float(now if now is not None else time.time())
        c = self.cfg
        if self.used_today >= c.get("daily_cap", 15):
            return False, "已达今日上限 %d" % c.get("daily_cap", 15)
        if self.last_at > 0:
            since = cur - self.last_at
            cd = c.get("cooldown_sec", 300)
            if since < cd:
                return False, "冷却中，还剩 %d 秒" % int(cd - since)
            mi = c.get("min_interval_sec", 60)
            if since < mi:
                return False, "间隔不足 %d 秒" % mi
        return True, ""

    # ── 变化检测 ──────────────────────────────────────────────
    def changed(self, dhash):
        """画面变化是否够大。第一次总是 True。"""
        th = self.cfg.get("change_threshold", 8)
        if self.last_hash is None:
            self.last_hash = dhash
            return True
        dist = hamming(self.last_hash, dhash)
        self.last_hash = dhash
        return dist >= th

    # ── pending 截图 ──────────────────────────────────────────
    def put_pending(self, pil, fg, now=None):
        """被动模式：截图先存着，不自动触发。"""
        cur = float(now if now is not None else time.time())
        self.pending = (pil, fg, cur)

    def take_pending(self, now=None):
        """取走 pending 截图；过期返回 None。"""
        cur = float(now if now is not None else time.time())
        if self.pending is None:
            return None
        pil, fg, ts = self.pending
        self.pending = None
        if cur - ts > self.cfg.get("pending_ttl_sec", 60):
            _log.debug("[主动看屏] pending 已过期，丢弃")
            return None
        return pil, fg

    def expire_pending(self, now=None):
        """清理过期 pending（不取走，直接丢）。"""
        cur = float(now if now is not None else time.time())
        if self.pending is not None:
            _ts = self.pending[2]
            if cur - _ts > self.cfg.get("pending_ttl_sec", 60):
                self.pending = None
                return True
        return False

    # ── 记账 ──────────────────────────────────────────────────
    def mark_fired(self, now=None):
        cur = float(now if now is not None else time.time())
        self.used_today += 1
        self.last_at = cur
        self.watched += 1

    def mark_skipped(self):
        self.skipped += 1

    def snapshot(self):
        """给持久化用的轻量快照。"""
        return {
            "day": self.day,
            "used_today": self.used_today,
            "last_at": self.last_at,
            "watched": self.watched,
            "skipped": self.skipped,
        }

    def restore(self, data):
        """从快照恢复。任何异常字段回落默认，绝不抛。"""
        if not isinstance(data, dict):
            return
        try:
            self.day = str(data.get("day") or self.day)
        except Exception:
            pass
        for key, attr in (("used_today", "used_today"),
                          ("watched", "watched"),
                          ("skipped", "skipped")):
            try:
                setattr(self, attr, max(0, int(data.get(key) or 0)))
            except Exception:
                pass
        try:
            self.last_at = float(data.get("last_at") or 0)
        except Exception:
            self.last_at = 0.0
