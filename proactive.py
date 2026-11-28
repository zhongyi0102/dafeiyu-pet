# -*- coding: utf-8 -*-
"""proactive.py —「主动搭话」核心逻辑（状态检测 / 本地过滤 / 调用模型）

设计要点：
  - 只用三种状态：活跃 / 发呆 / 离开。后续逻辑只读 state。
  - 输入空闲时间直接读 Windows GetLastInputInfo，不自己累加。
  - 窗口切换只比较「句柄 + 进程名」，不用标题（标题会自己变）。
  - 发呆时长 = min(输入空闲, 窗口未切换)。
  - 阈值在设置值 ±20% 内随机浮动，避免每次卡点触发。
  - 本地过滤命中就不调用模型（不耗 token）。
  - 不做本机 HTTP 接口，沿用聊天页配置的 Key/地址/模型。
"""
import ctypes
import io
import datetime
import json
import random
import re
import threading
import time

# ───────────────────────── 默认值 ─────────────────────────

# 工作时间段（HH:MM 起止 + 星期 0~6，0=周一）
DEFAULT_SESSIONS = [
    {"start": "09:00", "end": "12:00", "days": [0, 1, 2, 3, 4]},
    {"start": "14:00", "end": "18:00", "days": [0, 1, 2, 3, 4]},
]

DEFAULT_IDLE_MIN = 10          # 发呆阈值（分钟）
DEFAULT_AWAY_MIN = 30          # 离开阈值（分钟）
DEFAULT_COOLDOWN_MIN = 20      # 冷却（分钟）
DEFAULT_DAILY_MAX = 6          # 每日上限
# 掷骰概率：满足所有触发条件后，实际去问模型的概率（0~1）。
# 借鉴 dsh-speak-up：先本地掷骰，不中就完全不花 token。
DEFAULT_FIRE_PROB = 0.65

# 跳过关键词（视频/游戏/会议等）
DEFAULT_SKIP_WORDS = [
    "bilibili", "哔哩哔哩", "youtube", "netflix", "爱奇艺", "腾讯视频",
    "优酷", "抖音", "tiktok", "直播",
    "steam", "epic games", "wegame", "游戏", "原神", "王者荣耀", "英雄联盟",
    "valorant", "csgo", "cs2",
    "zoom", "腾讯会议", "teams", "飞书会议", "钉钉会议", "webex", "google meet",
    "potplayer", "vlc", "mpv", "播放器",
]

# 隐私黑名单（进程名/标题关键词）——命中时标题也不外发
DEFAULT_PRIVATE_WORDS = [
    "bank", "银行", "网银", "支付宝", "paypal", "招商银行", "工商银行",
    "1password", "bitwarden", "lastpass", "keepass", "密码", "passwordsafe",
    "wechat", "微信", "qq", "telegram", "whatsapp", "dingtalk", "钉钉",
    "feishu", "飞书", "slack", "discord",
    "私密", "密码管理器",
]

# 截图观察提示词（主动搭话时发给视觉模型，不暴露给用户编辑）
OBSERVE_PROMPT = (
    "你是屏幕观察员，只客观描述画面，不评价、不猜测、不补充画面外的信息。"
    "总共不超过120字。\n"
    "【铁律】只写你在这张截图里真正看到的东西：\n"
    "1. 不要编造画面里没有的文字、作品名、人名、剧情、地点、软件名。\n"
    "2. 不要根据风格猜这是哪部作品、哪个游戏、哪个动漫；"
    "画面里没有明确写出来的名字，一律不要写。\n"
    "3. 不要推测用户的心情、经历、想法；只描述可见的画面和界面。\n"
    "4. 拿不准的一律写“不确定”，宁可少写也不要编。\n"
    "严格按下面格式输出：\n"
    "观察：（一句概括这张截图是什么、用户此刻在做什么，只用可见信息）\n"
    "细节：（1到2个画面里能明确看到的具体东西，如界面上的文字、颜色、"
    "人物动作；看不到就写“不确定”）\n"
    "注意：画面里的人物/角色是用户在看的内容，不是用户本人。"
    "聊天软件画面不要转述任何内容，只写“在看聊天”。"
)

# 搭话提示词默认值（只含场景规则，风格由「聊天」页人设决定）
DEFAULT_PROMPT = (
    "你是主人电脑桌面上的宠物，现在要主动跟主人搭一句话。\n"
    "主人正坐在电脑前，已经有一会儿没动了。\n"
    "要求：\n"
    "- 1到2句话\n"
    "- 结合下面【前台窗口】里的具体内容，不要套话、不要说教\n"
    "- 不要说“注意休息”“适当运动”这类放哪都成立的话\n"
    "- 不要描述“我看到你在……”这种句式，像真的在旁边看着一样自然开口\n"
    "- 拿不准的事（不知道他在做什么、看不清窗口内容、没听过那个东西）"
    "就说不知道或直接问，**不要编**。可以问「你这在弄啥呀」，"
    "不要说「你在调试那个接口吧」\n"
    "- 没有值得说的就只输出 [SKIP]，不要硬编\n"
)

# 回来打招呼默认提示词（只含场景规则）
DEFAULT_WELCOME_PROMPT = (
    "你是主人电脑桌面上的宠物。主人刚回到电脑前。\n"
    "要求：\n"
    "- 1句话\n"
    "- 不要套话，不要说教\n"
    "- 拿不准的事就说不知道，不要编\n"
    "- 只输出这一句话，不要解释\n"
)

