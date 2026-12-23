# -*- coding: utf-8 -*-
"""rvc_enhance.py — 本地 RVC 推理增强纯算法（autotune / formant / cleanup）。

设计来源说明（借鉴思路，重新实现，不直接复制源码）：
  - Applio（MIT License，https://github.com/IAHispano/Applio）：
      * rvc/infer/pipeline.py          的 Autotune.autotune_f0（F0 半音吸附）
      * rvc/lib/tools/formant.py       的 FormantShifter（相位保持倒谱包络变形）
      * rvc/lib/tools/audio_cleanup.py 的 light 模式（FFmpeg afftdn 轻量谱减）
  - 约束：纯逻辑零 Qt；所有增强默认严格 no-op，不改变原有输出；
    不提供 speech（DeepFilterNet3）模式，避免过滤持续歌声/伴奏。
"""
from __future__ import annotations

import math
import os
import shutil

# 仅允许 off / light；speech（DeepFilterNet3）对唱歌有吞音风险，不暴露。
ALLOWED_CLEANUP_MODES = ("off", "light")
CLEANUP_SAMPLE_RATE = 48000
CLEANUP_STRENGTH_DB = 12.0
FORMANT_MAX_SEMITONES = 12.0


def autotune_f0(f0, strength=0.0):
    """将 F0 轮廓按 strength(0~1) 向最近十二平均律半音温和吸附。

    - strength <= 0：严格 no-op，直接返回原输入。
    - strength > 0：在 MIDI 对数频率空间吸附（等价于等音程最近半音）；
      低强度（如 0.2）保留大部分颤音/滑音，高强度会削平颤音并出现阶梯感。
    - 非有限值或 <= 0（清音/静音）帧保持原值不动。
    """
    s = float(strength)
    if not math.isfinite(s):
        raise ValueError("autotune strength must be finite")
    import numpy as np

    arr = f0 if isinstance(f0, np.ndarray) else np.asarray(f0)
    if arr.size == 0 or s <= 0.0:
        return f0 if isinstance(f0, np.ndarray) else arr
    s = min(1.0, s)
    out_dtype = arr.dtype if np.issubdtype(arr.dtype, np.floating) else np.float64
    work = arr.astype(np.float64, copy=True).reshape(-1)
    valid = np.isfinite(work) & (work > 0.0)
    if np.any(valid):
        freq = work[valid]
        midi = 69.0 + 12.0 * np.log2(freq / 440.0)
        nearest = np.floor(midi + 0.5)
        snapped = midi + (nearest - midi) * s
        work[valid] = 440.0 * np.power(2.0, (snapped - 69.0) / 12.0)
    return work.reshape(arr.shape).astype(out_dtype, copy=False)


def recompute_f0_coarse(f0_hz):
    """按 RVC 原版 255-bucket mel 量化，从 Hz 轮廓重算 f0_coarse(int32)。"""
    import numpy as np

    arr = np.asarray(f0_hz, dtype=np.float64)
    f0_mel_min = 1127.0 * np.log(1.0 + 50.0 / 700.0)
    f0_mel_max = 1127.0 * np.log(1.0 + 1100.0 / 700.0)
    safe = np.where(np.isfinite(arr), np.maximum(arr, 0.0), 0.0)
    f0_mel = 1127.0 * np.log(1.0 + safe / 700.0)
    pos = f0_mel > 0
    f0_mel[pos] = (
        (f0_mel[pos] - f0_mel_min) * 254.0 / (f0_mel_max - f0_mel_min) + 1.0
    )
    f0_mel[f0_mel <= 1] = 1
    f0_mel[f0_mel > 255] = 255
    return np.rint(f0_mel).astype(np.int32)


