# -*- coding: utf-8 -*-
r"""rvc_server.py — 桌宠语音服务（用 RVC 官方推理流程）

为什么用官方 VC 类而不是手写推理：
  手写版本缺了官方 pipeline 的关键步骤（rmvpe 音高提取、分块处理、
  RMS 包络混合、特征索引），导致合成声音和文本内容完全对不上。
  官方 infer/vc/modules.py 的 VC.vc_single() 是训练时配套的完整流程。

运行环境：E:\dafeiyu-pet\voice-server\engines\rvc311（Python 3.11 + torch 2.14 CPU）
依赖模型：
  E:\dafeiyu-pet\voice-server\src\rvc-src\assets\rmvpe\rmvpe.pt        172.8 MB（F0 提取）
  E:\dafeiyu-pet\voice-server\src\rvc-src\assets\hubert_base\           180.4 MB（内容特征）
  E:\dafeiyu-pet\voice-server\models\rvc\xiaoxiao.safetensors        52.6 MB（音色）

接口：
  GET  /health                  -> {"ok": true, "loaded": bool, ...}
  POST /convert  (audio/wav)    -> audio/wav（转换后的音色）
"""
import io
import os
import sys
import tempfile
import threading
import time

RVC_SRC = os.environ.get("RVC_SRC", r"E:\dafeiyu-pet\voice-server\src\rvc-src")
MODEL_PATH = os.environ.get(
    "RVC_MODEL", r"E:\dafeiyu-pet\voice-server\models\rvc\xiaoxiao.pth")
HOST = os.environ.get("RVC_HOST", "127.0.0.1")
PORT = int(os.environ.get("RVC_PORT", "9880"))
SPEAKER_ID = int(os.environ.get("RVC_SPEAKER", "0"))

# 官方代码用相对路径找 i18n/assets，必须在源码根目录下运行
os.chdir(RVC_SRC)
sys.path.insert(0, RVC_SRC)
# 官方 get_vc 里 person = f'{weight_root}/{sid}'，所以 weight_root
# 要指向模型所在目录，sid 只传文件名
os.environ["weight_root"] = os.path.dirname(os.path.abspath(MODEL_PATH))
os.environ.setdefault("index_root", os.path.join(RVC_SRC, "logs"))
os.environ.setdefault("outside_index_root",
                      os.path.join(RVC_SRC, "assets", "indices"))
os.environ.setdefault("rmvpe_root", os.path.join(RVC_SRC, "assets", "rmvpe"))

import numpy as np
import torch

from fastapi import FastAPI, HTTPException, Request, Response

app = FastAPI(title="dafeiyu rvc")
_state = {"vc": None, "loaded": False, "loading": False}
_lock = threading.Lock()


def _torch_cuda():
    """是否有可用 CUDA。"""
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


def _log(msg):
    print("[rvc_server] %s" % msg, flush=True)


def _write_err(where, ex):
    import traceback
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "rvc_error.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n===== %s @ %s =====\n"
                    % (where, time.strftime("%Y-%m-%d %H:%M:%S")))
            f.write(traceback.format_exc())
        _log("%s 失败: %s" % (where, ex))
    except Exception:
        pass


def _load_vc():
    if _state["loaded"]:
        return
    with _lock:
        if _state["loaded"]:
            return
        _state["loading"] = True
        try:
            _do_load_vc()
            _state["loaded"] = True
        finally:
            _state["loading"] = False


def _ensure_pth(model_path):
    """官方 VC 只吃 .pth（含 config/f0/version）。若给的是 safetensors，
    自动转换成同目录的 .pth（只做一次）。"""
    if model_path.lower().endswith(".pth"):
        if os.path.exists(model_path):
            return model_path
        # 没有 .pth，看看有没有同名 safetensors
        alt = os.path.splitext(model_path)[0] + ".safetensors"
        if not os.path.exists(alt):
            raise FileNotFoundError("找不到模型: %s" % model_path)
        model_path = alt
    if model_path.lower().endswith(".safetensors"):
        dst = os.path.splitext(model_path)[0] + ".pth"
        if os.path.exists(dst):
            return dst
        _log("转换 safetensors -> pth: %s" % os.path.basename(dst))
        import json as _json
        import struct as _struct
        from safetensors.torch import load_file
        with open(model_path, "rb") as f:
            n = _struct.unpack("<Q", f.read(8))[0]
            hdr = _json.loads(f.read(n).decode("utf-8"))
        meta = hdr.get("__metadata__") or {}
        cfg = _json.loads(meta.get("config", "[]"))
        sd = load_file(model_path)
        torch.save({
            "weight": sd,
            "config": cfg,
            "f0": 1 if str(meta.get("f0", "true")).lower() == "true" else 0,
            "version": meta.get("version", "v2"),
            "info": meta.get("info", ""),
        }, dst)
        _log("转换完成: %s" % dst)
        return dst
    return model_path


