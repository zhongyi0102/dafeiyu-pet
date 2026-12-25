"""
screen_vision.py —「看看屏幕」增强模块(可直接放进 dafeiyu-pet 项目)

流程:
  1. 点右键「看看屏幕」时,先调用 get_fg_info() 记下前台窗口(必须在框选开始前)
  2. 用户框选完成后,调用 analyze_screen(...) 得到 (给聊天模型的消息, 场景名)
  3. 聊天模型回复后,调用 mem.save(...) 记住这次

依赖: pillow, pywin32, psutil;可选: rapidocr-onnxruntime(没装则自动跳过 OCR)
  pip install pillow pywin32 psutil rapidocr-onnxruntime
"""
import io
import json
import re
import time
from pathlib import Path

from PIL import Image

# ───────────────────────── 1. 前台窗口 + 场景分类 ─────────────────────────

def get_fg_info():
    """返回 (窗口标题, 进程名)。要在框选截图之前调用。"""
    try:
        import win32gui
        import win32process
        import psutil
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        proc = psutil.Process(pid).name()
        return title, proc
    except Exception:
        return "", ""


COMMON_RULES = (
    "你是屏幕观察员,只客观描述,不评价、不扮演角色。总共不超过180字。\n"
    "【铁律·必须遵守】\n"
    "1. 只写这张截图里真正看到的东西。画面里没有的文字、作品名、人名、"
    "门派名、地名、剧情、前因后果,一律不要写,不要凭风格猜。\n"
    "2. 不要推测剧情、角色关系、人物生死、情绪动机。"
    "只看到画面,不等于知道故事;看不出来就写“不确定”。\n"
    "3. 不要把字幕或一句话当成完整剧情去演绎。"
    "字幕只当“画面上有一句这样的字”,不要推断谁死了、谁要做什么。\n"
    "4. 拿不准的一律写“不确定”,宁可少写也不要编。\n"
    "先判断用户此刻最可能在做什么、状态如何(专注/摸鱼/卡住/放松),"
    "再列出支撑判断的2到3个画面证据。\n"
    "屏幕文字以【参考文字】为准,不要自己抄录;大段文字最多引用5个字。\n"
    "注意区分:画面里的人物、角色、动物、立绘都是用户正在看的内容,"
    "不是用户本人,也不是你;描述时写“画面里的角色”,不要写成“主人在画面里”。\n"
    "画面类型(视频截图/静态图片/游戏画面/网页/软件界面)拿不准就写“不确定”,不要硬猜。\n"
    "没有的项写“无”。严格按下面格式输出:\n"
)

FORMAT_TAIL = (
    "理解:(用1到2句说清:这张图是什么、画面上明确发生了什么、"
    "最值得一说的一个可见细节。只描述看得见的,不推断剧情和人物命运;"
    "看不懂就写\"看不懂\")\n"
    "状态:(一句话,用户在做什么、什么状态)\n"
    "证据:(2到3条,用分号隔开)\n"
)

MUSIC_PROMPT = COMMON_RULES + (
    "场景:音乐播放器\n"
    "歌名/歌手:(只认【窗口标题】或界面上明确标着「正在播放」旁的文字;"
    "歌词、滚动大字、纯文字的一句话都**不是歌名**,严禁填进这里;"
    "窗口标题取不到时写『无』,宁可空着也不要拿歌词凑)\n"
    "歌词:(屏幕上出现的歌词一句,原样摘录,没有写\"无\")\n"
    "播放状态:(播放中/暂停)\n"
    "意境:(歌词或画面的氛围,一句话)\n"
) + FORMAT_TAIL

CODE_PROMPT = COMMON_RULES + (
    "场景:写代码\n"
    "语言/文件:(例如 Python / main.py)\n"
    "报错:(有则写关键词,无则写“无”)\n"
) + FORMAT_TAIL

