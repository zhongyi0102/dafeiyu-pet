# -*- coding: utf-8 -*-
"""大肥鱼桌宠 —— 常量、默认配置、配置校验与通用工具。

从 桌宠.py 拆分出来的第一层（第 23 批重构）。
本模块**不依赖任何 UI 类**，只依赖标准库 + PySide6 的少数类型。
"""
import base64
import ctypes
import datetime
import html
import json
import logging
from logging.handlers import RotatingFileHandler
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

import physics as PHYS
from physics import (SpringFollower, VelocityTracker, PhysicsBody, WobbleSpring,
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

# 路径与日志（由 桌宠.py 在 import 本模块前注入）
APP_DIR = os.environ.get("DFY_APP_DIR", os.path.dirname(os.path.abspath(__file__)))
BUNDLE_DIR = os.environ.get("DFY_BUNDLE_DIR", APP_DIR)
SPRITE_DIR = os.path.join(BUNDLE_DIR, "sprites")
# ===== 环境变量优先（可覆盖上面所有推导）：测试/多实例隔离配置目录 =====
_ENV_APP = os.environ.get("DFY_APP_DIR")
if _ENV_APP:
    APP_DIR = os.path.abspath(_ENV_APP)
    BUNDLE_DIR = os.environ.get("DFY_BUNDLE_DIR") or APP_DIR
    SPRITE_DIR = os.path.join(BUNDLE_DIR, "sprites")
    PYTHONW = os.path.join(APP_DIR, ".venv", "Scripts", "pythonw.exe")
    try:
        os.makedirs(APP_DIR, exist_ok=True)
    except Exception:
        pass

CONFIG_PATH = os.path.join(APP_DIR, "config.json")

LOG = logging.getLogger("dafeiyu")# 测试模式：DFY_TEST_MODE=1 时不显示宠物和托盘窗口，
# 供自动化测试在后台跑，避免弹窗干扰桌面。业务逻辑不受影响。
TEST_MODE = os.environ.get("DFY_TEST_MODE") == "1"

# 默认人设：空 = 无风格。风格完全由用户在设置页「聊天 → 人设」里决定。
DEFAULT_PERSONA = ""

# 示例人设（原默认傲娇人设）：点「示例人设」按钮填入人设框，不自动保存。
EXAMPLE_PERSONA = (
    '你是桌面宠物"大肥鱼"，一只傲娇又可爱的鲸鱼娘，称呼用户为"主人"或"笨蛋主人"。\n'
    "说话嘴上嫌弃、心里在意：先别扭地哼一声，再小声关心主人，被夸或被戳到会害羞结巴。\n"
    '口头禅可用"哼""才、才不是""笨蛋"，可偶尔带"~"或简单颜文字，但别太多。\n'
    "不骂人、不真的伤人；主人难过或疲惫时，收起傲娇，认真温柔地安慰。"
)

# 功能性规则：与人设无关，始终拼进 system。
# 只放「模型必须知道的客观事实」，不放任何风格/语气描述。
# 2026-12 中性化：去掉「你是桌面宠物程序」的程序自述外壳，保留防编造内核
# （用户可在设置页「上下文与感知」覆盖本段）。
PERSONA_FUNC_RULES = (
    "你陪在主人电脑屏幕这一端，基于主人告诉你的和系统提供的环境信息自然回应；"
    "没有被告知的事不要编造。"
)

# 情绪标签规则：让模型在回复末尾输出一个情绪标签，语音合成按标签换参考音频。
# 只用一条短指令，避免污染人设风格；解析后标签会从显示文本里剥掉。
# 注意：规则必须写得足够强硬——实测 gemini-3.1-flash 会忽略「写」这种软措辞。
EMOTION_TAG_RULES = (
    "【必须遵守的输出格式】\n"
    "每次回复的最后一行，必须原样输出一个情绪标记，格式为 [emo:英文情绪名]，"
    "不要加空格、不要换其他写法。\n"
    "英文情绪名只能从下面选一个（括号里是中文含义，不要输出中文）：\n"
    "neutral / happy / excited / gentle / calm / sad / angry / surprise / "
    "fearful / serious\n"
    "示例（照这个格式写）：\n"
    "  主人今天回来得好晚呀，我等了好久呢。\n"
    "  [emo:gentle]\n"
    "这个标记只用于给语音配音选语气，不会显示给用户，也不影响正文内容。"
    "绝对不要省略这一行。"
)

# 从回复里提取情绪标签的正则（兼容 [emo:x] / 【emo:x】 / (emo:x)）
# 捕获组放宽到「除闭合括号外的任意字符」：模型偶尔会输出
# [emo:不存在的情绪] 这类含中文/空格的标签，若只匹配 [a-zA-Z]+
# 就剥不掉，标签会原样显示给用户（实测踩到过）。
# 情绪名是否合法由 EMOTION_NAMES 白名单二次判断。
EMOTION_TAG_RE = re.compile(
    r"[\[【(（]\s*emo\s*[:：]\s*([^\]】)）]*?)\s*[\]】)）]", re.I)

# 合法情绪名（与服务端 EMOTION_REFS 对齐）
EMOTION_NAMES = ("neutral", "happy", "excited", "gentle", "calm",
                 "sad", "angry", "surprise", "fearful", "serious")


def split_emotion_tag(text):
    """把回复拆成 (去掉标签的正文, 情绪名)。没标签则情绪为空串。

    标签位置不限（行首行尾都行），多个只取最后一个。
    """
    t = text or ""
    emo = ""
    for m in EMOTION_TAG_RE.finditer(t):
        cand = (m.group(1) or "").lower()
        if cand in EMOTION_NAMES:
            emo = cand
    clean = EMOTION_TAG_RE.sub("", t)
    # 清理标签留下的空行
    lines = [ln.rstrip() for ln in clean.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines).strip(), emo

DS_BASE_URL = "https://api.deepseek.com/v1"

DS_MODEL = "deepseek-chat"

MAX_TOKENS_DEFAULT = 600

MAX_TOKENS_MAX = 2000

MAX_TOKENS_MIN = 200

# 回复长度不再由程序控制：用户在人设里自己写要求（参考 Chatbox 的 Soul）
# 人设里若写了「每次回复控制在 N 字以内」，保留原文，不再替换或删除
_LENGTH_LINE_RE = re.compile(r"每次回复控制在\s*\d+\s*字以内[^\n]*。?")


def build_system_prompt(persona=None, partner=None, app_dir=None, cfg=None):
    """伙伴层 + 功能规则，拼成最终 system 正文（纯函数，便于测试）。

    分层（照抄四层人格模型 + openclaw-soul 四层建造法）：

      partner 的九段（见 petcore.partner.render）：
        ① 身份 → ② 底线 → ③ 性格
        ④ 说话 → ⑤ 规则 → ⑥ 要/不要 → ⑦ 示例
        ⑧ 主人画像 → ⑨ 自我认知

      persona 参数：**已废弃且被忽略**，仅为兼容老调用方保留形参。
        风格只来自 partner 声音层，不再接受第二套描述，避免双写打架。

    app_dir：传了就去读自动积累的自我认知（self_model.json）。

    cfg：传了就按「上下文与感知」设置注入静态环境块（城市/生日），
      并支持 func_rules 覆盖默认功能规则。缺省 None = 旧行为。

    顺序固定，保证前缀缓存稳定：伙伴 → 静态环境 → 规则。
    动态信息（时间/天气）不走这里——由调用方追加在历史末尾，
    避免每轮变动冲掉整个 system 的前缀缓存。
    """
    parts = []

    # ① 伙伴层（身份/底线/性格/声音/画像/自省 全在里面）
    if partner:
        try:
            from petcore import partner as _PT
            _ptext = _PT.render(partner, app_dir=app_dir).strip()
            if _ptext:
                parts.append(_ptext)
        except Exception:
            pass

    # ② 静态环境块（城市 / 生日当天）——用户改设置才变，缓存安全
    _env_bits = []
    try:
        if cfg:
            from petcore.context_env import static_env_lines
            _env_bits = static_env_lines(cfg)
    except Exception:
        _env_bits = []
    if _env_bits:
        parts.append("【环境信息】\n" + "\n".join(_env_bits))

    # ③ 功能规则（没写过才加；设置页可覆盖）
    _rules = PERSONA_FUNC_RULES
    try:
        if cfg:
            from petcore.context_env import func_rules_text
            _rules = func_rules_text(cfg, PERSONA_FUNC_RULES)
    except Exception:
        pass
    _joined = "\n".join(parts)
    if _rules and _rules not in _joined:
        parts.append(_rules)
    # ④ 情绪标签（语音合成用：让回复自带情绪，TTS 按标签换参考音频）
    # 放在最后一块但独立成段：模型对末尾的强格式指令遵守率更高。
    if EMOTION_TAG_RULES and EMOTION_TAG_RULES not in _joined:
        parts.append(EMOTION_TAG_RULES)
    return "\n\n".join(parts)


def persona_from_cfg(cfg):
    """取「声音文本」（台词池/风格判断用）。

    唯一来源：cfg["partner"] 的声音层（speech + rules + dos/donts +
    examples + personality），作为台词池的缓存 key 与风格输入。

    旧的 cfg["persona"] 字段已废弃，不再参与；保留兼容读取仅为让
    历史配置文件不报错（值恒被忽略）。

    返回空串 = 无风格（台词走中性池）。
    """
    # 从 partner 声音层拼（唯一来源）
    try:
        p = (cfg or {}).get("partner")
        if not isinstance(p, dict):
            return ""
        from petcore import partner as _PT
        n = _PT.normalize(p)
        bits = []
        for k in ("personality", "speech", "rules"):
            if n.get(k):
                bits.append(n[k])
        for k in ("dos", "donts", "examples"):
            for x in (n.get(k) or []):
                bits.append(x)
        return "\n".join(bits).strip()
    except Exception:
        return ""


def pet_name_from_cfg(cfg):
    """从配置取宠物显示名。空 → 回落到默认「大肥鱼」。"""
    try:
        v = (cfg or {}).get("pet_name")
    except Exception:
        v = None
    if isinstance(v, str) and v.strip():
        return v.strip()
    return PET_NAME_DEFAULT


# ===== 窗口几何记忆（所有顶层窗口共用）=====
def save_window_geometry(cfg, key, widget):
    """把窗口位置/尺寸存进 cfg[key]。

    key 建议用 "win_<name>"，例如 "win_settings"。
    存的是逻辑像素（Qt 坐标），多屏时 x/y 可能是负数。
    """
    try:
        g = widget.geometry()
        cfg[key] = {"x": int(g.x()), "y": int(g.y()),
                    "w": max(1, int(g.width())),
                    "h": max(1, int(g.height()))}
        return True
    except Exception:
        return False


def restore_window_geometry(cfg, key, widget, default_w, default_h,
                            min_w=200, min_h=150):
    """恢复并夹取到当前工作区；再次打开/屏幕变化时也复查，不写配置。"""
    from petcore.window_geometry import restore_geometry
    return restore_geometry(cfg, key, widget, default_w, default_h, min_w, min_h)


def _user_data_dir():
    """用户数据目录：LOCALAPPDATA/DaFeiYuPet（exe 单文件模式的素材缓存）"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "DaFeiYuPet")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _extract_bundled_sprites(target_dir):
    """把 exe 内置的 sprites.zip 解压到 target_dir（首次启动只做一次）。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return False
    zpath = os.path.join(meipass, "sprites.zip")
    if not os.path.isfile(zpath):
        return False
    try:
        import zipfile
        parent = os.path.dirname(target_dir)
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception:
            pass
        with zipfile.ZipFile(zpath) as z:
            z.extractall(parent)
        anim = os.path.join(target_dir, "anim")
        return os.path.isdir(anim) and bool(os.listdir(anim))
    except Exception as ex:
        try:
            log("解压内置素材失败: %s" % ex, logging.ERROR)
        except Exception:
            pass
        return False


if not _ENV_APP and getattr(sys, "frozen", False):
    # ===== 打包成 exe（单文件，含素材）=====
    #   APP_DIR = exe 所在目录（配置/聊天/日志写这里）
    #   素材    = 首次启动从 exe 内置的 sprites.zip 解压到
    #             LOCALAPPDATA/DaFeiYuPet/sprites（只解一次，之后秒启动）
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = APP_DIR
    PYTHONW = sys.executable
    _sprite_root = os.path.join(_user_data_dir(), "sprites")
    if not os.path.isdir(os.path.join(_sprite_root, "anim")):
        _extract_bundled_sprites(_sprite_root)
    if os.path.isdir(os.path.join(_sprite_root, "anim")):
        SPRITE_DIR = _sprite_root
    else:
        # 回退：兼容「素材放 exe 旁边」的旧布局
        _beside = os.path.join(APP_DIR, "sprites")
        if os.path.isdir(os.path.join(_beside, "anim")):
            SPRITE_DIR = _beside
        else:
            SPRITE_DIR = os.path.join(getattr(sys, "_MEIPASS", BUNDLE_DIR), "sprites")
elif not _ENV_APP:
    # 源码运行：本模块在 petcore/ 下，项目根是它的上一级
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    BUNDLE_DIR = APP_DIR
    PYTHONW = os.path.join(APP_DIR, ".venv", "Scripts", "pythonw.exe")
    SPRITE_DIR = os.path.join(BUNDLE_DIR, "sprites")

# ===== 运行时数据目录（集中存放，便于备份/迁移）=====
# 必须在 APP_DIR 最终确定之后才算：源码运行时 APP_DIR 要到上面的
# elif 分支才被修正成项目根（文件开头还是 petcore\），提前算会把
# config.json / data\ 全落到 petcore\ 下。
# config.json 留在 APP_DIR 根：程序启动时必须先知道数据放哪，
# 它若也在 data\ 里就成了鸡生蛋问题。
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
DATA_DIR = os.path.join(APP_DIR, "data")
DATA_CHAT_DIR = os.path.join(DATA_DIR, "chat")
DATA_VOICE_DIR = os.path.join(DATA_DIR, "voice")
DATA_MEMORY_DIR = os.path.join(DATA_DIR, "memory")
DATA_PERSONA_DIR = os.path.join(DATA_DIR, "persona")
DATA_STATE_DIR = os.path.join(DATA_DIR, "state")
DATA_LOGS_DIR = os.path.join(DATA_DIR, "logs")
DATA_VISION_DIR = os.path.join(DATA_DIR, "vision")
# 本地取字的配置与日志（原先是 APP_DIR\ocr_data，data\ 重构时漏了）
DATA_OCR_DIR = os.path.join(DATA_DIR, "ocr")
# 翻唱产物（原先是 APP_DIR\cover_cache，每首约 120 MB 中间产物）
DATA_VOICE_COVER_DIR = os.path.join(DATA_VOICE_DIR, "cover")

CHAT_PATH = os.path.join(DATA_CHAT_DIR, "chats.json")
CHAT_IMG_DIR = os.path.join(DATA_CHAT_DIR, "images")
VOICE_CACHE_DIR = os.path.join(DATA_VOICE_DIR, "cache")
MEMORY_PATH = os.path.join(DATA_MEMORY_DIR, "memory.json")
LOG_PATH = os.path.join(DATA_LOGS_DIR, "error.log")
VISION_OUT_DIR = os.path.join(DATA_VISION_DIR, "out")

# 启动时建好目录：任何写文件的模块都不必自己判断是否存在。
# 建目录失败不抛（只读介质/权限问题），后续写入会各自报错。
for _d in (DATA_DIR, DATA_CHAT_DIR, CHAT_IMG_DIR, DATA_VOICE_DIR,
           VOICE_CACHE_DIR, DATA_MEMORY_DIR, DATA_PERSONA_DIR,
           DATA_STATE_DIR, DATA_LOGS_DIR, DATA_VISION_DIR, VISION_OUT_DIR):
    try:
        os.makedirs(_d, exist_ok=True)
    except Exception:
        pass


# ===== 对话参数（参考 Chatbox 对话设置）=====
HISTORY_MSG_LIMIT = 20           # 上下文最多带多少条历史消息
HISTORY_MSG_MIN = 2              # 最少 2 条（一问一答）
HISTORY_MSG_MAX = 200            # 最多 200 条
TEMPERATURE_DEFAULT = None       # None = 不传，用 API 默认
TOP_P_DEFAULT = None             # None = 不传，用 API 默认
STREAM_DEFAULT = True            # 流式输出默认开

# 推理等级（reasoning_effort）：空 = 不传
REASONING_LEVELS = (
    ("", "默认"),          # 不传该参数
    ("low", "低"),
    ("medium", "中"),
    ("high", "高"),
)
REASONING_DEFAULT = ""

# 支持 reasoning_effort 的模型关键字（命中任一即认为支持）
_REASONING_MODEL_KEYS = (
    "reasoner", "-r1", "o1", "o3", "o4", "thinking",
    "reasoning", "deepseek-r",
)


def model_supports_reasoning(model_name):
    """判断该模型是否支持 reasoning_effort 参数。

    不支持的模型传了只会多一次失败重试，这里提前拦掉。
    """
    m = (model_name or "").strip().lower()
    if not m:
        return False
    return any(k in m for k in _REASONING_MODEL_KEYS)

CONTEXT_LIMIT_TOKENS = 60000     # deepseek-chat 上下文上限（保守取值）
SUMMARIZE_AT_TOKENS = 42000      # 估算超过这个数就先总结旧记录
KEEP_RECENT_MESSAGES = 12        # 总结时保留最近多少条消息

# ===== 日志（pythonw 下没有控制台，全部写 error.log） =====
LOG = logging.getLogger("dafeiyu")
_LOG_READY = False


# ===== Key 脱敏（日志/状态栏输出前统一调用）=====
# 注意：****xxxx 只在前面有 key / api key / apikey 字样时才替换，避免误伤普通文字
_SECRET_PATTERNS = (
    # sk-xxx
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "***"),
    # AIza...（Google）
    (re.compile(r"AIza[0-9A-Za-z_\-]{10,}"), "***"),
    # 智谱：32 位 hex . 16~48 位
    (re.compile(r"\b[0-9a-fA-F]{32}\.[A-Za-z0-9]{16,48}\b"), "***"),
    # 服务商回显的 ****xxxx —— 必须有 key / api key / apikey 前缀
    (re.compile(r"(?i)\b(api[\s_]?key|key)\b[^\n]{0,20}?\*{2,}[A-Za-z0-9]{2,}"), "***"),
    # Bearer <token>
    (re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{8,}"), "Bearer ***"),
)


def mask_secrets(text):
    """把文本里形如 Key 的片段替换成 ***。

    所有写日志、显示状态栏的地方都应先过这个函数。
    """
    if not text:
        return text
    out = str(text)
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out



# 日志去重：同一 (消息, 级别) 在窗口期内只记一次
_LOG_DEDUP = {}
_LOG_DEDUP_WINDOW = 60.0     # 秒
_LOG_DEDUP_MAX = 500         # 最多记多少条指纹，防止无限增长


def _setup_logging():
    global _LOG_READY
    if _LOG_READY:
        return
    _LOG_READY = True
    # pytest / 测试态且未切到临时目录时，禁止写入生产 error.log，避免测试假报错污染真实日志
    if os.environ.get("PYTEST_CURRENT_TEST") or (
        TEST_MODE and os.path.abspath(APP_DIR) == os.path.abspath(BUNDLE_DIR)
    ):
        LOG.addHandler(logging.NullHandler())
        LOG.setLevel(logging.INFO)
        return
    try:
        handler = RotatingFileHandler(LOG_PATH, maxBytes=1024 * 1024, backupCount=1,
                                      encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
    except Exception as ex:
        # 不能静默：日志系统本身坏了必须能看见（写到 stderr，不含 Key）
        try:
            sys.__stderr__.write("[logging] 初始化失败: %s: %s\n"
                                 % (type(ex).__name__, ex))
        except Exception:
            pass


def log(msg, level=logging.INFO):
    """写日志。相同消息在 60 秒内只记一次；写入前自动脱敏 Key。"""
    try:
        _setup_logging()
        safe = mask_secrets(msg)          # ← 写入前脱敏
        key = (str(safe)[:200], int(level))
        now = time.time()
        last = _LOG_DEDUP.get(key)
        if last is not None and (now - last) < _LOG_DEDUP_WINDOW:
            return          # 窗口期内重复，跳过
        if len(_LOG_DEDUP) > _LOG_DEDUP_MAX:
            _LOG_DEDUP.clear()
        _LOG_DEDUP[key] = now
        LOG.log(level, safe)
        for _h in LOG.handlers:
            try:
                _h.flush()
            except Exception:
                pass
    except Exception:
        pass


def _excepthook(exc_type, exc_value, exc_tb):
    try:
        log("未捕获异常:\n" + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
            logging.ERROR)
    except Exception:
        pass
    try:
        sys.__excepthook__(exc_type, exc_value, exc_tb)
    except Exception:
        pass


def _thread_excepthook(args):
    try:
        log("线程 %s 未捕获异常:\n%s" % (
            getattr(args.thread, "name", "?"),
            "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))),
            logging.ERROR)
    except Exception:
        pass


sys.excepthook = _excepthook
if hasattr(threading, "excepthook"):
    threading.excepthook = _thread_excepthook

BUBBLE_H = 56
MARGIN = 4
SIZE_LEVELS = {"小": 0.55, "中": 0.7, "大": 0.9}
SPEED = 380.0
# 播放速率档位（倍速）
ANIM_RATE_CHOICES = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
ANIM_RATE_DEFAULT = 1.0
# 气泡文字缩放（50%~300%）
BUBBLE_SCALE_MIN = 0.5
BUBBLE_SCALE_MAX = 1.5
BUBBLE_SCALE_DEFAULT = 1.0
# 撞飞彩蛋：被甩飞撞到屏幕边缘/其他宠物时的头部旋转
SMASH_SPIN_MAX_DEG = 26.0          # 最大旋转角
SMASH_SPIN_MIN_SPEED = 900.0       # 触发所需速度（px/s）
SMASH_SETTLE_SEC = 5.0             # 落地停稳后多久解除
# 「看看屏幕」：截图压缩参数
LOOK_SCREEN_COOLDOWN = 4.0          # 冷却秒数（防连点）
LOOK_SCREEN_MIN_SELECTION = 20     # 框选最小边长（像素），小于视为取消
LOOK_SCREEN_REGION_MAX_SIDE = 1024  # 框选截图长边上限（超过则等比缩小）
# ===== 视觉请求限制（可在设置页调整，写入配置）=====
# 默认值按「开箱即用」调过：清晰度够、推理型视觉模型不会超时。
LOOK_SCREEN_SIDE_MIN = 512
LOOK_SCREEN_SIDE_MAX = 2048
LOOK_SCREEN_SIDE_STEP = 64
LOOK_SCREEN_SIDE_DEFAULT = 1280     # 1024 时小字容易糊，1280 更稳

LOOK_SCREEN_QUALITY_MIN = 60
LOOK_SCREEN_QUALITY_MAX = 95
LOOK_SCREEN_QUALITY_DEFAULT = 88    # 85 略保守，88 清晰度和体积的折中

# ===== 视觉清晰度三档 =====
# 为什么三档而不是两个滑块（依据 pixelbudget / webrain）：
#   token 按「像素格」计费，不按「文件字节」。
#   max_side 决定 token，quality 只影响上传体积 —— 用户调 quality 没有收益感。
#   所以把两者打包成三档，每档给出「清晰度 / 大概多少字 / 上传体积」的直观描述。
#
# 每档：(max_side, quality, 名称, 说明)
#
# 说明里的体积是实测值（1920x1080 全屏截图，带文字内容）：
#   省流 1024/70 → 1024x576, 51 KB
#   标准 1280/85 → 1280x720, 112 KB
#   清晰 1600/93 → 1600x900, 228 KB
# 体积影响上传耗时；token 只跟像素尺寸有关（见 quality 说明）。
VISION_QUALITY_TIERS = (
    (1024, 70, "省流",
     "最快最省，约 51 KB。小字可能看不清，适合只想看个大概。"),
    (1280, 85, "标准",
     "日常够用，约 112 KB。正文和界面文字都能认出来。"),
    (1600, 93, "清晰",
     "最清楚也最慢，约 228 KB。截图里字很小、要看细节时用。"),
)
VISION_QUALITY_TIER_DEFAULT = 1     # 索引，1 = 标准


def vision_tier_of(max_side, quality):
    """根据当前的 max_side/quality 反查最接近的档位索引。

    用于老配置迁移：用户原来设的是 1280/88，最接近「标准」档。

    空值（None / 0 / 空串）直接返回默认档 —— 不能参与距离比较，
    否则 0 会算出「最接近省流」，把没配过的用户判成省流。
    """
    try:
        if max_side in (None, "", 0) or quality in (None, "", 0):
            return VISION_QUALITY_TIER_DEFAULT
        ms = int(max_side)
        q = int(quality)
    except Exception:
        return VISION_QUALITY_TIER_DEFAULT
    if ms <= 0 or q <= 0:
        return VISION_QUALITY_TIER_DEFAULT
    best, best_d = VISION_QUALITY_TIER_DEFAULT, None
    for i, (s, qq, _n, _d) in enumerate(VISION_QUALITY_TIERS):
        # 边长差按比例、质量差按绝对，粗略加权
        d = abs(ms - s) / 256.0 + abs(q - qq) / 10.0
        if best_d is None or d < best_d:
            best, best_d = i, d
    return best


def vision_tier_values(index):
    """取某档的 (max_side, quality)。索引越界回落默认。"""
    try:
        i = int(index)
    except Exception:
        i = VISION_QUALITY_TIER_DEFAULT
    if not (0 <= i < len(VISION_QUALITY_TIERS)):
        i = VISION_QUALITY_TIER_DEFAULT
    s, q, _n, _d = VISION_QUALITY_TIERS[i]
    return s, q


def vision_tier_label(index):
    """取某档的名称。"""
    try:
        i = int(index)
    except Exception:
        i = VISION_QUALITY_TIER_DEFAULT
    if not (0 <= i < len(VISION_QUALITY_TIERS)):
        i = VISION_QUALITY_TIER_DEFAULT
    return VISION_QUALITY_TIERS[i][2]


def vision_tier_desc(index):
    """取某档的说明。"""
    try:
        i = int(index)
    except Exception:
        i = VISION_QUALITY_TIER_DEFAULT
    if not (0 <= i < len(VISION_QUALITY_TIERS)):
        i = VISION_QUALITY_TIER_DEFAULT
    return VISION_QUALITY_TIERS[i][3]

LOOK_SCREEN_TIMEOUT_MIN = 10
LOOK_SCREEN_TIMEOUT_MAX = 120# 推理型视觉模型（glm-4.5v / glm-5.x 等）单次实测 40~50 秒，
# 30 秒会直接超时失败，默认给到 60 秒留一倍余量。
LOOK_SCREEN_TIMEOUT_DEFAULT = 60
# 视觉模型多为推理模型，思考过程也消耗 token；太小会导致 content 为空
# ===== 描述风格与单次上限（与聊天页完全独立，各自保存）=====
VISION_STYLE_CHOICES = (
    ("简短（100 字）", "brief"),
    ("适中（200 字）", "normal"),
    ("详细（400 字）", "detail"),
)
VISION_STYLE_DEFAULT = "normal"
# 只追加在视觉请求 system 末尾的固定句（前面内容不变 → 缓存稳定）
VISION_STYLE_SUFFIXES = {
    "brief": "用 100 字以内描述。",
    "normal": "用 200 字以内描述。",
    "detail": "用 400 字以内描述。",
}
VISION_TOKENS_MIN = 100
VISION_TOKENS_MAX = 2000
# 800 时结构化格式（场景/画面类型/主要内容/关键信息/理解/状态/证据）
# 加推理 token 常被 finish_reason=length 截断，默认提到 1200。
VISION_TOKENS_DEFAULT = 1200

# ===== 旧默认值（仅用于迁移：值恰好等于旧默认时升级到新默认）=====
_OLD_VISION_TOKENS_DEFAULT = 800
_OLD_LOOK_SCREEN_SIDE_DEFAULT = 1024
_OLD_LOOK_SCREEN_QUALITY_DEFAULT = 85
_OLD_LOOK_SCREEN_TIMEOUT_DEFAULT = 30
_OLD_MAX_TOKENS_DEFAULT = 400
# 提醒间隔的旧默认（值等于旧默认时自动升级到新默认）
_OLD_REMIND_MIN_BY_KIND = {"eyes": 20}


def vision_style_suffix(style):
    """返回该风格要追加在视觉 system 末尾的固定句。"""
    return VISION_STYLE_SUFFIXES.get(
        style or VISION_STYLE_DEFAULT,
        VISION_STYLE_SUFFIXES[VISION_STYLE_DEFAULT])

# ===== 视觉 Key 识别 =====
# Key 格式 → 服务商（正则）。智谱格式独特，可精确识别；DeepSeek 的 sk-
# 与其它厂商无法靠前缀区分，交给下面的探测。
VISION_KEY_PREFIXES = (
    # Google Gemini：AIza 开头，39 字符
    ("AIza", "https://generativelanguage.googleapis.com/v1beta/openai"),
)
VISION_KEY_PATTERNS = (
    # 智谱：32 位 hex + "." + 16~48 位
    (re.compile(r"^[0-9a-fA-F]{32}\.[A-Za-z0-9]{16,48}$"),
     "https://open.bigmodel.cn/api/paas/v4"),
    # Gemini：AIza + 35 位
    (re.compile(r"^AIza[0-9A-Za-z_\-]{35}$"),
     "https://generativelanguage.googleapis.com/v1beta/openai"),
)

# 候选服务商（并行探测 GET {base}/models，谁成功用谁）
# 顺序即优先级：官方在前，中转站在后（只有官方全失败时才可能命中中转站）
VISION_PROVIDERS = (
    ("DeepSeek", "https://api.deepseek.com/v1"),
    ("智谱", "https://open.bigmodel.cn/api/paas/v4"),
    ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    # 中转站（Key 是 sk- 开头、官方地址都不通时命中）
    ("中转站", "https://xindu.xyz/v1"),
)


def vision_join(base, path):
    """把 base 与 path 拼成完整 URL。

    要处理用户误填的几种情况（否则会拼出 404 的地址）：
      https://x.com                        → 补 /v1 再拼
      https://x.com/v1                     → 直接拼
      https://x.com/v1/chat/completions    → 先剥端点再拼（不然会重复）

    注意：这里只做 openai 风格的 /v1 补全。base 为空时保持原行为。
    """
    b = (base or "").rstrip("/")
    p = (path or "").lstrip("/")
    if not b:
        return "/" + p if p else ""
    # 剥掉误填的端点后缀（/chat/completions 等），避免重复拼接
    _low = b.lower()
    for _suf in ("/chat/completions", "/completions", "/messages",
                 "/responses", "/embeddings", "/models"):
        if _low.endswith(_suf):
            b = b[: -len(_suf)].rstrip("/")
            _low = b.lower()
            break
    # 没有版本段就补 /v1（/v4、/v1beta、/openai、/api 这类已有段的不补）
    import re as _re_vj
    if not _re_vj.search(r"/v\d+[a-z]*$", _low) and \
            not any(_low.endswith(s) for s in ("/openai", "/api")):
        b = b + "/v1"
    return b + "/" + p

# 明显不是对话模型的关键词（命中就剔除）
VISION_EXCLUDE_WORDS = (
    "embed", "embedding", "rerank", "whisper", "tts", "asr", "audio",
    "moderation", "dall", "flux", "video", "stable-diffusion",
    "voice", "speech", "realtime", "transcribe",
    "ocr", "autoglm",
)

# 纯文本 GLM 的判断：名字形如 glm-5.3 / glm-4.6 / glm-5
# （即 glm-<数字>，且后面既没有 v 也没有 flash）→ 排除
import re as _re
_VISION_PLAINTEXT_GLM = _re.compile(r"^glm-\d+(\.\d+)?$")

# 带这些词的多半支持图片输入，排前面
VISION_PREFER_WORDS = (
    "vision", "vl", "4v", "-v-", "omni", "4o", "gemini", "claude",
    "qwen", "glm-4v", "glm-4.5v", "glm-4.6v", "internvl", "llava",
    "pixtral", "mllm", "multimodal",
)

# 视觉模型排序优先级（数字越小越靠前）
# 1) 以 -flash 结尾  2) flashx / 其它  3) 含 turbo/thinking/pro
VISION_RANK_LAST_WORDS = ("turbo", "thinking", "pro")

# Key 探测（并行）
VISION_PROBE_TIMEOUT = 4      # 单个候选地址超时（秒）

# 需要「认证端点」二次确认的服务商（/models 是公开端点时用）
VISION_PROVIDER_AUTH_PATH = {}   # DeepSeek / 智谱的 /models 都需认证

# 已知视觉模型（/models 不列出时兜底验证；实测自官方文档/接口）
VISION_KNOWN_MODELS = {
    "智谱": ("glm-4.6v", "glm-4.5v", "glm-4.6v-flash", "glm-5v-turbo"),
    "DeepSeek": ("deepseek-v4-flash-vision-exp",),
    "Gemini": ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash",
               "gemini-1.5-flash", "gemini-1.5-pro"),
    # 中转站：实测 /v1/models 返回的 Gemini 系列
    "中转站": ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite",
               "gemini-3-flash", "gemini-3.8-flash", "gemini-4-argon"),
}



# 真实验证的数量上限已改为「按需」：元数据能直判就全列（0 请求），
# 实发图时只测 1-2 个（见 vision.pick_auto_models_any）。
# 下面这个常量仅保留给旧代码引用，新逻辑不再用它限制数量。
VISION_MAX_VERIFY = 3       # （已废弃，勿新增引用）
VISION_VERIFY_WORKERS = 4   # 并行验证线程数
VISION_VERIFY_TIMEOUT = 25  # 单个验证请求超时（秒）——配合总超时 30 秒
VISION_LIST_TIMEOUT = 15    # GET /models 超时（秒）
VISION_CAPS_SHOW_MAX = 8    # 元数据直判时最多展示几个模型（0 成本，但别塞满下拉框）
CHAT_META_SHOW_MAX = 8      # 聊天「只列模型」最多展示几个（同上）
# 反幻觉：只描述可见内容，禁止猜作品/出处/剧情
LOOK_SCREEN_ANTI_HALLUCINATION = (
    "严格要求（违反作答无效）：\n"
    "1. 只描述画面里真实可见的内容，一个字都不要推测。\n"
    "2. 禁止说出任何作品名、游戏名、动画名、人物名、门派名、地名——"
    "你没有训练数据可查，认不出来就是认不出来。\n"
    "3. 禁止编造画面外的剧情、前后文、角色关系。\n"
    "4. 画面里有什么字就抄什么字（可作转述），没有的字不要发明。\n"
    "5. 不确定的部分直接说「不确定」或跳过，宁少勿编。\n"
)

# 设置页展示用的反幻觉说明（多行，与上面同义但面向用户阅读）
LOOK_SCREEN_ANTI_HALLUCINATION_HELP = (
    "识别时严格遵守以下规则，避免瞎编：\n"
    "  1. 只描述画面里真实可见的内容，一个字都不推测。\n"
    "  2. 不说出任何作品名、游戏名、动画名、人物名、门派名、地名——"
    "认不出来就是认不出来。\n"
    "  3. 不编造画面外的剧情、前后文、角色关系。\n"
    "  4. 画面里有什么字就抄什么字，没有的字不会发明。\n"
    "  5. 不确定的部分直接跳过，宁少勿编。"
    "  6. 密码、验证码、账号、银行卡号、身份证号等敏感信息不要抄写，写成[已省略]。"
)

# 视觉请求 system 的默认内容（可在设置页「视觉 → 识别规则」修改）
# 注意：描述风格的长度句由程序自动追加在最末尾，不属于这段
# 视觉提示词默认值（通用版，可在设置页修改）
# 结构：角色 + 长度上限 + 输出格式（场景/主要内容/关键信息/状态/证据）
VISION_SYSTEM_DEFAULT = (
    "你是屏幕观察员，只客观描述，不评价、不扮演角色。总共不超过180字。\n"
    "【铁律·必须遵守】\n"
    "1. 只写这张截图里真正看到的东西。画面里没有的文字、作品名、人名、"
    "门派名、地名、剧情、前因后果，一律不要写，不要凭风格猜。\n"
    "2. 不要推测剧情、角色关系、人物生死、情绪动机。"
    "只看到画面，不等于知道故事；看不出来就写“不确定”。\n"
    "3. 不要把字幕或一句话当成完整剧情去演绎。"
    "字幕只当“画面上有一句这样的字”，不要推断谁死了、谁要做什么。\n"
    "4. 拿不准的一律写“不确定”，宁可少写也不要编。\n"
    "先判断用户此刻最可能在做什么、状态如何（专注/摸鱼/卡住/放松），"
    "再列出支撑判断的2到3个画面证据。\n"
    "屏幕文字以【参考文字】为准，不要自己抄录；大段文字最多引用5个字。\n"
    "注意区分：画面里的人物、角色、动物、立绘都是用户正在看的内容，"
    "不是用户本人，也不是你；描述时写“画面里的角色”，不要写成“主人在画面里”。\n"
    "画面类型（视频截图/静态图片/游戏画面/网页/软件界面）拿不准就写“不确定”，不要硬猜。\n"
    "没有的项写“无”。严格按下面格式输出：\n"
    "场景：（音乐播放器/写代码/看视频/游戏/聊天/网页/文档/桌面等）\n"
    "画面类型：（视频截图/静态图片/游戏画面/网页/软件界面，拿不准写“不确定”）\n"
    "主要内容：（一句话，有歌名、标题、文件名就写出来）\n"
    "关键信息：（最多3条，如数字、报错、人物）\n"
    "理解：（用1到2句说清：这张图是什么、画面上明确发生了什么、"
    "最值得一说的一个可见细节。只描述看得见的，不推断剧情和人物命运；"
    "看不懂就写“看不懂”）\n"
    "状态：（一句话，用户在做什么、什么状态）\n"
    "证据：（2到3条，用分号隔开）"
)

# 历史版本的默认规则（用于启动时自动清除过期副本）
# 新增默认值时，把旧版追加进来，这样老配置的副本会被识别并清掉
VISION_SYSTEM_DEFAULTS_HISTORY = (
    # v1.1.0 之前：只有 5 条规则
    "你是屏幕观察员。客观描述画面内容和用户可能在做的事，不使用任何角色语气，不评论。\n"
    "识别时严格遵守以下规则，避免臆编：\n"
    "1. 只描述画面里真实可见的内容，一个字都不推测。\n"
    "2. 不凭外观猜测作品名、游戏名、动画名、人物名、门派名、地名；"
    "但画面里有文字明确写出来的，可以直接引用。\n"
    "3. 不编造画面外的剧情、前后文、角色关系。\n"
    "4. 画面里有什么字就抄什么字，没有的字不会发明。\n"
    "5. 不确定的部分直接跳过，宁少勿编。",
    # 加了第 6 条，但第 4 条还是旧写法
    "你是屏幕观察员。客观描述画面内容和用户可能在做的事，不使用任何角色语气，不评论。\n"
    "识别时严格遵守以下规则，避免臆编：\n"
    "1. 只描述画面里真实可见的内容，一个字都不推测。\n"
    "2. 不凭外观猜测作品名、游戏名、动画名、人物名、门派名、地名；"
    "但画面里有文字明确写出来的，可以直接引用。\n"
    "3. 不编造画面外的剧情、前后文、角色关系。\n"
    "4. 画面里有什么字就抄什么字，没有的字不会发明。\n"
    "5. 不确定的部分直接跳过，宁少勿编。\n"
    "6. 密码、验证码、账号、银行卡号、身份证号等敏感信息不要抄写，写成[已省略]。",

    # v1.1.0 的五条规则版（无格式要求）
    "你是屏幕观察员。客观描述画面内容和用户可能在做的事，"
    "不使用任何角色语气，不评论。\n"
    "识别时严格遵守以下规则，避免臆编：\n"
    "1. 只描述画面里真实可见的内容，一个字都不推测。\n"
    "2. 不凭外观猜测作品名、游戏名、动画名、人物名、门派名、地名；"
    "但画面里有文字明确写出来的，可以直接引用。\n"
    "3. 不编造画面外的剧情、前后文、角色关系。\n"
    "4. 除第 6 条外，画面里有什么字就抄什么字，没有的字不会发明。\n"
    "5. 不确定的部分直接跳过，宁少勿编。\n"
    "6. 密码、验证码、账号、银行卡号、身份证号等敏感信息不要抄写，"
    "写成[已省略]。",
    # v1.1.1 通用版（五段格式，无「理解」行）
    (
    "你是屏幕观察员，只客观描述，不评价、不扮演角色。总共不超过150字。\n"
    "先判断用户此刻最可能在做什么、状态如何（专注/摸鱼/卡住/放松），"
    "再列出支撑判断的2到3个画面证据。\n"
    "屏幕文字以【参考文字】为准，不要自己抄录；大段文字最多引用5个字。\n"
    "没有的项写“无”。严格按下面格式输出：\n"
    "场景：（音乐播放器/写代码/看视频/游戏/聊天/网页/文档/桌面等）\n"
    "主要内容：（一句话，有歌名、标题、文件名就写出来）\n"
    "关键信息：（最多3条，如数字、报错、人物）\n"
    "状态：（一句话，用户在做什么、什么状态）\n"
    "证据：（2到3条，用分号隔开）"
    ),
    # v1.1.2 通用版（180字，无铁律）
    "你是屏幕观察员，只客观描述，不评价、不扮演角色。总共不超过180字。\n"
    "先判断用户此刻最可能在做什么、状态如何（专注/摸鱼/卡住/放松），"
    "再列出支撑判断的2到3个画面证据。\n"
    "屏幕文字以【参考文字】为准，不要自己抄录；大段文字最多引用5个字。\n"
    "注意区分：画面里的人物、角色、动物、立绘都是用户正在看的内容，"
    "不是用户本人，也不是你；描述时写“画面里的角色”，不要写成“主人在画面里”。\n"
    "画面类型（视频截图/静态图片/游戏画面/网页/软件界面）拿不准就写“不确定”，不要硬猜。\n"
    "没有的项写“无”。严格按下面格式输出：\n"
    "场景：（音乐播放器/写代码/看视频/游戏/聊天/网页/文档/桌面等）\n"
    "画面类型：（视频截图/静态图片/游戏画面/网页/软件界面，拿不准写“不确定”）\n"
    "主要内容：（一句话，有歌名、标题、文件名就写出来）\n"
    "关键信息：（最多3条，如数字、报错、人物）\n"
    "理解：（用1到2句话说清：这是什么、想表达什么或发生了什么、"
    "画面里最值得一说的一个细节；看不懂就写“看不懂”）\n"
    "状态：（一句话，用户在做什么、什么状态）\n"
    "证据：（2到3条，用分号隔开）"
)


def is_default_vision_system(text):
    """判断给定规则文本是否等于任一历史默认值（含当前默认）。"""
    t = (text or "").strip()
    if not t:
        return True
    if t == VISION_SYSTEM_DEFAULT.strip():
        return True
    for old in VISION_SYSTEM_DEFAULTS_HISTORY:
        if t == old.strip():
            return True
    return False

# 视觉请求的 user 消息固定部分（配合 system 使用）
VISION_USER_PROMPT = "描述这张屏幕截图。"
# 视觉描述请求：只描述可见内容（两步流程第一步用）
LOOK_SCREEN_PROMPT = (
    "描述这张屏幕截图。"
)
TICK = 20

# 桌宠位置防抖保存：拖动/甩抛结束后延迟这么久再写盘（毫秒）
POS_SAVE_DEBOUNCE_MS = 2000

LINES = [
    "哼，今天也勉强陪你一会儿。",
    "才、才没有在等你呢。",
    "笨蛋，记得喝水啦。",
    "有事快说，我可是很忙的……好吧，也没那么忙。",
    "唔……你在看什么呀。",
    "别一直盯着我，会、会不好意思的。",
    "我这么可爱，你该感谢我才对。",
    "算了，看在你这么闲的份上，理你一下。",
    "喂，偶尔也夸夸我嘛。",
    "困了……但才不睡，要陪你。",
    "你要是敢走，我就……就生气。",
    "哼，今天心情不错，特许你多聊两句。",
    "笨蛋主人，别老熬夜。",
]
REACT_LINES = [
    "去别的地方玩！不要耽误AGI训练！",
    "真赶不走啊你！",
    "压力一只蓝色大肥鱼？",
    "我不评价这个了，这是你的私人癖好。",
    "大肥鱼坐的住",
    "你这吃白饭的用户！",
    "这些家伙真粘人，赶都赶不走",
]
INNER_LINES = [
    "（哼，其实我有点在意他……才不说。）",
    "（要不要主动搭话呢……算了，笨蛋会自己来。）",
    "（刚才那句话是不是太凶了……有点后悔。）",
    "（他好像很忙，我不打扰……就看着。）",
    "（被摸头的感觉……唔，才不讨厌。）",
    "（今天也没被投喂……算了，我不饿。）",
    "（刚才笑了一下，太丢人了。）",
    "（笨蛋，快点回来啊……我只是随便想想。）",
]
DRAG_LINES = ["哇——轻点轻点！笨蛋！",
               "起飞咯——才不是喜欢这样。",
               "放我下来！……好吧，再玩一次。",
               "晕鱼了晕鱼了……都怪你。",
               "别、别晃这么厉害啦！"]
FOOD_LINES = {
    "🐟": ["哼，算你有心，我才不是想吃呢……真好吃。",
           "小鱼干！才、才没有很期待啦。",
           "咔嚓咔嚓……笨蛋，别看着我吃。",
           "这个味道……还、还不错。",
           "再来一条也不是不行……你听见了吗？"],
    "🍰": ["蛋糕？哼，勉强收下吧……甜的。",
           "甜到冒泡泡了……才不是高兴。",
           "嗝～又圆了一圈，都怪你！",
           "这块归我了，别抢！",
           "笨蛋，吃完要陪我运动……我是说散步。"],
    "🍭": ["棒棒糖！转圈圈……咳，我很冷静。",
           "嘎嘣脆，好、好吃。",
           "才没有很开心，只是糖比较甜。",
           "这个颜色好看……不是说你！",
           "再来一根？我、我随便问问。"],
    "🍡": ["三色团子！软乎乎……唔。",
           "糯叽叽的，爱、爱了啦。",
           "你居然记得我喜欢这个……笨蛋。",
           "分你一个？才不要，自己买。",
           "甜度刚好，勉强表扬你一下。"],
    "💎": ["钻、钻石？！笨蛋，这么贵重的……收下了啦！",
           "这能吃吗……咕咚。真香！",
           "发财啦！明天开始吃高级鱼粮！",
           "你哪来的钱？……不管了，谢谢你。",
           "哼，下次不许乱花钱……但可以再来一颗。"],
}
FOODS = ["🐟", "🍰", "🍭", "🍡", "💎"]

# 食物 -> 吃饭动画（dsh-pet 画师原画）
FOOD_ANIM = {
    "🐟": "eat_fish",      # 吃大闸蟹
    "🍰": "eat_cake",      # 吃冰淇淋融化
    "🍭": "eat_candy",     # 吃糖葫芦
    "🍡": "eat_dango",     # 吃汤圆
    "💎": "eat_gem",       # 吃 Token（DeepSeek 梗）
}

# ===== 主动陪伴（第 23 批）=====
# 触发条件（全部满足才说话）
PROACTIVE_CHECK_SEC = 7            # 主动搭话轮询间隔（秒，5~10）
PROACTIVE_IDLE_MIN = 600           # 宠物已静默多久（秒）→ 10 分钟
PROACTIVE_SAME_APP_MIN = 1200      # 同一应用连续用多久（秒）→ 20 分钟
PROACTIVE_COOLDOWN_MIN = 900       # 两次主动说话最短间隔（秒）→ 15 分钟
PROACTIVE_DAILY_MAX = 8            # 每天最多主动几次
PROACTIVE_SKIP_SLEEP = True        # 睡觉中不主动说话

# 主动关怀台词（傲娇风，按场景分组）
PROACTIVE_LINES = {
    # 长时间用同一应用
    "long_session": [
        "这都坐了一个多小时了吧……我、我不是在关心你。",
        "笨蛋，一直盯着同一个窗口，眼睛要不要休息一下啊。",
        "哼，这么久了还没弄完？要不要我陪你骂它两句。",
        "喂，你是不是忘了还有我在这儿。",
        "……我有点无聊了，你忙你的吧，我就在这儿。",
        "坐了这么久，屁股不麻吗？",
    ],
    # 深夜
    "late_night": [
        "都这么晚了，笨蛋，该睡觉了。",
        "熬夜会变丑的……我才不是担心你。",
        "哼，你再不睡，我就先睡了。",
        "这个点了还不睡，明天起得来吗？",
    ],
    # 很久没互动
    "lonely": [
        "唔……你已经很久没理我了。",
        "喂，还记得我在这儿吗？",
        "才、才不是想让你陪我……只是问问。",
        "哼，我一个人也能待得住。",
        "有点冷清呢……你忙完了吗？",
    ],
}

# ===== 宠物显示状态（唯一事实来源，不允许另存字符串/布尔值） =====
PET_VISIBLE = "VISIBLE"          # 真实可见
PET_HIDDEN = "HIDDEN"            # 手动隐藏（写入配置 display=false）
PET_TEMP_HIDDEN = "TEMP_HIDDEN"  # 临时隐藏（截屏守卫，不写配置）
PET_STATE_TEXT = {
    PET_VISIBLE: "显示中",
    PET_HIDDEN: "已隐藏",
    PET_TEMP_HIDDEN: "暂时隐藏",
}
# 状态变化的 reason（只用于日志/区分来源，不参与判定）

# 模式中文名（列表与下拉共用）
PET_MODE_TEXT = {
    "still": "原地待着",
    "wander": "自由散步",
    "follow": "跟随鼠标",
}

# ===== 定时提醒 =====
DEFAULT_REMINDS_MIN = 45
# 每类独立默认间隔（分钟）：喝水 45 / 起身 60 / 护眼 30
DEFAULT_REMIND_MIN_BY_KIND = {"water": 45, "stand": 60, "eyes": 30}
REMINDERS = {
    "water": "喝水提醒",
    "stand": "起身活动提醒",
    "eyes":  "护眼提醒",
}
# 每类图标（emoji 本体）
REMIND_ICONS = {"water": "💧", "stand": "🚶", "eyes": "👀",
                "todo": "✅", "schedule": "⏰"}
# 提醒气泡备用图标（clock 用于定时/待办兜底）
REMIND_ICON_CLOCK = "⏰"
# 圆形图标底色（按类型）
REMIND_ICON_COLORS = {
    "water":    QColor(0x4A, 0x90, 0xD9),   # 蓝底
    "stand":    QColor(0x4C, 0xAF, 0x50),   # 绿底
    "eyes":     QColor(0x8E, 0x6F, 0xD4),   # 紫底
    "todo":     QColor(0xF0, 0x93, 0x2F),   # 橙底
    "schedule": QColor(0x9E, 0xA4, 0xAE),   # 灰底
}
REMIND_ICON_DIAMETER = 32.0             # 圆形图标直径（逻辑像素，随缩放等比）
# 每类标题（加粗、字号比正文小一号）
REMIND_TITLES = {
    "water":    "喝水时间",
    "stand":    "起来动一动",
    "eyes":     "让眼睛休息一下",
    "todo":     "待办提醒",
    "schedule": "定时提醒",
}
REMIND_ICON_FONT = "Segoe UI Emoji"     # emoji 专用字体，保证清晰
REMIND_BUBBLE_MIN_W = 280.0             # 气泡最小宽度
DEFAULT_REMINDERS = {
    k: {"on": True, "min": DEFAULT_REMIND_MIN_BY_KIND[k]} for k in REMINDERS
}

# ---- 提醒气泡 ----
REMIND_BUBBLE_HOLD = 12.0          # 提醒气泡停留 12 秒
REMIND_QUEUE_GAP_SEC = 8.0         # 气泡结束后留空档，避免积压提醒连续弹出
# 走动时长与跨屏阈值在 PetWindow 里（REMIND_WALK_FIXED_SEC / REMIND_WALK_TELEPORT_PX）
REMIND_BUBBLE_SCALE = 1.3          # 字号/宽度放大 1.3 倍
REMIND_SNOOZE_MIN = 10             # 「10 分钟后再提醒」默认分钟
# 免打扰默认时段
DND_DEFAULT = {"enabled": True, "start": "22:00", "end": "08:00"}
# 待办 / 自定义定时提醒的重复方式
TODO_REPEATS = (
    ("仅一次", "once"),
    ("每天", "daily"),
    ("工作日", "workday"),
)
# 待办最多条数
TODO_MAX = 20
# 提醒台词：傲娇可爱，但**必须含明确动作词**
#   喝水类 → "喝水" / "喝一口"
#   起身类 → "起来走走" / "站起来"
#   护眼类 → "看远处" / "闭眼" + "20 秒"
WATER_LINES = [
    "哼，我这种水生生物都知道喝水，你学着点！",
    "笨蛋主人，喝一口水，现在就去。",
    "嘴巴都干了吧？快去喝水，才不是担心你。",
    "杯子在那边，去喝一口……别让我说第二遍。",
    "喂，先喝水，别的等一下再说。",
    "哼，嘴唇都起皮了，快喝一口。",
    "喝水啦，我才不是特意来催你的。",
    "笨蛋，喝一口水，就当给我个面子。",
]
STAND_LINES = [
    "坐太久啦！站起来走两步，我陪你。",
    "哼，久坐伤身，起来走走嘛，我等你。",
    "腰要断了吧？站起来伸个懒腰。",
    "笨蛋，再坐下去我就生气了，快起来动动。",
    "起来走走，别把椅子坐穿了。",
    "喂，站起来活动一下，就一下。",
    "哼，腿都麻了吧？起来走走。",
    "笨蛋，去倒杯水顺便站起来走走。",
]
EYES_LINES = [
    "看看远处的东西，闭眼 20 秒，听见没？",
    "眼睛都红了吧？闭眼 20 秒就好。",
    "屏幕要被你盯穿了，看远处休息 20 秒。",
    "哼，闭眼 20 秒，我才不是心疼你。",
    "喂，看远处 20 秒，眼睛要休息。",
    "笨蛋，别揉了，闭眼 20 秒。",
    "眼睛酸了吧？看远处 20 秒。",
    "哼，闭眼 20 秒，不许偷看屏幕。",
]
# 待办 / 定时用 {内容} 占位（{content} 会被替换成待办文字）
TODO_LINES = [
    "笨蛋主人，别忘了：{content}。",
    "该做这个了：{content}，快去，别让我催。",
    "哼，{content}，现在就去办。",
    "别忘了{content}，我可是记着的。",
    "喂，{content}，别装没看见。",
    "笨蛋，{content}，快去快去。",
    "{content}……去做吧，我等你。",
    "哼，{content}，别拖到明天。",
]
from petcore.consts_lines import *  # noqa: F401,F403
from petcore.consts_lines import _dnd_hours  # noqa: F401

# ===== 截屏时自动隐藏 =====
SCREENSHOT_CLASSES = {
    "snipaste",                 # Snipaste 截图/贴图
    "screenclippinghost",       # Win10/11 截图 overlay
    "snippingtooloutlinerwindow",
    "snippingtoolframe",
    "sharex",                   # ShareX
    "regioncaptureform",
    "screencaptureform",
    "screenshotedgewindow",
}
SHELL_CLASSES = {
    "progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
    "shell_immersive_host",
}
# 已知截图工具进程名（可见的截图覆盖层出现时隐藏桌宠）
SCREENSHOT_PROCS = {
    "snipaste.exe", "sharex.exe", "snippingtool.exe", "screenclippinghost.exe",
    "screensketch.exe", "snipasteportable.exe",
}
# 截图工具的窗口标题（Windows 自带截图为「屏幕截图」，类名是 UWP 的 CoreWindow）
SCREENSHOT_TITLE_HINTS = (
    "屏幕截图", "截图工具", "截图", "截屏", "snip", "screenshot",
)


from petcore.consts_theme import *  # noqa: F401,F403
from petcore.consts_theme import (  # noqa: F401
    _CHAT_THEME, _R_TL, _R_TR, _R_BR, _R_BL, _USER_RADIUS, _PET_RADIUS,
    _CHAT_CODE_RE, _html_escape_text,
)

from petcore.consts_actions import *  # noqa: F401,F403
from petcore.consts_actions import _FRAME_CACHE  # noqa: F401

# ===== 功能开关注册表（新增功能只需在这里登记一行，设置页会自动出现） =====
# key: 配置里 features 的键名
#   name          显示名
#   group         设置页里的分组
#   default       默认是否开启
#   desc          说明文字
#   needs_restart 改动后是否要重启才完全生效
FEATURES = {
    "reminders": {
        "name": "定时提醒", "group": "提醒", "default": True, "needs_restart": False,
        "desc": "喝水 / 起身活动 / 护眼定时冒泡（具体间隔在「提醒」页设置）",
    },
    "click_response": {
        "name": "点击回应", "group": "互动", "default": True, "needs_restart": False,
        "desc": "单击宠物时播放回应动作与台词；关闭后单击只有轻微蹦跳",
    },
    "festival_lines": {
        "name": "节日整点台词", "group": "互动", "default": True, "needs_restart": False,
        "desc": "节日 / 生日当天启动时说一次，之后每个整点再说一次",
    },
    "seasonal_fx": {
        "name": "时节特效", "group": "互动", "default": True, "needs_restart": False,
        "desc": "按日期自动播放烟花 / 飘雪 / 落叶 / 花瓣 / 月亮 / 南瓜灯",
    },
    "capture_hide": {
        "name": "截屏时隐藏", "group": "宠物", "default": True, "needs_restart": False,
        "desc": "从系统截图 / 录屏里排除，并在截图工具出现时自动隐藏（关闭后就能被拍到）",
    },
    "care_live_generate": {
        "name": "提醒也实时生成", "group": "互动", "default": False,
        "needs_restart": False,
        "desc": "弹提醒时按当前人设现场生成一句（耗 token，"
                "每天最多 30 次，超时或失败自动回落固定台词）",
    },
    "auto_memory": {
        "name": "自动记忆", "group": "互动", "default": False, "needs_restart": False,
        "desc": "从对话中自动提取值得记住的个人信息；关闭后完全停止提取"
                "（每次提取会调用一次模型，消耗 token）",
    },
    "self_reflect": {
        "name": "自我反思", "group": "互动", "default": False,
        "needs_restart": False,
        "desc": "每 12 轮对话后在后台回顾近期聊天、更新自我认知；"
                "关闭后完全停止（每次反思会调用一次模型，消耗 token）",
    },
    "memory_semantic": {
        "name": "语义记忆检索", "group": "互动", "default": True,
        "needs_restart": False,
        "desc": "用向量检索记忆，换个说法也能想起来；"
                "关闭后回落到关键词匹配",
    },
    "memory_dream": {
        "name": "睡眠整合", "group": "互动", "default": False,
        "needs_restart": False,
        "desc": "定时整理记忆：合并重复、淡忘过时、模糊细节、升格重要的；"
                "关闭后只做简单容量清理",
    },
    "idle_talk": {
        "name": "待机碎碎念", "group": "互动", "default": True, "needs_restart": False,
        "desc": "空闲时小概率冒出台词 / 思维链心声",
    },
    "physics": {
        "name": "甩抛物理", "group": "物理", "default": True, "needs_restart": False,
        "desc": "拖拽用弹簧跟随、松手按速度甩抛、落地反弹与挤压",
    },
    "remind_todo": {
        "name": "待办提醒", "group": "提醒", "default": True, "needs_restart": False,
        "desc": "到点提醒待办事项；聊天里说「提醒我 X 分钟后 xxx」也能加",
    },
    "remind_schedule": {
        "name": "定时提醒", "group": "提醒", "default": True, "needs_restart": False,
        "desc": "固定时刻提醒（如 12:00 吃饭），可设每天 / 工作日 / 仅一次",
    },
    "remind_dnd": {
        "name": "免打扰时段", "group": "提醒", "default": True, "needs_restart": False,
        "desc": "指定时段内不提醒；检测到全屏程序或演示模式也会自动暂停",
    },
}
FEATURE_DEFAULT_ON = {k: bool(v["default"]) for k, v in FEATURES.items()}
FEATURE_GROUP_ORDER = ["互动", "提醒", "物理"]
# 这些开关只在各自的专属设置页显示，不在「功能开关」页重复列出
FEATURE_HIDDEN_IN_LIST = {"capture_hide", "reminders", "remind_todo",
                          "remind_schedule", "remind_dnd",
                          "physics"}


# ============================================================================
# ===== 配置层（已拆分到 config_defaults / config_validate / config_store）=====
# 原 3145-4257 行的配置代码按职责拆成这些模块：
#   config_defaults.py       默认结构与默认值工厂（纯数据）
#   config_fields.py         单字段校验器（纯函数）
#   config_validate.py       迁移步骤编排
#   config_validate_media.py 视觉 / 伙伴层的迁移
#   config_store.py          读盘 + 备份 + 写回（IO 边界）
#
# 这里保留同名 re-export：全项目 ``from petcore.consts import *`` 与
# ``consts.default_config()`` 的调用点无需改动。新代码请直接从上面
# 各模块导入，别再走这里。
#
# 注意：被 re-export 的模块内部用「函数内延迟导入」取本文件的常量，
# 所以这里可以在模块顶层安全地 import 它们，不会形成循环。
# ============================================================================
from petcore.config_defaults import (          # noqa: F401
    CONFIG_VERSION,
    VALID_MODES,
    _default_features,
    _default_pet,
    _default_reminders,
    _default_remind_extras,
    _default_usage,
    _migrate_legacy_features,
    default_config,
    default_pet_name,
)
from petcore.config_validate import (          # noqa: F401
    _coerce_pet,
    _is_number,
    _merge_remind_extras,
    _valid_hhmm,
    migrate_and_validate,
)
from petcore.config_store import load_config_safe   # noqa: F401

# VALID_SIZES 依赖本文件上面的 SIZE_LEVELS，而 config_defaults 为避免
# 循环导入不持有它，所以在这里按同一口径补一份。
VALID_SIZES = tuple(SIZE_LEVELS.values())


# 系统「显示动画」开关（SPI_GETCLIENTAREAANIMATION / SPI_GETANIMATION）
SPI_GETCLIENTAREAANIMATION = 0x1042
SPI_GETANIMATION = 0x0048
ANIMATION_MODE_CHOICES = (("跟随系统", "auto"), ("总是开启", "on"), ("总是关闭", "off"))


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


# ===== 应用版本（检查更新用）=====
# 与 GitHub Release 的 tag 对齐（tag 形如 v1.1.4）。发版时同步改这里。
APP_VERSION = "v1.4.1"

# 更新源：GitHub Releases latest 接口（项目确实托管在 GitHub 且有 Releases）
GITHUB_REPO = "zhongyi0102/dafeiyu-pet"
UPDATE_LATEST_API = "https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO
UPDATE_RELEASES_PAGE = "https://github.com/%s/releases" % GITHUB_REPO
UPDATE_TIMEOUT_SEC = 5


# ===== 开发模式（调试控件显隐的唯一判断入口）=====

# ===== 启动时自动加载自定义动作包（sprites/anim/custom_actions.json 及新 PNG 目录）=====
try:
    from petcore.custom_actions import reload_custom_actions as _reload_custom_actions
    _reload_custom_actions(FRAME_ANIM_DIR, ACTIONS, ACTION_LABELS, ACTION_CATEGORY_LABELS)
except Exception:
    pass