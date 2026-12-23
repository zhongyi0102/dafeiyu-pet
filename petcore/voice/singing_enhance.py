# -*- coding: utf-8 -*-
"""singing_enhance.py — 翻唱 WORLD 后处理增强（纯逻辑零 Qt）：对齐→F0修跑调/八度→颤音/气声/尾淡→重合成。"""
import importlib.util, math, os, shutil, time
from dataclasses import asdict, dataclass, field

import numpy as np

F0_FLOOR, F0_CEIL, PEAK_TARGET, HIGH_CUT_HZ = 65.0, 1000.0, 0.95, 6000.0
JUMP_THR_ST, HIGH_DEV_ST, OCTAVE_DEV_ST, FP_DEFAULT_MS = 2.0, 1.5, 7.0, 10.0


@dataclass
class EnhanceParams:
    f0_source_mix: float = 0.45; pitch_shift: float | None = None; fix_jumps: bool = True; smooth: bool = True
    vibrato_depth_cents: float = 6.0; vibrato_rate_hz: float = 5.5; vibrato_min_ms: float = 450.0
    breath: float = 0.08; breath_mix: float = 0.0; tail_fade_ms: float = 120.0; formant_scale: float = 1.0
    high_keep: float = 0.35; align_crossfade_ms: float = 8.0; frame_period_ms: float = 5.0; f0_method: str = "auto"


@dataclass
class EnhanceResult:
    ok: bool; out_path: str = ""; error: str = ""; fallback_copy: bool = False
    params: dict = field(default_factory=dict); metrics: dict = field(default_factory=dict); elapsed_sec: float = 0.0


PRESETS: dict[str, dict] = {
    "gentle": {"f0_source_mix": 0.30, "vibrato_depth_cents": 0.0, "breath": 0.0, "tail_fade_ms": 0.0, "high_keep": 0.40},
    "balanced": {},
    "expressive": {"f0_source_mix": 0.60, "vibrato_depth_cents": 18.0, "vibrato_rate_hz": 5.8, "breath": 0.20,
                   "breath_mix": 0.10, "tail_fade_ms": 240.0, "formant_scale": 1.015, "high_keep": 0.30},
}
RECOMMENDED_PRESET = "balanced"


def _v64(x) -> np.ndarray:
    return np.asarray(x, dtype=np.float64).reshape(-1)


def is_pyworld_available() -> bool:
    try:
        return importlib.util.find_spec("pyworld") is not None
    except Exception:
        return False


def resolve_params(params=None, preset=None) -> EnhanceParams:
    if isinstance(params, EnhanceParams): return params
    if preset and preset not in PRESETS: raise ValueError("未知预设: %s" % preset)
    raw = dict(PRESETS[preset]) if preset else {}
    if isinstance(params, dict): raw.update(params)
    return EnhanceParams(**{k: v for k, v in raw.items() if k in EnhanceParams.__dataclass_fields__})


def load_wav(path: str) -> tuple[np.ndarray, int, int]:
    if not path or not os.path.isfile(path):
        raise FileNotFoundError("WAV 不存在: %s" % path)
    try:
        import soundfile as sf
        arr, sr = sf.read(path, dtype="float32", always_2d=True)
    except ImportError:
        from scipy.io import wavfile
        sr, a = wavfile.read(path)
        a = a.astype(np.float32) / (32768.0 if a.dtype == np.int16 else 2147483648.0 if a.dtype == np.int32 else 1.0)
        arr = a[:, None] if a.ndim == 1 else a
    ch = int(arr.shape[1])
    return (arr.mean(axis=1) if ch > 1 else arr[:, 0]).astype(np.float32), int(sr), ch


def save_wav(path: str, samples, sr: int, channels: int = 1) -> None:
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    ch = max(1, int(channels))
    if ch > 1: arr = np.repeat(arr[:, None], ch, axis=1)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    try:
        import soundfile as sf; sf.write(path, arr, int(sr), subtype="PCM_16")
    except ImportError:
        from scipy.io import wavfile; wavfile.write(path, int(sr), (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16))