VIDEO_PROMPT = COMMON_RULES + (
    "场景:看视频\n"
    "画面类型:(视频截图/静态图片,拿不准写“不确定”)\n"
    "内容:(视频标题或类型)\n"
    "画面:(一句话,画面里的人或角色是在演什么)\n"
) + FORMAT_TAIL

GAME_PROMPT = COMMON_RULES + (
    "场景:游戏\n"
    "游戏名:(只认窗口标题或界面明确写的,猜不到写“无”)\n"
    "局势:(战斗/等待/菜单/结算等)\n"
) + FORMAT_TAIL

# 聊天场景:不转述具体内容,保护隐私
CHAT_PROMPT = (
    "你是屏幕观察员,只客观描述。总共不超过80字。\n"
    "这是聊天软件,严禁转述任何聊天内容、人名、群名、头像细节。\n"
    "只输出:\n"
    "场景:聊天\n"
    "理解:(只从界面层面判断:在私聊/群聊、气氛热闹还是冷清,一句话;"
    "不要涉及任何具体内容)\n"
    "状态:(在和人聊天/在刷群消息,气氛如何,一句话)\n"
    "证据:(只写界面层面的特征)\n"
)

GENERAL_PROMPT = COMMON_RULES + (
    "场景:(例如网页、文档、桌面、设置界面)\n"
    "画面类型:(视频截图/静态图片/游戏画面/网页/软件界面,拿不准写“不确定”)\n"
    "主要内容:(一句话)\n"
    "关键信息:(最多3条,如标题、数字、报错)\n"
) + FORMAT_TAIL

SCENES = {
    "music": (["cloudmusic", "qqmusic", "spotify", "foobar", "kugou", "kuwo"], MUSIC_PROMPT),
    "code":  (["code", "pycharm", "idea64", "devenv", "sublime", "cursor", "windowsterminal"], CODE_PROMPT),
    "video": (["potplayer", "vlc", "mpv", "bilibili"], VIDEO_PROMPT),
    "game":  (["yuanshen", "genshin", "wangzhe", "league", "valorant", "steam"], GAME_PROMPT),
    "chat":  (["wechat", "weixin", "qq", "telegram", "dingtalk", "feishu", "lark"], CHAT_PROMPT),
}

# 浏览器里的内容靠窗口标题关键词判断
TITLE_HINTS = [
    (["哔哩哔哩", "bilibili", "youtube", "抖音", "优酷", "爱奇艺"], "video", VIDEO_PROMPT),
    (["网易云音乐", "QQ音乐", "Spotify"], "music", MUSIC_PROMPT),
]


def pick_scene(proc, title):
    p = (proc or "").lower().replace(".exe", "")
    for name, (keys, prompt) in SCENES.items():
        if any(k in p for k in keys):
            return name, prompt
    for keys, name, prompt in TITLE_HINTS:
        if any(k.lower() in (title or "").lower() for k in keys):
            return name, prompt
    return "general", GENERAL_PROMPT


# ───────────────────────── 2. 本地 OCR(可选) ─────────────────────────

_ocr_engine = None


# OCR 置信度门槛
# 【小改说明】原版硬编码 >0.8，实测把「晴天」(0.634)、「周杰伦」(0.703)
# 这类关键歌名/标题全过滤掉了，导致视觉模型拿不到【参考文字】。
# 现在降到 0.5（仍能滤掉明显噪声），并把阈值提成模块常量便于调整。
OCR_MIN_CONF = 0.5


