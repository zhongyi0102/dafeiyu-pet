# -*- coding: utf-8 -*-
"""breath_mixer.py — 李诗雅本人真实换气库混音（纯 numpy，零 Qt）。"""
from __future__ import annotations

import glob
import os
import random
import threading
import wave

import numpy as np

_CACHE_LOCK = threading.Lock()
_BREATH_CACHE: dict[str, list[tuple[str, np.ndarray, int]]] = {}
_LAST_PICK_LOCK = threading.Lock()
_LAST_PICK_NAME: dict[str, str] = {}

_MIN_AUDIO_SEC = 1.5
_LEAD_BEFORE_NEXT_MS = 70.0
_FADE_MS = 15.0
_FRAME_MS = 10.0
_MIN_REL_DB = -24.0
_MAX_REL_DB = -18.0


def _default_breath_dir() -> str:
    env = os.environ.get("DFY_BUNDLE_DIR", "").strip()
    if env:
        return os.path.join(env, "voice-server", "refs", "breaths-lisy")
    try:
        import petcore.consts as _consts

        base = getattr(_consts, "BUNDLE_DIR", None) or getattr(_consts, "APP_DIR", "")
        if base:
            return os.path.join(base, "voice-server", "refs", "breaths-lisy")
    except Exception:
        pass
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "voice-server", "refs", "breaths-lisy")


def _load_wav_mono(path: str) -> tuple[np.ndarray, int] | None:
    try:
        with wave.open(path, "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
        if sw != 2 or ch not in (1, 2) or sr < 8000 or nframes <= 0 or not raw:
            return None
        usable = len(raw) - (len(raw) % (ch * 2))
        if usable <= 0:
            return None
        pcm = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
        mono = pcm.reshape(-1, 2).mean(axis=1).astype(np.float32) if ch == 2 else pcm
        return mono, int(sr)
    except Exception:
        return None


def _load_breath_bank(breath_dir: str) -> list[tuple[str, np.ndarray, int]]:
    d = os.path.abspath(breath_dir or _default_breath_dir())
    if not os.path.isdir(d):
        return []
    with _CACHE_LOCK:
        cached = _BREATH_CACHE.get(d)
        if cached is not None:
            return cached
    items: list[tuple[str, np.ndarray, int]] = []
    for path in sorted(glob.glob(os.path.join(d, "*.wav"))):
        loaded = _load_wav_mono(path)
        if loaded is not None:
            sig, src_sr = loaded
            if sig.size >= 16:
                items.append((os.path.basename(path), sig, src_sr))
    with _CACHE_LOCK:
        _BREATH_CACHE[d] = items
    return items


def clear_breath_cache() -> None:
    """清空换气样本缓存与上次抽取记录（便于单测隔离）。"""
    with _CACHE_LOCK:
        _BREATH_CACHE.clear()
    with _LAST_PICK_LOCK:
        _LAST_PICK_NAME.clear()


def _resample_linear(sig: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or sig.size == 0:
        return sig.astype(np.float32, copy=True)
    dst_len = max(1, int(round(sig.size * (dst_sr / float(src_sr)))))
    x_old = np.linspace(0.0, 1.0, sig.size, endpoint=False, dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False, dtype=np.float64)
    return np.interp(x_new, x_old, sig).astype(np.float32)


def _apply_cosine_fades(sig: np.ndarray, sr: int, fade_ms: float = _FADE_MS) -> np.ndarray:
    fade_n = min(int(round(sr * (fade_ms / 1000.0))), sig.size // 2)
    if fade_n <= 1:
        return sig
    out = sig.copy()
    ramp = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))).astype(np.float32)
    out[:fade_n] *= ramp
    out[-fade_n:] *= ramp[::-1]
    return out


def _detect_inner_pauses(
    mono: np.ndarray,
    sr: int,
    min_pause_ms: float,
) -> tuple[list[tuple[int, int]], float]:
    """检测句间静音段（跳过音频最开头/最末尾），返回 ([(start_s, end_s), ...], speech_rms)。"""
    hop = max(1, int(round(sr * (_FRAME_MS / 1000.0))))
    n_frames = mono.size // hop
    if n_frames < 8:
        return [], 0.0
    frames = mono[: n_frames * hop].reshape(n_frames, hop)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64))
    peak_rms = float(np.max(frame_rms)) if frame_rms.size else 0.0
    if peak_rms < 1e-4:
        return [], 0.0

    active_mask = frame_rms > max(1e-4, peak_rms * 0.05)
    if not np.any(active_mask):
        return [], 0.0
    speech_rms = float(np.sqrt(np.mean(frame_rms[active_mask] ** 2)))
    sil_thresh = max(1e-4, speech_rms * 0.08)
    is_sil = frame_rms < sil_thresh
    min_frames = max(1, int(round(float(min_pause_ms) / _FRAME_MS)))

    pauses: list[tuple[int, int]] = []
    i = 0
    while i < n_frames:
        if not is_sil[i]:
            i += 1
            continue
        j = i
        while j < n_frames and is_sil[j]:
            j += 1
        # 严格跳过开头与末尾静音，仅保留句间停顿
        if i > 0 and j < n_frames and (j - i) >= min_frames:
            pauses.append((i * hop, j * hop))
        i = j
    return pauses, speech_rms


