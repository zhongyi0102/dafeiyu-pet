# -*- coding: utf-8 -*-
r"""gptsovits_server.py — 桌宠语音服务（GPT-SoVITS / yin1 音色直出）

与现有两个服务并存，互不影响：
  rvc_server.py       : Edge-TTS 生成 → RVC 换成晓晓音色（快，约 2 秒）
  voxcpm_server.py    : VoxCPM2 直出（慢，约 3 分钟，48kHz 高音质）
  gptsovits_server.py : GPT-SoVITS 直出（本文件；CPU 下约为音频时长的 1.5 倍）

和 RVC 的区别：RVC 是「先有基准语音再换音色」，GPT-SoVITS 是
「文本直接合成音色」，少了 Edge-TTS 这一环，也不需要联网。

运行环境：E:\dafeiyu-pet\voice-server\refs\voice-models-yin1\yin1\env311（Python 3.11 + torch 2.6 CPU）
模型目录：E:\dafeiyu-pet\voice-server\refs\voice-models-yin1\yin1\models
  yin1.ckpt   GPT 语义模型（决定语调、断句）
  yin1.pth    SoVITS 声学模型（决定音色）
  ref9s.wav   参考音频（推理必填，须与参考文本原样配对）

接口：
  GET  /health               -> {"ok": true, "loaded": bool, ...}
  POST /tts  {"text": "..."} -> audio/wav（一次性返回，慢但音质最好）
  POST /tts_stream {"text": "..."} -> audio/L16 流（边生成边返回，首音快）

环境变量（都有默认值，不改也能跑）：
  GPT_ROOT    模型根目录，默认 E:\dafeiyu-pet\voice-server\refs\voice-models-yin1\yin1
  GPT_HOST    监听地址，默认 127.0.0.1
  GPT_PORT    监听端口，默认 9882
  GPT_MAXLEN  单次最长文本，默认 800 字
  GPT_REF_TEXT 参考文本，须与参考音频配对
  GPT_SOVITS  SoVITS 声学模型路径（决定音色）。默认读 config.json 的
              voice.sovits_path，没配则用 models/yin1.pth
  GPT_CONFIG  桌宠 config.json 路径，默认 项目根/config.json

音色切换：改 config.json 的 voice.sovits_path 后重启服务即可。
融合模型在 voice-server\refs\voice-models-blend\ 下（blend_a00~a100）。
"""
import io
import json
import os
import re
import sys
import threading
import time
import wave

# 限制 CPU 线程池，稳控虚拟内存峰值
_GPT_THREADS = os.environ.get("GPT_THREADS") or "2"
for _tk in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
            "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_tk, _GPT_THREADS)
# 默认开启 g2pW 多音字消歧（决定「啊/了/呢/吧/的/得」自然读法）；chinese2.py 内已有 OOM 自动回退 pypinyin
os.environ.setdefault("is_g2pw", "True")

ROOT = os.environ.get("GPT_ROOT", r"E:\dafeiyu-pet\voice-server\refs\voice-models-yin1\yin1")
REPO = os.path.join(ROOT, "GPT-SoVITS")
MODELS = os.path.join(ROOT, "models")
HOST = os.environ.get("GPT_HOST", "127.0.0.1")
PORT = int(os.environ.get("GPT_PORT", "9882"))
MAX_LEN = int(os.environ.get("GPT_MAXLEN", "800"))

REF_AUDIO = os.path.join(MODELS, "ref9s.wav")
REF_TEXT = os.environ.get(
    "GPT_REF_TEXT",
    "动画中的人物，但是我们也要给她空间对不对，不能一直打扰她。")

# ---- 情绪参考音频（每套「参考音频 + 精确对应文本」）----
# 情绪由参考音频的韵律决定，切换参考音频即切换情绪。
EMOTION_REFS_QINGQIU = {
    "neutral":  ("ref_neutral.wav",  "今天天气还不错，我在窗边坐了一会儿。"),
    "happy":    ("ref_happy.wav",    "太好了！你终于回来啦，我等你好久了。"),
    "excited":  ("ref_excited.wav",  "太好了！你终于回来啦，我等你好久了。"),
    "gentle":   ("ref_gentle.wav",   "别急，慢慢来，我陪着你呢。"),
    "calm":     ("ref_calm.wav",     "今天天气还不错，我在窗边坐了一会儿。"),
    "sad":      ("ref_sad.wav",      "算了……反正也没什么大不了的。"),
    "angry":    ("ref_angry.wav",    "你怎么能这样！我真的生气了！"),
    "surprise": ("ref_surprise.wav", "诶？真的吗！你怎么会在这里？"),
    "fearful":  ("ref_fearful.wav",  "有点怕……你确定要走这条路吗？"),
    "serious":  ("ref_serious.wav",  "这件事我需要认真跟你说一下。"),
}
EMOTION_REFS_LISY = {
    "neutral":  ("ref_neutral.wav",  "配音导演和剧组在试音的时候选择我，可能是因为我跟诗雅有贴合的部分。"),
    "calm":     ("ref_neutral.wav",  "配音导演和剧组在试音的时候选择我，可能是因为我跟诗雅有贴合的部分。"),
    "happy":    ("ref_happy.wav",    "哦，没关系，查户口就查户口吧。"),
    "excited":  ("ref_happy.wav",    "哦，没关系，查户口就查户口吧。"),
    "gentle":   ("ref_gentle.wav",   "如果要是对这个有声书不感兴趣的，只是喜欢诗雅的小伙伴，那明天晚上就。"),
    "sad":      ("ref_sad.wav",      "我觉得不管他的正剧结局还是番外结局。"),
    "fearful":  ("ref_sad.wav",      "我觉得不管他的正剧结局还是番外结局。"),
    "angry":    ("ref_angry.wav",    "能用诗雅跟我说喜欢你吗？不可能！"),
    "serious":  ("ref_angry.wav",    "能用诗雅跟我说喜欢你吗？不可能！"),
    "surprise": ("ref_surprise.wav", "我的天哪，真是不看不知道，一看吓一跳！"),
}
# 情绪关键词 → 情绪名（简单规则匹配，不需要额外模型）
EMOTION_KEYWORDS = [
    ("surprise", ("诶", "咦", "啊？", "真的吗", "怎么会", "居然", "竟然", "天哪")),
    ("excited",  ("太好了", "太棒", "耶", "冲", "快点", "终于")),
    ("happy",    ("哈哈", "开心", "高兴", "喜欢", "好呀", "嘻嘻", "嘿嘿")),
    ("sad",      ("算了", "唉", "难过", "失落", "没意思", "无所谓")),
    ("angry",    ("才没有", "才不是", "谁说", "少来", "生气", "讨厌", "烦", "气死", "怎么能", "过分")),
    ("fearful",  ("怕", "害怕", "恐怖", "吓", "不敢")),
    ("gentle",   ("别急", "慢慢", "乖", "安心", "陪着你", "没事的")),
    ("serious",  ("认真", "严肃", "重要", "必须", "注意")),
]


def detect_emotion(text):
    """从文本里猜情绪（规则匹配，0 成本）。猜不出返回 neutral。"""
    t = (text or "")
    for name, kws in EMOTION_KEYWORDS:
        for k in kws:
            if k in t:
                return name
    # 标点提示：多个感叹号 → excited，问号+感叹 → surprise
    if t.count("！") + t.count("!") >= 2:
        return "excited"
    if ("？" in t or "?" in t) and ("！" in t or "!" in t):
        return "surprise"
    return "neutral"


_STAGE_DIR_RE = re.compile(r"[（(\[【\*][^）)\]】\*]{1,16}[）)\]】\*]")
_LEAD_LAUGH_RE = re.compile(
    r"(^|[。！？!?\n]\s*)(?:嘿嘿+|嘻嘻+|呵呵+|哈哈+|噗嗤?|嘤嘤+|额+)[…\.。，,！!~～\s]*"
)