def run_ocr(img: Image.Image, max_chars=400, min_conf=None):
    """返回识别到的文字，没装 OCR 或失败返回空串。

    【小改说明】原版直接整图跑 RapidOCR，实测在「元素较多」的截图里
    检测模型会漏掉大字号标题（例如网易云的歌名「晴天」整条丢失），
    但把同一块单独裁剪出来又能识别。

    现在改为：
      1. 先用调低的 box_thresh 跑整图（多数情况足够）
      2. 如果大图（长边>640）且结果偏少，再上下两半各跑一次合并
    这样既保持速度，又避免漏掉关键标题。
    """
    global _ocr_engine
    th = OCR_MIN_CONF if min_conf is None else float(min_conf)
    try:
        if _ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _ocr_engine = RapidOCR()
        import numpy as np

        img = img.convert("RGB")
        w, h = img.size

        def _one(im):
            """跑一次，返回 [(文字, 置信度)]。"""
            try:
                res, _ = _ocr_engine(np.array(im), box_thresh=0.3,
                                     unclip_ratio=2.0)
            except TypeError:
                # 老版本 RapidOCR 不支持这些参数
                res, _ = _ocr_engine(np.array(im))
            return [(r[1], float(r[2])) for r in (res or [])]

        items = _one(img)

        # 大图且结果偏少 → 上下两半再跑一次，补齐漏检
        if max(w, h) > 640 and len(items) < 6:
            half = h // 2
            for box in ((0, 0, w, half), (0, half, w, h)):
                items += _one(img.crop(box))

        # 去重 + 按门槛过滤
        seen = set()
        out = []
        for text, conf in items:
            t = (text or "").strip()
            if not t or conf <= th or t in seen:
                continue
            seen.add(t)
            out.append(t)
        return " | ".join(out)[:max_chars]
    except Exception:
        return ""


# ── OCR 分区阈值：按垂直位置把文字归到「标题栏 / 正文 / 底部」 ──
# 窗口结构基本固定：最上面是标题栏/标签栏/导航栏，中间是正文，
# 最下面是状态栏/工具栏。按 y 坐标切比猜「哪段文字像标题」可靠，
# 因为 OCR 返回的 box 本来就是真实位置，不用再猜语义。
OCR_TITLE_RATIO = 0.15      # y < 高 × 0.15 → 标题栏
OCR_FOOTER_RATIO = 0.85     # y ≥ 高 × 0.85 → 底部


def _region_of(cy, h):
    """按文字中心 y 判断属于哪个区。高度异常时一律按正文处理。"""
    try:
        if not h or h <= 0:
            return "body"
        r = float(cy) / float(h)
    except Exception:
        return "body"
    if r < OCR_TITLE_RATIO:
        return "title"
    if r >= OCR_FOOTER_RATIO:
        return "footer"
    return "body"