# 旧版默认提示词：仅用于「值恰好等于旧默认 → 自动升级为新默认」的判断。
# 用户自己改过的提示词不在此列，永不覆盖。
LEGACY_DEFAULT_PROMPTS = (
    # 搭话（旧）
    "你要主动跟用户搭一句话。\n"
    "用户正坐在电脑前，已经有一会儿没动了。\n"
    "【重要】你只能依据下面提供的【前台窗口】和【屏幕观察】来说话：\n"
    "- 里面没有提到的作品名、歌名、游戏名、人名、剧情、数字，"
    "一律不许出现，不许猜、不许编。\n"
    "- 不确定是什么就只描述你确实知道的部分（比如“这个界面”“这段代码”）。\n"
    "- 观察里写了“不确定”的，就当作不知道，别提。\n"
    "要求：\n"
    "- 1到2句话。语气遵循 system 里的人设描述；人设没写就正常说话。\n"
    "- 结合上面提供的具体内容说，不要套话、不要说教。\n"
    "- 不要说“注意休息”“适当运动”这类放哪都成立的话。\n"
    "- 不要用“我看到你在……”这种句式，像真的在旁边看着一样自然开口。\n"
    "- 信息不够、没值得说的，就只输出 [SKIP]，绝对不要硬编。\n",
    # 回来打招呼（旧）
    "用户刚回到电脑前。\n"
    "要求：\n"
    "- 1句话。语气遵循 system 里的人设描述；人设没写就正常说话。\n"
    "- 不要套话，不要说教。\n"
    "- 只输出这一句话，不要解释。\n",
)


def is_legacy_default_prompt(text):
    """该文本是否是旧版默认提示词（用于自动升级）。"""
    t = (text or "").strip()
    if not t:
        return False
    return any(t == (x or "").strip() for x in LEGACY_DEFAULT_PROMPTS)


# ───────────────────────── 配置读写 ─────────────────────────

def default_cfg():
    """「主动搭话」默认配置。"""
    return {
        "enabled": False,
        "sessions": [dict(s) for s in DEFAULT_SESSIONS],
        "idle_min": DEFAULT_IDLE_MIN,
        "away_min": DEFAULT_AWAY_MIN,
        "cooldown_min": DEFAULT_COOLDOWN_MIN,
        "daily_max": DEFAULT_DAILY_MAX,
        "fire_prob": DEFAULT_FIRE_PROB,
        # 未回应上限：连续被无视这么多次后不再完全静默，改为降频继续
        # （astrbot_plugin_proactive_chat 的 max_unanswered_times，默认 4）
        "max_unanswered": 4,
        # 启动后多久才开始主动（分钟），避免一开机就凑上来
        "startup_grace_min": 5,
        # 冲动阈值：0 = 用 needs_engine 的默认（0.45），>0 覆盖
        "impulse_threshold": 0.0,
        # 驱动权重（原 partner.drives 移到这里 —— 它是行为参数，不是文本）
        # 4 维：relatedness 想连接 / curiosity 想理解 / play 想尝试 / meaning 想明白自己
        "drives": {
            "relatedness": 0.45,
            "curiosity": 0.30,
            "play": 0.15,
            "meaning": 0.10,
        },
        "send_title": True,
        "private_words": list(DEFAULT_PRIVATE_WORDS),
        "skip_words": list(DEFAULT_SKIP_WORDS),
        "prompt": DEFAULT_PROMPT,
        "welcome_enabled": False,
        "welcome_prompt": DEFAULT_WELCOME_PROMPT,
    }