def _clean_for_speech(text):
    """朗读前置清洗（不影响聊天气泡文字）：去动作舞台指示、去生硬书面拟声词、自然化标点节奏。"""
    s = (text or "").strip()
    if not s:
        return s
    # 去括号动作描写，如 (笑)、（叹气）、*摸头*
    s = _STAGE_DIR_RE.sub("", s)
    # 去句首/独立的书面拟声词（情绪已在此前由原文检测完毕）
    s = _LEAD_LAUGH_RE.sub(r"\1", s)
    # 省略号转自然轻停顿逗号；去掉波浪号（避免 TTS 莫名卡顿）
    s = re.sub(r"[…]{1,}|\.{3,}", "，", s)
    s = re.sub(r"[~～]+", "", s)
    # 合并重复标点、清掉开头残留标点
    s = re.sub(r"([，,。！？!?])\1+", r"\1", s)
    s = re.sub(r"^[，,。、\s]+", "", s).strip()
    # 若清洗后无有效字词，回退原文避免空串报错
    if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", s):
        return (text or "").strip()
    return s


def get_emotion_ref(emotion):
    """取某情绪的 (参考音频路径, 参考文本)。文件不存在则回退到默认参考。"""
    item = EMOTION_REFS.get(emotion or "neutral")
    if item:
        p = os.path.join(EMOTION_DIR, item[0])
        if os.path.exists(p):
            return p, item[1]
    return REF_AUDIO, REF_TEXT


def _read_voice_cfg():
    """读桌宠 config.json 的 voice 段（读不到就返回空 dict）。"""
    p = os.environ.get("GPT_CONFIG") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "config.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        v = cfg.get("voice")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _resolve_path_from_cfg(env_key, cfg_key, default_name):
    vcfg = _read_voice_cfg()
    cand = os.environ.get(env_key) or vcfg.get(cfg_key) or default_name
    if not os.path.isabs(cand):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if os.sep in cand or "/" in cand:
            cand = os.path.join(base, cand)
        else:
            cand = os.path.join(MODELS, cand)
    return cand


def _resolve_sovits():
    """决定用哪个 SoVITS 音色模型。"""
    return _resolve_path_from_cfg("GPT_SOVITS", "sovits_path", "yin1.pth")


def _resolve_gpt():
    """决定用哪个 GPT (s1) 语调模型。"""
    return _resolve_path_from_cfg("GPT_S1", "gpt_path", "yin1.ckpt")


def _resolve_emotion_dir():
    """决定情绪参考音频目录。

    默认走 lisY（李诗雅）那套参考音频——当前音色就是 lisY。
    要切回清秋时把 config.json 的 voice.emotion_dir 指到 emotion-refs，
    或用 GPT_EMOTION_DIR 环境变量覆盖。
    """
    return _resolve_path_from_cfg(
        "GPT_EMOTION_DIR", "emotion_dir",
        r"E:\dafeiyu-pet\voice-server\refs\emotion-refs-lisy")


def _load_external_emotion_refs(emo_dir, fallback_map):
    """优先从情绪目录的 refs.json 自动加载配对表，并跳过缺失或时长不在 2.5~10s 的异常参考。"""
    cfg_p = os.path.join(emo_dir, "refs.json")
    raw = None
    if os.path.exists(cfg_p):
        try:
            with open(cfg_p, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            if isinstance(data, dict) and data:
                raw = data
        except Exception:
            raw = None
    src = raw if raw is not None else fallback_map
    out = {}
    for k, v in src.items():
        if not (isinstance(v, (list, tuple)) and len(v) >= 2):
            continue
        fn, txt = str(v[0]).strip(), str(v[1]).strip()
        p = os.path.join(emo_dir, fn)
        if not os.path.exists(p):
            continue
        try:
            with wave.open(p, "rb") as wf:
                dur = wf.getnframes() / float(wf.getframerate() or 1)
            if dur < 2.5 or dur > 10.0:
                continue
        except Exception:
            pass
        out[str(k).strip().lower()] = (fn, txt)
    return out or dict(fallback_map)


GPT_WEIGHTS = _resolve_gpt()
SOVITS_WEIGHTS = _resolve_sovits()
EMOTION_DIR = _resolve_emotion_dir()
_DEFAULT_EMOTION_REFS = (
    EMOTION_REFS_LISY
    if "lisy" in os.path.basename(EMOTION_DIR).lower()
    else EMOTION_REFS_QINGQIU
)
EMOTION_REFS = _load_external_emotion_refs(EMOTION_DIR, _DEFAULT_EMOTION_REFS)
# 若默认 ref9s.wav 不存在，自动回退到当前情绪目录的 ref_neutral.wav
if not os.path.exists(REF_AUDIO):
    _fallback_ref = os.path.join(EMOTION_DIR, "ref_neutral.wav")
    if os.path.exists(_fallback_ref):
        REF_AUDIO = _fallback_ref
        REF_TEXT = EMOTION_REFS["neutral"][1]
# 音色显示名（health 里回显，便于确认当前加载的是哪个）
VOICE_NAME = os.path.splitext(os.path.basename(SOVITS_WEIGHTS))[0]

# 官方代码用相对路径找 assets/pretrained_models，必须切到仓库根目录
os.chdir(REPO)
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "GPT_SoVITS"))
# jieba_fast 在 CPython 3.11 无预编译包，用兼容补丁映射到纯 python jieba
sys.path.insert(0, os.path.join(ROOT, "shims"))
os.environ.setdefault(
    "PYTHONPATH", REPO + os.pathsep + os.path.join(REPO, "GPT_SoVITS"))

# ---- 启动守卫 1：解释器必须是 env311 里的 python ----
# 背景：用系统 python（D:\Program Files (x86)\python.exe）跑本脚本时，
# 会加载到与解释器不匹配的 torch 二进制（c10.dll），Python 层还没来得及
# 报任何错就直接段错误：0xc0000005「指令引用了 0x... 内存。该内存不能为
# written」。这个崩溃无法被 try/except 捕获，只能在加载 torch 之前拦下。
_EXPECTED_PY = os.path.join(ROOT, "env311", "Scripts", "python.exe")
if os.path.normcase(os.path.abspath(sys.executable)) != \
        os.path.normcase(_EXPECTED_PY):
    sys.stderr.write(
        "[gptsovits] 拒绝启动：解释器不对。\n"
        "  当前解释器: %s\n"
        "  要求的解释器: %s\n"
        "  请用「启动GPT语音服务.bat」启动（它强制用上面的解释器）。\n"
        "  用系统 python 跑会加载不匹配的 torch，导致 c10.dll 崩溃。\n"
        % (sys.executable, _EXPECTED_PY))
    sys.exit(1)

# ---- 启动守卫 2：端口已被占用就退出，避免双实例 ----
# 两个实例会争抢 9882，请求随机落到某个实例上；其中一个用错解释器时
# 还会周期性弹「应用程序错误」框，抢游戏/桌面的焦点。
import socket
def _port_busy(port, host="127.0.0.1"):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        return s.connect_ex((host, port)) == 0
    except Exception:
        return False
    finally:
        s.close()

if _port_busy(PORT):
    sys.stderr.write(
        "[gptsovits] 端口 %d 已被占用，服务可能已在运行，本实例退出。\n"
        "  避免双实例争抢端口。\n" % PORT)
    sys.exit(1)

from fastapi import FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

app = FastAPI(title="dafeiyu gptsovits")
_state = {"tts": None, "loaded": False, "loading": False}
_load_lock = threading.Lock()      # 只保护加载
_run_lock = threading.Lock()       # 推理串行：prompt_cache 是共享状态

# 自然口语黄金采样基线（rep=1.30 稳住离散语义帧防碎停顿，speed=1.00 对齐 4.2~4.4 字/秒倾诉节奏）
TUNED_PARAMS = {
    "top_k": int(os.environ.get("GPT_TOP_K", "10")),
    "top_p": float(os.environ.get("GPT_TOP_P", "0.80")),
    "temperature": float(os.environ.get("GPT_TEMP", "0.74")),
    "repetition_penalty": float(os.environ.get("GPT_REP_PENALTY", "1.30")),
    "fragment_interval": float(os.environ.get("GPT_FRAG_INTERVAL", "0.08")),
    "speed_factor": float(os.environ.get("GPT_SPEED", "1.00")),
}