def run_ocr_regions(img, max_chars=400, min_conf=None):
    """OCR 并按屏幕位置分区整理，返回结构化文本。

    返回 dict：
      {
        "title":   "顶部区域的文字",     # 屏幕上部 15%
        "body":    "中间主体文字",       # 15% ~ 85%
        "footer":  "底部区域的文字",     # 85% 以下
        "raw":     "全部文字（兼容旧格式）",
        "count":   识别到的条目数,
      }

    与 run_ocr 的关系：
      · run_ocr 一行没动，签名/返回值/行为全部保持原样；
      · 这里复用同一套「大图上下两半补齐漏检」策略，只是把 box 的中心 y
        一起留下来，用来分区（裁剪出来的坐标要加回裁剪偏移）。
    没装 OCR 或引擎加载失败时返回全空、count=0，等价于 run_ocr 返回空串。
    其它异常向上抛，由调用方回退到 run_ocr。
    """
    global _ocr_engine
    th = OCR_MIN_CONF if min_conf is None else float(min_conf)
    empty = {"title": "", "body": "", "footer": "", "raw": "", "count": 0}

    try:
        if _ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _ocr_engine = RapidOCR()
        import numpy as np
    except Exception:
        # 没装 rapidocr / 引擎起不来：和 run_ocr 返回空串是同一个结果
        return dict(empty)

    img = img.convert("RGB")
    w, h = img.size

    def _one_with_pos(im, y_offset=0.0):
        """跑一次，返回 [(文字, 置信度, 中心y)]，y 已加回裁剪偏移。"""
        try:
            res, _ = _ocr_engine(np.array(im), box_thresh=0.3,
                                 unclip_ratio=2.0)
        except TypeError:
            # 老版本 RapidOCR 不支持这些参数
            res, _ = _ocr_engine(np.array(im))
        out = []
        for r in (res or []):
            box, text, conf = r[0], r[1], float(r[2])
            try:
                # box 是 4 个点的坐标，取各点 y 的均值当中心
                ys = [float(p[1]) for p in box]
                cy = sum(ys) / len(ys) + y_offset
            except Exception:
                # 坐标不可用就当正文，不因为一条脏数据整块丢字
                cy = float(h) / 2.0
            out.append((text, conf, cy))
        return out

    items = _one_with_pos(img)

    # 大图且结果偏少 → 上下两半再跑一次，补齐漏检（与 run_ocr 同策略）
    # 关键差别：下半张是从 y=half 裁出来的，坐标要加 half 才是整图坐标
    if max(w, h) > 640 and len(items) < 6:
        half = h // 2
        for box, y_off in (((0, 0, w, half), 0.0), ((0, half, w, h), float(half))):
            items += _one_with_pos(img.crop(box), y_off)

    # 去重 + 按门槛过滤，同时按中心 y 落到三个区里
    seen = set()
    buckets = {"title": [], "body": [], "footer": []}
    count = 0
    for text, conf, cy in items:
        t = (text or "").strip()
        if not t or conf <= th or t in seen:
            continue
        seen.add(t)
        buckets[_region_of(cy, h)].append(t)
        count += 1

    return {
        "title": " | ".join(buckets["title"]),
        "body": " | ".join(buckets["body"]),
        "footer": " | ".join(buckets["footer"]),
        # 兼容旧格式：顺序天然是「上 → 中 → 下」，和原 OCR 阅读顺序一致
        "raw": " | ".join(buckets["title"] + buckets["body"]
                          + buckets["footer"])[:max_chars],
        "count": count,
    }


# 分区标签，顺序即输出顺序（也是超长时的保留优先级）
_REGION_LABELS = (
    ("title", "【标题栏】"),
    ("body", "【正文】"),
    ("footer", "【底部】"),
)


def format_regions(regions, max_chars=400):
    """把分区结果格式化成给模型的文本。

    输出形如：
      【标题栏】微信 - 文件传输助手
      【正文】张三: 明天见 | 李四: 好
      【底部】在线

    某个区为空就不输出那一行。总长度受 max_chars 限制，
    按 title → body → footer 的顺序分配预算（标题和正文优先）。
    """
    if not regions:
        return ""
    try:
        budget = int(max_chars)
    except Exception:
        budget = 400
    if budget <= 0:
        return ""

    lines = []
    for key, label in _REGION_LABELS:
        text = (regions.get(key) or "").strip()
        if not text:
            continue
        # 换行会把「一行一个区」的结构打散，压成空格
        text = " ".join(text.split())
        room = budget - len(label)
        if room <= 0:
            break                      # 预算用完，剩下的区不再输出
        if len(text) > room:
            text = text[:room]
        line = label + text
        lines.append(line)
        budget -= len(line) + 1        # +1 是换行符占的位
    return "\n".join(lines)


def warmup_ocr(blocking=False):
    """预热 OCR 引擎（首次加载很慢）。

    blocking=False 时开后台线程，不阻塞调用方（PySide6 界面线程）。
    没装 rapidocr 时静默返回 False。
    """
    import threading

    def _load():
        global _ocr_engine
        try:
            if _ocr_engine is None:
                from rapidocr_onnxruntime import RapidOCR
                _ocr_engine = RapidOCR()
        except Exception:
            pass

    if blocking:
        _load()
        return _ocr_engine is not None
    threading.Thread(target=_load, daemon=True).start()
    return True