def _pick_non_repeating(
    bank: list[tuple[str, np.ndarray, int]],
    dir_key: str,
    last_name: str,
    rng,
) -> tuple[str, np.ndarray, int]:
    if len(bank) == 1:
        return bank[0]
    candidates = [item for item in bank if item[0] != last_name]
    choice = candidates[rng.randrange(len(candidates))]
    with _LAST_PICK_LOCK:
        _LAST_PICK_NAME[dir_key] = choice[0]
    return choice


def inject_real_breaths(
    audio,
    sr: int,
    *,
    breath_dir: str = "",
    enabled: bool = True,
    prob: float = 0.65,
    min_pause_ms: float = 400.0,
    rel_db: float = -20.0,
    rng=None,
):
    """在句间大停顿（>= min_pause_ms）尾部自然混入李诗雅本人真实换气声。

    支持 1D `[n]` 或 2D `[ch, n]` float32 数组；目录不存在、短音频(<1.5s)或异常时安全原样返回。
    """
    if not enabled or audio is None:
        return audio
    try:
        sr_i = int(sr)
        if sr_i < 8000:
            return audio
        arr = np.asarray(audio, dtype=np.float32)
        if arr.ndim == 1:
            is_1d = True
            work = arr.reshape(1, -1)
        elif arr.ndim == 2 and arr.shape[0] in (1, 2):
            is_1d = False
            work = arr
        else:
            return audio

        n = work.shape[1]
        if n / float(sr_i) < _MIN_AUDIO_SEC:
            return audio

        resolved_dir = os.path.abspath(breath_dir or _default_breath_dir())
        bank = _load_breath_bank(resolved_dir)
        if not bank:
            return audio

        mono = work[0] if work.shape[0] == 1 else np.mean(work, axis=0)
        pauses, speech_rms = _detect_inner_pauses(mono, sr_i, float(min_pause_ms))
        if not pauses or speech_rms < 1e-4:
            return audio

        p = max(0.0, min(1.0, float(prob)))
        if p <= 0.0:
            return audio
        clamped_db = max(_MIN_REL_DB, min(_MAX_REL_DB, float(rel_db)))
        target_rms = speech_rms * float(10.0 ** (clamped_db / 20.0))
        lead_samples = int(round(sr_i * (_LEAD_BEFORE_NEXT_MS / 1000.0)))
        rand = rng if rng is not None else random

        with _LAST_PICK_LOCK:
            last_name = _LAST_PICK_NAME.get(resolved_dir, "")

        out = None
        for p_start, p_end in pauses:
            if p < 1.0 and rand.random() >= p:
                continue
            name, raw_b, src_sr = _pick_non_repeating(bank, resolved_dir, last_name, rand)
            last_name = name

            b = _resample_linear(raw_b, src_sr, sr_i)
            max_len = max(16, (p_end - p_start) - lead_samples)
            if b.size > max_len:
                b = b[:max_len]
            b = _apply_cosine_fades(b, sr_i, _FADE_MS)
            b_rms = float(np.sqrt(np.mean(b * b, dtype=np.float64)))
            if b_rms < 1e-7:
                continue
            b = (b * (target_rms / b_rms)).astype(np.float32)

            end_pos = max(p_start + b.size, p_end - lead_samples)
            end_pos = min(p_end, end_pos)
            start_pos = end_pos - b.size
            if start_pos < p_start:
                start_pos = p_start
                end_pos = min(p_end, start_pos + b.size)
                b = b[: end_pos - start_pos]
            if b.size <= 0:
                continue

            if out is None:
                out = work.copy()
            out[:, start_pos:end_pos] += b[np.newaxis, :]

        if out is None:
            return audio
        return out[0] if is_1d else out
    except Exception:
        return audio


__all__ = ["clear_breath_cache", "inject_real_breaths"]
