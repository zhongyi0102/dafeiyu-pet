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
import sys
import threading
import time
import wave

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
    "neutral":  ("ref_neutral.wav",  "动画中的人物，但是我们也要给她空间对不对，不能一直打扰她。"),
    "calm":     ("ref_neutral.wav",  "动画中的人物，但是我们也要给她空间对不对，不能一直打扰她。"),
    "happy":    ("ref_happy.wav",    "一个非常完整、非常立体的故事，那我也是很喜欢这个角色的。"),
    "excited":  ("ref_happy.wav",    "一个非常完整、非常立体的故事，那我也是很喜欢这个角色的。"),
    "gentle":   ("ref_gentle.wav",   "要休息的小伙伴，早点去休息吧。"),
    "sad":      ("ref_sad.wav",      "一般来说，如果是轻微的情绪不好，或者轻微的压力的话。"),
    "fearful":  ("ref_sad.wav",      "一般来说，如果是轻微的情绪不好，或者轻微的压力的话。"),
    "angry":    ("ref_angry.wav",    "能用诗雅跟我说喜欢你吗？不可能！"),
    "serious":  ("ref_angry.wav",    "能用诗雅跟我说喜欢你吗？不可能！"),
    "surprise": ("ref_surprise.wav", "我的天哪，真是不看不知道，一看吓一跳，原来我这条。"),
}
# 情绪关键词 → 情绪名（简单规则匹配，不需要额外模型）
EMOTION_KEYWORDS = [
    ("surprise", ("诶", "咦", "啊？", "真的吗", "怎么会", "居然", "竟然", "天哪")),
    ("excited",  ("太好了", "太棒", "耶", "冲", "快点", "终于")),
    ("happy",    ("哈哈", "开心", "高兴", "喜欢", "好呀", "嘻嘻", "嘿嘿")),
    ("sad",      ("算了", "唉", "难过", "失落", "没意思", "无所谓", "算了")),
    ("angry",    ("生气", "讨厌", "烦", "气死", "怎么能", "过分")),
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


GPT_WEIGHTS = _resolve_gpt()
SOVITS_WEIGHTS = _resolve_sovits()
EMOTION_DIR = _resolve_emotion_dir()
EMOTION_REFS = (
    EMOTION_REFS_LISY
    if "lisy" in os.path.basename(EMOTION_DIR).lower()
    else EMOTION_REFS_QINGQIU
)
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

from fastapi import FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

app = FastAPI(title="dafeiyu gptsovits")
_state = {"tts": None, "loaded": False, "loading": False}
_load_lock = threading.Lock()      # 只保护加载
_run_lock = threading.Lock()       # 推理串行：prompt_cache 是共享状态

# 精调采样参数（A/B 盲听实测：稳语调、自然停顿、无重复/漂移）
TUNED_PARAMS = {
    "top_k": int(os.environ.get("GPT_TOP_K", "12")),
    "top_p": float(os.environ.get("GPT_TOP_P", "0.85")),
    "temperature": float(os.environ.get("GPT_TEMP", "0.75")),
    "repetition_penalty": float(os.environ.get("GPT_REP_PENALTY", "1.35")),
    "fragment_interval": float(os.environ.get("GPT_FRAG_INTERVAL", "0.20")),
    "speed_factor": float(os.environ.get("GPT_SPEED", "1.0")),
}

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


def _cache_key(text, emo, ref_wav, ref_txt):
    sig = "|".join([
        VOICE_NAME,
        os.path.basename(GPT_WEIGHTS),
        os.path.basename(EMOTION_DIR),
        str(emo),
        os.path.basename(ref_wav),
        str(ref_txt),
        str(TUNED_PARAMS["temperature"]),
        str(TUNED_PARAMS["top_p"]),
        str(TUNED_PARAMS["top_k"]),
        str(TUNED_PARAMS["speed_factor"]),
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


def _polish_pcm(pcm, sr=32000):
    """轻量录音棚后处理（<1ms）：去直流 + 70Hz 高通去低频杂音 + 响度统一 + 柔和 tanh 限幅。"""
    import numpy as np
    x = np.asarray(pcm, dtype=np.float32)
    if x.size == 0:
        return np.zeros(0, dtype=np.int16)
    if float(np.abs(x).max()) > 1.5:
        x = x / 32768.0
    x = x - float(np.mean(x))
    # 1 阶高通 (~70 Hz)
    rc = 1.0 / (2.0 * np.pi * 70.0)
    dt = 1.0 / float(sr)
    alpha = rc / (rc + dt)
    try:
        from scipy.signal import lfilter
        y = lfilter([alpha, -alpha], [1.0, -alpha], x).astype(np.float32)
    except Exception:
        y = x
    rms = float(np.sqrt(np.mean(y ** 2)))
    if rms > 1e-5:
        gain = min(0.16 / rms, 4.0)
        y = y * gain
    y = np.tanh(y * 1.15) / np.tanh(1.15) * 0.90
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


def _build_tts():
    """构建 TTS 实例（CPU 模式，version=v2Pro 对应训练时的版本）。"""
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


def _synthesize(text, emotion=None, ref_path="", ref_text=None):
    """合成语音。emotion 为空则自动从文本猜；猜不出用 neutral。

    ref_path：强制参考音频（单一音色模式）。给了且存在就用它；
    ref_text：与 ref_path 对应的参考文本（可选；不传则回退默认 REF_TEXT，传 "" 则走无参考文本模式）。
    """
    _load_model()
    tts = _state["tts"]
    if tts is None:
        raise RuntimeError("模型未加载")

    # 情绪：显式指定优先，否则按文本猜
    _emo = (emotion or "").strip().lower() or detect_emotion(text)
    if ref_path and os.path.exists(ref_path):
        _ref_wav = ref_path
        _ref_txt = REF_TEXT if ref_text is None else str(ref_text)
        _emo = "forced"
    else:
        if _emo not in EMOTION_REFS:
            _emo = "neutral"
        _ref_wav, _ref_txt = get_emotion_ref(_emo)
    _log("情绪=%s 参考=%s" % (_emo, os.path.basename(_ref_wav)))

    ckey = _cache_key(text, _emo, _ref_wav, _ref_txt)
    cached = _cache_get(ckey)
    if cached is not None:
        import numpy as np
        pcm = np.frombuffer(cached, dtype=np.int16)
        _log("缓存命中 (<5ms) %d 采样点" % len(pcm))
        return _wav_bytes(pcm, 32000)

    inputs = {
        "text": text,
        "text_lang": "zh",
        "ref_audio_path": _ref_wav,
        "prompt_text": _ref_txt,
        "prompt_lang": "zh",
        "text_split_method": "cut5",
        "batch_size": 1,
        "seed": 42,
        # CPU 上并行推理容易把内存吃满，串行更稳
        "parallel_infer": False,
        **TUNED_PARAMS,
    }

    t0 = time.time()
    # prompt_cache 是共享状态，并发会互相污染，这里串行
    with _run_lock:
        chunks = []
        sr = 32000
        for sr, audio in tts.run(inputs):
            chunks.append(audio)
    if not chunks:
        raise RuntimeError("推理没有产出音频")

    import numpy as np
    pcm = _polish_pcm(np.concatenate([np.asarray(c) for c in chunks]), sr)
    if sr == 32000:
        _cache_put(ckey, pcm.tobytes(), len(text))
    dt = time.time() - t0
    _log("合成完成 %.1f 秒  %d Hz  %d 采样点  峰值 %.3f RMS %.4f" % (
        dt, sr, len(pcm), float(np.abs(pcm).max())/32768,
        float(np.sqrt((pcm.astype(np.float64)**2).mean()))/32768))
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
    }


@app.post("/tts")
async def tts(request: Request):
    """接受 JSON {"text": ..., "emotion": "happy"}，也兼容 audio/plain 直传文本。

    emotion 可选：不传则按文本关键词自动猜（0 成本）。
    可选值：neutral/happy/excited/gentle/calm/sad/angry/surprise/fearful/serious
    """
    text = ""
    emotion = ""
    ref_path = ""
    ref_text = None
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            body = await request.json()
            text = (body or {}).get("text") or ""
            emotion = (body or {}).get("emotion") or ""
            ref_path = (body or {}).get("ref_path") or ""
            if isinstance(body, dict) and "ref_text" in body:
                ref_text = body.get("ref_text")
        except Exception:
            raise HTTPException(400, "bad json")
    else:
        raw = await request.body()
        text = raw.decode("utf-8", errors="ignore")

    text = (text or "").strip()
    if not text:
        raise HTTPException(400, "empty text")
    if len(text) > MAX_LEN:
        _log("文本过长 %d 字，截断到 %d 字" % (len(text), MAX_LEN))
        text = text[:MAX_LEN]

    try:
        out = _synthesize(text, emotion=emotion, ref_path=ref_path, ref_text=ref_text)
    except Exception as ex:
        _write_err("tts", ex)
        raise HTTPException(500, "gptsovits failed: %s" % ex)
    return Response(content=out, media_type="audio/wav")


@app.post("/tts_stream")
async def tts_stream(request: Request):
    """流式合成：边生成边返回裸 PCM（audio/L16, 32000Hz, mono, 16bit LE）。

    客户端拿到第一块就能开始播，不必等整句合成完。
    末尾返回 0 字节块表示结束；出错时中断连接（客户端按已收到的播放）。
    """
    text = ""
    emotion = ""
    ref_path = ""
    ref_text = None
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            body = await request.json()
            text = (body or {}).get("text") or ""
            emotion = (body or {}).get("emotion") or ""
            ref_path = (body or {}).get("ref_path") or ""
            if isinstance(body, dict) and "ref_text" in body:
                ref_text = body.get("ref_text")
        except Exception:
            raise HTTPException(400, "bad json")
    else:
        raw = await request.body()
        text = raw.decode("utf-8", errors="ignore")

    text = (text or "").strip()
    if not text:
        raise HTTPException(400, "empty text")
    if len(text) > MAX_LEN:
        text = text[:MAX_LEN]

    _load_model()
    tts = _state["tts"]
    if tts is None:
        raise HTTPException(500, "model not loaded")

    # 参考音频：强制 ref_path 优先（单一音色），否则按情绪查表
    if ref_path and os.path.exists(ref_path):
        _ref_wav = ref_path
        _ref_txt = REF_TEXT if ref_text is None else str(ref_text)
        _emo = "forced"
    else:
        _emo = (emotion or "").strip().lower() or detect_emotion(text)
        if _emo not in EMOTION_REFS:
            _emo = "neutral"
        _ref_wav, _ref_txt = get_emotion_ref(_emo)
    _log("流式情绪=%s 参考=%s" % (_emo, os.path.basename(_ref_wav)))

    def gen():
        import numpy as np
        ckey = _cache_key(text, _emo, _ref_wav, _ref_txt)
        cached = _cache_get(ckey)
        if cached is not None:
            _log("流式缓存命中 (<5ms) %d 字节" % len(cached))
            step = 16384
            for off in range(0, len(cached), step):
                yield cached[off: off + step]
            return

        inputs = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": _ref_wav,
            "prompt_text": _ref_txt,
            "prompt_lang": "zh",
            "text_split_method": "cut5",
            "batch_size": 1,
            "seed": 42,
            "parallel_infer": False,
            # 关键：逐片段返回，而不是等整句
            "return_fragment": True,
            **TUNED_PARAMS,
        }
        t0 = time.time()
        n_chunk = 0
        raw_parts = []
        with _run_lock:
            for item in tts.run(inputs):
                # tts.run 在 return_fragment 模式产出 (sr, audio)
                if not (isinstance(item, tuple) and len(item) == 2):
                    continue
                sr, audio = item
                if audio is None:
                    continue
                a = _polish_pcm(audio, sr)
                if a.size == 0:
                    continue
                b = a.tobytes()
                raw_parts.append(b)
                n_chunk += 1
                if n_chunk == 1:
                    _log("流式首音 %.2f 秒" % (time.time() - t0))
                yield b
        if raw_parts:
            _cache_put(ckey, b"".join(raw_parts), len(text))
        _log("流式完成 %.1f 秒  %d 块" % (time.time() - t0, n_chunk))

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