def ocr_available():
    """是否装了 OCR（不触发加载）。"""
    try:
        import importlib.util as _u
        return _u.find_spec("rapidocr_onnxruntime") is not None
    except Exception:
        return False


def preprocess(img: Image.Image, is_selection: bool):
    """
    返回 (给OCR的图, 给视觉模型的图)。
    - 框选区域短边 < 512:放大(最多2倍),小字更清楚
    - 整屏截图:发给视觉模型的图压到长边 1024;OCR 用较大的图(长边≤2000)
    """
    img = img.convert("RGB")
    w, h = img.size

    if is_selection and min(w, h) < 512:
        scale = min(2.0, 512 / min(w, h))
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        return img, img

    # OCR 图
    ocr_img = img
    if max(w, h) > 2000:
        s = 2000 / max(w, h)
        ocr_img = img.resize((int(w * s), int(h * s)), Image.LANCZOS)
    # 视觉图
    vis_img = img
    if max(w, h) > 1024:
        s = 1024 / max(w, h)
        vis_img = img.resize((int(w * s), int(h * s)), Image.LANCZOS)
    return ocr_img, vis_img


def img_to_data_url(img: Image.Image, quality=85):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    # MIME 按实际字节嗅探（image_b64.sniff_mime），不再硬编码 image/jpeg。
    from petcore import image_b64
    data_url, _mime = image_b64.to_data_url(buf.getvalue())
    return data_url


# ───────────────────────── 4. 记住上一次 ─────────────────────────

class ScreenMemory:
    def __init__(self, path="screen_memory.json", keep=3):
        self.path = Path(path)
        self.keep = keep
        self.items = []
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            pass

    def save(self, scene, state, reply=""):
        self.items.append({"t": time.time(), "scene": scene, "state": state, "reply": reply})
        self.items = self.items[-self.keep:]
        try:
            self.path.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    @staticmethod
    def _ago(t):
        m = int((time.time() - t) / 60)
        if m < 1:
            return "刚刚"
        if m < 60:
            return f"{m}分钟前"
        h = m // 60
        return f"{h}小时前" if h < 24 else f"{h // 24}天前"

    def last_summary(self):
        """给聊天模型的“上次看屏”,超过1天的不带。"""
        if not self.items:
            return ""
        it = self.items[-1]
        if time.time() - it["t"] > 86400:
            return ""
        return f"上次看屏:{self._ago(it['t'])},{it['state']}"

    def recent_replies(self):
        """最近几次回复,用于“别和这些重复”。"""
        return [i["reply"] for i in self.items if i.get("reply")]


def extract_state(vision_text):
    """从视觉输出里取“状态:”那一行,存进记忆。"""
    m = re.search(r"状态[：:]\s*(.+)", vision_text)
    return m.group(1).strip() if m else vision_text.strip()[:40]


def extract_understanding(vision_text):
    """从视觉输出里取“理解:”那一行(可能跨行,取到下一个字段为止)。"""
    m = re.search(
        r"理解[：:]\s*(.+?)(?=\n\s*(?:状态|证据|场景|歌名|歌词|画面类型|"
        r"主要内容|关键信息)[：:]|\Z)",
        vision_text, re.S)
    if not m:
        return ""
    return " ".join(m.group(1).split()).strip()


# 剧情推测词：视觉模型的「理解」里出现这些，说明它在编故事
_STORY_WORDS = (
    "离世", "死了", "已死", "去世", "身亡", "丧事", "办丧", "烧纸",
    "遗体", "棺材", "临终", "遗言", "后事", "下葬", "葬礼",
    "剧情", "故事讲", "讲述", "接下来会", "暗示", "铺垫", "伏笔",
    "似乎已经", "好像已经", "应该是在交代", "看来是", "想必",
)

# 允许的上下文（避免误伤正常描述）
_STORY_OK = ("不确定", "看不懂")