# 全自动按情绪自适应采样（外层已切 <=60 字 cut0 块，内部 fragment_interval=0.08 防止二次叠加停顿）
_EMOTION_SAMPLING = {
    "gentle":   {"top_k": 10, "top_p": 0.80, "temperature": 0.72, "repetition_penalty": 1.30, "fragment_interval": 0.08},
    "sad":      {"top_k": 10, "top_p": 0.80, "temperature": 0.72, "repetition_penalty": 1.30, "fragment_interval": 0.08},
    "fearful":  {"top_k": 10, "top_p": 0.80, "temperature": 0.72, "repetition_penalty": 1.30, "fragment_interval": 0.08},
    "calm":     {"top_k": 10, "top_p": 0.80, "temperature": 0.72, "repetition_penalty": 1.30, "fragment_interval": 0.08},
    "happy":    {"top_k": 12, "top_p": 0.82, "temperature": 0.78, "repetition_penalty": 1.28, "fragment_interval": 0.08},
    "excited":  {"top_k": 12, "top_p": 0.82, "temperature": 0.80, "repetition_penalty": 1.28, "fragment_interval": 0.08},
    "angry":    {"top_k": 12, "top_p": 0.82, "temperature": 0.78, "repetition_penalty": 1.28, "fragment_interval": 0.08},
    "surprise": {"top_k": 12, "top_p": 0.82, "temperature": 0.78, "repetition_penalty": 1.28, "fragment_interval": 0.08},
}


def _tuned_params_for(emotion):
    p = dict(TUNED_PARAMS)
    ov = _EMOTION_SAMPLING.get((emotion or "neutral").lower())
    if ov:
        p.update(ov)
    return p

# 仅在未显式传入 base_speed 时使用（补偿各参考音频自身语速，避免客户端+服务端双重减速）
_EMOTION_SPEED_MULT = {
    "neutral":  1.00,
    "calm":     1.00,
    "happy":    1.03,
    "excited":  1.05,
    "gentle":   1.02,
    "surprise": 1.00,
    "sad":      1.02,
    "fearful":  1.01,
    "angry":    1.02,
    "serious":  1.00,
}


def _effective_speed(emotion, base_speed=None):
    """单点控速：客户端显式传 speed 时直接钳制生效，不再二次乘情绪倍率。"""
    if base_speed is not None:
        try:
            return round(max(0.94, min(1.08, float(base_speed))), 3)
        except Exception:
            pass
    base = float(TUNED_PARAMS.get("speed_factor", 1.00))
    mult = _EMOTION_SPEED_MULT.get((emotion or "neutral").lower(), 1.0)
    return round(max(0.94, min(1.08, base * mult)), 3)


def _speech_rate_cps(speech_text, n_samples, sr):
    """估算实际朗读语速（有效字/秒）；文本太短返回 (0, 0.0)。"""
    n_ch = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", speech_text or ""))
    dur = float(n_samples) / float(sr or 32000)
    if n_ch < 4 or dur <= 0.05:
        return n_ch, 0.0
    return n_ch, n_ch / dur


def _is_speed_abnormal(speech_text, n_samples, sr):
    """检测 GPT 自回归采样偶发语速跑偏（过快吞字 / 过慢拖腔）。"""
    n_ch, cps = _speech_rate_cps(speech_text, n_samples, sr)
    if n_ch < 4 or cps <= 0.0:
        return False, cps
    lo = 1.8 if n_ch <= 8 else 2.4
    hi = 6.2 if n_ch <= 8 else 5.6
    return (cps < lo or cps > hi), cps


def _aux_refs_for(main_ref_path):
    """取同目录下其余纯净参考音频供 v2Pro 多参考融合，稳定锚定原声声纹。"""
    out = []
    main_abs = os.path.normcase(os.path.abspath(main_ref_path)) if main_ref_path else ""
    for emo in ("neutral", "happy", "gentle"):
        item = EMOTION_REFS.get(emo)
        if not item:
            continue
        p = os.path.join(EMOTION_DIR, item[0])
        if os.path.exists(p) and os.path.normcase(os.path.abspath(p)) != main_abs:
            if p not in out:
                out.append(p)
    return out[:2]

# 常用短句 LRU 内存+磁盘缓存（命中 <5ms，免重复 CPU 推理）
from collections import OrderedDict  # noqa: E402
import hashlib  # noqa: E402
_CACHE_LOCK = threading.Lock()
_MEM_CACHE = OrderedDict()   # key -> raw int16 PCM bytes (32kHz mono)
_MEM_CACHE_MAX = 64
_DISK_CACHE_MAX = 200
_CACHE_MAX_CHARS = 60
_CACHE_STATS = {"hits": 0, "misses": 0}
_CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "voice-server", "cache", "tts_cache")
os.makedirs(_CACHE_DIR, exist_ok=True)


def _cache_key(text, emo, ref_wav, ref_txt, speed=None):
    try:
        st = os.stat(ref_wav)
        ref_sig = "%s:%d:%d" % (os.path.basename(ref_wav), st.st_size, int(st.st_mtime))
    except Exception:
        ref_sig = os.path.basename(ref_wav)
    sig = "|".join([
        "v5_dualband_debreath",
        VOICE_NAME,
        os.path.basename(GPT_WEIGHTS),
        os.path.basename(EMOTION_DIR),
        str(emo),
        ref_sig,
        str(ref_txt),
        str(TUNED_PARAMS["temperature"]),
        str(TUNED_PARAMS["top_p"]),
        str(TUNED_PARAMS["top_k"]),
        str(_effective_speed(emo, speed)),
        text,
    ])
    return hashlib.sha1(sig.encode("utf-8")).hexdigest()[:24]


def _cache_get(key):
    with _CACHE_LOCK:
        pcm = _MEM_CACHE.get(key)
        if pcm is not None:
            _MEM_CACHE.move_to_end(key)
            _CACHE_STATS["hits"] += 1
            return pcm
    disk_p = os.path.join(_CACHE_DIR, key + ".pcm")
    if os.path.exists(disk_p):
        try:
            pcm = open(disk_p, "rb").read()
            if len(pcm) >= 3200:
                with _CACHE_LOCK:
                    _MEM_CACHE[key] = pcm
                    _MEM_CACHE.move_to_end(key)
                    while len(_MEM_CACHE) > _MEM_CACHE_MAX:
                        _MEM_CACHE.popitem(last=False)
                    _CACHE_STATS["hits"] += 1
                return pcm
        except Exception:
            pass
    with _CACHE_LOCK:
        _CACHE_STATS["misses"] += 1
    return None


def _cache_put(key, pcm_bytes, text_len):
    if not pcm_bytes or len(pcm_bytes) < 3200 or text_len > _CACHE_MAX_CHARS:
        return
    with _CACHE_LOCK:
        _MEM_CACHE[key] = pcm_bytes
        _MEM_CACHE.move_to_end(key)
        while len(_MEM_CACHE) > _MEM_CACHE_MAX:
            _MEM_CACHE.popitem(last=False)
    try:
        disk_p = os.path.join(_CACHE_DIR, key + ".pcm")
        with open(disk_p, "wb") as fp:
            fp.write(pcm_bytes)
        # 超过上限时按修改时间清理最旧条目
        files = [os.path.join(_CACHE_DIR, f) for f in os.listdir(_CACHE_DIR) if f.endswith(".pcm")]
        if len(files) > _DISK_CACHE_MAX:
            files.sort(key=lambda p: os.path.getmtime(p))
            for old in files[: len(files) - _DISK_CACHE_MAX]:
                try:
                    os.remove(old)
                except OSError:
                    pass
    except Exception:
        pass


def _trim_edges_pcm(y, sr, pad_head_ms=40, pad_tail_ms=50, thresh=0.008):
    """裁掉句首/句尾多余死寂静音，保留自然呼吸余量（纯 numpy，<0.3ms）。"""
    import numpy as np
    win = max(1, int(sr * 0.01))
    n_fr = y.size // win
    if n_fr < 4:
        return y
    frames = y[:n_fr * win].reshape(n_fr, win)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    pk = float(rms.max()) if rms.size else 0.0
    cut = max(thresh, pk * 0.02)
    idx = np.where(rms >= cut)[0]
    if idx.size == 0:
        return y
    i0 = max(0, int(idx[0]) * win - int(sr * pad_head_ms / 1000.0))
    i1 = min(y.size, int(idx[-1] + 1) * win + int(sr * pad_tail_ms / 1000.0))
    return y[i0:i1]


def _biquad_peaking(fc, gain_db, q, sr):
    """标准 RBJ 参量均衡器二阶节系数（零额外依赖）。"""
    import math
    a = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * fc / float(sr)
    sn, cs = math.sin(w0), math.cos(w0)
    alpha = sn / (2.0 * q)
    b0 = 1.0 + alpha * a
    b1 = -2.0 * cs
    b2 = 1.0 - alpha * a
    a0 = 1.0 + alpha / a
    a1 = -2.0 * cs
    a2 = 1.0 - alpha / a
    return [b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]


