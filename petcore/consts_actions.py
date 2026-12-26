# -*- coding: utf-8 -*-
"""动画链、转向样式、动作表、帧序列与时节特效常量（数据外置至 assets/data/actions.json）。"""
import datetime
import os
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from petcore.consts import SPRITE_DIR
from petcore.data_loader import load_json as _load_json

_ACT_DATA = _load_json("actions.json")

# ===== 动画链（每只宠物独立运行） =====
ANIM_CROSS_FADE_MS = 150
ACTION_CATEGORY_WEIGHTS = {"idle": 10, "turn": 5, "move": 5}
ACTIONS = _ACT_DATA["ACTIONS"]
TURN_DIRS = {"turn_left": ("left", -1), "turn_right": ("right", 1),
             "turn_up": ("up", None), "turn_down": ("down", None)}

# 转向样式
TURN_STYLE = _ACT_DATA["TURN_STYLE"]
TURN_STRENGTH_CHOICES = (("弱", 0.55), ("中", 0.80), ("强", 1.00))
TURN_STRENGTH_DEFAULT = 1.00

# 动作风格权重系数
ACTION_STYLE = _ACT_DATA["ACTION_STYLE"]
ACTION_STRENGTH_CHOICES = (("弱", 0.55), ("中", 0.80), ("强", 1.00))
ACTION_STRENGTH_DEFAULT = 1.00

# 翻唱气泡台词
COVER_DONE_LINES = _ACT_DATA["COVER_DONE_LINES"]
COVER_FAIL_LINES = _ACT_DATA["COVER_FAIL_LINES"]
COVER_BUSY_LINES = _ACT_DATA["COVER_BUSY_LINES"]

# 情绪动作映射（保留原 tuple 结构）
MOOD_ACTIONS = tuple(
    (row[0], tuple(row[1]), row[2], row[3])
    for row in _ACT_DATA["MOOD_ACTIONS"]
)
MOOD_COOLDOWN_DEFAULT = 20

# ===== 工作状态联动 =====
WORK_STATES = {k: tuple(v) for k, v in _ACT_DATA["WORK_STATES"].items()}
WORK_STATE_ORDER = ("thinking", "working", "waiting", "success", "error", "idle")
WORK_RESULT_HOLD = 2.2

# ===== 待机分级（tier）=====
ANIMATION_TIERS_DEFAULT = {"small": 0.58, "medium": 0.30, "large": 0.12}
TIER_COOLDOWN = {"small": 0.0, "medium": 24.0, "large": 90.0}
TIER_GLOBAL_GAP = {"small": 0.0, "medium": 12.0, "large": 35.0}
VALID_TIERS = ("small", "medium", "large")
FRAME_CODE_WEIGHT = 0.40

# ===== 久无互动升级 =====
IDLE_BORED_AFTER = 300.0
IDLE_SIT_AFTER = 600.0
IDLE_SLEEP_AFTER = 1200.0
IDLE_BORED_BOOST = 3.0
SLEEP_ZZZ_LINES = ["Zzz…", "呼…呼…", "（睡着了）", "（哼，梦里也在嫌弃你）", "（别走……）"]
IDLE_TIRED_ACTIONS = ("idle_yawn", "idle_rubeye")
IDLE_SIT_ACTIONS = ("idle_lie", "idle_sleep")
IDLE_SLEEP_ACTIONS = ("idle_sleep",)

# ===== 连招 =====
COMBOS = _ACT_DATA["COMBOS"]

# 时段划分：9 档
TIME_SLOTS = [tuple(x) for x in _ACT_DATA["TIME_SLOTS"]]
TIME_SLOT_ALIAS = {k: tuple(v) for k, v in _ACT_DATA["TIME_SLOT_ALIAS"].items()}
VALID_TIME_OF_DAY = tuple([name for _h, name in TIME_SLOTS]) + (
    "morning", "noon", "evening", "night", "any")


def current_time_slot(now=None):
    """返回 9 档之一，如「深夜」「下午」。"""
    h = (now or datetime.datetime.now()).hour
    for start, name in TIME_SLOTS:
        if h >= start:
            return name
    return "凌晨"


def time_matches(tag, now=None):
    """动作的 time_of_day 标签是否命中当前时段（支持 9 档与旧的 4 档）。"""
    if not tag or tag == "any":
        return True
    slot = current_time_slot(now)
    if tag == slot:
        return True
    names = TIME_SLOT_ALIAS.get(tag)
    return bool(names and slot in names)


# ===== 帧序列动画（sprites/anim/<动作名>/0001.png ...） =====
FRAME_ANIM_DIR = os.path.join(SPRITE_DIR, "anim")
FRAME_ANIM_MAX_CACHE = 12
FRAME_ANIM_EXTS = (".png", ".webp")
FRAME_ANIM_FPS_DEFAULT = 12.0
FRAME_FIELDS = ("frames_dir", "fps", "loop", "hold_last", "facing")
VALID_FACING = ("front", "side", "back")
FACING_TO_NAME = {"front": "正面", "side": "侧面", "back": "背面"}