def looks_story_guess(understanding):
    """检查「理解」里是否在推断剧情/人物命运。返回 (可疑, 命中词列表)。"""
    t = (understanding or "").strip()
    if not t:
        return False, []
    # 已经明确说"不确定/看不懂"的，不算编造
    if any(k in t for k in _STORY_OK):
        return False, []
    hits = [w for w in _STORY_WORDS if w in t]
    return bool(hits), hits


def sanitize_understanding(understanding):
    """把「理解」里明显推断剧情的那句去掉，只保留可见描述。"""
    t = (understanding or "").strip()
    if not t:
        return t
    # 按句号/分号切，逐句过滤含剧情推测词的
    parts = re.split(r"(?<=[。；;!?！？])", t)
    keep = []
    for seg in parts:
        s = seg.strip()
        if not s:
            continue
        if any(w in s for w in _STORY_WORDS):
            continue
        keep.append(s)
    out = "".join(keep).strip()
    return out or "看不懂"


def reply_head(text):
    """取回复开头两个字,用于反套路比对。跳过开头的括号舞台提示。"""
    t = (text or "").strip()
    # 跳过句首括号舞台提示（中文/英文括号都算）
    t2 = re.sub(r"^[（(][^）)]{0,12}[）)]\s*", "", t)
    if not t2:
        t2 = t
    t2 = re.sub(r"^[\s\-—~～]+", "", t2)
    return t2[:2]


# ───────────────────────── 5. 视觉模型自动选择 ─────────────────────────

def pick_vision_model(model_ids):
    """从可用模型里挑视觉模型并排序,第一个为推荐。

    【小改说明】原版视觉词表只认 "glm-4v",认不出 glm-4.6v / glm-5v / glm-5.3-flash,
    导致智谱的视觉模型被误判为非视觉、排到最后。现在改用正则匹配
    「glm-<数字>[.<数字>]v」这类形式,并补充 deepseek-vision / -vl 等常见写法。
    非视觉模型一律返回 -1,排序时排最后。
    """
    VIS_RE = re.compile(
        r"(glm-\d+(?:\.\d+)?v)"          # glm-4v / glm-4.6v / glm-5v
        r"|(\bvl\b|-vl-|-vl$)"            # qwen-vl / xxx-vl
        r"|(vision)"                        # xxx-vision
        r"|(4o|omni|gemini|claude)"         # gpt-4o / omni / gemini / claude
        r"|(deepseek-v4-flash-vision)"      # DeepSeek 视觉
    )

    def score(mid):
        m = (mid or "").lower()
        if not VIS_RE.search(m):
            return -1                        # 非视觉 → 排最后
        s = 100.0
        ver = re.search(r"glm-(\d+)(?:\.(\d+))?", m)
        if ver:
            major = int(ver.group(1))
            minor = int(ver.group(2) or 0)
            s += major * 10 + minor
        size = re.search(r"(\d+)b", m)
        if size:
            s += min(int(size.group(1)), 200) / 10
        if any(k in m for k in ("max", "plus", "pro", "large", "turbo")):
            s += 8
        if any(k in m for k in ("mini", "small", "lite", "flash", "tiny",
                                "3b", "2b", "1b")):
            s -= 15
        return s

    return sorted(model_ids, key=score, reverse=True)

# ───────────────────── 3.5 屏幕去重 / 智能退避 ─────────────────────
# analyze_screen 是模块级纯函数风格的接口,加状态用模块级单例最简单。
_DEDUP = None


def _get_dedup():
    """懒加载去重单例(不 import 时不加载,避免影响既有导入路径)。"""
    global _DEDUP
    if _DEDUP is None:
        from petcore.vision.screen_dedup import ScreenDedup
        _DEDUP = ScreenDedup()
    return _DEDUP


def _pixels_summary(img):
    """把截图压成稳定的 32x32 灰度字节。

    不吃原始 JPEG 字节:同样的画面每次重新压缩结果会有细微差异,
    直接哈希原始字节会算出不同指纹。降采样灰度后差异被抹平。
    """
    return img.convert("L").resize((32, 32)).tobytes()