def _pink_room_tone(n_samples, sr=32000, level_db=-64.0, seed=42):
    """生成柔和滤波的极微粉红底噪（-64 dBFS），消除段间数学绝对静音(-inf dB)割裂感。"""
    import numpy as np
    if n_samples <= 0:
        return np.zeros(0, dtype=np.float32)
    rng = np.random.default_rng(seed)
    w = rng.normal(0.0, 1.0, size=n_samples).astype(np.float32)
    try:
        from scipy.signal import lfilter
        # 1 阶低通滚降（~380Hz）模拟温暖近讲房间本底空气感
        b = [0.072]
        a = [1.0, -0.928]
        p = lfilter(b, a, w).astype(np.float32)
    except Exception:
        p = w
    rms = float(np.sqrt(np.mean(p ** 2))) + 1e-9
    target_rms = 10.0 ** (level_db / 20.0)
    return p * (target_rms / rms)


def _soft_compress(y, sr=32000, threshold_db=-18.0, ratio=1.6, max_gr_db=2.5):
    """慢启动软膝盖动态压缩（<1ms）：平滑尖峰，保留关键词轻重音与尾音气声落差。"""
    import numpy as np
    if y.size < 256:
        return y
    win = max(1, int(sr * 0.02))  # 20ms 慢启动包络
    abs_y = np.abs(y)
    kernel = np.ones(win, dtype=np.float32) / float(win)
    env = np.convolve(abs_y, kernel, mode="same") + 1e-7
    env_db = 20.0 * np.log10(env)
    over = np.maximum(0.0, env_db - threshold_db)
    gr_db = np.minimum(max_gr_db, over * (1.0 - 1.0 / float(ratio)))
    gain = np.power(10.0, -gr_db / 20.0).astype(np.float32)
    return y * gain


_INTERJECTION_HEADS = frozenset("嗯哦啊唉诶哎呀哈哟唔嘿喂嗨")
_HANZI_RE = re.compile(r"[\u4e00-\u9fff]")
_CLAUSE_SPLIT_RE = re.compile(r"[，,。！？!?；;：:…\n]")


def _extract_breath_features(y, sr):
    """32ms 窗 / 10ms 步长提取 120-10000Hz 三频段占比、RMS、ZCR 与 90 分位活跃电平。"""
    import numpy as np
    hop = max(1, int(sr * 0.010))
    win = max(hop, int(sr * 0.032))
    if y.size < win + hop * 4:
        return None
    n_fr = (y.size - win) // hop + 1
    w_hann = np.hanning(win).astype(np.float32)
    freqs = np.fft.rfftfreq(win, d=1.0 / float(sr))
    m_lo = (freqs >= 120) & (freqs <= 1200)
    m_mid = (freqs > 1200) & (freqs < 3000)
    m_hi = (freqs >= 3000) & (freqs <= 10000)
    m_band = (freqs >= 120) & (freqs <= 10000)

    rms = np.zeros(n_fr, dtype=np.float32)
    zcr = np.zeros(n_fr, dtype=np.float32)
    lo_r = np.zeros(n_fr, dtype=np.float32)
    mid_r = np.zeros(n_fr, dtype=np.float32)
    hi_r = np.zeros(n_fr, dtype=np.float32)

    for i in range(n_fr):
        fr = y[i * hop: i * hop + win]
        rms[i] = float(np.sqrt(np.mean(fr ** 2)))
        zcr[i] = float(np.mean(fr[:-1] * fr[1:] < 0))
        sp = np.abs(np.fft.rfft(fr * w_hann)) ** 2
        tot = float(np.sum(sp[m_band])) + 1e-12
        lo_r[i] = float(np.sum(sp[m_lo])) / tot
        mid_r[i] = float(np.sum(sp[m_mid])) / tot
        hi_r[i] = float(np.sum(sp[m_hi])) / tot

    voiced_rms = rms[(lo_r >= 0.65) & (rms > 0.012)]
    ref_rms = float(np.percentile(voiced_rms, 90)) if voiced_rms.size >= 8 else float(
        np.percentile(rms, 90)) if rms.size else 0.08
    ref_rms = max(ref_rms, 0.02)
    return hop, rms, zcr, lo_r, mid_r, hi_r, ref_rms


def _suppress_internal_breaths(y, sr=32000, text="", gain_db=-18.0):
    """双频段全轨吸气抑制（<2ms）：
    - 中频气流带（1.2-3.0kHz, mid>=0.45, lo<=0.38, hi<=0.35, zcr<=0.26）精准命中 00:09/00:14 类轻吸气；
    - 高频嘶气带（3-10kHz, hi>=0.42, lo<=0.38）兜底金属吸气；
    - 严格双门控（100~650ms、gap_after>=35ms、后方 600ms 内仍有主语音防削尾），绝不误伤 h/f/p/t/k/s/sh。
    """
    import numpy as np
    feats = _extract_breath_features(y, sr)
    if feats is None:
        return y
    hop, rms, zcr, lo_r, mid_r, hi_r, ref_rms = feats
    n_fr = rms.size
    sil_th = min(0.0055, max(0.0035, ref_rms * 0.04))
    br_hi = min(0.035, ref_rms * 0.25)

    is_sil = rms < sil_th
    is_voiced = (lo_r >= 0.65) & (rms > ref_rms * 0.20)
    in_amp = (rms >= sil_th * 0.85) & (rms <= br_hi)
    is_mid = in_amp & (mid_r >= 0.44) & (lo_r <= 0.40) & (hi_r <= 0.35) & (zcr <= 0.26)
    is_hf = in_amp & (hi_r >= 0.42) & (lo_r <= 0.38)
    is_br = is_mid | is_hf

    out = y.copy()
    scale = float(10.0 ** (gain_db / 20.0))
    fade_samp = int(sr * 0.015)

    i = 0
    while i < n_fr:
        if not is_br[i]:
            i += 1
            continue
        s = i
        while i < n_fr and (not is_voiced[i]) and (is_br[i] or (i + 1 < n_fr and is_br[i + 1])):
            i += 1
        e = i
        dur_ms = (e - s) * 10.0
        if dur_ms < 100.0 or dur_ms > 650.0 or int(np.sum(is_br[s:e])) < 5:
            continue

        # 跳过吸气边缘 <=3 帧低能量衰减过渡，再统计前后静默谷
        k = s - 1
        while k >= 0 and (not is_sil[k]) and (not is_voiced[k]) and rms[k] < sil_th * 1.8 and (s - 1 - k) < 3:
            k -= 1
        gb = 0
        while k >= 0 and is_sil[k]:
            gb += 1
            k -= 1
        k = e
        while k < n_fr and (not is_sil[k]) and (not is_voiced[k]) and rms[k] < sil_th * 1.8 and (k - e) < 3:
            k += 1
        ga = 0
        while k < n_fr and is_sil[k]:
            ga += 1
            k += 1
        gb_ms, ga_ms = gb * 10.0, ga * 10.0
        if ga_ms < 35.0 or (gb_ms < 25.0 and s > 8 and not (ga_ms >= 50.0 and dur_ms >= 150.0)):
            continue
        tail_end = min(n_fr, k + 60)
        if not bool(np.any(is_voiced[k: tail_end])):
            continue

        cut_s, cut_e = s * hop, min(e * hop, out.size)
        seg_len = cut_e - cut_s
        if seg_len < int(sr * 0.050):
            continue
        env = np.full(seg_len, scale, dtype=np.float32)
        f = min(fade_samp, seg_len // 2)
        if f > 0:
            ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, f, dtype=np.float32)))
            env[:f] = scale + (1.0 - scale) * ramp
            env[-f:] = scale + (1.0 - scale) * ramp[::-1]
        out[cut_s:cut_e] *= env
        kind = "mid" if float(np.mean(is_mid[s:e])) >= float(np.mean(is_hf[s:e])) else "hf"
        _log("[breath-%s] %.0f-%.0fms dur=%.0fms gb=%.0fms ga=%.0fms" % (
            kind, cut_s * 1000.0 / sr, cut_e * 1000.0 / sr, dur_ms, gb_ms, ga_ms))
    return out