def formant_shift_audio(audio, sr, semitones=0.0, quefrency_ms=1.0):
    """相位保持倒谱包络变形的共振峰移调。

    参数：
      audio       : 1-D float 单声道波形
      sr          : 采样率
      semitones   : 共振峰移动半音数；0 为严格 no-op；正偏亮/幼态，负偏厚/成熟
                    映射为 timbre scale = 2 ** (semitones / 12)，允许 [-12, 12]
      quefrency_ms: 倒谱包络 lifter 截止（毫秒，默认 1.0）
    返回同长度、同 dtype 的波形；不改变基频 F0 与相位。
    """
    import numpy as np

    shift = float(semitones)
    if not math.isfinite(shift):
        raise ValueError("formant shift must be finite")
    if abs(shift) < 1e-9:
        return audio
    if abs(shift) > FORMANT_MAX_SEMITONES:
        raise ValueError(
            "formant shift must be within [-%g, %g] semitones"
            % (FORMANT_MAX_SEMITONES, FORMANT_MAX_SEMITONES)
        )
    sr_i = int(sr)
    if sr_i <= 0:
        raise ValueError("sample rate must be positive")
    arr = np.asarray(audio)
    if arr.ndim != 1:
        raise ValueError("formant shift requires 1-D mono audio")
    if arr.size == 0:
        return audio
    frame_size, hop_size = 1024, 256
    cutoff = min(int(float(quefrency_ms) * 1e-3 * sr_i), frame_size // 2)
    if cutoff <= 0:
        return audio

    work = arr.astype(np.float64, copy=False)
    scale = 2.0 ** (shift / 12.0)
    window = np.hanning(frame_size + 1)[:-1]
    pad_left = frame_size - hop_size
    padded = np.pad(work, (pad_left, frame_size))
    n_frames = (len(padded) - frame_size) // hop_size + 1
    frames_view = np.lib.stride_tricks.sliding_window_view(padded, frame_size)
    bins = np.arange(frame_size // 2 + 1, dtype=np.float64)
    warped_bins = bins / scale
    out = np.zeros_like(padded)
    weights = np.zeros(len(padded), dtype=np.float64)
    w2 = window * window
    block = 256
    for start_f in range(0, n_frames, block):
        end_f = min(n_frames, start_f + block)
        starts = np.arange(start_f, end_f) * hop_size
        spec = np.fft.rfft(frames_view[starts] * window, axis=1)
        mag = np.abs(spec)
        cep = np.fft.irfft(np.log(np.maximum(mag, 1e-12)), n=frame_size, axis=1)
        cep[:, 1:cutoff] *= 2.0
        cep[:, cutoff + 1:] = 0.0
        env = np.exp(np.fft.rfft(cep, axis=1).real)
        env_w = np.empty_like(env)
        for j in range(env.shape[0]):
            env_w[j] = np.interp(warped_bins, bins, env[j], right=0.0)
        gain = env_w / np.maximum(env, 1e-12)
        proc = np.fft.irfft(spec * gain, n=frame_size, axis=1)
        for j, s0 in enumerate(starts):
            out[s0:s0 + frame_size] += proc[j] * window
            weights[s0:s0 + frame_size] += w2

    valid = weights > 1e-12
    out[valid] /= weights[valid]
    result = out[pad_left:pad_left + arr.size]
    if not np.isfinite(result).all():
        raise ValueError("formant shift produced non-finite audio")
    out_dtype = arr.dtype if np.issubdtype(arr.dtype, np.floating) else np.float32
    return result.astype(out_dtype, copy=False)


def _resolve_ffmpeg(ffmpeg_path=None):
    """定位 ffmpeg；ffmpeg_path 显式传入时只校验该文件，不回退 PATH。"""
    if ffmpeg_path is not None:
        p = str(ffmpeg_path).strip()
        return p if p and os.path.isfile(p) else ""
    for env_key in ("DFY_FFMPEG", "FFMPEG_BINARY"):
        cand = (os.environ.get(env_key) or "").strip()
        if cand and os.path.isfile(cand):
            return cand
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    return shutil.which(exe) or shutil.which("ffmpeg") or ""


def _ffmpeg_afftdn_filter(length, strength):
    """Applio light 同款 FFmpeg 谱减链：前补 50ms 稳定噪声估计，再裁回原长对齐。"""
    return (
        "apad=pad_dur=0.05,afftdn=nr=%.6g:nf=-50:tn=1:gs=8,"
        "atrim=start_sample=1200:end_sample=%d,asetpts=PTS-STARTPTS"
        % (float(strength), int(length) + 1200)
    )


def _resample_1d(data, orig_sr, target_sr):
    """1-D 单声道有理重采样（scipy resample_poly，返回 float32）。"""
    from math import gcd

    import numpy as np
    from scipy.signal import resample_poly

    o, t = int(orig_sr), int(target_sr)
    if o == t:
        return np.asarray(data, dtype=np.float32)
    g = gcd(o, t)
    return resample_poly(data, t // g, o // g).astype(np.float32)


def _run_afftdn(ffmpeg, work, rate, strength, work_dir=None):
    """调用 FFmpeg afftdn 处理 work，返回 (cleaned, warning)。失败不抛错。"""
    import subprocess
    import tempfile
    from pathlib import Path

    import numpy as np
    import soundfile as sf

    length = int(len(work))
    tmp_kwargs = {"prefix": "rvc-cleanup-"}
    if work_dir:
        os.makedirs(work_dir, exist_ok=True)
        tmp_kwargs["dir"] = work_dir
    try:
        with tempfile.TemporaryDirectory(**tmp_kwargs) as directory:
            folder = Path(directory)
            source, target = folder / "input.wav", folder / "output.wav"
            sf.write(str(source), work, rate, subtype="FLOAT")
            cmd = [
                str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source), "-af", _ffmpeg_afftdn_filter(length, strength),
                "-c:a", "pcm_f32le", str(target),
            ]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            res = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=max(120, length / float(rate) * 2 + 60),
                creationflags=flags,
            )
            if res.returncode != 0:
                detail = ((res.stderr or res.stdout) or "").strip()[-300:]
                return None, "cleanup-mode=light 失败（rc=%s），已跳过降噪: %s" % (
                    res.returncode, detail)
            cleaned, out_rate = sf.read(str(target), dtype="float32")
    except Exception as ex:
        return None, "cleanup-mode=light 异常（%s: %s），已跳过降噪" % (
            type(ex).__name__, ex)
    if out_rate != rate or cleaned.ndim != 1 or len(cleaned) < length:
        return None, "cleanup-mode=light 输出异常，已跳过降噪"
    if not np.isfinite(cleaned).all():
        return None, "cleanup-mode=light 输出含非有限值，已跳过降噪"
    return cleaned[:length], ""


def cleanup_audio(
    audio,
    sr,
    mode="off",
    strength=CLEANUP_STRENGTH_DB,
    ffmpeg_path=None,
    work_dir=None,
):
    """可选轻降噪：返回 (处理后的音频, warning 文本)。

    - mode="off"：严格 no-op，直接返回原输入与空 warning。
    - mode="light"：FFmpeg afftdn 轻量谱减（参考 Applio light 模式，默认 12 dB 上限）。
    - 不支持 speech 或其他模式（ValueError）。
    - ffmpeg/依赖缺失或运行失败：不抛错，返回原音频 + 清晰 warning，主流程不受影响。
    """
    import numpy as np

    mode_s = (mode or "off").strip().lower()
    if mode_s == "off":
        return audio, ""
    if mode_s != "light":
        raise ValueError(
            "Unsupported cleanup mode %r (only 'off'/'light' allowed; "
            "'speech' is disabled for singing)" % (mode,)
        )
    s = float(strength)
    if not math.isfinite(s) or not (1.0 <= s <= 30.0):
        raise ValueError("cleanup strength must be within 1..30 dB")
    sr_i = int(sr)
    if sr_i <= 0:
        raise ValueError("sample rate must be positive")
    arr = np.asarray(audio)
    if arr.ndim != 1:
        raise ValueError("cleanup requires 1-D mono audio")
    if arr.size == 0 or not bool(np.any(arr)):
        return audio, ""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        return audio, "cleanup-mode=light 不可用（未找到 ffmpeg），已跳过降噪"
    data = arr.astype(np.float32, copy=False)
    if not np.isfinite(data).all():
        return audio, "cleanup-mode=light 输入含非有限值，已跳过降噪"
    try:
        rate = CLEANUP_SAMPLE_RATE
        work = _resample_1d(data, sr_i, rate)
        cleaned, warn = _run_afftdn(ffmpeg, work, rate, s, work_dir=work_dir)
        if cleaned is None:
            return audio, warn
        cleaned = _resample_1d(cleaned, rate, sr_i)
    except Exception as ex:
        return audio, "cleanup-mode=light 依赖异常（%s: %s），已跳过降噪" % (
            type(ex).__name__, ex)
    if len(cleaned) > len(data):
        cleaned = cleaned[:len(data)]
    elif len(cleaned) < len(data):
        cleaned = np.pad(cleaned, (0, len(data) - len(cleaned)))
    return cleaned.astype(np.float32, copy=False), ""