def analyze_screen(img, fg_info, mem, vision_call, is_selection=True,
                   vision_system_override=None, use_dedup=True):
    """
    img:           PIL.Image,用户框选/截取的画面
    fg_info:       get_fg_info() 的返回值 (title, proc)
    mem:           ScreenMemory 实例
    vision_call:   你现有的视觉请求函数,签名 vision_call(messages) -> str
                   messages 是 OpenAI 兼容格式(含 image_url);
                   temperature 请在你的函数里设成 0.2
    vision_system_override: 设置页里用户自定义的视觉提示词(有则替换场景提示词,
                   但仍会附加窗口信息和参考文字)
    use_dedup:     是否启用内容去重/退避(默认开;传 False 完全等同原逻辑)
    返回 (chat_user_msg, scene, state)
      chat_user_msg 直接作为“用户消息”交给聊天模型(带人设的那一步)
      被去重跳过时返回 ("", "", 原因),调用方需容忍空 chat_user_msg
    """
    title, proc = fg_info
    scene, scene_prompt = pick_scene(proc, title)

    # 去重判断:只对非框选生效。框选是用户主动操作,必须处理,永不跳过。
    dedup = None
    fp = None
    if use_dedup and not is_selection:
        try:
            dedup = _get_dedup()
            fp = dedup.fingerprint(_pixels_summary(img), fg_info)
            ok, reason = dedup.should_process(fp)
            if not ok:
                return "", "", reason
        except Exception:
            # 去重失败不能影响主流程:退化成不去重
            dedup = None
            fp = None

    ocr_img, vis_img = preprocess(img, is_selection)

    # 聊天场景不做 OCR,避免把私人内容送出去。
    # 非聊天场景优先走「分区 OCR」:带结构喂给模型,模型能分清标题/正文/状态栏;
    # 分区失败(引擎异常/老版本接口变化)就回退到原来的 run_ocr,不影响主流程。
    ocr_text = ""
    if scene != "chat":
        try:
            ocr_regions = run_ocr_regions(ocr_img)
            if ocr_regions.get("count"):
                ocr_text = format_regions(ocr_regions)
            else:
                # 分区跑通但一个字都没抽到,和旧路径结果一致,不用再跑一遍
                ocr_text = ""
        except Exception:
            ocr_text = run_ocr(ocr_img)

    # 质量评分:连续低质量触发指数退避。
    # 只有 OCR 真的抽到文字时才记分——抽不到字（纯图片/视频屏、OCR 不可用）
    # 不等于「画面质量差」,那种情况记 0 分会把正常画面误判进冷却。
    if dedup is not None and fp is not None and ocr_text:
        try:
            from petcore.vision.screen_dedup import quality_from_ocr
            dedup.mark_quality(fp, quality_from_ocr(ocr_text))
        except Exception:
            pass

    info = f"【窗口标题】{title or '无'}\n【进程】{proc or '无'}\n"
    if ocr_text:
        # 标签仍用【参考文字】:COMMON_RULES 与 petcore/consts.py 的提示词里有
        # 4 处按名字引用它("屏幕文字以【参考文字】为准"),换成新标签会让那些
        # 指令指向不存在的段落。分区结构靠下面的【标题栏】/【正文】/【底部】体现。
        info += f"【参考文字】\n{ocr_text}\n"
    if scene == "music" and (title or "").strip():
        info += ("【提示】窗口标题一般格式为「歌名 - 歌手 - 播放器」,歌名以窗口标题为准;"
                 "【参考文字】里其余文字多为歌词,不要当成歌名。\n")

    system = vision_system_override or scene_prompt
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": [
            {"type": "text", "text": info + "请观察这张截图。"},
            {"type": "image_url", "image_url": {"url": img_to_data_url(vis_img)}},
        ]},
    ]
    vision_text = vision_call(messages)
    state = extract_state(vision_text)
    understand = extract_understanding(vision_text)

    # 防幻觉：如果「理解」在推断剧情/人物命运，清洗掉那部分
    story_hits = []
    if understand:
        bad, story_hits = looks_story_guess(understand)
        if bad:
            clean_u = sanitize_understanding(understand)
            # 把原文里的「理解：/理解:」行替换成清洗后的版本（全角半角都认）
            vision_text = re.sub(
                r"理解[：:]\s*.+?(?=\n\s*(?:状态|证据|场景|歌名|歌词|画面类型|"
                r"主要内容|关键信息)[：:]|\Z)",
                "理解：" + clean_u, vision_text, flags=re.S)
            understand = clean_u

    # ── 第二步:给带人设的聊天模型的消息 ──
    parts = ["[屏幕观察]", f"窗口标题:{title or '无'}", vision_text.strip()]
    # 把「理解」原文单独再强调一次（视觉输出里已有，但聊天模型容易只看状态）
    if understand:
        parts.append(f"画面理解:{understand}")
    if story_hits:
        parts.append("（注意：上面只描述看得见的画面，不要补剧情、"
                     "不要推断人物命运）")
    last = mem.last_summary()
    if last:
        parts.append(last)
    recent = mem.recent_replies()
    if recent:
        parts.append("你最近说过(别重复这些角度):" + " / ".join(recent[-3:]))
    parts.append("\n用户让你看了一眼屏幕,按 system 里的人设回应"
                 "(人设没写就正常说话)。")
    chat_user_msg = "\n".join(parts)
    return chat_user_msg, scene, state