def normalize_cfg(raw):
    """把配置补齐/夹紧，返回可直接用的 dict（不修改入参）。"""
    d = default_cfg()
    if not isinstance(raw, dict):
        return d
    out = {}
    out["enabled"] = bool(raw.get("enabled", d["enabled"]))
    # 时间段
    ss = raw.get("sessions")
    if isinstance(ss, list) and ss:
        fixed = []
        for s in ss:
            if not isinstance(s, dict):
                continue
            st = str(s.get("start") or "09:00")
            en = str(s.get("end") or "18:00")
            if not re.match(r"^\d{1,2}:\d{2}$", st):
                st = "09:00"
            if not re.match(r"^\d{1,2}:\d{2}$", en):
                en = "18:00"
            days = s.get("days")
            if not isinstance(days, list):
                days = [0, 1, 2, 3, 4]
            days = sorted({int(x) for x in days if isinstance(x, (int, float))
                           and 0 <= int(x) <= 6})
            fixed.append({"start": st, "end": en, "days": days})
        out["sessions"] = fixed or [dict(x) for x in DEFAULT_SESSIONS]
    else:
        out["sessions"] = [dict(x) for x in DEFAULT_SESSIONS]

    def _int(key, lo, hi):
        try:
            v = int(raw.get(key, d[key]))
        except Exception:
            v = d[key]
        return max(lo, min(hi, v))

    out["idle_min"] = _int("idle_min", 1, 120)
    out["away_min"] = _int("away_min", 2, 240)
    out["cooldown_min"] = _int("cooldown_min", 1, 240)
    out["daily_max"] = _int("daily_max", 1, 50)
    # 掷骰概率：0~1，非法值回落到默认
    try:
        _fp = float(raw.get("fire_prob", d["fire_prob"]))
    except Exception:
        _fp = d["fire_prob"]
    out["fire_prob"] = max(0.0, min(1.0, _fp))
    # 冲动阈值：0~1，不填则用 needs_engine 的默认值（0.45）。
    # 之前不在白名单里，调用方只能从原始 cfg 字典读，是个特例。
    try:
        _it = float(raw.get("impulse_threshold", d.get("impulse_threshold") or 0.0))
    except Exception:
        _it = 0.0
    out["impulse_threshold"] = max(0.0, min(1.0, _it))
    # 驱动权重（4 维，夹到 0~1，归一化到和为 1）
    _dr = raw.get("drives")
    if isinstance(_dr, dict):
        _got = {}
        for _k in ("relatedness", "curiosity", "play", "meaning"):
            try:
                _got[_k] = max(0.0, min(1.0, float(_dr.get(_k, d["drives"][_k]))))
            except Exception:
                _got[_k] = d["drives"][_k]
        _tot = sum(_got.values())
        out["drives"] = ({k: round(v / _tot, 3) for k, v in _got.items()}
                         if _tot > 0 else dict(d["drives"]))
    else:
        out["drives"] = dict(d["drives"])
    out["max_unanswered"] = _int("max_unanswered", 1, 20)
    out["startup_grace_min"] = _int("startup_grace_min", 0, 120)
    out["send_title"] = bool(raw.get("send_title", True))

    for key in ("private_words", "skip_words"):
        v = raw.get(key)
        if isinstance(v, list):
            out[key] = [str(x).strip() for x in v if str(x).strip()]
        else:
            out[key] = list(d[key])

    for key in ("prompt", "welcome_prompt"):
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            # 旧版默认值自动升级为新默认；用户自定义的保持不覆盖
            if is_legacy_default_prompt(v):
                out[key] = d[key]
            else:
                out[key] = v
        else:
            out[key] = d[key]

    out["welcome_enabled"] = bool(raw.get("welcome_enabled", False))
    return out


# ───────────────────────── 时间窗口 ─────────────────────────

def _hm_to_min(s):
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return -1


def in_work_session(cfg, now=None):
    """当前是否落在任一工作时间段内。返回 (是否在内, 命中的段索引或 -1)。"""
    now = now or datetime.datetime.now()
    wd = now.weekday()                    # 0=周一
    cur = now.hour * 60 + now.minute
    for i, s in enumerate(cfg.get("sessions") or []):
        days = s.get("days") or []
        if days and wd not in days:
            continue
        a = _hm_to_min(s.get("start"))
        b = _hm_to_min(s.get("end"))
        if a < 0 or b < 0 or a == b:
            continue
        if a < b:
            if a <= cur < b:
                return True, i
        else:                             # 跨午夜
            if cur >= a or cur < b:
                return True, i
    return False, -1


# ───────────────────────── Windows 状态读取 ─────────────────────────

class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def input_idle_seconds():
    """读 GetLastInputInfo，返回输入空闲秒数。失败返回 0。"""
    try:
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        now = ctypes.windll.kernel32.GetTickCount()
        # 32 位计数器回绕
        diff = (now - lii.dwTime) & 0xFFFFFFFF
        if diff > 0x7FFFFFFF:
            diff = 0
        return max(0.0, diff / 1000.0)
    except Exception:
        return 0.0


def shrink_for_vision(pil_img, max_side=1024, quality=80):
    """把 PIL 图片压成长边 ≤ max_side 的 JPEG data URL（只用于发给视觉模型）。"""
    try:
        from PIL import Image
        from petcore import image_b64
        img = pil_img.convert("RGB")
        w, h = img.size
        m = max(w, h)
        if m > max_side:
            s = max_side / float(m)
            img = img.resize((max(1, int(w * s)), max(1, int(h * s))),
                             Image.LANCZOS if hasattr(Image, "LANCZOS") else 0)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        # MIME 一律按实际字节嗅探，不再硬编码 image/jpeg：
        # 上游改 format 时前缀自动跟着走，不会再发错 MIME。
        data_url, _mime = image_b64.to_data_url(buf.getvalue())
        return data_url
    except Exception as ex:
        import logging
        logging.getLogger("dafeiyu").warning(
            "[主动] shrink_for_vision 失败: %s: %s" % (type(ex).__name__, ex))
        return ""


def foreground_window():
    """返回 (hwnd, 进程名, 标题)。失败时各项为空。"""
    try:
        user32 = ctypes.windll.user32
        h = user32.GetForegroundWindow()
        if not h:
            return 0, "", ""
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(h, buf, 512)
        title = (buf.value or "").strip()
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        name = ""
        try:
            import psutil
            name = psutil.Process(pid.value).name() or ""
        except Exception:
            name = ""
        return int(h), name, title
    except Exception:
        return 0, "", ""


def screen_locked():
    """锁屏 / 屏保 / 休眠时返回 True（此时应暂停计时）。"""
    try:
        user32 = ctypes.windll.user32
        # 锁屏：OpenInputDesktop 失败
        hdesk = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_READOBJECTS
        if not hdesk:
            return True
        user32.CloseDesktop(hdesk)
    except Exception:
        pass
    try:
        # 屏保运行中
        if ctypes.windll.user32.SystemParametersInfoW(0x0072, 0, None, 0):
            return True
    except Exception:
        pass
    return False