def _do_load_vc():
    _log("加载官方 RVC 流程…")
    global MODEL_PATH
    MODEL_PATH = _ensure_pth(MODEL_PATH)
    from configs.config import Config
    from infer.vc.modules import VC

    # Config 是 @singleton_variable 装饰的无参单例
    cfg = Config()
    _log("Config: device=%s dtype=%s is_half=%s"
         % (cfg.device, cfg.dtype, cfg.is_half))

    vc = VC(cfg)
    # get_vc 只吃文件名（内部拼 weight_root）
    model_name = os.path.basename(MODEL_PATH)
    _log("加载音色模型: %s（weight_root=%s）"
         % (model_name, os.environ.get("weight_root")))
    vc.get_vc(model_name)
    _state["vc"] = vc

    # 准备索引候选：模型目录下的 indices/，按相似度排序
    model_dir = os.path.dirname(os.path.abspath(MODEL_PATH))
    idx_dirs = [
        os.path.join(model_dir, "indices"),
        os.environ.get("outside_index_root", ""),
        os.path.join(RVC_SRC, "logs", "qingqiu_v2"),
        os.path.join(RVC_SRC, "logs", "qingqiu"),
    ]
    stem = os.path.splitext(os.path.basename(MODEL_PATH))[0]  # qingqiu
    cands = []
    for d in idx_dirs:
        if not d or not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if not f.endswith(".index"):
                continue
            p = os.path.join(d, f)
            # 优先名字里含模型名的
            score = 0
            if stem in f:
                score += 100
            # 其次用最新的
            try:
                score += os.path.getmtime(p) / 1e9
            except Exception:
                pass
            cands.append((score, p))
    cands.sort(reverse=True)
    _state["index_candidates"] = [p for _, p in cands]
    _log("索引候选 %d 个: %s" % (
        len(cands),
        [os.path.basename(p) for _, p in cands[:3]] or "无"))

    _log("官方 RVC 就绪（speaker=%d）" % SPEAKER_ID)


def _to_wav_if_needed(raw, tmpdir):
    """Edge-TTS 输出的是 MP3，RVC 需要 WAV。自动识别并转换。"""
    if raw[:4] == b"RIFF":
        return raw, "wav"
    # MP3 帧头：ff fb / ff f3 / ff f2 / ID3
    is_mp3 = (raw[:3] == b"ID3" or
              (len(raw) > 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0))
    if not is_mp3:
        return raw, "unknown"

    mp3_path = os.path.join(tmpdir, "in.mp3")
    wav_path = os.path.join(tmpdir, "in_conv.wav")
    with open(mp3_path, "wb") as f:
        f.write(raw)

    # 用 ffmpeg 转成 RVC 要求的 16k 单声道 WAV
    import subprocess
    for exe in (r"E:\DevTools\bin\ffmpeg.exe", "ffmpeg"):
        try:
            r = subprocess.run(
                [exe, "-y", "-loglevel", "error", "-i", mp3_path,
                 "-ar", "16000", "-ac", "1", wav_path],
                capture_output=True, timeout=30)
            if r.returncode == 0 and os.path.isfile(wav_path):
                with open(wav_path, "rb") as f:
                    return f.read(), "mp3->wav"
        except Exception:
            continue
    raise RuntimeError("MP3 转 WAV 失败（ffmpeg 不可用）")


def _env_float(name, default):
    """读环境变量转 float，非法值退回默认。"""
    try:
        v = os.environ.get(name)
        return float(v) if v is not None and v.strip() != "" else default
    except Exception:
        return default


def _highpass(audio, sr, cutoff=45.0, order=4):
    """高通滤波，滤掉 <50Hz 次声波噪声。

    依据 RVC 官方 Changelog：「训练推理均对 <50Hz 的频段进行滤波过滤」。
    实测未滤波时 0-50Hz 能量占比高达 39.6%，这些不是人声频段，
    会掩盖音节包络、让 whisper 之类的识别器听不出内容。
    """
    try:
        from scipy.signal import butter, sosfilt
        if len(audio) < int(sr * 0.05):
            return audio
        nyq = sr / 2.0
        if cutoff >= nyq:
            return audio
        sos = butter(order, cutoff, btype="highpass", fs=sr, output="sos")
        return sosfilt(sos, audio).astype(np.float32)
    except Exception as ex:
        _log("高通滤波失败（跳过）: %s: %s" % (type(ex).__name__, ex))
        return audio


