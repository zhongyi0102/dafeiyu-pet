# -*- coding: utf-8 -*-
r"""care.py — 主动关心触发引擎（阶段①：只做框架）

职责：
  - 管理每个关心类型的冷却、每日上限、优先级、互斥
  - 维护 care_state.json（原子写、损坏自愈）
  - 提供「本周期该触发哪一条」的决策（同一时刻最多一条）

不负责：
  - 台词、按钮、开关（后续阶段）
  - 静默判断的具体实现（由调用方传入 busy 原因）
  - 实际弹气泡（由桌宠调用 _fire_reminder）

计数规则（重要）：
  只有气泡真的显示出来（mark_fired）才记当日次数、冷却、last_fire。
  被静默规则或 _fire_reminder 的二次判断拦住时调用 mark_deferred，
  不消耗次数、不进入正式冷却，只按短间隔顺延重试。
"""
import json
import logging
import math
import os
import shutil
import time

_logger = logging.getLogger("dafeiyu")


def _log(msg, level=logging.INFO):
    try:
        _logger.log(level, msg)
    except Exception:
        pass


# 被拦截时顺延重试的间隔（秒）
DEFER_RETRY_SEC = 60

# 启动后多久内不触发（秒）
STARTUP_GRACE_SEC = 300

# 一条关心弹出后，全局互斥窗口（秒）
ACTIVE_HOLD_SEC = 8

# 实时生成每日上限（与 consts.LIVE_GEN_DAILY_MAX 保持一致）
# 这里单独定义一份，避免 care.py 对 consts 产生导入依赖
LIVE_GEN_DAILY_MAX = 30

# 主动搭话等同类连续忽略多少次后当天降频停提；健康提醒不参与。
IGNORE_STREAK_LIMIT = 3
HEALTH_REMINDER_KINDS = frozenset(("water", "stand", "eyes"))

# 「别吵我」默认静默小时数
MUTE_HOURS_DEFAULT = 4

# 连续多少天点「别提这个」后提示是否关闭该类
MUTE_DAYS_HINT = 3


