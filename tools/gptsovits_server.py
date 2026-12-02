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
    "以前我很期待两个人相处的日子。夏天我穿着小吊带，露出好看的锁骨。")
# s1（GPT/语调）权重：可用环境变量切换，便于 A/B 对比新旧模型
GPT_WEIGHTS = os.environ.get("GPT_S1") or os.path.join(MODELS, "yin1.ckpt")

# ---- 情绪参考音频（Edge-TTS pitch/rate 情绪 → GPT-SoVITS 转清秋音色）----
# 每种情绪一套「参考音频 + 对应文本」。情绪由参考音频的韵律决定，
# 所以切参考音频就是切情绪。
EMOTION_DIR = os.environ.get(
    "GPT_EMOTION_DIR",
    r"E:\dafeiyu-pet\voice-server\refs\emotion-refs")
EMOTION_REFS = {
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


def _resolve_sovits():
    """决定用哪个 SoVITS 音色模型。

    优先级：GPT_SOVITS 环境变量 → config.json voice.sovits_path → yin1.pth
    相对路径按项目根解析，方便配置里写短路径。
    """
    vcfg = _read_voice_cfg()
    cand = (os.environ.get("GPT_SOVITS")
            or vcfg.get("sovits_path")
            or "yin1.pth")
    if not os.path.isabs(cand):
        # 相对项目根；只给文件名则落在 models/ 下
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if os.sep in cand or "/" in cand:
            cand = os.path.join(base, cand)
        else:
            cand = os.path.join(MODELS, cand)
    return cand


SOVITS_WEIGHTS = _resolve_sovits()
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
    """加载模型（首次较慢，之后常驻）。"""
    if _state["loaded"]:
        return
    with _load_lock:
        if _state["loaded"]:
            return
        _state["loading"] = True
        try:
            _state["tts"] = _build_tts()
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


def _synthesize(text, emotion=None, ref_path=""):
    """合成语音。emotion 为空则自动从文本猜；猜不出用 neutral。

    ref_path：强制参考音频（单一音色模式）。给了且存在就用它 + neutral 的
    prompt_text，不按 emotion 换参考——换参考会改变音色，长音频必须锁死一个。
    """
    _load_model()
    tts = _state["tts"]
    if tts is None:
        raise RuntimeError("模型未加载")

    # 情绪：显式指定优先，否则按文本猜
    _emo = (emotion or "").strip().lower() or detect_emotion(text)
    if ref_path and os.path.exists(ref_path):
        _ref_wav, _ref_txt = ref_path, REF_TEXT
        _emo = "forced"
    else:
        if _emo not in EMOTION_REFS:
            _emo = "neutral"
        _ref_wav, _ref_txt = get_emotion_ref(_emo)
    _log("情绪=%s 参考=%s" % (_emo, os.path.basename(_ref_wav)))

    inputs = {
        "text": text,
        "text_lang": "zh",
        "ref_audio_path": _ref_wav,
        "prompt_text": _ref_txt,
        "prompt_lang": "zh",
        "text_split_method": "cut5",
        "batch_size": 1,
        "speed_factor": 1.0,
        "seed": 42,
        # CPU 上并行推理容易把内存吃满，串行更稳
        "parallel_infer": False,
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
    pcm = np.concatenate([np.asarray(c) for c in chunks])
    # 峰值 + RMS 双归一化：不同参考音频产出音量差异巨大
    # （清秋 RMS 0.18 vs 李诗雅 RMS 0.0027，差 66 倍）
    _p = float(np.abs(pcm).max()) if pcm.size else 0
    _r = float(np.sqrt((pcm.astype(np.float64) ** 2).mean())) if pcm.size else 0
    if _p > 0:
        pcm = pcm / _p * 28000  # 峰值归一到 0.85
    if _r > 0 and _r < 3000:  # RMS 过低（<0.09 float）再提升
        pcm = pcm * (3000 / _r)
        pcm = np.clip(pcm, -32768, 32767)
    pcm = pcm.astype(np.int16)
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
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            body = await request.json()
            text = (body or {}).get("text") or ""
            emotion = (body or {}).get("emotion") or ""
            ref_path = (body or {}).get("ref_path") or ""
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
        out = _synthesize(text, emotion=emotion, ref_path=ref_path)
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
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            body = await request.json()
            text = (body or {}).get("text") or ""
            emotion = (body or {}).get("emotion") or ""
            ref_path = (body or {}).get("ref_path") or ""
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
        _ref_wav, _ref_txt = ref_path, REF_TEXT
        _emo = "forced"
    else:
        _emo = (emotion or "").strip().lower() or detect_emotion(text)
        if _emo not in EMOTION_REFS:
            _emo = "neutral"
        _ref_wav, _ref_txt = get_emotion_ref(_emo)
    _log("流式情绪=%s 参考=%s" % (_emo, os.path.basename(_ref_wav)))

    def gen():
        import numpy as np
        inputs = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": _ref_wav,
            "prompt_text": _ref_txt,
            "prompt_lang": "zh",
            "text_split_method": "cut5",
            "batch_size": 1,
            "speed_factor": 1.0,
            "seed": 42,
            "parallel_infer": False,
            # 关键：逐片段返回，而不是等整句
            "return_fragment": True,
            "fragment_interval": 0.15,
        }
        t0 = time.time()
        n_chunk = 0
        with _run_lock:
            for item in tts.run(inputs):
                # tts.run 在 return_fragment 模式产出 (sr, audio)
                if not (isinstance(item, tuple) and len(item) == 2):
                    continue
                sr, audio = item
                if audio is None:
                    continue
                a = np.asarray(audio)
                if a.dtype != np.int16:
                    a = np.clip(a.astype("float32"), -1.0, 1.0)
                    a = (a * 32767).astype(np.int16)
                n_chunk += 1
                yield a.tobytes()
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