class FrameAnimCache:
    """帧序列缓存：按 (动作名, 高度) 缓存预缩放后的 QPixmap 列表，LRU 淘汰。"""

    def __init__(self, max_items=FRAME_ANIM_MAX_CACHE):
        self.max_items = max(1, int(max_items))
        self._cache = {}
        self._order = []
        self._seq = 0
        self._failed = set()
        self.errors = []

    @staticmethod
    def dir_for(action, spec):
        sub = (spec or {}).get("frames_dir") or action
        return os.path.join(FRAME_ANIM_DIR, sub)

    @staticmethod
    def list_frames(action, spec):
        """列出目录里全部 png，按文件名排序。返回 (paths, error)。"""
        d = FrameAnimCache.dir_for(action, spec)
        if not os.path.isdir(d):
            return [], "帧目录不存在: %s" % d
        try:
            names = [n for n in os.listdir(d)
                     if os.path.splitext(n)[1].lower() in FRAME_ANIM_EXTS]
        except Exception as ex:
            return [], "读取帧目录失败 %s: %s" % (d, ex)
        if not names:
            return [], "帧目录为空（没有 png）: %s" % d
        names.sort()
        return [os.path.join(d, n) for n in names], None

    def get(self, action, spec, height):
        """返回预缩放到 height 的帧列表；失败返回 (None, error)。"""
        key = (action, int(height))
        if key in self._failed:
            return None, self._last_error.get(key, "此前加载失败")
        item = self._cache.get(key)
        if item is not None:
            self._touch(key)
            return item["frames"], None
        frames, err = self._load(action, spec, int(height))
        if err:
            self._failed.add(key)
            self._last_error = getattr(self, "_last_error", {})
            self._last_error[key] = err
            self.errors.append(err)
            return None, err
        total = sum(p.width() * p.height() * 4 for p in frames)
        self._cache[key] = {"frames": frames, "bytes": total}
        self._order.append(key)
        self._evict()
        return frames, None

    def _load(self, action, spec, height):
        paths, err = self.list_frames(action, spec)
        if err:
            return None, err
        frames = []
        sizes = set()
        for path in paths:
            pix = QPixmap(path)
            if pix.isNull():
                return None, "帧图片无法读取: %s" % path
            sizes.add((pix.width(), pix.height()))
            frames.append(pix)
        if len(sizes) > 1:
            w0, h0 = frames[0].width(), frames[0].height()
            fixed = []
            for pix in frames:
                if (pix.width(), pix.height()) != (w0, h0):
                    fixed.append(pix.scaled(w0, h0, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
                else:
                    fixed.append(pix)
            frames = fixed
            msg = ("帧尺寸不一致（%s），已统一到 %dx%d：%s"
                   % (action, w0, h0, FrameAnimCache.dir_for(action, spec)))
            self.errors.append(msg)
        if height > 0:
            scaled = []
            for pix in frames:
                if pix.height() != height:
                    scaled.append(pix.scaledToHeight(height,
                                                     Qt.TransformationMode.SmoothTransformation))
                else:
                    scaled.append(pix)
            frames = scaled
        if not frames:
            return None, "没有可用帧: %s" % action
        return frames, None

    def _touch(self, key):
        if key in self._order:
            self._order.remove(key)
        self._order.append(key)

    def _evict(self):
        while len(self._cache) > self.max_items:
            old = self._order.pop(0)
            self._cache.pop(old, None)

    def stats(self):
        """返回 (动作数, 估算字节数)。"""
        n = len(self._cache)
        total = sum(it["bytes"] for it in self._cache.values())
        return n, total

    def clear(self, action=None):
        if action is None:
            self._cache.clear()
            self._order.clear()
            self._failed.clear()
            return
        for key in list(self._cache):
            if key[0] == action:
                self._cache.pop(key, None)
                if key in self._order:
                    self._order.remove(key)
        for key in list(self._failed):
            if key[0] == action:
                self._failed.discard(key)


_FRAME_CACHE = FrameAnimCache()


def action_spec(action):
    """动作配置：优先 ACTIONS（动画链），其次 CLICK_RESPONSES（点击回应等临时动作）。"""
    spec = ACTIONS.get(action)
    if spec:
        return spec
    return CLICK_RESPONSES.get(action)


def frame_anim_spec(action):
    """取动作的帧动画配置；没有 frames_dir 且目录不存在则返回 None。"""
    spec = action_spec(action)
    if not spec:
        return None
    if spec.get("frames_dir"):
        return spec
    if os.path.isdir(os.path.join(FRAME_ANIM_DIR, action)):
        return spec
    return None


def action_has_frames(action):
    """这个动作是否应该走帧序列（已声明或目录存在）。"""
    return frame_anim_spec(action) is not None


# 单击回应 / 动作标签 / 时节特效
CLICK_RESPONSES = _ACT_DATA["CLICK_RESPONSES"]
SQUASH_CURVE = {"freq": 3.0, "amp_x": 0.14, "amp_y": 0.12, "gain": 1.0, "decay": 2.2}
SQUASH_UNITS = 1.0
ACTION_LABELS = _ACT_DATA["ACTION_LABELS"]
ACTION_CATEGORY_LABELS = _ACT_DATA["ACTION_CATEGORY_LABELS"]
SEASONAL_EFFECTS = {
    k: (dict(v, trigger=tuple(v["trigger"]))
        if isinstance(v.get("trigger"), list) else dict(v))
    for k, v in _ACT_DATA["SEASONAL_EFFECTS"].items()
}
SEASONAL_ACTIONS = _ACT_DATA["SEASONAL_ACTIONS"]
SEASONAL_DEFAULT_ON = True
SEASONAL_AUTO_COOLDOWN = 1800
PARTICLE_MAX = 220
SEASONAL_ASSETS = {}

BALANCE_URL = "https://api.deepseek.com/user/balance"
BALANCE_URL_ZHIPU = "https://open.bigmodel.cn/api/biz/account/query-customer-account-report"
BALANCE_PROVIDERS = (
    ("deepseek", "DeepSeek"),
    ("zhipu", "智谱 GLM"),
)