def _convert_wav(wav_bytes):
    _load_vc()
    vc = _state["vc"]
    if vc is None:
        raise RuntimeError("VC 未加载")

    d = tempfile.mkdtemp(prefix="dfy_rvc_")
    # 自动识别格式：Edge-TTS 给的是 MP3，RVC 需要 WAV
    wav_bytes, fmt = _to_wav_if_needed(wav_bytes, d)
    if fmt == "unknown":
        raise RuntimeError("无法识别的音频格式（不是 WAV 也不是 MP3）")
    _log("输入格式: %s  %d 字节" % (fmt, len(wav_bytes)))

    inp = os.path.join(d, "in.wav")
    with open(inp, "wb") as f:
        f.write(wav_bytes)

    # ---- RVC 推理参数（依据 RVC 官方 + 社区调研）----
    # index_rate: 特征检索强度。0.0 等于关闭检索，无法还原音节/语调细节，
    #   官方 2.0 changelog 的「特征检索增加时序维度」即为此机制。
    # rms_mix_rate: 音量包络混合率。0.25 会把音节强弱抹平（CV 降到 0.24，
    #   正常人声 0.5-1.5，听感变成一片糊），1.0 完整保留原始包络。
    # protect: 保护清辅音和呼吸声、防止电音撕裂，社区建议拉满 0.5。
    INDEX_RATE = _env_float("RVC_INDEX_RATE", 0.75)
    RMS_MIX = _env_float("RVC_RMS_MIX", 1.0)
    PROTECT = _env_float("RVC_PROTECT", 0.5)

    # 索引文件：优先用模型目录下 indices/ 里的，找不到就留空（退化为纯模型推理）
    index_path = ""
    for cand in _state.get("index_candidates", []):
        if cand and os.path.isfile(cand):
            index_path = cand
            break

    t0 = time.time()
    status, result = vc.vc_single(
        SPEAKER_ID, inp, 0, "rmvpe", index_path,
        INDEX_RATE, 0, RMS_MIX, PROTECT)
    _log("推理参数: index_rate=%.2f rms_mix=%.2f protect=%.2f index=%s"
         % (INDEX_RATE, RMS_MIX, PROTECT,
            os.path.basename(index_path) if index_path else "无"))
    dt = time.time() - t0
    if not result or result[0] is None or result[1] is None:
        raise RuntimeError("vc_single 失败: %s" % status)
    sr, audio = result[0], result[1]
    _log("转换完成 %.2fs  %d Hz  %d 采样点" % (dt, sr, len(audio)))

    audio = np.asarray(audio, dtype=np.float32)

    # 高通滤波：滤掉 <50Hz 次声波噪声（官方训练/推理都会做，我们此前缺失）
    hp_cut = _env_float("RVC_HIGHPASS_HZ", 45.0)
    if hp_cut > 0:
        before = float((np.abs(np.fft.rfft(audio)) ** 2).sum())
        audio = _highpass(audio, sr, cutoff=hp_cut)
        _log("高通 %.0fHz 已应用" % hp_cut)

    # RMS 目标归一化（不用峰值拉满，避免整体过响导致“炸”）
    TARGET_RMS_DB = -18.0
    rms = float(np.sqrt((audio ** 2).mean()))
    if rms > 1e-6:
        audio = audio * (10 ** ((TARGET_RMS_DB - 20 * np.log10(rms)) / 20))
    # 峰值兜底，防止削波
    peak = float(np.abs(audio).max())
    if peak > 0.95:
        audio = audio / peak * 0.95
    import wave
    pcm = (audio * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.tobytes())
    try:
        os.remove(inp)
        os.rmdir(d)
    except Exception:
        pass
    return buf.getvalue()


@app.get("/health")
def health():
    return {
        "ok": True,
        "mode": "official-vc",
        "model": os.path.basename(MODEL_PATH),
        "model_exists": os.path.exists(MODEL_PATH),
        "loaded": bool(_state["loaded"]),
        "loading": bool(_state["loading"]),
        "device": (str(getattr(_state.get("cfg"), "device", "cpu"))
                   if _state.get("cfg") else
                   ("cuda" if _torch_cuda() else "cpu")),
    }


@app.post("/convert")
async def convert(request: Request):
    body = await request.body()
    if not body or len(body) < 100:
        raise HTTPException(400, "empty audio")
    try:
        out = _convert_wav(body)
    except Exception as ex:
        _write_err("convert", ex)
        raise HTTPException(500, "rvc failed: %s" % ex)
    return Response(content=out, media_type="audio/wav")


if __name__ == "__main__":
    import uvicorn
    _log("源码: %s" % RVC_SRC)
    _log("模型: %s（存在=%s）" % (MODEL_PATH, os.path.exists(MODEL_PATH)))
    _log("监听: http://%s:%d" % (HOST, PORT))
    threading.Thread(target=_load_vc, daemon=True).start()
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