def _trim_head_sigh(y, sr=32000, text=""):
    """裁掉块首偶发孤立短叹气（如 00:00 '哎' + >=150ms 静默谷 -> '是的'），
    对短句(<8字)与真实语气词开头('嗯，好的'/'哦，对')100% 放行，并向左回溯保留首字清声母。
    """
    import numpy as np
    cleaned = (text or "").strip()
    if len(_HANZI_RE.findall(cleaned)) < 8:
        return y
    fc = _CLAUSE_SPLIT_RE.split(cleaned, maxsplit=1)[0].strip()
    fc_hz = _HANZI_RE.findall(fc)
    if len(fc_hz) <= 1 or fc_hz[0] in _INTERJECTION_HEADS:
        return y

    feats = _extract_breath_features(y, sr)
    if feats is None:
        return y
    hop, rms, _zcr, lo_r, _mid_r, _hi_r, ref_rms = feats
    n_fr = rms.size
    sil_th = min(0.004, ref_rms * 0.04)
    is_sil = rms < sil_th
    is_voiced = (lo_r >= 0.65) & (rms > ref_rms * 0.20)
    scan_f = min(n_fr, 70)  # 前 700ms

    s = 0
    while s < scan_f and is_sil[s]:
        s += 1
    if s >= scan_f:
        return y
    e = s
    while e < n_fr and not is_sil[e]:
        e += 1
    burst_ms = (e - s) * 10.0
    if burst_ms < 40.0 or burst_ms > 280.0:
        return y

    g_end = e
    while g_end < n_fr and is_sil[g_end]:
        g_end += 1
    gap_ms = (g_end - e) * 10.0
    if gap_ms < 150.0 or g_end >= n_fr:
        return y
    if float(np.mean(rms[s:e])) > ref_rms * 0.55:
        return y

    v_idx = g_end
    while v_idx < n_fr and not is_voiced[v_idx]:
        v_idx += 1
    if v_idx >= n_fr:
        return y

    sp_start = v_idx
    while sp_start > g_end and (v_idx - sp_start) < 16 and not is_sil[sp_start - 1]:
        sp_start -= 1
    cut_to = max(0, sp_start * hop - int(sr * 0.045))
    if cut_to <= e * hop or cut_to >= y.size - int(sr * 0.20):
        return y

    _log("[head-sigh-trim] burst=%.0f-%.0fms gap=%.0fms cut_to=%.0fms fc=%s" % (
        s * 10.0, e * 10.0, gap_ms, cut_to * 1000.0 / sr, fc[:8]))
    trimmed = y[cut_to:].copy()
    fi = min(int(sr * 0.012), trimmed.size)
    if fi > 0:
        trimmed[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    return trimmed


def _deess_eq(y, sr=32000):
    """轻度去齿音（<0.5ms）：7.0kHz -2.0dB 宽 Q 驯服高频嘶气，不闷人声。"""
    try:
        from scipy.signal import sosfilt
        import numpy as np
        sos = np.array([_biquad_peaking(7000.0, -2.0, 1.1, sr)], dtype=np.float64)
        return sosfilt(sos, y.astype(np.float64)).astype(np.float32)
    except Exception:
        return y


def _polish_pcm(pcm, sr=32000, trim_silence=True, text=""):
    """纯 CPU 严格顺序声学后处理（<2.5ms）：
    去直流 -> 85Hz 高通 -> 块首吸气抑制 -> 头尾精修(45/75ms) -> 活跃响度统一(0.14)
    -> 轻去齿音(7kHz -2dB) -> 1.6:1 软压缩 -> 最后铺 -68dBFS 粉红底噪桥 + 20ms 余弦防咔哒。
    """
    import numpy as np
    x = np.asarray(pcm, dtype=np.float32)
    if x.size == 0:
        return np.zeros(0, dtype=np.int16)
    if float(np.abs(x).max()) > 1.5:
        x = x / 32768.0
    x = x - float(np.mean(x))
    # 1 阶高通 (~85 Hz) 切亚低频轰鸣
    rc = 1.0 / (2.0 * np.pi * 85.0)
    dt = 1.0 / float(sr)
    alpha = rc / (rc + dt)
    try:
        from scipy.signal import lfilter
        y = lfilter([alpha, -alpha], [1.0, -alpha], x).astype(np.float32)
    except Exception:
        y = x
    if trim_silence:
        y = _suppress_internal_breaths(y, sr=sr, text=text, gain_db=-18.0)
        y = _trim_head_sigh(y, sr=sr, text=text)
        y = _trim_edges_pcm(y, sr, pad_head_ms=45, pad_tail_ms=75)
    # 按活跃语音帧算 RMS（目标 ~-19 LUFS，防跨情绪/跨块音量跳变）
    active = y[np.abs(y) > 0.015]
    rms = float(np.sqrt(np.mean(active ** 2))) if active.size >= 128 else float(
        np.sqrt(np.mean(y ** 2)))
    if rms > 0.015:
        gain = min(0.14 / rms, 2.2)
        y = y * gain
    # 轻去齿音 + 软压缩，最后才铺 -68 dBFS 连续粉红底噪（防压缩器泵大底噪）
    y = _deess_eq(y, sr)
    y = _soft_compress(y, sr, threshold_db=-18.0, ratio=1.6, max_gr_db=2.5)
    y = y + _pink_room_tone(y.size, sr=sr, level_db=-68.0, seed=int(y.size) % 997 + 7)
    # 透明峰值保护
    pk = float(np.max(np.abs(y))) if y.size else 0.0
    if pk > 0.92:
        y = y * (0.92 / pk)
    fn = min(int(0.020 * sr), y.size // 4)
    if fn > 0:
        t = np.linspace(0.0, np.pi, fn, dtype=np.float32)
        fi = 0.5 * (1.0 - np.cos(t))
        y[:fn] *= fi
        y[-fn:] *= fi[::-1]
    return np.clip(y * 32767.0, -32768, 32767).astype(np.int16)


def _log(msg):
    print("[gptsovits] %s" % msg, flush=True)


def _write_err(where, ex):
    import traceback
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "gptsovits_error.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n===== %s @ %s =====\n"
                    % (where, time.strftime("%Y-%m-%d %H:%M:%S")))
            f.write(traceback.format_exc())
        _log("%s 失败: %s" % (where, ex))
    except Exception:
        pass


def _patch_fast_langdetect():
    """避免 split_lang 加载 130MB full fasttext 模型触发 Windows MemoryError: bad allocation。"""
    try:
        import fast_langdetect as _fld
        _orig = getattr(_fld, "detect", None)
        if not callable(_orig) or getattr(_fld, "_dfy_patched", False):
            return

        def _safe_detect(text, *a, **kw):
            t = str(text or "")
            zh = len(re.findall(r"[\u4e00-\u9fff]", t))
            jp = len(re.findall(r"[\u3040-\u30ff]", t))
            ko = len(re.findall(r"[\uac00-\ud7af]", t))
            en = len(re.findall(r"[A-Za-z]", t))
            if jp > 0 and jp >= zh:
                lang = "ja"
            elif ko > 0 and ko >= zh:
                lang = "ko"
            elif zh > 0 or en == 0:
                lang = "zh"
            else:
                lang = "en"
            return [{"lang": lang, "score": 1.0}]

        _fld.detect = _safe_detect
        _fld._dfy_patched = True
    except Exception:
        pass


def _patch_g2pw_safe():
    """限制 ONNX 线程与内存池，避免 g2pW.onnx 触发 Windows bad allocation；
    若极端低内存下仍加载失败，自动降级 pypinyin，保证语音链路不断。
    """
    try:
        import onnxruntime as _ort
        if getattr(_ort, "_dfy_patched", False):
            return
        _orig_sess = _ort.InferenceSession

        def _safe_sess(path_or_bytes, sess_options=None, *a, **kw):
            if sess_options is None:
                sess_options = _ort.SessionOptions()
            try:
                sess_options.intra_op_num_threads = 2
                sess_options.inter_op_num_threads = 1
                sess_options.enable_cpu_mem_arena = False
                sess_options.enable_mem_pattern = False
            except Exception:
                pass
            return _orig_sess(path_or_bytes, sess_options=sess_options, *a, **kw)

        _ort.InferenceSession = _safe_sess
        _ort._dfy_patched = True
    except Exception:
        pass


def _build_tts():
    """构建 TTS 实例（CPU 模式，version=v2Pro 对应训练时的版本）。"""
    _patch_fast_langdetect()
    _patch_g2pw_safe()
    from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config
    cfg = TTS_Config({"custom": {
        "device": "cpu",          # 本机无 NVIDIA 显卡，只能 CPU
        "is_half": False,         # CPU 不支持半精度，必须 False
        "version": "v2Pro",
        "t2s_weights_path": GPT_WEIGHTS,
        "vits_weights_path": SOVITS_WEIGHTS,
        "cnhuhbert_base_path": os.path.join(
            "GPT_SoVITS", "pretrained_models", "chinese-hubert-base"),
        "bert_base_path": os.path.join(
            "GPT_SoVITS", "pretrained_models", "chinese-roberta-wwm-ext-large"),
    }})
    _log("device=%s is_half=%s version=%s"
         % (cfg.device, cfg.is_half, cfg.version))
    t0 = time.time()
    tts = TTS(cfg)
    _log("模型加载完成 %.1f 秒" % (time.time() - t0))
    return tts


# ---- 多情绪参考特征内存预缓存（拆至 _gptsovits_ref_cache.py 守住行数预算） ----
_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
from _gptsovits_ref_cache import (  # noqa: E402
    _REF_CACHE, _REF_CACHE_LOCK, _REF_CACHE_STATS, _apply_ref_cache_with_text,
    _normalize_prompt_text, _ref_cache_get, _ref_cache_key, _ref_cache_reset,
    _ref_cache_snapshot, prewarm_one_ref as _prewarm_one_ref_impl,
    ref_cache_size, warm_emotion_refs as _warm_emotion_refs_impl,
)


def _prewarm_one_ref(tts, ref_wav, ref_txt):
    return _prewarm_one_ref_impl(tts, ref_wav, ref_txt, _run_lock, _log)


def warm_emotion_ref_cache(tts=None, only_missing=True):
    """可控预热各情绪参考特征；DFY_PREWARM_REFS=0 可关，无模型/不支持时优雅跳过。"""
    tts_obj = tts if tts is not None else _state.get("tts")
    return _warm_emotion_refs_impl(tts_obj, EMOTION_DIR, EMOTION_REFS, _run_lock, _log, only_missing=only_missing)


def _load_model():
    """加载模型（首次较慢，之后常驻），并预热默认参考音频减少首句延迟。"""
    if _state["loaded"]:
        return
    with _load_lock:
        if _state["loaded"]:
            return
        _state["loading"] = True
        try:
            tts = _build_tts()
            if os.path.exists(REF_AUDIO):
                try:
                    t_w = time.time()
                    tts.set_ref_audio(REF_AUDIO)
                    _log("参考音频预热完成 %.2f 秒 (%s)" % (
                        time.time() - t_w, os.path.basename(REF_AUDIO)))
                except Exception as ex:
                    _log("参考音频预热跳过: %s" % ex)
            _state["tts"] = tts
            _state["loaded"] = True
            # 模型就绪后异步预热各情绪参考特征（DFY_PREWARM_REFS=0 可关；失败不影响主服务）
            try:
                threading.Thread(target=warm_emotion_ref_cache, kwargs={"tts": tts}, daemon=True).start()
            except Exception as ex:
                _log("情绪参考后台预热启动失败: %s" % ex)
        finally:
            _state["loading"] = False


def _wav_bytes(pcm, sr):
    """int16 波形 → WAV 字节。

    注意：TTS.run() 产出的是 **int16**，不能再乘 32768，
    否则每个采样都会顶到满量程造成爆音。
    """
    import numpy as np
    a = np.asarray(pcm)
    if a.dtype != np.int16:
        a = np.clip(a.astype("float32"), -1.0, 1.0)
        a = (a * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(a.tobytes())
    return buf.getvalue()


def _run_tts_once(tts, req_inputs):
    """执行一次串行合成并释放中间张量；遇 g2pW 内存不足自动降级 pypinyin 重试。"""
    import gc
    import numpy as np

    def _exec():
        with _run_lock:
            # 参考特征预缓存命中：整份 prompt_cache 快照浅拷贝回 tts，底层跳过 set_ref_audio 与 BERT；
            # 未命中则照常跑一轮（并把刚编码好的 prompt_cache 补拍入池）。
            ref_wav = str(req_inputs.get("ref_audio_path") or ""); ref_txt = str(req_inputs.get("prompt_text") or "")
            key = _ref_cache_key(ref_wav, ref_txt, str(req_inputs.get("prompt_lang") or "zh"))
            with _REF_CACHE_LOCK:
                snap = _REF_CACHE.get(key) if key is not None else None
                if key is not None: _REF_CACHE_STATS["hits" if snap is not None else "misses"] += 1
            if snap is not None:
                _apply_ref_cache_with_text(tts, snap, ref_txt)
            out_chunks = []
            out_sr = 32000
            for out_sr, audio in tts.run(req_inputs):
                out_chunks.append(audio)
            if snap is None and key is not None:
                fresh = _ref_cache_snapshot(tts)
                if fresh:
                    with _REF_CACHE_LOCK: _REF_CACHE[key] = fresh; _REF_CACHE_STATS["encodes"] += 1
        if not out_chunks:
            raise RuntimeError("推理没有产出音频")
        out_pcm = _polish_pcm(
            np.concatenate([np.asarray(c) for c in out_chunks]),
            out_sr,
            text=str(req_inputs.get("text") or ""),
        )
        del out_chunks
        gc.collect()
        return out_pcm, out_sr

    try:
        return _exec()
    except Exception as ex:
        msg = str(ex)
        if "g2pW" in msg or "bad allocation" in msg:
            disabled = False
            for mname, mod in list(sys.modules.items()):
                if (mname == "chinese2" or mname.endswith(".chinese2")) and getattr(mod, "is_g2pw", False):
                    setattr(mod, "is_g2pw", False)
                    disabled = True
            if disabled:
                _log("g2pW 内存不足，已自动降级 pypinyin 重试")
                return _exec()
        raise


_PROSODY_SENT_RE = re.compile(r"[^。！？!?\n…]+(?:[。！？!?…]+|\n+|$)")
_CALM_FAMILY = frozenset({"sad", "gentle", "calm", "fearful"})


def _punctuation_pause_ms(text, base_ms=None):
    """差异化标点停顿 + ±15% 确定性微抖动（打破 500ms 节拍器感，拉开疏密呼吸对比）。"""
    s = (text or "").strip()
    if not s:
        return 0
    if s.endswith(("……", "...", "…", "——")):
        ms = 660
    elif s.endswith(("？", "?", "！", "!")):
        ms = 400
    elif s.endswith("。"):
        ms = 360
    elif s.endswith(("，", ",", "；", ";", "、")):
        ms = 200
    else:
        ms = 280
    # ±15% 确定性微扰动，打破等时机械感
    h = int(hashlib.md5(s.encode("utf-8")).hexdigest()[:4], 16)
    jitter = 0.85 + (h % 31) * 0.01  # [0.85, 1.15]
    return max(150, min(820, int(ms * jitter)))


def _split_prosody_chunks(text, first_max=46, chunk_max=60):
    """均衡 2 块切分（替代硬 cut3）：
    - <=58 字直接整段 cut0 一次推理；
    - 59~115 字均衡切 2 块（如 104 字独白：前 2 句 45 字 + 后 4 句 59 字），减少上下文清零与吸气风险。
    """
    s = (text or "").strip()
    if not s:
        return []
    if len(s) <= 58:
        return [s]
    raw_sents = [m.group(0).strip() for m in _PROSODY_SENT_RE.finditer(s) if m.group(0).strip()]
    if len(raw_sents) <= 1:
        return [s]
    chunks = []
    cur = ""
    for sent in raw_sents:
        limit = first_max if not chunks else chunk_max
        if not cur:
            cur = sent
        elif len(cur) + len(sent) <= limit:
            cur = cur + sent
        else:
            chunks.append(cur)
            cur = sent
    if cur:
        if chunks and len(cur) <= 18 and len(chunks[-1]) + len(cur) <= 64:
            chunks[-1] = chunks[-1] + cur
        else:
            chunks.append(cur)
    return chunks


def _coalesce_segments(segments, default_emotion="", default_speed=None, first_max=46, chunk_max=60):
    """整段单情绪锁 + 均衡长块合并：
    硬不变量：单次连贯回复/独白强制锁定唯一主情绪（按字数加权，悲伤/抒情优先于 gentle），
    彻底根绝段内切换 ref_audio 导致的“前一句带笑、后一句变脸”精神分裂听感。
    """
    cleaned = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        t = str(seg.get("text") or "").strip()
        if not t:
            continue
        emo = str(seg.get("emotion") or default_emotion or "neutral").strip().lower()
        sp = seg.get("speed") if seg.get("speed") is not None else default_speed
        pms = seg.get("pause_ms")
        cleaned.append({"text": t, "emotion": emo, "speed": sp, "pause_ms": pms})
    if not cleaned:
        return []

    # 计算整段主情绪（字数最多；若含 sad 且总长 <=180 字，锁定 sad 防 gentle 误切带笑）
    emo_chars = {}
    for s in cleaned:
        emo_chars[s["emotion"]] = emo_chars.get(s["emotion"], 0) + len(s["text"])
    total_chars = sum(emo_chars.values())
    if "sad" in emo_chars and emo_chars["sad"] >= total_chars * 0.30:
        locked_emo = "sad"
    else:
        locked_emo = max(emo_chars.items(), key=lambda kv: kv[1])[0]
    for s in cleaned:
        s["emotion"] = locked_emo

    if len(cleaned) <= 1:
        return cleaned

    merged = []
    for seg in cleaned:
        if not merged:
            merged.append(dict(seg))
            continue
        prev = merged[-1]
        limit = first_max if len(merged) == 1 else chunk_max
        eff_limit = 64 if (seg is cleaned[-1] and len(seg["text"]) <= 18) else limit
        if len(prev["text"]) + len(seg["text"]) <= eff_limit:
            prev["text"] = prev["text"] + seg["text"]
            prev["pause_ms"] = seg["pause_ms"]
            if prev["speed"] is not None and seg["speed"] is not None:
                prev["speed"] = round((float(prev["speed"]) + float(seg["speed"])) * 0.5, 3)
        else:
            merged.append(dict(seg))
    return merged


def _synthesize_single_chunk_pcm(tts, speech_text, _emo, _ref_wav, _ref_txt, speed=None):
    """单块（<=60字）直接 cut0 推理 + 语速异常自动稳态重试。"""
    import numpy as np

    eff_speed = _effective_speed(_emo, speed)
    # 块内已控长在 <=60 字，直接 cut0 让 s1 一次性贯通整块韵律，消除句号处冷启动重置
    split_method = "cut0" if len(speech_text) <= 62 else "cut3"
    inputs = {
        "text": speech_text,
        "text_lang": "zh",
        "ref_audio_path": _ref_wav,
        "aux_ref_audio_paths": [],
        "prompt_text": _ref_txt,
        "prompt_lang": "zh",
        "text_split_method": split_method,
        "batch_size": 1,
        "seed": -1,
        "parallel_infer": False,
        **_tuned_params_for(_emo),
        "speed_factor": eff_speed,
    }
    pcm, sr = _run_tts_once(tts, inputs)
    abnormal, cps = _is_speed_abnormal(speech_text, len(pcm), sr)
    if abnormal:
        _log("语速异常（%.1f 字/秒，speed=%.2f），稳态重试一次" % (cps, eff_speed))
        retry_inputs = dict(inputs)
        retry_inputs["temperature"] = 0.55
        retry_inputs["top_k"] = 6
        retry_inputs["top_p"] = 0.76
        retry_inputs["speed_factor"] = round(
            eff_speed * (0.90 if cps > 5.2 else 1.08), 3)
        try:
            pcm2, sr2 = _run_tts_once(tts, retry_inputs)
            _, cps2 = _speech_rate_cps(speech_text, len(pcm2), sr2)
            if cps2 > 0 and abs(cps2 - 4.0) < abs(cps - 4.0):
                pcm, sr, cps = pcm2, sr2, cps2
                _log("稳态重试采用（%.1f 字/秒）" % cps)
        except Exception:
            pass
    return pcm, sr, cps


def _synthesize_pcm(text, emotion=None, ref_path="", ref_text=None, speed=None):
    """合成语音，返回 (int16_pcm_ndarray, sr)。自动按 35~56 字渐进长块 cut0 推理。"""
    _load_model()
    tts = _state["tts"]
    if tts is None:
        raise RuntimeError("模型未加载")

    _emo = (emotion or "").strip().lower() or detect_emotion(text)
    speech_text = _clean_for_speech(text)
    if ref_path and os.path.exists(ref_path):
        _ref_wav = ref_path
        _ref_txt = REF_TEXT if ref_text is None else str(ref_text)
        _emo = "forced"
    else:
        if _emo not in EMOTION_REFS:
            _emo = "neutral"
        _ref_wav, _ref_txt = get_emotion_ref(_emo)
    _log("情绪=%s 参考=%s 朗读=%s" % (_emo, os.path.basename(_ref_wav), speech_text[:30]))

    ckey = _cache_key(speech_text, _emo, _ref_wav, _ref_txt, speed=speed)
    cached = _cache_get(ckey)
    if cached is not None:
        import numpy as np
        pcm = np.frombuffer(cached, dtype=np.int16)
        _log("缓存命中 (<5ms) %d 采样点" % len(pcm))
        return pcm, 32000

    import numpy as np

    t0 = time.time()
    chunks = _split_prosody_chunks(speech_text)
    if len(chunks) <= 1:
        pcm, sr, cps = _synthesize_single_chunk_pcm(
            tts, speech_text, _emo, _ref_wav, _ref_txt, speed=speed)
    else:
        parts = []
        sr = 32000
        for ci, ctxt in enumerate(chunks):
            cpcm, sr, _ = _synthesize_single_chunk_pcm(
                tts, ctxt, _emo, _ref_wav, _ref_txt, speed=speed)
            parts.append(cpcm)
            if ci < len(chunks) - 1:
                sil = _silence_pcm(_punctuation_pause_ms(ctxt), sr)
                if sil.size > 0:
                    parts.append(sil)
        pcm = np.concatenate(parts)
        _, cps = _speech_rate_cps(speech_text, len(pcm), sr)

    if sr == 32000:
        _cache_put(ckey, pcm.tobytes(), len(text))
    dt = time.time() - t0
    _log("合成完成 %.1f 秒  %d Hz  %d 采样点  %d块  %.1f字/秒  峰值 %.3f RMS %.4f" % (
        dt, sr, len(pcm), max(1, len(chunks)), cps, float(np.abs(pcm).max())/32768,
        float(np.sqrt((pcm.astype(np.float64)**2).mean()))/32768))
    return pcm, sr


def _silence_pcm(ms, sr=32000):
    """生成 -64 dBFS 柔和粉红房间空气底噪，与片段内底噪桥无缝衔接。"""
    import numpy as np
    n = int(max(0, min(1500, int(ms or 0))) * int(sr or 32000) / 1000)
    if n <= 0:
        return np.zeros(0, dtype=np.int16)
    noise = _pink_room_tone(n, sr=sr, level_db=-68.0, seed=(n % 997) + 13)
    return np.clip(noise * 32767.0, -32768, 32767).astype(np.int16)


def _iter_segment_pcm(segments, default_emotion="", ref_path="", ref_text=None, default_speed=None):
    """自动合并兼容情绪段为 35~56 字连贯长块，依次产出 (pcm_int16, sr) 与标点感知自然呼吸停顿。"""
    merged = _coalesce_segments(
        segments, default_emotion=default_emotion, default_speed=default_speed)
    for idx, seg in enumerate(merged):
        seg_text = seg["text"]
        seg_emo = seg["emotion"]
        seg_sp = seg["speed"]
        pcm, sr = _synthesize_pcm(
            seg_text, emotion=seg_emo, ref_path=ref_path,
            ref_text=ref_text, speed=seg_sp)
        yield pcm, sr
        if idx < len(merged) - 1:
            pms = _punctuation_pause_ms(seg_text, base_ms=seg.get("pause_ms"))
            sil = _silence_pcm(pms, sr)
            if sil.size > 0:
                yield sil, sr


def _synthesize(text, emotion=None, ref_path="", ref_text=None, speed=None, segments=None):
    """合成语音；支持逐句 segments 韵律脚本与单段合成。"""
    if segments and isinstance(segments, list):
        import numpy as np
        parts = []
        out_sr = 32000
        for pcm, sr in _iter_segment_pcm(
            segments, default_emotion=emotion or "",
            ref_path=ref_path, ref_text=ref_text, default_speed=speed,
        ):
            parts.append(pcm)
            out_sr = sr
        if parts:
            return _wav_bytes(np.concatenate(parts), out_sr)
    pcm, sr = _synthesize_pcm(
        text, emotion=emotion, ref_path=ref_path,
        ref_text=ref_text, speed=speed)
    return _wav_bytes(pcm, sr)


class TTSReq(BaseModel):
    text: str


@app.get("/health")
def health():
    return {
        "ok": True,
        "mode": "gptsovits",
        "loaded": bool(_state["loaded"]),
        "loading": bool(_state["loading"]),
        "device": "cpu",
        "voice": VOICE_NAME,
        "sovits_path": SOVITS_WEIGHTS,
        "model_exists": all(os.path.exists(p) for p in
                            (GPT_WEIGHTS, SOVITS_WEIGHTS, REF_AUDIO)),
        "emotion_supported": sorted(
            k for k, (fn, _t) in EMOTION_REFS.items()
            if os.path.exists(os.path.join(EMOTION_DIR, fn))),
        "emotion_dir": EMOTION_DIR,
        "tuned_params": TUNED_PARAMS,
        "cache": {"mem": len(_MEM_CACHE), **_CACHE_STATS},
        "ref_cache_size": ref_cache_size(),
        "ref_cache": dict(_REF_CACHE_STATS),
    }


async def _parse_tts_req(request):
    """解析 /tts 与 /tts_stream 的请求体，返回 (text, emotion, ref_path, ref_text, speed, segments)。"""
    text, emotion, ref_path, ref_text, speed, segments = "", "", "", None, None, None
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            body = await request.json()
            text = (body or {}).get("text") or ""
            emotion = (body or {}).get("emotion") or ""
            ref_path = (body or {}).get("ref_path") or ""
            if isinstance(body, dict) and "ref_text" in body:
                ref_text = body.get("ref_text")
            if isinstance(body, dict) and body.get("speed") is not None:
                speed = float(body.get("speed"))
            if isinstance(body, dict) and isinstance(body.get("segments"), list):
                segments = body.get("segments")
        except Exception:
            raise HTTPException(400, "bad json")
    else:
        raw = await request.body()
        text = raw.decode("utf-8", errors="ignore")
    text = (text or "").strip()
    if not text and not segments:
        raise HTTPException(400, "empty text")
    if len(text) > MAX_LEN:
        _log("文本过长 %d 字，截断到 %d 字" % (len(text), MAX_LEN))
        text = text[:MAX_LEN]
    return text, emotion, ref_path, ref_text, speed, segments


@app.post("/tts")
async def tts(request: Request):
    """接受 JSON {"text": ..., "emotion": "happy", "segments": [...]}，也兼容纯文本。"""
    text, emotion, ref_path, ref_text, speed, segments = await _parse_tts_req(request)
    try:
        out = _synthesize(text, emotion=emotion, ref_path=ref_path,
                          ref_text=ref_text, speed=speed, segments=segments)
    except Exception as ex:
        _write_err("tts", ex)
        raise HTTPException(500, "gptsovits failed: %s" % ex)
    return Response(content=out, media_type="audio/wav")


def _stream_segments_gen(segments, emotion, ref_path, ref_text, speed):
    t0 = time.time()
    n_seg = 0
    for pcm, _sr in _iter_segment_pcm(
        segments, default_emotion=emotion or "",
        ref_path=ref_path, ref_text=ref_text, default_speed=speed,
    ):
        b = pcm.tobytes()
        n_seg += 1
        if n_seg == 1:
            _log("逐句流式首句 %.2f 秒" % (time.time() - t0))
        step = 16384
        for off in range(0, len(b), step):
            yield b[off: off + step]
    _log("逐句流式完成 %.1f 秒  %d 段" % (time.time() - t0, n_seg))


@app.post("/tts_stream")
async def tts_stream(request: Request):
    """流式合成：边生成边返回裸 PCM（audio/L16, 32000Hz, mono, 16bit LE）。

    客户端拿到第一块就能开始播，不必等整句合成完。
    末尾返回 0 字节块表示结束；出错时中断连接（客户端按已收到的播放）。
    """
    text, emotion, ref_path, ref_text, speed, segments = await _parse_tts_req(request)

    _load_model()
    tts = _state["tts"]
    if tts is None:
        raise HTTPException(500, "model not loaded")

    if segments:
        return StreamingResponse(
            _stream_segments_gen(segments, emotion, ref_path, ref_text, speed),
            media_type="audio/L16",
            headers={
                "X-Sample-Rate": "32000",
                "X-Channels": "1",
                "X-Sample-Width": "2",
                "Cache-Control": "no-store",
            })

    # 参考音频：强制 ref_path 优先（单一音色），否则按原文猜情绪再清洗朗读文本
    speech_text = _clean_for_speech(text)
    if ref_path and os.path.exists(ref_path):
        _ref_wav = ref_path
        _ref_txt = REF_TEXT if ref_text is None else str(ref_text)
        _emo = "forced"
    else:
        _emo = (emotion or "").strip().lower() or detect_emotion(text)
        if _emo not in EMOTION_REFS:
            _emo = "neutral"
        _ref_wav, _ref_txt = get_emotion_ref(_emo)
    _log("流式情绪=%s 参考=%s 朗读=%s" % (_emo, os.path.basename(_ref_wav), speech_text[:30]))

    def gen():
        import numpy as np
        ckey = _cache_key(speech_text, _emo, _ref_wav, _ref_txt, speed=speed)
        cached = _cache_get(ckey)
        if cached is not None:
            _log("流式缓存命中 (<5ms) %d 字节" % len(cached))
            step = 16384
            for off in range(0, len(cached), step):
                yield cached[off: off + step]
            return

        chunks = _split_prosody_chunks(speech_text)
        t0 = time.time()
        n_chunk = 0
        raw_parts = []
        for ci, ctxt in enumerate(chunks):
            a, sr, _ = _synthesize_single_chunk_pcm(
                tts, ctxt, _emo, _ref_wav, _ref_txt, speed=speed)
            if a.size == 0:
                continue
            b = a.tobytes()
            raw_parts.append(b)
            n_chunk += 1
            if n_chunk == 1:
                _log("流式首音 %.2f 秒（%d字）" % (time.time() - t0, len(ctxt)))
            step = 16384
            for off in range(0, len(b), step):
                yield b[off: off + step]
            if ci < len(chunks) - 1:
                sil = _silence_pcm(_punctuation_pause_ms(ctxt), sr)
                if sil.size > 0:
                    sb = sil.tobytes()
                    raw_parts.append(sb)
                    yield sb
        if raw_parts:
            _cache_put(ckey, b"".join(raw_parts), len(text))
        _log("流式完成 %.1f 秒  %d 块" % (time.time() - t0, n_chunk))
        try:
            import gc
            gc.collect()
        except Exception:
            pass

    return StreamingResponse(
        gen(),
        media_type="audio/L16",
        headers={
            "X-Sample-Rate": "32000",
            "X-Channels": "1",
            "X-Sample-Width": "2",
            "Cache-Control": "no-store",
        })


if __name__ == "__main__":
    import uvicorn
    _log("模型根目录: %s" % ROOT)
    _log("权重: %s（存在=%s）" % (GPT_WEIGHTS, os.path.exists(GPT_WEIGHTS)))
    _log("音色: %s（存在=%s）"
         % (SOVITS_WEIGHTS, os.path.exists(SOVITS_WEIGHTS)))
    if not os.path.exists(SOVITS_WEIGHTS):
        _log("!!! 音色模型不存在，检查 config.json 的 voice.sovits_path")
    _log("参考音频: %s（存在=%s）"
         % (REF_AUDIO, os.path.exists(REF_AUDIO)))
    _log("监听: http://%s:%d" % (HOST, PORT))
    if os.environ.get("GPT_PRELOAD", "1").strip() != "0":
        def _bg_preload():
            time.sleep(2.0)
            try:
                _load_model()
            except Exception as ex:
                _log("后台预热跳过: %s" % ex)
        threading.Thread(target=_bg_preload, daemon=True).start()
    # 后台预加载，让首个请求不必等太久
    threading.Thread(target=_load_model, daemon=True).start()
    cfg = uvicorn.Config(app, host=HOST, port=PORT, log_level="info")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=False)
    t.start()
    try:
        while t.is_alive():
            t.join(0.5)
    except KeyboardInterrupt:
        server.should_exit = True
        t.join(5)