def _resample_mono(y, src_sr: int, dst_sr: int) -> np.ndarray:
    arr = np.asarray(y, dtype=np.float64)
    if arr.ndim > 1: arr = arr.mean(axis=1)
    if int(src_sr) == int(dst_sr) or not arr.size: return arr.astype(np.float32)
    try:
        from scipy.signal import resample_poly
        g = max(1, math.gcd(int(src_sr), int(dst_sr)))
        return resample_poly(arr, int(dst_sr) // g, int(src_sr) // g).astype(np.float32)
    except Exception:
        n = max(1, int(round(arr.size * float(dst_sr) / float(src_sr))))
        return np.interp(np.linspace(0, 1, n), np.linspace(0, 1, arr.size), arr).astype(np.float32)


def _active_bounds(y, sr: int, rel: float = 0.08, abs_floor: float = 0.004):
    hop = max(1, int(round(sr * 0.01))); n = y.size // hop
    if n <= 0: return 0, n, hop
    env = np.sqrt(np.mean(y[: n * hop].astype(np.float64).reshape(n, hop) ** 2, axis=1) + 1e-12)
    idx = np.flatnonzero(env > max(abs_floor, float(np.percentile(env, 95)) * rel))
    return (int(idx[0]), int(idx[-1]) + 1, hop) if idx.size else (0, n, hop)


def align_vocals(src, sr_src: int, conv, sr_conv: int, crossfade_ms: float = 8.0, target_sr: int | None = None):
    sr = int(target_sr or sr_conv)
    s, c = _resample_mono(src, int(sr_src), sr), _resample_mono(conv, int(sr_conv), sr)
    info = {"sr": sr, "align_shift_ms": 0.0, "trimmed_samples": 0, "length": 0,
            "src_dur": s.size / sr, "conv_dur": c.size / sr}
    if s.size and c.size:
        (s0, _, hop), (c0, _, _) = _active_bounds(s, sr), _active_bounds(c, sr)
        lag = int(s0 - c0); shift = lag * hop if abs(lag) > 15 else 0
        if shift and abs(shift) < min(s.size, c.size) // 4:
            if shift > 0: s = s[shift:]
            else: c = c[-shift:]
            info["align_shift_ms"] = round(shift * 1000.0 / sr, 2)
        n = int(min(s.size, c.size)); info["trimmed_samples"] = int(max(s.size, c.size) - n)
        s_al, c_al = s[:n].copy(), c[:n].copy()
        k = int(min(n // 2, int(round(sr * max(0.0, crossfade_ms) / 1000.0))))
        if k > 1:
            ramp = (0.5 * (1 - np.cos(np.pi * np.linspace(0, 1, k)))).astype(np.float32)
            for x in (s_al, c_al): x[:k] *= ramp; x[-k:] *= ramp[::-1]
    else:
        n = int(min(s.size, c.size))
        s_al, c_al = s[:n], c[:n]
    info["length"] = n
    return s_al, c_al, sr, info


def _voiced_runs(mask) -> list[tuple[int, int]]:
    m = np.asarray(mask, dtype=bool).reshape(-1)
    if not m.size: return []
    d = np.diff(np.concatenate(([False], m, [False])).astype(np.int8))
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def _f0_to_midi(f0) -> np.ndarray:
    a = np.asarray(f0, dtype=np.float64)
    return np.where(a > 0, 69.0 + 12.0 * np.log2(np.maximum(a, 1e-6) / 440.0), np.nan)


def _midi_to_f0(midi) -> np.ndarray:
    return 440.0 * np.power(2.0, (np.asarray(midi, dtype=np.float64) - 69.0) / 12.0)


def _ensure_audio(wav, sr: int | None):
    if isinstance(wav, (str, os.PathLike)):
        y, fsr, _ = load_wav(str(wav))
        return (y, fsr) if sr is None else ((y if int(sr) == fsr else _resample_mono(y, fsr, int(sr))), int(sr))
    if sr is None: raise ValueError("ndarray 输入必须指定 sr")
    return np.asarray(wav, dtype=np.float32).reshape(-1), int(sr)


def _gate_f0(f0, y, hop: int, floor: float = 0.004, rel: float = 0.08,
             f0_min: float = 0.0, f0_max: float = 1e9) -> np.ndarray:
    out = np.asarray(f0, dtype=np.float32).copy()
    n = min(out.size, y.size // max(1, hop))
    if n <= 0: return out
    rms = np.sqrt(np.mean(np.asarray(y[: n * hop], dtype=np.float64).reshape(n, hop) ** 2, axis=1) + 1e-12)
    p90 = float(np.percentile(rms, 90))
    thr = max(1e-4, min(float(floor), p90 * 0.2), p90 * float(rel))
    out[n:] = 0.0; out[:n][(rms < thr) | (out[:n] < f0_min) | (out[:n] > f0_max)] = 0.0
    return out


def _smooth_voiced_midi(midi: np.ndarray, window: int = 3) -> np.ndarray:
    out = np.array(midi, dtype=np.float64, copy=True)
    if window < 3: return out
    for a, b in _voiced_runs(np.isfinite(out)):
        if b - a >= 3:
            seg = out[a:b]
            out[a + 1: b - 1] = np.median(np.stack([seg[:-2], seg[1:-1], seg[2:]], axis=0), axis=0)
    return out


def _slew_limit_midi(midi: np.ndarray, max_step: float = 0.9) -> np.ndarray:
    out = np.array(midi, dtype=np.float64, copy=True)
    for a, b in _voiced_runs(np.isfinite(out)):
        seg = out[a:b]
        for i in range(1, seg.size): seg[i] = seg[i - 1] + np.clip(seg[i] - seg[i - 1], -max_step, max_step)
        for i in range(seg.size - 2, -1, -1): seg[i] = seg[i + 1] + np.clip(seg[i] - seg[i + 1], -max_step, max_step)
    return out


def _smooth_voiced_mean(midi: np.ndarray, win: int = 5) -> np.ndarray:
    out = np.array(midi, dtype=np.float64, copy=True)
    k = win // 2; ker = np.hanning(win + 2)[1:-1]; ker /= ker.sum()
    for a, b in _voiced_runs(np.isfinite(out)):
        if b - a >= win: out[a:b] = np.convolve(np.pad(out[a:b], k, mode="edge"), ker, mode="valid")
    return out


def _numpy_f0(y, sr: int, frame_period_ms: float = FP_DEFAULT_MS,
              f0_floor: float = F0_FLOOR, f0_ceil: float = F0_CEIL):
    y16 = _resample_mono(y, int(sr), 16000).astype(np.float64)
    fps = max(0.001, frame_period_ms / 1000.0)
    hop, win = max(1, int(16000 * fps)), 640
    n = max(1, int(round(y16.size / 16000.0 / fps)))
    out = np.zeros(n, dtype=np.float32)
    tpos = np.arange(n, dtype=np.float64) * fps
    nb = min(n, 0 if y16.size < win else 1 + (y16.size - win) // hop)
    if nb <= 0: return out, tpos
    cs = np.concatenate(([0.0], np.cumsum(y16 ** 2)))
    st = np.arange(nb) * hop
    rms = np.sqrt((cs[st + win] - cs[st]) / win + 1e-12)
    hann = np.hanning(win)
    lo, hi = int(16000 / f0_ceil), min(win - 2, int(16000 / f0_floor))
    p90 = float(np.percentile(rms, 90))
    for i in np.flatnonzero(rms > max(1e-4, min(0.004, p90 * 0.2), p90 * 0.08)):
        s = y16[i * hop: i * hop + win]
        fr = (s - s.mean()) * hann
        ac = np.fft.irfft(np.abs(np.fft.rfft(fr, 2048)) ** 2, 2048)
        if ac[0] > 1e-9:
            row = ac[lo: hi + 1] / ac[0]
            mx = float(row.max())
            if mx >= 0.45:
                loc = np.flatnonzero((row[1:-1] >= row[:-2]) & (row[1:-1] >= row[2:]) & (row[1:-1] >= 0.85 * mx)) + 1
                k = int(loc[0]) if loc.size else int(np.argmax(row))
                kp, kn = max(0, k - 1), min(row.size - 1, k + 1)
                den = row[kp] - 2.0 * row[k] + row[kn]
                kf = k + (0.5 * (row[kp] - row[kn]) / den if abs(den) > 1e-12 else 0.0)
                out[i] = 16000.0 / (lo + kf)
    return out, tpos


def _pyworld_f0(y, sr: int, frame_period_ms: float = FP_DEFAULT_MS,
                f0_floor: float = F0_FLOOR, f0_ceil: float = F0_CEIL, method: str = "harvest"):
    import pyworld as pw
    y64 = np.ascontiguousarray(y, dtype=np.float64)
    fn = pw.dio if method == "dio" else pw.harvest
    f0, tpos = fn(y64, sr, f0_floor=f0_floor, f0_ceil=f0_ceil, frame_period=frame_period_ms)
    if method == "dio": f0 = pw.stonemask(y64, f0, tpos, sr)
    hop = max(1, int(round(sr * max(0.001, frame_period_ms / 1000.0))))
    return _gate_f0(f0, y64, hop, 0.004, 0.08, f0_floor, f0_ceil), np.asarray(tpos, dtype=np.float64)


def _rmvpe_f0(y, sr: int, frame_period_ms: float = FP_DEFAULT_MS,
              f0_floor: float = F0_FLOOR, f0_ceil: float = F0_CEIL):
    try:
        from petcore.voice.cover_f0 import _load_rmvpe, _rmvpe_model_path
        path = _rmvpe_model_path()
        model = _load_rmvpe(path) if path else None
        import torch
    except Exception:
        return None
    y16 = _resample_mono(y, int(sr), 16000)
    if model is None or y16.size < 1600:
        return None
    with torch.no_grad():
        raw = model.infer_from_audio(torch.from_numpy(np.ascontiguousarray(y16)).float().unsqueeze(0), thred=0.03)
    f0 = _gate_f0(np.asarray(raw, dtype=np.float32).reshape(-1), y16, 160, 0.006, 0.08, f0_floor, f0_ceil)
    fps = max(0.001, frame_period_ms / 1000.0)
    n = max(1, int(round(y16.size / 16000.0 / fps)))
    tpos = np.arange(n, dtype=np.float64) * fps
    return f0[np.clip(np.floor((tpos + fps * 0.5) / 0.01).astype(int), 0, max(0, f0.size - 1))].astype(np.float32), tpos


def extract_f0_contour(wav, sr: int | None = None, frame_period_ms: float = FP_DEFAULT_MS,
                       f0_floor: float = F0_FLOOR, f0_ceil: float = F0_CEIL,
                       method: str = "auto") -> tuple[np.ndarray, np.ndarray]:
    """F0 contour -> (f0_hz, tpos)."""
    y, sr = _ensure_audio(wav, sr)
    m = (method or "auto").lower()
    if m in ("auto", "rmvpe"):
        try:
            res = _rmvpe_f0(y, sr, frame_period_ms, f0_floor, f0_ceil)
        except Exception:
            res = None
        if res is not None:
            return res
        m = "harvest" if is_pyworld_available() else "numpy"
    if m in ("harvest", "pyworld", "dio") and is_pyworld_available():
        return _pyworld_f0(y, sr, frame_period_ms, f0_floor, f0_ceil, "dio" if m == "dio" else "harvest")
    if m in ("harvest", "pyworld", "dio", "numpy"):
        return _numpy_f0(y, sr, frame_period_ms, f0_floor, f0_ceil)
    raise ValueError("未知 F0 方式: %s" % method)


def _f0_stats(f0, jump_threshold_st: float = JUMP_THR_ST) -> dict:
    arr = _v64(f0)
    v = arr > 0
    midi = _f0_to_midi(arr)
    pair = v[1:] & v[:-1]
    dm = np.abs(np.diff(midi))[pair] if np.any(pair) else np.zeros(0)
    vf = arr[v]
    vm = _f0_to_midi(vf)
    q = lambda a, p: float(np.percentile(a, p)) if a.size else 0.0
    return {"voiced_frames": int(v.sum()), "voiced_ratio": float(v.mean()) if arr.size else 0.0,
            "median_hz": float(np.median(vf)) if vf.size else 0.0, "median_midi": q(vm, 50),
            "p10_midi": q(vm, 10), "p50_midi": q(vm, 50), "p90_midi": q(vm, 90),
            "jitter_cents": float(np.median(dm) * 100.0) if dm.size else 0.0,
            "jump_count": int(np.sum(dm >= jump_threshold_st)),
            "octave_jump_count": int(np.sum((dm >= 10.5) & (dm <= 13.5)))}


def _audio_stats(y, sr: int) -> dict:
    a = _v64(y)
    rms = float(np.sqrt(np.mean(a ** 2) + 1e-12)) if a.size else 0.0
    return {"rms": rms, "rms_db": float(20.0 * math.log10(max(rms, 1e-6))),
            "peak": float(np.max(np.abs(a))) if a.size else 0.0, "duration_sec": a.size / float(sr)}


def analyze_f0_contour(path_or_wav, sr: int | None = None, frame_period_ms: float = FP_DEFAULT_MS,
                       method: str = "auto", source=None, source_sr: int | None = None,
                       jump_threshold_st: float = JUMP_THR_ST) -> dict:
    y, sr = _ensure_audio(path_or_wav, sr)
    f0, tpos = extract_f0_contour(y, sr, frame_period_ms, method=method)
    out = _f0_stats(f0, jump_threshold_st)
    out.update(sr=sr, f0=f0, tpos=tpos, midi=_f0_to_midi(f0), frame_period_ms=float(frame_period_ms), **_audio_stats(y, sr))
    if source is not None:
        sy, ssr = _ensure_audio(source, source_sr)
        s_al, c_al, sr2, ainfo = align_vocals(sy, ssr, y, sr)
        f0s, _ = extract_f0_contour(s_al, sr2, frame_period_ms, method=method)
        f0c, _ = extract_f0_contour(c_al, sr2, frame_period_ms, method=method)
        out["vs_source"] = {**compare_f0_contours(f0s, f0c, jump_threshold_st), **_audio_stats(c_al, sr2), "align": ainfo}
    return out


def estimate_pitch_shift(f0_src, f0_conv) -> float:
    a, b = _v64(f0_src), _v64(f0_conv)
    n = min(a.size, b.size)
    both = ((a[:n] > 0) & (b[:n] > 0)) if n else np.zeros(0, dtype=bool)
    if int(both.sum()) < 5:
        return 0.0
    d = _f0_to_midi(b[:n][both]) - _f0_to_midi(a[:n][both])
    med = float(np.median(d))
    inl = np.abs(d - med) <= 2.0
    return float(np.median(d[inl])) if int(inl.sum()) >= 5 else med


def map_f0_to_target(f0_conv, f0_src, pitch_shift=None, f0_source_mix=0.45, fix_jumps=True, smooth=True,
                     jump_threshold_st=JUMP_THR_ST, high_dev_st=HIGH_DEV_ST, octave_dev_st=OCTAVE_DEV_ST):
    fc, fs = _v64(f0_conv), _v64(f0_src); out = fc.copy(); n = min(fc.size, fs.size)
    info = {"pitch_shift": 0.0, "high_dev_frames": 0, "octave_frames": 0, "replaced_frames": 0}
    if n == 0: return out.astype(np.float32), info
    shift = float(estimate_pitch_shift(fs[:n], fc[:n]) if pitch_shift is None else pitch_shift)
    info["pitch_shift"] = shift
    mc = _f0_to_midi(fc[:n]); mm = _f0_to_midi(np.where(fs[:n] > 0, fs[:n] * 2.0 ** (shift / 12.0), 0.0))
    both = np.isfinite(mc) & np.isfinite(mm)
    if np.any(both):
        if smooth: mm = _smooth_voiced_midi(mm, 3)
        w = np.full(n, float(np.clip(f0_source_mix, 0.0, 1.0)))
        if fix_jumps:
            dev = np.where(both, np.abs(mc - mm), 0.0)
            hi = both & (dev > high_dev_st); octv = both & (dev > octave_dev_st)
            keep = np.zeros(n, dtype=bool)
            for a, b in _voiced_runs(hi):
                if b - a >= 2: keep[a:b] = True
            w[keep] = np.maximum(w[keep], 0.85); w[octv] = 1.0
            for a, b in _voiced_runs(np.isfinite(mc)):
                for j in np.flatnonzero(np.abs(np.diff(mc[a:b])) >= jump_threshold_st):
                    for k in (a + int(j), a + int(j) + 1):
                        if a <= k < b and both[k]: w[k] = max(w[k], 0.95)
            info["high_dev_frames"], info["octave_frames"] = int(keep.sum()), int(octv.sum())
        m_new = mc.copy()
        if w.max() > 0: m_new[both] = mc[both] + w[both] * (mm[both] - mc[both])
        if fix_jumps: m_new = _smooth_voiced_mean(_slew_limit_midi(m_new, 1.8), 7)
        info["replaced_frames"] = int((both & (w > 0)).sum())
        v = np.zeros(n); fin = np.isfinite(m_new); v[fin] = _midi_to_f0(m_new[fin]); out[:n] = v
    return out.astype(np.float32), info


def apply_vibrato(f0, tpos, depth_cents=0.0, rate_hz=5.5, min_duration_ms=450.0, onset_ms=160.0):
    f, t = _v64(f0).copy(), _v64(tpos)
    if depth_cents <= 0.0 or rate_hz <= 0.0 or f.size < 2: return f.astype(np.float32)
    fp = max(float(np.median(np.diff(t))) if t.size > 1 else 0.005, 1e-4)
    midi = _f0_to_midi(f); fade_s = min(0.12, max(0.02, min_duration_ms * 0.00025)); onset_s = max(0.0, onset_ms / 1000.0)
    for a, b in _voiced_runs(np.isfinite(midi)):
        dur = (b - a) * fp
        if dur * 1000.0 < min_duration_ms: continue
        tau = np.arange(b - a) * fp
        env = np.minimum(1.0, tau / onset_s) if onset_s > 0 else np.ones(b - a)
        env = env * np.clip((dur - tau) / fade_s, 0.0, 1.0)
        midi[a:b] += (depth_cents / 100.0) * (env * env * (3.0 - 2.0 * env)) * np.sin(2.0 * math.pi * rate_hz * tau)
    out = f.copy(); out[f > 0] = _midi_to_f0(midi[f > 0]); return out.astype(np.float32)


def enhance_ap(ap, ap_src=None, breath: float = 0.0, breath_mix: float = 0.0) -> np.ndarray:
    out = np.array(ap, dtype=np.float64, copy=True)
    m = float(np.clip(breath_mix, 0.0, 1.0)) if ap_src is not None else 0.0
    if m > 0 and out.ndim == 2:
        s = np.asarray(ap_src, dtype=np.float64)
        nf, nb = min(out.shape[0], s.shape[0]), min(out.shape[1], s.shape[1])
        out[:nf, :nb] = (1.0 - m) * out[:nf, :nb] + m * s[:nf, :nb]
    b = float(np.clip(breath, 0.0, 1.0))
    if b > 0 and out.ndim == 2 and out.shape[1]:
        out += 0.35 * b * np.linspace(0.15, 1.0, out.shape[1])[None, :] * (1.0 - out)
    return np.clip(out, 0.0, 0.98)


def warp_spectral_envelope(sp, formant_scale: float = 1.0) -> np.ndarray:
    a, s = np.asarray(sp, dtype=np.float64), float(formant_scale)
    if a.ndim != 2 or not a.size or abs(s - 1.0) < 1e-3 or s <= 0.2:
        return a.copy()
    b = a.shape[1]
    pos = np.clip(np.arange(b, dtype=np.float64) / s, 0.0, b - 1.0)
    lo = np.floor(pos).astype(np.int64)
    hi = np.minimum(lo + 1, b - 1)
    fr = pos - lo
    return np.ascontiguousarray(a[:, lo] * (1.0 - fr) + a[:, hi] * fr)


def apply_tail_fade(samples, sr: int, fade_ms: float = 0.0) -> np.ndarray:
    y = np.asarray(samples, dtype=np.float32).reshape(-1).copy()
    k = int(min(y.size, max(0, int(sr * fade_ms / 1000.0))))
    if y.size and sr > 0 and k >= 2: y[y.size - k:] *= (0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, k)))).astype(np.float32)
    return y


def compare_f0_contours(f0_src, f0_conv, jump_threshold_st=JUMP_THR_ST, pitch_shift=None):
    a, b = _v64(f0_src), _v64(f0_conv); n = min(a.size, b.size); a, b = a[:n], b[:n]
    shift = float(estimate_pitch_shift(a, b) if pitch_shift is None else pitch_shift)
    ma, mb = _f0_to_midi(a), _f0_to_midi(b); both = np.isfinite(ma) & np.isfinite(mb)
    err = np.abs(mb[both] - shift - ma[both]) if np.any(both) else np.zeros(0)
    sa, sb = _f0_stats(a, jump_threshold_st), _f0_stats(b, jump_threshold_st)
    q = lambda x, p: float(np.percentile(x, p)) if x.size else float("nan")
    return {"pitch_shift": shift, "f0_err_median_st": q(err, 50),
            "f0_err_mean_st": float(err.mean()) if err.size else float("nan"), "f0_err_p90_st": q(err, 90),
            "overlap_voiced_ratio": float(both.mean()) if n else 0.0, "src_voiced_ratio": sa["voiced_ratio"],
            "voiced_ratio": sb["voiced_ratio"], "src_jump_count": sa["jump_count"], "jump_count": sb["jump_count"],
            "octave_jump_count": sb["octave_jump_count"], "jitter_cents": sb["jitter_cents"]}


def _synthesize_world(conv_mono: np.ndarray, src_al: np.ndarray, sr: int, p: EnhanceParams):
    import pyworld as pw
    fp_ms = float(p.frame_period_ms)
    f0_conv, tpos = extract_f0_contour(conv_mono, sr, fp_ms, F0_FLOOR, F0_CEIL, p.f0_method)
    f0_src, _ = extract_f0_contour(src_al, sr, fp_ms, F0_FLOOR, F0_CEIL, p.f0_method)
    x64 = np.ascontiguousarray(conv_mono, dtype=np.float64)
    fft_size = int(pw.get_cheaptrick_fft_size(sr, F0_FLOOR))
    sp = pw.cheaptrick(x64, f0_conv.astype(np.float64), tpos, sr, fft_size=fft_size)
    ap = pw.d4c(x64, f0_conv.astype(np.float64), tpos, sr, fft_size=fft_size)
    f0_pad = np.zeros(len(f0_conv), dtype=np.float32)
    nc = min(len(f0_conv), len(f0_src))
    f0_pad[:nc] = f0_src[:nc]
    f0_new, info = map_f0_to_target(f0_conv, f0_pad, p.pitch_shift, p.f0_source_mix, p.fix_jumps, p.smooth)
    if p.vibrato_depth_cents > 0:
        f0_new = apply_vibrato(f0_new, tpos, p.vibrato_depth_cents, p.vibrato_rate_hz, p.vibrato_min_ms)
    ap_src = pw.d4c(np.ascontiguousarray(src_al, dtype=np.float64), f0_pad.astype(np.float64), tpos, sr, fft_size=fft_size) if (p.breath_mix > 0 and src_al.size) else None
    ap = enhance_ap(ap, ap_src, p.breath, p.breath_mix)
    if abs(p.formant_scale - 1.0) > 1e-3: sp = warp_spectral_envelope(sp, p.formant_scale)
    y = pw.synthesize(f0_new.astype(np.float64), np.ascontiguousarray(sp), np.ascontiguousarray(ap), sr, fp_ms).astype(np.float32)
    n = conv_mono.size
    y = np.pad(y, (0, n - y.size)) if y.size < n else y[:n].copy()
    r0, r1 = (float(np.sqrt(np.mean(x.astype(np.float64) ** 2) + 1e-12)) for x in (conv_mono, y))
    if r0 > 1e-4 and r1 > 1e-4:
        y = (y * float(np.clip(r0 / r1, 0.3, 3.0))).astype(np.float32)
    if p.high_keep > 0 and 0 < HIGH_CUT_HZ < sr * 0.5 and n >= 8:
        mask = np.clip((np.fft.rfftfreq(n, 1.0 / sr) - HIGH_CUT_HZ) / max(200.0, sr * 0.01), 0.0, 1.0)
        hp = np.fft.irfft(np.fft.rfft(x64) * mask, n=n).astype(np.float32)
        y = (y + float(p.high_keep) * hp).astype(np.float32)
    if p.tail_fade_ms > 0: y = apply_tail_fade(y, sr, p.tail_fade_ms)
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    y_out = (y * (PEAK_TARGET / peak)).astype(np.float32) if peak > PEAK_TARGET > 0 else y
    shift = float(info["pitch_shift"])
    st10 = max(1, int(round(10.0 / fp_ms)))
    return y_out, {"pitch_shift": shift, "f0_info": info,
                   "vs_source_before": compare_f0_contours(f0_pad[::st10], f0_conv[::st10], pitch_shift=shift),
                   "vs_source_after": compare_f0_contours(f0_pad[::st10], f0_new[::st10], pitch_shift=shift), **_audio_stats(y_out, sr)}


def _fallback_copy(conv_path: str, out_path: str) -> bool:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        if os.path.abspath(conv_path) != os.path.abspath(out_path): shutil.copyfile(conv_path, out_path)
        return True
    except Exception:
        return False


def enhance_singing_vocal(conv_path: str, source_path: str, out_path: str,
                          params=None, preset: str | None = None) -> EnhanceResult:
    """WORLD enhance entry; safe copy on error."""
    t0, p = time.monotonic(), resolve_params(params, preset)
    pd = asdict(p)

    def _res(ok: bool, err: str = "", copied: bool = False, metrics=None) -> EnhanceResult:
        return EnhanceResult(ok, out_path if (ok or copied) else "", err, copied, pd, metrics or {}, time.monotonic() - t0)

    if not (conv_path and os.path.isfile(conv_path)): return _res(False, "转换音频不存在: %s" % conv_path)
    if not (source_path and os.path.isfile(source_path)):
        return _res(False, "源干声不存在", _fallback_copy(conv_path, out_path))
    if not is_pyworld_available(): return _res(False, "pyworld 不可用", _fallback_copy(conv_path, out_path))
    try:
        cm, sr_c, ch = load_wav(conv_path); sm, sr_s, _ = load_wav(source_path)
        if cm.size < sr_c * 0.05 or sm.size < sr_s * 0.05:
            return _res(False, "音频过短", _fallback_copy(conv_path, out_path))
        s_al, c_al, sr, ainfo = align_vocals(sm, sr_s, cm, sr_c, p.align_crossfade_ms)
        y, stats = _synthesize_world(c_al, s_al, sr, p); save_wav(out_path, y, sr, ch)
        stats.update(align=ainfo, used_method=p.f0_method, elapsed_sec=round(time.monotonic() - t0, 3))
        return _res(True, metrics=stats)
    except Exception as ex:
        return _res(False, "增强失败 %s: %s" % (type(ex).__name__, ex), _fallback_copy(conv_path, out_path))