def is_fullscreen_foreground():
    """前台是否全屏应用（覆盖整块屏幕且无边框）。"""
    try:
        user32 = ctypes.windll.user32
        h = user32.GetForegroundWindow()
        if not h:
            return False
        rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
        # 避免依赖 wintypes，直接定义
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        r = RECT()
        if not user32.GetWindowRect(h, ctypes.byref(r)):
            return False
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        return (r.left <= 0 and r.top <= 0
                and r.right >= sw and r.bottom >= sh)
    except Exception:
        return False


# ───────────────────────── 状态检测 ─────────────────────────

ACTIVE = "active"
IDLE = "idle"
AWAY = "away"


class StateTracker:
    """只负责算「活跃 / 发呆 / 离开」，其余逻辑读 state。

    - 输入空闲直接读 GetLastInputInfo
    - 窗口切换只比 (hwnd, 进程名)
    - 发呆时长 = min(输入空闲, 窗口未切换)
    - 阈值每次进入新周期时在 ±20% 内随机一次
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = ACTIVE
        self.last_hwnd = 0
        self.last_proc = ""
        self.switch_ts = time.time()      # 最后切换时间
        self.idle_eff = 0.0               # 有效发呆秒数
        self._thresholds = None           # (idle_sec, away_sec) 本周期随机后的值
        self._fired_this_idle = False     # 一次发呆只搭话一次
        self._last_state_before = ACTIVE

    def _pick_thresholds(self, idle_min, away_min):
        """±20% 随机浮动（每个发呆周期只随机一次）。"""
        if self._thresholds is None:
            f1 = random.uniform(0.8, 1.2)
            f2 = random.uniform(0.8, 1.2)
            i = max(10.0, idle_min * 60.0 * f1)
            a = max(i + 30.0, away_min * 60.0 * f2)
            self._thresholds = (i, a)
        return self._thresholds

    def tick(self, idle_min, away_min, own_hwnds=()):
        """轮询一次，返回 (state, 有效发呆秒数, 前台信息 dict)。

        调用方保证只在工作时间段内调用。
        """
        if screen_locked():
            # 锁屏/屏保：暂停计时（不推进，也不改状态）
            return self.state, self.idle_eff, {"proc": "", "title": "", "hwnd": 0}

        hwnd, proc, title = foreground_window()

        # 桌宠自己的窗口不算切换
        own = False
        try:
            own = int(hwnd) in set(int(x) for x in own_hwnds if x)
        except Exception:
            own = False

        now = time.time()
        if not own and (hwnd != self.last_hwnd or proc != self.last_proc):
            self.last_hwnd = hwnd
            self.last_proc = proc
            self.switch_ts = now

        idle_in = input_idle_seconds()
        same_win = max(0.0, now - self.switch_ts)
        self.idle_eff = min(idle_in, same_win)

        i_th, a_th = self._pick_thresholds(idle_min, away_min)
        prev = self.state
        if self.idle_eff >= a_th:
            self.state = AWAY
        elif self.idle_eff >= i_th:
            self.state = IDLE
        else:
            self.state = ACTIVE
            # 回到活跃：本发呆周期结束，阈值下次重随机
            self._thresholds = None
            self._fired_this_idle = False

        self._last_state_before = prev
        return self.state, self.idle_eff, {
            "proc": proc, "title": title, "hwnd": hwnd, "own": own,
        }

    def can_fire(self):
        """这次发呆是否还没搭过话。"""
        return not self._fired_this_idle

    def mark_fired(self):
        """真的开口了（气泡显示了）。"""
        self._fired_this_idle = True

    def mark_skipped(self):
        """这次机会放弃（未回应 / 冲动不足 / 掷骰未中）—— **并没有说话**。

        与 mark_fired 效果相同（本次发呆不再重试），但语义不同：
        mark_fired 表示「说过了」，mark_skipped 表示「决定不说」。
        分开命名是为了让调用点读起来诚实。
        """
        self._fired_this_idle = True

    def was_away(self):
        """上一次 tick 的状态是否离开（用于「回来打招呼」）。"""
        return self._last_state_before == AWAY


# ───────────────────────── 本地过滤 ─────────────────────────

def _hit(text, words):
    """text 是否命中任一关键词（不区分大小写）。返回命中的词或空串。"""
    low = (text or "").lower()
    for w in words or []:
        w = (w or "").strip().lower()
        if w and w in low:
            return w
    return ""


def local_filter(info, cfg, cooldown_left_sec, used_today, chat_key_ok):
    """本地过滤：命中就返回原因字符串，否则返回 ""。

    顺序：没 Key → 每日上限 → 冷却 → 隐私 → 全屏 → 跳过词
    """
    if not chat_key_ok:
        return "没配聊天 Key"
    if used_today >= int(cfg.get("daily_max") or 0):
        return "已达每日上限"
    if cooldown_left_sec > 0:
        return "冷却中"
    proc = info.get("proc") or ""
    title = info.get("title") or ""
    both = "%s %s" % (proc, title)
    w = _hit(both, cfg.get("private_words"))
    if w:
        return "命中隐私黑名单（%s）" % w
    if is_fullscreen_foreground():
        return "前台是全屏应用"
    w = _hit(both, cfg.get("skip_words"))
    if w:
        return "命中跳过词（%s）" % w
    return ""


# ───────────────────────── 搭话提示词组装 ─────────────────────────

def _persona_prefix(persona=""):
    """把伙伴层/人设拼到 system 开头；空返回空串。

    现在传进来的通常是 partner.render() 的结果（四层结构），
    也可能是迁移期的旧 persona 文本。两者格式一样，直接前置即可。
    """
    p = (persona or "").strip()
    if not p:
        return ""
    return p + "\n\n"


def build_messages(cfg, info, idle_sec, recent_lines, now=None,
                   persona="", memories=None, partner=None):
    """组装发给聊天模型的 messages。返回 (system, user)。

    persona：迁移期的旧人设文本（空 = 没有）。
    partner：伙伴层配置（四层结构）。传了就用 partner.render() 渲染，
             **优先于 persona** —— 主动搭话也要知道自己是谁。
    memories：核心记忆（手动记忆 + ★ 核心），用来做「上次你说那个事…」
              这种引子。空/None 则不加这一段。
    """
    now = now or datetime.datetime.now()
    parts = []
    parts.append("当前时间：%s" % now.strftime("%Y-%m-%d %H:%M %A"))
    parts.append("主人已经 %d 分钟没动了。" % max(1, int(idle_sec // 60)))
    if cfg.get("send_title"):
        proc = info.get("proc") or "未知"
        title = (info.get("title") or "").strip()
        if len(title) > 60:
            title = title[:58] + "…"
        parts.append("前台程序：%s" % proc)
        if title:
            parts.append("窗口标题：%s" % title)
    else:
        parts.append("前台程序：%s" % (info.get("proc") or "未知"))
    # 核心记忆：给她一个「记得主人的事」的抓手。
    # 只放少量（最多 6 条、每条截 40 字），避免挤掉窗口信息。
    _mems = [str(x).strip() for x in (memories or []) if str(x).strip()]
    if _mems:
        parts.append("你记得关于主人的事（可以用上，但别生硬地背）：")
        for x in _mems[:6]:
            parts.append("- " + x[:40])
    if recent_lines:
        parts.append("你最近说过（别重复这些）：")
        for line in recent_lines[-5:]:
            parts.append("- " + str(line)[:60])
    user = "\n".join(parts)

    # system：伙伴层优先（身份+底线+性格+声音），其次旧 persona
    _head = ""
    if partner:
        try:
            from petcore import partner as _PT
            _head = _PT.render(partner).strip()
        except Exception:
            _head = ""
    if not _head:
        _head = (persona or "").strip()
    system = _persona_prefix(_head) + (cfg.get("prompt") or DEFAULT_PROMPT)
    return system, user


def build_observe_messages(info, shot_data_url, now=None):
    """截图观察：发给视觉模型的 messages。返回 None 表示不该发截图。"""
    if not shot_data_url:
        return None
    proc = info.get("proc") or "未知"
    title = (info.get("title") or "").strip()
    if len(title) > 60:
        title = title[:58] + "…"
    user = ("【进程】%s\n【窗口标题】%s\n请观察这张全屏截图。"
            % (proc, title))
    return [{"role": "system", "content": OBSERVE_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": user},
                {"type": "image_url", "image_url": {"url": shot_data_url}},
            ]}]


def build_welcome_messages(cfg, info, recent_lines, now=None,
                           persona="", partner=None):
    """回来打招呼的 messages。

    partner：伙伴层配置，传了就用它渲染 system 开头（优先于 persona）。
    """
    now = now or datetime.datetime.now()
    parts = ["当前时间：%s" % now.strftime("%Y-%m-%d %H:%M %A"),
             "用户刚回到电脑前。"]
    if cfg.get("send_title"):
        proc = info.get("proc") or "未知"
        title = (info.get("title") or "").strip()
        if len(title) > 60:
            title = title[:58] + "…"
        parts.append("前台程序：%s" % proc)
        if title:
            parts.append("窗口标题：%s" % title)
    if recent_lines:
        parts.append("你最近说过（别重复这些）：")
        for line in recent_lines[-5:]:
            parts.append("- " + str(line)[:60])
    _head = ""
    if partner:
        try:
            from petcore import partner as _PT
            _head = _PT.render(partner).strip()
        except Exception:
            _head = ""
    if not _head:
        _head = (persona or "").strip()
    system = _persona_prefix(_head) + (
        cfg.get("welcome_prompt") or DEFAULT_WELCOME_PROMPT)
    return system, "\n".join(parts)


# ───────────────────────── 回复清洗 ─────────────────────────

def clean_reply(text):
    """清洗模型回复：去 [SKIP]、去引号包裹、限长。

    返回空串表示「不搭话」。
    """
    t = (text or "").strip()
    if not t:
        return ""
    # 明确 SKIP（search 会匹配任意位置的 [SKIP]，句中也算）
    if re.search(r"\[\s*SKIP\s*\]", t, re.I) or t.upper() == "SKIP":
        return ""
    # 去掉其他方括号标记（如 [开心]、[动作]）。
    # 注意：不能只删 [SKIP]——那行原本顺带清理所有方括号，删掉后
    # [开心] 这类标签会漏出来显示给用户。
    t = re.sub(r"\[[^\[\]]{1,12}\]", "", t).strip()
    # 去掉整句被引号包住的情况
    if len(t) >= 2 and t[0] in "\"'“「『" and t[-1] in "\"'”」』":
        t = t[1:-1].strip()
    # 去掉「宠物：」这类前缀
    t = re.sub(r"^[^：:\n]{1,6}[：:]\s*", "", t) if "\n" not in t[:12] else t
    # 太长就截到句号
    if len(t) > 80:
        cut = max(t.rfind(c, 0, 80) for c in "。！？!?~…")
        t = t[:cut + 1] if cut > 20 else t[:80]
    return t.strip()


# ───────────────────────── 幻觉检测 ─────────────────────────

# 回复里出现这些，说明模型在编造具体作品/内容
_QUOTED_RE = re.compile(r"[《【「『]([^》】」』]{1,30})[》】」』]")


def looks_hallucinated(reply, source_text):
    """粗检：回复里的《书名号》内容是否真在观察/窗口信息里出现过。

    只查书名号/方括号里提到的专有名词，避免误伤普通用词。
    source_text: 发给模型的 user 内容（含窗口标题与屏幕观察）。
    返回 (是否可疑, 可疑词列表)。
    """
    if not reply:
        return False, []
    src = (source_text or "").lower()
    bad = []
    for m in _QUOTED_RE.finditer(reply):
        word = (m.group(1) or "").strip()
        if not word or len(word) < 2:
            continue
        # 常见非专有名词白名单（不该被当成幻觉）
        if word in ("已省略", "无", "不确定", "参考文字", "屏幕观察", "前台窗口"):
            continue
        if word.lower() not in src:
            bad.append(word)
    return bool(bad), bad


def strip_hallucinated(reply, bad_words):
    """把回复里的可疑书名号内容换成中性表述，避免说出不存在的作品名。"""
    out = reply or ""
    for w in bad_words:
        for lq, rq in (("《", "》"), ("【", "】"), ("「", "」"), ("『", "』")):
            out = out.replace(lq + w + rq, "这个")
    return out.strip()


# ───────────────────────── 调用模型 ─────────────────────────

def call_chat(base_url, api_key, model, system, user, timeout=60,
              max_tokens=300, temperature=0.9, top_p=0.95, messages=None):
    """调用模型（OpenAI 兼容），返回 (text, err)。同步阻塞，调用方放线程里。

    messages 传入时直接作为请求体（用于带 image_url 的截图观察），
    否则用 system/user 组装两条消息。
    """
    try:
        import requests
    except Exception as ex:
        return "", "requests 不可用: %s" % ex
    url = (base_url or "").rstrip("/") + "/chat/completions"
    if messages:
        msgs = messages
    else:
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    payload = {
        "model": model,
        "messages": msgs,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": top_p,
    }
    try:
        r = requests.post(url,
                          headers={"Authorization": "Bearer " + (api_key or ""),
                                   "Content-Type": "application/json"},
                          json=payload, timeout=timeout)
        if r.status_code != 200:
            return "", "HTTP %s" % r.status_code
        d = r.json()
        ch = (d.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        return (msg.get("content") or "").strip(), ""
    except Exception as ex:
        return "", "%s: %s" % (type(ex).__name__, str(ex)[:80])


# ───────────────────────── 状态持久化（每日计数等） ─────────────────────────

class RuntimeState:
    """运行期状态：每日计数、冷却、连续无视次数、最近说过的话。

    持久化到 proactive_state.json（用户数据目录），重启保留计数与最近台词。
    """

    def __init__(self, path):
        self.path = path
        self.day = ""
        self.used = 0
        self.last_fire_ts = 0.0
        self.ignored_streak = 0
        self.interval_mult = 1.0
        self.blocked_today = False
        self.recent = []
        # 上次主动消息发出时，用户最后一次互动的时间戳。
        # 用于判断「上次主动之后主人有没有理我」（whalepal 的未回应静默）。
        self.last_user_act_ts = 0.0
        # 渴望度（revive-companion 的做法）：
        # 每次「考虑开口但没开口」就累加，真的开口后清零。
        # 这让「想念」变成累积的东西，而不是每次独立随机数。
        self.desire = 0.0
        # 采纳统计（cs329z 第18讲的「准确率」）：
        #   shown   真的显示出来的条数
        #   clicked 其中被主人点开的条数
        # 用来回答「发了到底有没有用」。按天聚合，跨天清零。
        self.shown = 0
        self.clicked = 0
        # 按类别的无视计数（cs329z：拒绝某类建议后，只对该类静默退避）。
        # 键是类别名（目前只有 "chat"，将来提醒类会有自己的键）。
        # 全局 ignored_streak 保留做兼容，但判断时优先看分项。
        self.ignored_by_kind = {}
        self.unanswered_total_by_kind = {}
        # 已经为哪一次主动（last_fire_ts）记过「被无视」，
        # 避免每次 tick 都重复计数。
        self.ignored_marked_for = 0.0
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                return
            self.day = str(d.get("day") or "")
            self.used = int(d.get("used") or 0)
            self.last_fire_ts = float(d.get("last_fire_ts") or 0.0)
            self.ignored_streak = int(d.get("ignored_streak") or 0)
            self.interval_mult = float(d.get("interval_mult") or 1.0)
            self.blocked_today = bool(d.get("blocked_today", False))
            self.recent = list(d.get("recent") or [])[-10:]
            self.last_user_act_ts = float(d.get("last_user_act_ts") or 0.0)
            self.desire = max(0.0, min(1.0, float(d.get("desire") or 0.0)))
            self.shown = max(0, int(d.get("shown") or 0))
            self.clicked = max(0, int(d.get("clicked") or 0))
            _ibk = d.get("ignored_by_kind")
            if isinstance(_ibk, dict):
                self.ignored_by_kind = {
                    str(k): max(0, int(v or 0)) for k, v in _ibk.items()
                    if str(k)
                }
            self.ignored_marked_for = float(d.get("ignored_marked_for") or 0.0)
        except Exception:
            pass
        try:
            _ut = d.get("unanswered_total_by_kind")
            if isinstance(_ut, dict):
                self.unanswered_total_by_kind = {
                    str(k): int(v) for k, v in _ut.items()
                    if isinstance(v, (int, float))}
            else:
                self.unanswered_total_by_kind = {}
        except Exception:
            self.unanswered_total_by_kind = {}

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({
                    "day": self.day, "used": self.used,
                    "last_fire_ts": self.last_fire_ts,
                    "ignored_streak": self.ignored_streak,
                    "interval_mult": self.interval_mult,
                    "blocked_today": self.blocked_today,
                    "recent": self.recent[-10:],
                    "last_user_act_ts": self.last_user_act_ts,
                    "desire": round(self.desire, 4),
                    "shown": self.shown,
                    "clicked": self.clicked,
                    "ignored_by_kind": dict(self.ignored_by_kind),
                    "ignored_marked_for": self.ignored_marked_for,
                    "unanswered_total_by_kind": dict(
                        getattr(self, "unanswered_total_by_kind", {}) or {}),
                }, f, ensure_ascii=False)
        except Exception:
            pass

    def roll_day(self):
        """跨天重置。"""
        today = datetime.date.today().isoformat()
        if self.day != today:
            self.day = today
            self.used = 0
            self.blocked_today = False
            self.ignored_streak = 0
            self.interval_mult = 1.0
            self.ignored_by_kind = {}
            # 采纳统计按天清零（要看「今天发了有没有用」）
            self.shown = 0
            self.clicked = 0
            self.save()

    # ---------- 采纳统计（准确率）----------
    #
    # cs329z 第18讲：主动式 Agent 要看「准确率」——
    # 发出的主动打扰中有多少比例真正被用户采纳。
    #
    # 我们已有的信号：
    #   _on_proactive_clicked()  用户点开气泡 → 采纳
    #   没点没回                  → 忽略
    #
    # 这里只做计数，不改任何决策逻辑（后续可以让它驱动调参）。

    def mark_shown(self):
        """一条主动消息真的显示出来了。"""
        self.shown += 1
        self.save()

    def mark_adopted(self):
        """主人点开了这条主动消息（采纳）。"""
        self.clicked += 1
        self.save()

    def adopt_rate(self):
        """采纳率（0~1）。今天还没发过返回 0.0。"""
        try:
            if self.shown <= 0:
                return 0.0
            return max(0.0, min(1.0, float(self.clicked) / float(self.shown)))
        except Exception:
            return 0.0

    def stats_line(self):
        """一行摘要，给设置页/日志显示。"""
        if self.shown <= 0:
            return "今天还没主动说过话"
        return "今天说了 %d 次，你点开 %d 次（%.0f%%）" % (
            self.shown, self.clicked, self.adopt_rate() * 100)

    def mark_fire(self, line):
        self.last_fire_ts = time.time()
        self.used += 1
        # 记录「这条主动消息发出时，最后一次用户互动是什么时候」。
        # 用来判断「上次主动之后主人有没有理我」——
        # whalepal 的做法：未回应就保持安静，直到主人先互动。
        self.last_user_act_ts = self._last_user_act()
        # 真的开口了 → 渴望度清零（revive-companion：发送 → 概率重置）
        self.desire = 0.0
        if line:
            self.recent.append(line)
            self.recent = self.recent[-10:]
        self.save()

    # ---------- 渴望度（revive-companion）----------
    #
    # 核心：每次「考虑了但没开口」就累加，开口后清零。
    # 这让「想念」变成累积的东西，而不是每次独立随机数。
    #
    # revive-companion 的原话：
    #   「如果没命中，概率会增长：错过 → 概率 +8%，发送 → 重置」
    #   一晚上的曲线 00:00 7% → 07:00 95%（好想发消息啊！）
    #
    # 我们的实现更保守：每次 +0.08，上限 1.0，且**只在「考虑过但放弃」时加**。
    # 门控拦掉的情况（不在时间段/在忙/未回应）不加 —— 那些不是「想发没发」，
    # 而是「根本没到考虑这一步」。

    DESIRE_STEP = 0.08          # 每次「考虑但放弃」累加多少
    DESIRE_CAP = 1.0            # 上限

    def bump_desire(self, step=None):
        """累加渴望度（考虑了但没开口时调用）。"""
        try:
            s = self.DESIRE_STEP if step is None else float(step)
            self.desire = min(self.DESIRE_CAP, max(0.0, self.desire + s))
            self.save()
        except Exception:
            pass

    def reset_desire(self):
        """清零渴望度（真的开口后调用）。"""
        self.desire = 0.0
        self.save()

    def effective_fire_prob(self, base_prob):
        """把基础掷骰概率和渴望度合成最终概率。

        基础概率 p 是「这次想不想说」，渴望度是「憋了多久」。
        两者取较大值而不是相乘 —— 相乘会让长久的想念反而更不容易开口。

        desire=0    → 用 base_prob
        desire=0.5  → max(base_prob, 0.5)
        desire=1.0  → 1.0（憋到极限必说）
        """
        try:
            b = max(0.0, min(1.0, float(base_prob)))
            d = max(0.0, min(1.0, float(self.desire or 0.0)))
            return max(b, d)
        except Exception:
            return 0.0

    def _last_user_act(self):
        """最近一次用户互动的时间戳（点她/拖她/发消息都算）。

        没有可用信号时返回当前时间（等价于「刚刚有互动」，
        避免因为取不到值而永久静默）。
        """
        try:
            import proactive as _P
            idle = float(_P.input_idle_seconds() or 0)
            return time.time() - max(0.0, idle)
        except Exception:
            return time.time()

    def awaiting_reply(self, max_unanswered=None):
        """上次主动之后主人一直没互动 → True（完全静默）。

        判定用「互动时间是否晚于主动时间」：只要用户在那之后有任何
        动作（点她 / 拖她 / 发消息），mark_clicked() 会把时间戳更新到
        主动时间之后，本方法立刻转 False。

        max_unanswered（P0-1）：
          连续被无视达到这个次数后，不再完全静默 —— 返回 False，
          由调用方按降频方式继续（见 reply_penalty）。这样用户去忙
          一天回来，她不会一句都不说，显得像坏了。

        传 None 表示沿用旧行为（无限静默）。
        """
        if not self.last_fire_ts:
            return False
        try:
            act = float(getattr(self, "last_user_act_ts", 0.0) or 0.0)
            if not act:
                return False
            # 严格大于：用户互动时间晚于主动时间 = 已回应
            if act > float(self.last_fire_ts):
                return False
            # 未回应：检查是否已超过上限
            if max_unanswered is not None:
                try:
                    cap = int(max_unanswered)
                except Exception:
                    cap = 0
                if cap > 0 and self.unanswered_total("chat") >= cap:
                    return False        # 忍够了，不再完全静默
            return True
        except Exception:
            return False

    def reply_penalty(self, max_unanswered=None):
        """未回应达到上限后，给掷骰概率乘的降频系数（P0-1）。

        未达上限 → 1.0（不惩罚，正常流程由 awaiting_reply 完全拦住）
        超过上限 → 0.35 / 0.5 / 0.65 分档递减，越被无视越少说话，
                    但不会归零。
        """
        try:
            if max_unanswered is None:
                return 1.0
            cap = int(max_unanswered)
            if cap <= 0:
                return 1.0
            n = self.unanswered_total("chat")
            if n < cap:
                return 1.0
            over = n - cap
            # 0 次超出 → 0.65；1 次 → 0.5；2 次及以上 → 0.35
            return max(0.35, 0.65 - 0.15 * over)
        except Exception:
            return 1.0

    def mark_clicked(self):
        """被点开 → 清零无视计数、缩短间隔。"""
        self.ignored_streak = 0
        self.interval_mult = 1.0
        # 用户有互动了，未回应状态解除（总账也清零）
        self.reset_unanswered()
        self.last_user_act_ts = time.time()
        self.save()

    def mark_ignored(self, kind="chat"):
        """被无视 → 记一次；连续 3 次翻倍并当天停止。

        cs329z 第18讲：「用户拒绝建议后的静默退避能力 —— 当用户刚刚
        拒绝过某类建议后，绝不在五分钟后又换个花样弹出来烦人」。

        关键在「某类」：拒绝喝水提醒不该连带压掉搭话。
        所以计数按 kind 分开存，判定时优先看分项；全局 streak 保留做兼容。
        """
        k = str(kind or "chat")
        cur = int(self.ignored_by_kind.get(k) or 0) + 1
        self.ignored_by_kind[k] = cur
        # P0-1：总账单独累加，不受下面 3 次清零影响
        self.bump_unanswered(k)
        # 全局计数照旧累加（兼容老逻辑）
        self.ignored_streak += 1
        if cur >= 3:
            # 该类连续被无视 3 次 → 拉长间隔 + 今天不再试这一类
            self.interval_mult = min(8.0, self.interval_mult * 2.0)
            self.ignored_by_kind[k] = 0
            self.ignored_streak = 0
            self.blocked_today = True
        self.save()

    def ignored_count(self, kind="chat"):
        """某类被无视的连续次数（会被 mark_ignored 在 3 次后清零）。"""
        try:
            return int(self.ignored_by_kind.get(str(kind or "chat")) or 0)
        except Exception:
            return 0

    def unanswered_total(self, kind="chat"):
        """累计被无视次数（单调递增，只有用户互动才清零）。

        与 ignored_count 的区别：那个会在连续 3 次后清零并 blocked_today，
        是「退避」用的；这个是「忍了多久」的总账，P0-1 的上限判断要用它。
        """
        try:
            d = getattr(self, "unanswered_total_by_kind", None)
            if not isinstance(d, dict):
                return 0
            return int(d.get(str(kind or "chat")) or 0)
        except Exception:
            return 0

    def bump_unanswered(self, kind="chat"):
        """累加「被无视」总账（mark_ignored 内部调用）。"""
        try:
            k = str(kind or "chat")
            d = getattr(self, "unanswered_total_by_kind", None)
            if not isinstance(d, dict):
                d = {}
                self.unanswered_total_by_kind = d
            d[k] = int(d.get(k) or 0) + 1
        except Exception:
            pass

    def reset_unanswered(self, kind=None):
        """用户有互动 → 清零总账（全部或指定类别）。"""
        try:
            if kind is None:
                self.unanswered_total_by_kind = {}
            else:
                d = getattr(self, "unanswered_total_by_kind", None)
                if isinstance(d, dict):
                    d.pop(str(kind), None)
        except Exception:
            pass
