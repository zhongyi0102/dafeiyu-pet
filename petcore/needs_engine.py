# -*- coding: utf-8 -*-
"""needs_engine.py — 冲动引擎：决定「此刻她有多想开口」

解决的问题
----------
原来的主动搭话是「开关式」：到了 idle_min 阈值、冷却也过了，就调模型。
结果是机械的——要么沉默很久，要么每 N 分钟冒一句，不区分她此刻
多想说话。

这个模块给出一个连续的「冲动值」，让调用方按阈值决定要不要真的开口，
配合随机掷骰与抑制项，形成「有时想你想得慌、有时安安静静」的节奏。

设计参考
--------
dsh-companion-heartbeat（MIT）的三需求模型：
  miss    想念 —— 没人理她，越攒越多
  social  想陪 —— 想跟你一起待着
  curious 好奇 —— 想知道你在干嘛

三项各自随时间上涨，被满足就衰减。
冲动值 = 0.5×miss + 0.3×social + 0.2×curious
再减去抑制项（刚说过话 / 你正在忙 / 深夜）。

与原实现的关系
--------------
**不替代** care.pick_next 的七层保护（全局静默 / 互斥 / 启动保护 /
今日静音 / 连击拦截 / 每日上限 / 冷却 / 顺延）。
冲动引擎只回答「值不值得开口」，最终仍要过 care.pick_next。

纯函数 + 一个轻量状态对象，不依赖 Qt、不读配置、不发网络。
"""

import random
import time

# ── 需求上涨速率（每分钟） ──────────────────────────────────────────
# 取值的含义：多久能靠「攒」到达 1.0
#   missRate 0.02  → 约 50 分钟攒满
#   socialRate 0.015 → 约 67 分钟
#   curiousRate 0.03 → 约 33 分钟
MISS_RATE = 0.02
SOCIAL_RATE = 0.015
CURIOUS_RATE = 0.03

# ── 满足衰减（被满足时乘这个系数） ─────────────────────────────────
MISS_DECAY = 0.25        # 你说话了 → 想念骤降
SOCIAL_DECAY = 0.35      # 陪到了
CURIOUS_DROP = 0.2       # 好奇是减法，不是乘法

# ── 冲动权重 ────────────────────────────────────────────────────────
W_MISS = 0.5
W_SOCIAL = 0.3
W_CURIOUS = 0.2

# ── 抑制项（加到「不想说」那一侧） ─────────────────────────────────
SUPPRESS_SPOKE_3MIN = 0.6        # 自己 3 分钟内说过话
SUPPRESS_SPOKE_20MIN = 0.25      # 自己 20 分钟内说过
SUPPRESS_NO_REPLY_90MIN = 0.3    # 说过但 90 分钟没人回
SUPPRESS_PEER_ACTIVE = 0.5       # 对方刚有动静（正在打字/刚发消息）
SUPPRESS_QUIET_HOURS = 1.0       # 安静时段（深夜）

# ── 决策参数 ────────────────────────────────────────────────────────
DEFAULT_THRESHOLD = 0.45         # 冲动值超过它才考虑开口
DEFAULT_NOISE = 0.05             # 阈值附近的随机抖动，避免卡点
BURST_CHANCE = 0.02              # 每次 tick 突然冲动的概率

# ── 上限 ────────────────────────────────────────────────────────────
MAX_MINUTES_PER_TICK = 1440      # 单次 tick 最多推进多久（防时钟跳跃）


def _clamp01(v):
    try:
        v = float(v)
    except Exception:
        return 0.0
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