class CareState:
    """关心引擎的状态存储与决策。

    状态文件结构见 care_state.json；写入用「临时文件 + os.replace」保证原子。
    读到损坏文件时先备份成 .corrupt.<时间戳>，再重建空状态，绝不抛异常。
    """

    def __init__(self, path, kinds=None):
        self.path = path
        self.kinds = dict(kinds or {})
        self.day = ""
        self.used = {}          # kind -> 当日已触发次数
        self.last_fire = {}     # kind -> 上次成功触发的时间戳
        self.deferred_until = {}  # kind -> 顺延重试的最早时间戳
        self.snoozed_until = {}   # kind -> 用户显式延后的本次提醒时间
        self.started_at = 0.0   # 程序启动时间（用于前 5 分钟保护）
        self.active_until = 0.0  # 全局互斥窗口结束时间
        self.ignored_streak = {}  # kind -> 连续忽略次数（气泡超时无操作）
        self.muted_kinds = {}     # kind -> 当天不再出现的日期（YYYY-MM-DD）
        self.muted_until = 0.0    # 「别吵我」全局静默截止时间戳
        self.muted_days = {}      # kind -> 连续多少天被「别提这个」
        self.stats = {}           # kind -> {"fired":n,"acked":n,"ignored":n}
        # 好感度（阶段⑥）：只影响台词，不影响功能
        self.affection = 50
        self.aff_day = ""         # 当天日期（跨天重置每日上限）
        self.aff_gain_today = 0   # 当天靠聊天加了多少
        # 实时生成计数（阶段③）
        self.live_gen_day = ""
        self.live_gen_used = 0
        self.load()

    # ---------- 持久化 ----------

    @staticmethod
    def _today(now=None):
        try:
            return time.strftime("%Y-%m-%d", time.localtime(now))
        except Exception:
            return ""

    def load(self):
        try:
            if not os.path.exists(self.path):
                self._reset_fields()
                return
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("顶层不是对象")
            self.day = str(data.get("day") or "")
            self.used = self._clean_map(data.get("used"))
            self.last_fire = self._clean_map(data.get("last_fire"), float)
            self.deferred_until = self._clean_map(
                data.get("deferred_until"), float)
            self.snoozed_until = self._clean_deadlines(data.get("snoozed_until"))
            try:
                self.started_at = float(data.get("started_at") or 0)
            except Exception:
                self.started_at = 0.0
            try:
                self.active_until = float(data.get("active_until") or 0)
            except Exception:
                self.active_until = 0.0
            self.ignored_streak = self._clean_map(
                data.get("ignored_streak"), int)
            self.muted_kinds = self._clean_map(
                data.get("muted_kinds"), str)
            try:
                self.muted_until = float(data.get("muted_until") or 0)
            except Exception:
                self.muted_until = 0.0
            self.muted_days = self._clean_map(data.get("muted_days"), int)
            try:
                self.affection = int(data.get("affection") or 50)
            except Exception:
                self.affection = 50
            self.aff_day = str(data.get("aff_day") or "")
            try:
                self.aff_gain_today = int(data.get("aff_gain_today") or 0)
            except Exception:
                self.aff_gain_today = 0
            self.live_gen_day = str(data.get("live_gen_day") or "")
            try:
                self.live_gen_used = int(data.get("live_gen_used") or 0)
            except Exception:
                self.live_gen_used = 0
            st = data.get("stats")
            self.stats = {}
            if isinstance(st, dict):
                for k, v in st.items():
                    if isinstance(v, dict):
                        self.stats[str(k)] = {
                            "fired": int(v.get("fired") or 0),
                            "acked": int(v.get("acked") or 0),
                            "ignored": int(v.get("ignored") or 0),
                        }
        except Exception as ex:
            # 损坏：备份后重建，绝不让启动失败
            self._quarantine(ex)
            self._reset_fields()

    def _clean_map(self, raw, caster=int):
        out = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                try:
                    out[str(k)] = caster(v)
                except Exception:
                    continue
        return out

    def _quarantine(self, ex):
        """把损坏的状态文件备份一份，便于事后排查。"""
        try:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            bak = "%s.corrupt.%s" % (self.path, stamp)
            shutil.copy2(self.path, bak)
            _log("[关心] care_state.json 损坏已备份为 %s（原因 %s）"
                 % (os.path.basename(bak), type(ex).__name__), logging.WARNING)
        except Exception as ex2:
            _log("[关心] 备份损坏状态失败: %s: %s"
                 % (type(ex2).__name__, ex2), logging.WARNING)

    @staticmethod
    def _clean_deadlines(raw):
        out = {}
        if isinstance(raw, dict):
            for kind, value in raw.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    if math.isfinite(value) and value > 0:
                        out[str(kind)] = float(value)
        return out

    def _reset_fields(self):
        self.day = self._today()
        self.used = {}
        self.last_fire = {}
        self.deferred_until = {}
        self.snoozed_until = {}
        self.started_at = 0.0
        self.active_until = 0.0
        self.ignored_streak = {}
        self.muted_kinds = {}
        self.muted_until = 0.0
        self.muted_days = {}
        self.stats = {}
        self.affection = 50
        self.aff_day = ""
        self.aff_gain_today = 0
        self.live_gen_day = ""
        self.live_gen_used = 0

    def save(self):
        """原子写：写 .tmp 再 os.replace。"""
        try:
            d = os.path.dirname(os.path.abspath(self.path))
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            data = {
                "version": 1,
                "day": self.day,
                "used": dict(self.used),
                "last_fire": dict(self.last_fire),
                "deferred_until": dict(self.deferred_until),
                "snoozed_until": dict(self.snoozed_until),
                "started_at": self.started_at,
                "active_until": self.active_until,
                "ignored_streak": dict(self.ignored_streak),
                "muted_kinds": dict(self.muted_kinds),
                "muted_until": self.muted_until,
                "muted_days": dict(self.muted_days),
                "stats": {k: dict(v) for k, v in self.stats.items()},
                "affection": int(self.affection),
                "aff_day": self.aff_day,
                "aff_gain_today": int(self.aff_gain_today),
                "live_gen_day": self.live_gen_day,
                "live_gen_used": int(self.live_gen_used),
                "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            return True
        except Exception as ex:
            _log("[关心] 保存 care_state.json 失败: %s: %s"
                 % (type(ex).__name__, ex), logging.ERROR)
            return False

    # ---------- 跨天 ----------

    def roll_day(self, now=None):
        """跨天自动清零当日计数。返回是否发生了重置。"""
        today = self._today(now)
        if self.day != today:
            self.day = today
            self.used = {}
            self.deferred_until = {}
            self.ignored_streak = {}
            # 跨天：清掉昨天设的「别提这个」（muted_kinds 存的就是日期）
            self.muted_kinds = {}
            _log("[关心] 跨天重置当日计数")
            return True
        return False

    # ---------- 启动保护 ----------

    def mark_started(self, now=None):
        """记录启动时间（前 STARTUP_GRACE_SEC 内不触发）。"""
        self.started_at = float(now if now is not None else time.time())
        self.save()

    def startup_grace_left(self, now=None):
        if self.started_at <= 0:
            return 0
        cur = float(now if now is not None else time.time())
        left = STARTUP_GRACE_SEC - (cur - self.started_at)
        return max(0.0, left)

    # ---------- 查询 ----------

    def used_today(self, kind):
        return int(self.used.get(kind) or 0)

    def cooldown_left(self, kind, now, cooldown_sec):
        """距离下次可触发还剩多少秒。"""
        # 用户明确选择的「本次稍后」不是新的周期提醒；到期后仍需经过
        # pick_next 的启动保护、静默、每日上限及顺延重试检查。
        snoozed = float(self.snoozed_until.get(kind) or 0)
        if snoozed > 0:
            return max(0.0, snoozed - float(now))
        last = float(self.last_fire.get(kind) or 0)
        if last <= 0:
            return 0.0
        return max(0.0, (last + cooldown_sec) - float(now))

    def defer_left(self, kind, now):
        until = float(self.deferred_until.get(kind) or 0)
        return max(0.0, until - float(now))

    def global_left(self, now):
        return max(0.0, self.active_until - float(now))

    # ---------- 决策 ----------

    def pick_next(self, now, candidates):
        """挑出本周期该触发的一条。

        candidates: [(kind, cooldown_sec, daily_max), ...]
        返回 (kind 或 None, 原因字符串)。
        规则：全局互斥 > 启动保护 > 每日上限 > 冷却/顺延 > 优先级最高。
        """
        cur = float(now)
        if self.global_muted_left(cur) > 0:
            return None, "全局静默中"
        if self.global_left(cur) > 0:
            return None, "全局互斥中"
        if self.startup_grace_left(cur) > 0:
            return None, "启动保护中"

        ready = []
        for kind, cd_sec, daily_max in candidates:
            if self.is_kind_muted_today(kind, cur):
                continue
            if self.is_streak_blocked(kind):
                continue
            if daily_max > 0 and self.used_today(kind) >= daily_max:
                continue
            if self.cooldown_left(kind, cur, cd_sec) > 0:
                continue
            if self.defer_left(kind, cur) > 0:
                continue
            ready.append(kind)

        if not ready:
            return None, "无到期项"

        # 优先级降序；同优先级按名字稳定排序，避免抖动
        ready.sort(key=lambda k: (-int(self.kinds.get(k, {}).get("priority", 0)), k))
        return ready[0], ""

    # ---------- 记账 ----------

    def mark_fired(self, kind, now=None):
        """记一次「决定开口」：次数 +1、刷新 last_fire、开全局互斥。

        ⚠️ 调用时机是**发出请求之前**，不是气泡显示之后。
        所以它记的是「这次机会用掉了」，而不是「真的说出来了」。

        为什么这样设计（qq-bridge 的教训）：主动轮如果因为模型判 SKIP
        或请求失败而没有说话，这次机会**也应该扣掉** —— 否则每次检查
        都会重新掷骰，SKIP 会变成「再来一次」，开口频率直接失控。

        因此 used_today 会大于「实际听到的句数」，这是刻意的。
        想看真实句数请用 proactive 的 st.used（成功后才 +1）。
        """
        cur = float(now if now is not None else time.time())
        self.roll_day(cur)
        self.used[kind] = self.used_today(kind) + 1
        self.last_fire[kind] = cur
        self.deferred_until.pop(kind, None)
        self.snoozed_until.pop(kind, None)
        self.active_until = cur + ACTIVE_HOLD_SEC
        self.save()
        _log("[关心] %s 触发（今日第 %d 次）" % (kind, self.used[kind]))

    def mark_deferred(self, kind, now=None, retry_sec=DEFER_RETRY_SEC):
        """被拦住：不记次数、不进入正式冷却，只按短间隔顺延。"""
        cur = float(now if now is not None else time.time())
        self.deferred_until[kind] = cur + max(1, int(retry_sec))
        self.save()
        _log("[关心] %s 顺延重试（%d 秒后）" % (kind, int(retry_sec)))

    # ---------- 降频与静默（阶段③）----------

    def _today_str(self, now=None):
        return self._today(now)

    def is_kind_muted_today(self, kind, now=None):
        """该类今天是否被「别提这个」关掉。"""
        return self.muted_kinds.get(kind) == self._today_str(now)

    def global_muted_left(self, now=None):
        """「别吵我」剩余秒数。"""
        cur = float(now if now is not None else time.time())
        return max(0.0, self.muted_until - cur)

    def is_streak_blocked(self, kind):
        """健康提醒不因未点击停提；保留旧忽略记录而不让其阻塞。"""
        if kind in HEALTH_REMINDER_KINDS:
            return False
        return int(self.ignored_streak.get(kind) or 0) >= IGNORE_STREAK_LIMIT

    def _stat(self, kind):
        st = self.stats.get(kind)
        if not isinstance(st, dict):
            st = {"fired": 0, "acked": 0, "ignored": 0}
            self.stats[kind] = st
        return st

    def note_acknowledged(self, kind, now=None):
        """用户点了「知道了」：连续忽略清零。"""
        self.ignored_streak.pop(kind, None)
        st = self._stat(kind)
        st["acked"] = int(st.get("acked") or 0) + 1
        self.save()
        _log("[关心] %s 已确认（累计 %d 次）" % (kind, st["acked"]))

    def note_ignored(self, kind, now=None):
        """健康提醒不记未点击降频；其他关心类沿用原忽略规则。"""
        if kind in HEALTH_REMINDER_KINDS:
            return
        cur = int(self.ignored_streak.get(kind) or 0) + 1
        self.ignored_streak[kind] = cur
        st = self._stat(kind)
        st["ignored"] = int(st.get("ignored") or 0) + 1
        self.save()
        if cur >= IGNORE_STREAK_LIMIT:
            _log("[关心] %s 连续忽略 %d 次，当天降频停提" % (kind, cur))
        else:
            _log("[关心] %s 被忽略（第 %d 次）" % (kind, cur))

    def mute_kind_today(self, kind, now=None):
        """「别提这个」：该类当天不再出现；返回连续天数（用于提示）。"""
        self.muted_kinds[kind] = self._today_str(now)
        days = int(self.muted_days.get(kind) or 0) + 1
        self.muted_days[kind] = days
        self.save()
        _log("[关心] %s 当天不再出现（连续 %d 天）" % (kind, days))
        return days

    def mute_all(self, hours=None, now=None):
        """「别吵我」：全局静默 N 小时。"""
        cur = float(now if now is not None else time.time())
        h = MUTE_HOURS_DEFAULT if hours is None else max(1, int(hours))
        self.muted_until = cur + h * 3600
        self.save()
        _log("[关心] 全局静默 %d 小时" % h)

    def clear_mute_all(self):
        self.muted_until = 0.0
        self.save()

    def snooze_kind(self, kind, seconds, now=None):
        """「等会儿」：按实际设置延后本次提醒，保留正式周期和计数。"""
        cur = float(now if now is not None else time.time())
        delay = max(1, int(seconds))
        previous = dict(self.snoozed_until)
        self.snoozed_until[kind] = cur + delay
        if not self.save():
            self.snoozed_until = previous
            return False
        _log("[关心] %s 本次延后 %d 秒" % (kind, delay))
        return True

    # ---------- 好感度（阶段⑥）----------

    AFF_INIT = 50
    AFF_MIN = 30
    AFF_MAX = 100
    AFF_GAIN_CHAT = 1
    AFF_GAIN_CHAT_DAILY_MAX = 10
    AFF_GAIN_ACK = 2

    def _aff_roll_day(self, now=None):
        """好感度的跨天重置（独立于关心计数的 day）。"""
        today = self._today(now)
        if self.aff_day != today:
            self.aff_day = today
            self.aff_gain_today = 0
            return True
        return False

    def _aff_clamp(self, v):
        try:
            v = int(v)
        except Exception:
            v = self.AFF_INIT
        return max(self.AFF_MIN, min(self.AFF_MAX, v))

    def _aff_up(self, delta, now=None):
        """加好感（受每日聊天加成上限约束）。"""
        self._aff_roll_day(now)
        d = max(0, int(delta))
        if d <= 0:
            return self.affection
        self.affection = self._aff_clamp(self.affection + d)
        self.save()
        return self.affection

    def note_interaction(self, now=None):
        """用户发消息：+1（每天最多 +10），不互动不会扣分。"""
        try:
            self._aff_roll_day(now)
            if self.aff_gain_today < self.AFF_GAIN_CHAT_DAILY_MAX:
                self.aff_gain_today = int(self.aff_gain_today) + self.AFF_GAIN_CHAT
                self.affection = self._aff_clamp(
                    self.affection + self.AFF_GAIN_CHAT)
                self.save()
            return self.affection
        except Exception as ex:
            _log("[好感] 记录互动失败: %s: %s"
                 % (type(ex).__name__, ex), logging.DEBUG)
            return self.affection

    def note_acknowledged_aff(self, now=None):
        """回应关心（点知道了）：+2。"""
        return self._aff_up(self.AFF_GAIN_ACK, now)

    def affection_tier(self):
        """当前好感度区间名（cold / normal / clingy）。"""
        try:
            v = int(self.affection)
        except Exception:
            v = self.AFF_INIT
        if v <= 30:
            return "cold"
        if v <= 60:
            return "normal"
        return "clingy"

    # ---------- 实时生成计数（阶段③）----------

    def _live_roll_day(self, now=None):
        today = self._today(now)
        if self.live_gen_day != today:
            self.live_gen_day = today
            self.live_gen_used = 0
            return True
        return False

    def live_gen_left(self, now=None, daily_max=None):
        """今天还能实时生成几次。"""
        self._live_roll_day(now)
        cap = LIVE_GEN_DAILY_MAX if daily_max is None else int(daily_max)
        return max(0, cap - int(self.live_gen_used))

    def note_live_generate(self, now=None):
        """记一次实时生成；返回是否仍在额度内（False 表示应回落）。"""
        self._live_roll_day(now)
        if self.live_gen_used >= LIVE_GEN_DAILY_MAX:
            return False
        self.live_gen_used = int(self.live_gen_used) + 1
        self.save()
        return True

    def live_gen_used_today(self, now=None):
        self._live_roll_day(now)
        return int(self.live_gen_used)

    def reset_timer(self, kind, now=None):
        """用户改了间隔/重新打开开关：把该类的计时清零重来。"""
        cur = float(now if now is not None else time.time())
        self.last_fire.pop(kind, None)
        self.deferred_until.pop(kind, None)
        self.snoozed_until.pop(kind, None)
        self.save()
        _log("[关心] %s 计时已重置" % kind)
