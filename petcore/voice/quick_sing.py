# -*- coding: utf-8 -*-
"""quick_sing.py — 20 秒“高潮片段快唱”核心模块（无 Qt 依赖）。

解决纯 CPU 整首翻唱需 10-15 分钟破坏互动心流的问题：
  1. 用短时 RMS 能量曲线自动定位原曲最抓耳的 20s 副歌高潮窗口；
  2. 前后各扩 1.5s 淡入淡出缓冲防首尾截句；
  3. 截取 WAV 片段后直接复用现有 _separate -> MIDI P92 定调 -> Seed-VC (16步) -> 唱片级混音，
     纯 CPU 约 1-2 分钟即可产出高质量副歌翻唱。
"""
from __future__ import annotations

import os
import subprocess
import wave

import numpy as np

from petcore.timeouts import COVER_STAGE

DEFAULT_HIGHLIGHT_SEC = 20.0
DEFAULT_PAD_SEC = 1.5
QUICK_SEEDVC_STEPS = "16"


def find_highlight_window(
    samples: np.ndarray,
    sr: int,
    clip_sec: float = DEFAULT_HIGHLIGHT_SEC,
    pad_sec: float = DEFAULT_PAD_SEC,
) -> tuple[float, float]:
    """基于滑窗 RMS 能量定位原曲最高能量（副歌）区间，返回 (start_sec, end_sec)。

    规则：
      - 优先避开前 15% 与后 10%（前奏/尾奏）；
      - 在候选区找到能量均值最高的 clip_sec 窗口，再前后各扩 pad_sec 防截句；
      - 若音频总长 <= clip_sec + 2*pad_sec，直接返回 (0.0, total_sec)。
    """
    a = np.asarray(samples, dtype=np.float32)
    if a.ndim == 2:
        a = a.mean(axis=1)
    total_sec = float(a.size) / float(sr) if sr > 0 else 0.0
    if total_sec <= 0.0:
        return 0.0, 0.0
    want = float(clip_sec) + 2.0 * float(pad_sec)
    if total_sec <= want:
        return 0.0, total_sec

    hop = max(1, int(sr * 0.25))  # 0.25s 步长
    n_frames = max(1, a.size // hop)
    trimmed = a[:n_frames * hop].reshape(n_frames, hop)
    energy = np.mean(trimmed ** 2, axis=1).astype(np.float64)

    win_frames = max(1, int(round(float(clip_sec) / 0.25)))
    if win_frames >= n_frames:
        return 0.0, total_sec

    csum = np.concatenate([[0.0], np.cumsum(energy)])
    win_energy = csum[win_frames:] - csum[:-win_frames]

    lo_idx = int(n_frames * 0.15)
    hi_idx = max(lo_idx + 1, int(n_frames * 0.90) - win_frames)
    hi_idx = min(hi_idx, win_energy.size)
    if lo_idx >= hi_idx:
        lo_idx, hi_idx = 0, win_energy.size

    best_idx = lo_idx + int(np.argmax(win_energy[lo_idx:hi_idx]))
    start_sec = max(0.0, best_idx * 0.25 - float(pad_sec))
    end_sec = min(total_sec, best_idx * 0.25 + float(clip_sec) + float(pad_sec))
    return float(start_sec), float(end_sec)


def extract_highlight_wav(
    src_path: str,
    out_wav: str,
    clip_sec: float = DEFAULT_HIGHLIGHT_SEC,
    pad_sec: float = DEFAULT_PAD_SEC,
    fade_sec: float = 0.8,
) -> tuple[float, float, str]:
    """从 WAV/MP3 定位并截出高潮片段为 16-bit WAV（带首尾平滑淡入淡出）。

    返回 (start_sec, end_sec, err)。
    """
    if not src_path or not os.path.exists(src_path):
        return 0.0, 0.0, "找不到源音频: %s" % src_path

    work_wav = src_path
    tmp_decoded = ""
    try:
        if not src_path.lower().endswith(".wav"):
            tmp_decoded = out_wav + ".decoded.wav"
            r = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", src_path,
                 "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", tmp_decoded],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=COVER_STAGE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode != 0 or not os.path.exists(tmp_decoded):
                return 0.0, 0.0, "ffmpeg 解码失败: %s" % (r.stderr or "")[-200:]
            work_wav = tmp_decoded

        with wave.open(work_wav, "rb") as w:
            sr = w.getframerate()
            ch = w.getnchannels()
            sw = w.getsampwidth()
            raw = w.readframes(w.getnframes())
        if sw != 2 or not raw:
            return 0.0, 0.0, "仅支持 16-bit WAV 切片"

        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        arr = arr.reshape(-1, ch) if ch > 1 else arr.reshape(-1, 1)
        start_sec, end_sec = find_highlight_window(arr, sr, clip_sec=clip_sec, pad_sec=pad_sec)
        i0 = max(0, int(round(start_sec * sr)))
        i1 = min(arr.shape[0], int(round(end_sec * sr)))
        seg = arr[i0:i1].copy()

        fade_n = min(seg.shape[0] // 4, int(sr * max(0.05, float(fade_sec))))
        if fade_n > 1:
            ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)[:, None]
            seg[:fade_n] *= ramp
            seg[-fade_n:] *= ramp[::-1]

        os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
        pcm = np.clip(seg * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(out_wav, "wb") as w:
            w.setnchannels(ch)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(pcm.tobytes())
        return start_sec, end_sec, ""
    except Exception as ex:
        return 0.0, 0.0, "%s: %s" % (type(ex).__name__, ex)
    finally:
        if tmp_decoded and os.path.exists(tmp_decoded):
            try:
                os.remove(tmp_decoded)
            except OSError:
                pass


def is_quick_sing_request(text: str) -> bool:
    """识别用户是否想要“快唱/副歌/来一段/哼几句”而非整首翻唱。"""
    s = str(text or "").strip()
    if not s:
        return False
    return any(k in s for k in ("快唱", "副歌", "高潮", "唱一段", "来一段", "唱两句", "哼几句", "清唱"))