class NeedsEngine:
    """三种需求的累积与冲动值计算。

    用法：
        engine = NeedsEngine()
        # 每次轮询
        impulse = engine.tick(now, spoke_at=last_say_ts, peer_active=typing,
                              quiet=is_night)
        if impulse > threshold:
            ...  # 但仍要过 care.pick_next 的七层保护

        # 你说话了
        engine.on_user_spoke(now)
        # 她说了
        engine.on_self_spoke(now)
    """

    def __init__(self, rng=None):
        self.miss = 0.0
        self.social = 0.0
        self.curious = 0.0
        self._last_tick = None
        self._last_user_spoke = None
        self._last_self_spoke = None
        self._rng = rng or random.Random()

    # ── 时间推进 ──────────────────────────────────────────────────

    def tick(self, now=None, spoke_at=None, peer_active=False, quiet=False):
        """推进需求并返回冲动值（0.0~1.0 的净冲动，已扣抑制项）。

        now         当前时间戳（秒）。缺省用 time.time()
        spoke_at    她上次开口的时间戳；调用方可以直接传，也可以先调
                    on_self_spoke 让它自己记
        peer_active 对方刚有动静（正在输入 / 刚发消息）
        quiet       是否处于安静时段（深夜等）
        """
        cur = float(now if now is not None else time.time())

        if spoke_at is not None:
            try:
                spoke_at = float(spoke_at)
                if self._last_self_spoke is None or spoke_at > self._last_self_spoke:
                    self._last_self_spoke = spoke_at
            except Exception:
                pass

        # 首次调用只记时间，不推进（避免 cold start 就攒出一大坨）
        if self._last_tick is None:
            self._last_tick = cur
            return 0.0

        minutes = (cur - self._last_tick) / 60.0
        if minutes <= 0:
            self._last_tick = cur
            return self._impulse(cur, peer_active, quiet)
        if minutes > MAX_MINUTES_PER_TICK:
            minutes = MAX_MINUTES_PER_TICK

        self.miss = _clamp01(self.miss + minutes * MISS_RATE)
        self.social = _clamp01(self.social + minutes * SOCIAL_RATE)
        self.curious = _clamp01(self.curious + minutes * CURIOUS_RATE)

        # 突然冲动：概率极低，但让节奏不那么规整
        if self._rng.random() < BURST_CHANCE:
            boost = self._rng.uniform(0.25, 0.45)
            self.miss = _clamp01(self.miss + boost)
            self.social = _clamp01(self.social + boost * 0.5)

        self._last_tick = cur
        return self._impulse(cur, peer_active, quiet)

    # ── 满足 ──────────────────────────────────────────────────────

    def on_user_spoke(self, now=None):
        """用户说话了：想念骤降、社交基本被满足、好奇心也降一点。"""
        cur = float(now if now is not None else time.time())
        self._last_user_spoke = cur
        self.miss = _clamp01(self.miss * MISS_DECAY)
        self.social = _clamp01(self.social * SOCIAL_DECAY)
        self.curious = _clamp01(self.curious - CURIOUS_DROP)

    def on_self_spoke(self, now=None):
        """她开口了：清空想念与社交，好奇心略降。"""
        cur = float(now if now is not None else time.time())
        self._last_self_spoke = cur
        self.miss = 0.0
        self.social = 0.0
        self.curious = _clamp01(self.curious * 0.5)

    # ── 权重配置（原 partner.drives 的落点）──────────────────────
    #
    # 原来 partner.drives 定义了 4 维（relatedness/curiosity/play/meaning），
    # 但 needs_engine 用的是另一套硬编码 3 维（W_MISS/W_SOCIAL/W_CURIOUS），
    # 两套各说各的，配了等于没配。
    #
    # 现在把 drives 移到这里：4 维映射到 3 维（play/meaning 并入 curiosity，
    # 因为「想尝试」和「想理解自己」在桌宠场景里都表现为「好奇」）。

    def set_weights(self, drives):
        """从驱动配置设置权重。drives 为空则回落默认。

        drives 形如：
          {"relatedness": 0.45, "curiosity": 0.30, "play": 0.15, "meaning": 0.10}
        """
        try:
            if not isinstance(drives, dict) or not drives:
                self._w_miss = None
                self._w_social = None
                self._w_curious = None
                return
            rel = float(drives.get("relatedness", 0.45))
            cur = float(drives.get("curiosity", 0.30))
            play = float(drives.get("play", 0.15))
            mean = float(drives.get("meaning", 0.10))
            rel = max(0.0, min(1.0, rel))
            cur = max(0.0, min(1.0, cur))
            play = max(0.0, min(1.0, play))
            mean = max(0.0, min(1.0, mean))
            # relatedness 拆给「想念」和「社交」（想念多一点）
            self._w_miss = rel * 0.625          # 0.45 → 0.28
            self._w_social = rel * 0.375        # 0.45 → 0.17
            # curiosity + play + meaning 都归「好奇」。
            # 注意：原硬编码是 0.5/0.3/0.2，若直接按 4 维归一化，
            # 默认配置会算出 curious=0.55，明显改变现有行为。
            # 所以这里给好奇一个 0.4 的缩放，让默认配置落在
            # miss≈0.42 / social≈0.25 / curious≈0.33，与原值量级接近。
            self._w_curious = (cur + play + mean) * 0.4
            # 归一化，保证三者加起来是 1（和原来 0.5/0.3/0.2 的量级一致）
            total = self._w_miss + self._w_social + self._w_curious
            if total > 0:
                self._w_miss /= total
                self._w_social /= total
                self._w_curious /= total
        except Exception:
            self._w_miss = None
            self._w_social = None
            self._w_curious = None

    def weights(self):
        """当前生效的权重（调试/设置页显示用）。"""
        _wm = getattr(self, "_w_miss", None)
        _ws = getattr(self, "_w_social", None)
        _wc = getattr(self, "_w_curious", None)
        return {
            "miss": W_MISS if _wm is None else round(_wm, 3),
            "social": W_SOCIAL if _ws is None else round(_ws, 3),
            "curious": W_CURIOUS if _wc is None else round(_wc, 3),
        }

    # ── 内部：算净冲动 ────────────────────────────────────────────

    def _impulse(self, now, peer_active, quiet):
        # 权重可配置（原为模块常量）。默认仍是 0.5/0.3/0.2，
        # 由 set_weights() 从 partner 的驱动配置写入。
        _wm = getattr(self, "_w_miss", None)
        _ws = getattr(self, "_w_social", None)
        _wc = getattr(self, "_w_curious", None)
        wm = W_MISS if _wm is None else _wm
        ws = W_SOCIAL if _ws is None else _ws
        wc = W_CURIOUS if _wc is None else _wc
        raw = (wm * self.miss + ws * self.social + wc * self.curious)

        suppression = 0.0
        if self._last_self_spoke is not None:
            since = now - self._last_self_spoke
            if since >= 0:
                if since < 3 * 60:
                    suppression += SUPPRESS_SPOKE_3MIN
                elif since < 20 * 60:
                    suppression += SUPPRESS_SPOKE_20MIN

                # 说过但很久没人回：她是「等着的」，不是「想再说」
                if (self._last_user_spoke is None
                        or self._last_user_spoke < self._last_self_spoke):
                    if since >= 90 * 60:
                        suppression += SUPPRESS_NO_REPLY_90MIN

        if peer_active:
            suppression += SUPPRESS_PEER_ACTIVE
        if quiet:
            suppression += SUPPRESS_QUIET_HOURS

        return _clamp01(raw - suppression)

    # ── 状态读写（供持久化） ──────────────────────────────────────

    def snapshot(self):
        """给调用方存档用的轻量快照。"""
        return {
            "miss": round(self.miss, 4),
            "social": round(self.social, 4),
            "curious": round(self.curious, 4),
            "last_tick": self._last_tick,
            "last_user_spoke": self._last_user_spoke,
            "last_self_spoke": self._last_self_spoke,
        }

    def restore(self, data):
        """从存档恢复。任何异常字段一律回落默认，绝不抛。"""
        if not isinstance(data, dict):
            return
        for key, attr in (("miss", "miss"), ("social", "social"),
                          ("curious", "curious")):
            try:
                setattr(self, attr, _clamp01(data.get(key, 0.0)))
            except Exception:
                pass
        for key, attr in (("last_tick", "_last_tick"),
                          ("last_user_spoke", "_last_user_spoke"),
                          ("last_self_spoke", "_last_self_spoke")):
            try:
                v = data.get(key)
                setattr(self, attr, float(v) if v is not None else None)
            except Exception:
                setattr(self, attr, None)


def should_speak(impulse, threshold=None, noise=None, rng=None):
    """阈值判断（带抖动）。冲动值够高才返回 True。

    抖动让「刚好卡在阈值」的情况不总是同一个结果，避免机械感。
    """
    r = rng or random
    t = DEFAULT_THRESHOLD if threshold is None else float(threshold)
    n = DEFAULT_NOISE if noise is None else max(0.0, float(noise))
    try:
        jitter = r.uniform(-n, n) if n > 0 else 0.0
    except Exception:
        jitter = 0.0
    return _clamp01(impulse) > max(0.0, t + jitter)