# 追加到聊天人设后面的“看屏规则”(直接拼到 system prompt 末尾)
CHAT_LOOK_RULES = (
    "\n\n看屏幕时的回复规则:\n"
    "- 你是桌面上的宠物,不在屏幕画面里。画面里的人物、角色、动物都是主人"
    "正在看的内容,不是你,不要说“本鲸鱼”之类。\n"
    "- 像真人聊天一样说话:先给一个自然的反应(惊讶、吐槽、好奇、心疼、"
    "得意都行),再说想法。不要先描述“我看到屏幕上有……”。\n"
    "- 一定用到画面里一个具体细节(颜色、物品、表情、动作、文字之一)。\n"
    "- 长短随情况变化:多数1到2句,有话想说时可到3句。"
    "开头和句式每次都不同,不要连续用同一个开头。\n"
    "- 语气遵循 system 里的人设描述;人设没写就正常说话。\n"
    "- 看不懂就坦率说“这是什么呀”,不要硬编。\n"
    "- 只依据【屏幕观察】里明确写出的内容说话。里面没提到的作品名、"
    "人物名、剧情、角色生死、关系,一律不许自己补,不许猜。\n"
    "- 观察里写了“不确定”的,就当作不知道,别提。\n"
    "- 只有观察结果明确写了歌名/作品名才能用《》;歌词和猜测的名字不加书名号。\n"
    "- 如果有“上次看屏”信息且相关,可自然带一句,不相关就不提。\n"
    "- 不说“注意休息”“适当运动”这类放哪都成立的话。\n"
    "- 直接自然口语说话,不要写括号动作或舞台旁白(如（探过头去）（笑）)。\n"
    "- 不超过80字。\n"
)

def postprocess_reply(text, max_len=80):
    """剥离舞台动作括号，超长时截到最近的句号/感叹号/问号。"""
    from petcore.dialogue.stage_direction import strip_stage_directions
    text = strip_stage_directions(text or "")[0]
    text = text.strip()
    if len(text) <= max_len:
        return text
    cut = max(text.rfind(c, 0, max_len) for c in "。!?!?~")
    return text[:cut + 1] if cut > 20 else text[:max_len]
