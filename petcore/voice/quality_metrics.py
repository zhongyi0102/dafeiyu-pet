# -*- coding: utf-8 -*-
"""quality_metrics.py — 语音/翻唱客观质量指标与 best-of-N 重排（纯逻辑零 Qt）。

提供 speaker_sim（3D-Speaker→MFCC）、f0_naturalness（RMVPE→librosa）、可选 MOS（SpeechMOS/NISQA）与 rank/select。
"""
from __future__ import annotations

import logging, math, os, shutil, sys, tempfile
from typing import Any, Callable, Sequence
import numpy as np
from petcore.voice.speaker_verify import cosine_similarity

__all__ = ["DEFAULT_WEIGHTS", "clear_caches", "compute_f0_naturalness", "compute_mos",
           "compute_mos_details", "compute_speech_similarity", "default_model_dir",
           "rank_candidates", "select_best"]
logger = logging.getLogger(__name__)

DEFAULT_TARGET_CENTER_MIDI, DEFAULT_SAFE_LOW_MIDI, DEFAULT_SAFE_HIGH_MIDI = 58.0, 52.0, 73.0
DEFAULT_WEIGHTS = {"speaker_sim": 0.50, "f0_naturalness": 0.35, "mos": 0.15}
DEFAULT_MODEL_DIR = r"E:\Caches\tmp\voice_metrics_models"
UTMOS_WEIGHT_NAME = "utmos22_strong_step7459_v1.pt"
_HOP, _F0_MIN, _F0_MAX, _RMS_FLOOR, _ANCHOR_TOL, _JITTER_TOL = 160, 65.0, 1100.0, 0.015, 1.5, 0.14
_SPK_CACHE: dict[str, Any] = {}
_VEC_CACHE: dict[tuple[Any, ...], np.ndarray | None] = {}
_UTMOS_CACHE: dict[tuple[str, str], Any] = {}


def clear_caches() -> None:
    _SPK_CACHE.clear(); _VEC_CACHE.clear(); _UTMOS_CACHE.clear()


def default_model_dir() -> str:
    env = os.environ.get("DFY_VOICE_METRICS_MODEL_DIR") or os.environ.get("VOICE_METRICS_MODEL_DIR")
    return env.strip() if env and env.strip() else DEFAULT_MODEL_DIR


def _file_sig(path: str):
    ap = os.path.abspath(path)
    try: st = os.stat(ap); return ap, int(st.st_size), int(st.st_mtime_ns)
    except OSError: return ap, -1, -1


def _read_audio(path: str):
    try:
        import soundfile as sf
        x, sr = sf.read(path, dtype="float32", always_2d=False)
    except Exception:
        try:
            from petcore.voice.cover_dsp import _read_wav_np
            x, sr = _read_wav_np(path)
        except Exception: return None
    a = np.asarray(x, np.float32)
    m = np.nan_to_num(a.mean(axis=1) if a.ndim == 2 else a.reshape(-1), copy=False).astype(np.float32, copy=False)
    return (m, int(sr)) if m.size and int(sr) > 0 else None


def _resample_audio(mono: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if mono.size == 0 or src_sr == dst_sr or src_sr <= 0 or dst_sr <= 0:
        return mono.astype(np.float32, copy=False)
    try:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(src_sr), int(dst_sr))
        return resample_poly(mono, int(dst_sr) // g, int(src_sr) // g).astype(np.float32)
    except Exception:
        n = max(1, int(round(mono.size * float(dst_sr) / float(src_sr))))
        return np.interp(np.linspace(0, 1, n, endpoint=False), np.linspace(0, 1, mono.size, endpoint=False), mono).astype(np.float32)


def _load_audio(path: Any, *, target_sr: int | None = None, max_duration_sec: float | None = None):
    if not path: return None
    try: p = os.fspath(path)
    except TypeError: return None
    loaded = _read_audio(p) if os.path.isfile(p) else None
    if loaded is None: return None
    mono, sr = loaded
    if target_sr and sr != target_sr:
        mono, sr = _resample_audio(mono, sr, target_sr), int(target_sr)
    max_n = int(sr * float(max_duration_sec)) if max_duration_sec and max_duration_sec > 0 else 0
    if 0 < max_n < mono.size:
        s = (mono.size - max_n) // 2
        mono = mono[s:s + max_n]
    return (np.ascontiguousarray(mono, np.float32), int(sr)) if mono.size else None


def _frame_rms(mono: np.ndarray, hop: int = _HOP) -> np.ndarray:
    if mono.size == 0: return np.zeros(0, np.float32)
    if mono.size < hop: return np.array([math.sqrt(float(np.mean(mono ** 2)) + 1e-12)], np.float32)
    frames = mono[:(mono.size // hop) * hop].reshape(-1, hop)
    return np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12).astype(np.float32)


# ---------------------------------------------------------------- speaker ----

def _speaker_lock(model_path: str | None = None):
    from petcore.voice.speaker_verify import SpeakerVoiceprintLock, default_speaker_model_path
    mp = os.fspath(model_path) if model_path else default_speaker_model_path()
    if not mp or not os.path.isfile(mp): return None
    if mp in _SPK_CACHE: return _SPK_CACHE[mp]
    lock = None
    try:
        cand = SpeakerVoiceprintLock(model_path=mp, store_path="")
        if cand.available(): lock = cand
    except Exception as exc:
        logger.debug("speaker load failed: %s", exc)
    _SPK_CACHE[mp] = lock
    return lock


def _norm_vec(vec) -> np.ndarray | None:
    if vec is None:
        return None
    a = np.asarray(vec, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(a))
    return (a / n).astype(np.float32) if a.size and math.isfinite(n) and n > 1e-12 else None


def _spectral_vec(samples: np.ndarray, sr: int):
    """纯 numpy FFT 对数频谱包络（librosa 不可用时的兜底）。"""
    if samples.size < 64 or sr <= 0: return None
    n, hop = 512, 256
    x = samples.astype(np.float32, copy=False)
    if x.size < n: x = np.pad(x, (0, n - x.size))
    spec = (np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n), axis=1)) ** 2).mean(axis=0)
    grid = np.geomspace(60.0, max(120.0, min(float(sr) * 0.48, 7600.0)), 32)
    return np.interp(grid, np.fft.rfftfreq(n, 1.0 / float(sr)), np.log(spec + 1e-10)).astype(np.float32)


def _mfcc_vec(samples: np.ndarray, sr: int):
    """librosa MFCC 均值+标准差；失败返回 None 触发频谱包络兜底。"""
    try:
        import librosa
        a = np.asarray(librosa.feature.mfcc(y=samples, sr=int(sr), n_mfcc=20, n_fft=1024, hop_length=256, n_mels=40), dtype=np.float32)
        return np.concatenate([a.mean(axis=1), a.std(axis=1)]).astype(np.float32)
    except Exception:
        return None


def _cached_vec(path: str, kind: str, tag: str = "", max_dur: float | None = 30.0):
    key = (kind, _file_sig(path), tag, max_dur)
    if key in _VEC_CACHE: return _VEC_CACHE[key]
    loaded = _load_audio(path, target_sr=16000, max_duration_sec=max_dur)
    vec = None
    if loaded and loaded[0].size >= 1600:
        if kind == "speaker":
            lock = _speaker_lock(tag or None)
            if lock is not None:
                try: vec = _norm_vec(lock._extract_embedding(*loaded))
                except Exception as exc: logger.debug("speaker embed failed: %s", exc)
        else:
            vec = _norm_vec(_mfcc_vec(*loaded))
            if vec is None: vec = _norm_vec(_spectral_vec(*loaded))
    if len(_VEC_CACHE) >= 128: _VEC_CACHE.clear()
    _VEC_CACHE[key] = vec
    return vec


def _mean_cos(target, refs) -> float | None:
    if target is None:
        return None
    sims = [cosine_similarity(target, r) for r in refs if r is not None]
    if not sims:
        return None
    val = float(np.mean(sims))
    return max(-1.0, min(1.0, val)) if math.isfinite(val) else None


def compute_speech_similarity(
    path: str, ref_paths: Sequence[str] | str | None, *, embedder: Callable | None = None,
    method: str = "auto", model_path: str | None = None, max_duration_sec: float | None = 30.0,
) -> float | None:
    """声纹余弦 [-1,1]；method: auto(声纹→MFCC) / speaker(仅声纹或 embedder) / mfcc。"""
    if not path: return None
    refs = [ref_paths] if isinstance(ref_paths, (str, os.PathLike)) else list(ref_paths or [])
    refs = [os.fspath(r) for r in refs if r]
    if not refs: return None
    p, mode = os.fspath(path), (method or "auto").strip().lower()
    if mode not in ("auto", "speaker", "mfcc"): mode = "auto"
    if mode != "mfcc" and embedder is not None:
        def em(q):
            pair = _load_audio(q, target_sr=16000, max_duration_sec=max_duration_sec)
            if pair is None: return None
            try: raw = embedder(*pair)
            except Exception: return None
            return None if raw is None else np.asarray(raw, np.float32).reshape(-1)
        sim = _mean_cos(em(p), [em(r) for r in refs])
        if sim is not None or mode == "speaker": return sim
        mode = "mfcc"
    if mode in ("auto", "speaker"):
        lock = _speaker_lock(model_path)
        if lock is not None:
            tag = getattr(lock, "model_path", "")
            sim = _mean_cos(_cached_vec(p, "speaker", tag, max_duration_sec),
                            [_cached_vec(r, "speaker", tag, max_duration_sec) for r in refs])
            if sim is not None: return sim
        if mode == "speaker": return None
    return _mean_cos(_cached_vec(p, "mfcc", "", max_duration_sec),
                     [_cached_vec(r, "mfcc", "", max_duration_sec) for r in refs])


# -------------------------------------------------------------------- F0 -----

def _extract_f0_contour(path, prefer_rmvpe, max_duration_sec, f0_provider):
    if f0_provider is not None:
        try: res = f0_provider(os.fspath(path) if path else "")
        except Exception: return None
        if not res or len(res) < 2: return None
        f0 = np.asarray(res[0], np.float32).reshape(-1)
        rms = np.ones(f0.size, np.float32) if res[1] is None else np.asarray(res[1], np.float32).reshape(-1)
        n = min(f0.size, rms.size)
        return (f0[:n], rms[:n], None, str(res[2]) if len(res) > 2 and res[2] else "injected") if n >= 5 else None
    loaded = _load_audio(path, target_sr=16000, max_duration_sec=max_duration_sec)
    if loaded is None or loaded[0].size < 1600: return None
    samples, rms = loaded[0], _frame_rms(loaded[0], _HOP)
    if prefer_rmvpe:
        try:
            from petcore.voice import cover_f0
            mp = cover_f0._rmvpe_model_path()
            if mp:
                import torch
                with torch.no_grad():
                    f0 = cover_f0._load_rmvpe(mp).infer_from_audio(torch.from_numpy(samples).float().unsqueeze(0), thred=0.03)
                f0 = np.asarray(f0, np.float32).reshape(-1)
                n = min(f0.size, rms.size)
                if n >= 5: return f0[:n], rms[:n], None, "rmvpe"
        except Exception as exc: logger.debug("RMVPE fallback librosa: %s", exc)
    try:
        import librosa
        kw = dict(fmin=_F0_MIN, fmax=_F0_MAX, sr=16000, frame_length=2048, hop_length=_HOP)
        for name in ("pyin", "yin"):
            try:
                if name == "pyin": f0, vf, _ = librosa.pyin(samples, **kw); n = min(len(f0), rms.size, len(vf))
                else: f0, vf = librosa.yin(samples, **kw), None; n = min(len(f0), rms.size)
                if n >= 5: return np.asarray(f0[:n], np.float32), rms[:n], None if vf is None else np.asarray(vf[:n], bool), "librosa_" + name
            except Exception: continue
    except Exception: pass
    return None


def _fluctuation(idx: np.ndarray, midi: np.ndarray):
    """连续浊音段二阶差分抖动（容忍颤音/滑音）与近邻八度跳变率。"""
    diffs = np.diff(idx); near = diffs <= 2; nn = int(near.sum())
    steps = np.abs(np.diff(midi))[near] if nn else np.zeros(0)
    oct_jumps = int(((steps >= 7.5) & (steps <= 16.5)).sum())
    oct_rate = float(oct_jumps / nn) if nn else 0.0
    jitter = 0.0
    if midi.size >= 3 and nn:
        c3 = (diffs[:-1] == 1) & (diffs[1:] == 1)
        s1, s2 = np.abs(midi[1:-1] - midi[:-2]), np.abs(midi[2:] - midi[1:-1])
        keep = c3 & ~(((s1 >= 7.5) & (s1 <= 16.5)) | ((s2 >= 7.5) & (s2 <= 16.5)))
        d2 = np.abs(midi[2:] - 2.0 * midi[1:-1] + midi[:-2])[keep]
        if d2.size: jitter = float(np.mean(np.minimum(d2, 6.0)))
    elif midi.size == 2 and nn:
        jitter = float(np.minimum(steps[0], 6.0))
    return float(jitter), oct_jumps, oct_rate


def compute_f0_naturalness(
    path: str, *, target_center_midi: float | None = DEFAULT_TARGET_CENTER_MIDI,
    safe_low_midi: float | None = DEFAULT_SAFE_LOW_MIDI, safe_high_midi: float | None = DEFAULT_SAFE_HIGH_MIDI,
    prefer_rmvpe: bool = True, max_duration_sec: float | None = 30.0, f0_provider: Callable | None = None,
) -> dict[str, Any]:
    """评估 F0 自然度，返回含 0~1 score 与明细 dict；不可用 available=False。"""
    ext = _extract_f0_contour(path, prefer_rmvpe, max_duration_sec, f0_provider)
    if ext is None: return {"score": 0.0, "available": False, "source": "none", "reason": "no_audio_or_extractor"}
    f0, rms, vflag, source = ext
    rms_thr = max(_RMS_FLOOR, float(np.percentile(rms, 60)) * 0.5)
    voiced = np.isfinite(f0) & np.isfinite(rms) & (rms > rms_thr) & (f0 >= _F0_MIN) & (f0 <= _F0_MAX)
    if vflag is not None: voiced &= vflag.astype(bool)
    total, v_cnt = int(f0.size), int(voiced.sum())
    if v_cnt < max(5, int(math.ceil(total * 0.02))):
        return {"score": 0.0, "available": False, "source": source, "reason": "insufficient_voiced",
                "voiced_ratio": v_cnt / max(1, total), "voiced_frames": v_cnt, "total_frames": total}
    idx = np.flatnonzero(voiced)
    f0_act = f0[idx].astype(np.float64)
    midi = 69.0 + 12.0 * np.log2(np.maximum(f0_act, 1e-6) / 440.0)
    med_f0, med_midi = float(np.median(f0_act)), float(np.median(midi))
    p10, p90 = float(np.percentile(midi, 10)), float(np.percentile(midi, 90))
    jitter, oct_jumps, oct_rate = _fluctuation(idx, midi)
    anchor_dev = 0.0 if target_center_midi is None else abs(med_midi - float(target_center_midi))
    anchor_score = 1.0 if target_center_midi is None or anchor_dev <= _ANCHOR_TOL else math.exp(-(anchor_dev - _ANCHOR_TOL) / 5.0)
    overflow = (max(0.0, float(safe_low_midi) - p10) + max(0.0, p90 - float(safe_high_midi))) if (
        safe_low_midi is not None and safe_high_midi is not None and float(safe_low_midi) <= float(safe_high_midi)) else 0.0
    range_score = math.exp(-0.25 * overflow)
    pitch_fit = range_score if target_center_midi is None else 0.65 * anchor_score + 0.35 * range_score
    jitter_score = math.exp(-max(0.0, jitter - _JITTER_TOL) / 0.35)
    oct_score = math.exp(-80.0 * oct_rate)
    score = max(0.0, min(1.0, 0.50 * jitter_score + 0.25 * oct_score + 0.25 * pitch_fit))
    return {"score": float(score), "available": True, "source": source, "median_f0_hz": med_f0, "median_midi": med_midi,
            "range_semitones": max(0.0, p90 - p10), "voiced_ratio": v_cnt / max(1, total),
            "jitter_semitones": jitter, "jitter_score": float(jitter_score), "octave_jumps": oct_jumps,
            "octave_jump_rate": oct_rate, "octave_score": float(oct_score),
            "anchor_deviation_semitones": float(anchor_dev), "pitch_fit_score": float(pitch_fit)}


# ------------------------------------------------------------------- MOS -----

def _temp_root() -> str:
    env = os.environ.get("DFY_VOICE_METRICS_TMP_DIR")
    if env and env.strip():
        os.makedirs(env.strip(), exist_ok=True); return env.strip()
    base = os.path.dirname(os.path.abspath(default_model_dir()))
    return base if base and os.path.isdir(base) else tempfile.gettempdir()


def _mos_weights(backend, model_dir, nisqa_weight, utmos_weight):
    raw = (backend or os.environ.get("DFY_VOICE_METRICS_MOS_BACKEND") or "auto").strip().lower()
    mode = "utmos" if raw in ("utmos", "utmos22", "speechmos") else "nisqa" if raw in ("nisqa", "nisqa_tts") else "auto"
    md = os.fspath(model_dir) if model_dir else default_model_dir()
    ut = utmos_weight or os.environ.get("DFY_VOICE_METRICS_UTMOS_WEIGHT") or os.path.join(md, UTMOS_WEIGHT_NAME)
    sm = os.environ.get("DFY_VOICE_METRICS_SPEECHMOS_DIR") or os.path.join(md, "SpeechMOS")
    ni = nisqa_weight or os.environ.get("DFY_VOICE_METRICS_NISQA_WEIGHT") or next((p for p in (
        os.path.join(md, d, n) for d in ("NISQA/weights", "NISQA", "") for n in ("nisqa_tts.tar", "nisqa.tar")) if os.path.isfile(p)), "")
    return mode, ut, sm, ni


def _utmos_model(weight: str, sm_dir: str):
    key = (os.path.abspath(weight), os.path.abspath(sm_dir) if sm_dir else "")
    if key in _UTMOS_CACHE: return _UTMOS_CACHE[key]
    model = None
    try:
        if sm_dir and os.path.isdir(sm_dir) and sm_dir not in sys.path: sys.path.insert(0, sm_dir)
        import torch
        from speechmos.utmos22.strong.model import UTMOS22Strong
        model = UTMOS22Strong(); model.load_state_dict(torch.load(weight, map_location="cpu", weights_only=True)); model.eval()
    except Exception as exc:
        logger.debug("UTMOS load failed: %s", exc); model = None
    _UTMOS_CACHE[key] = model
    return model


def _score_utmos(path: str, weight: str, sm_dir: str, max_duration_sec):
    if not os.path.isfile(weight): return None
    model = _utmos_model(weight, sm_dir)
    if model is None: return None
    try:
        import torch
        loaded = _load_audio(path, max_duration_sec=max_duration_sec)
        if loaded is None: return None
        x, sr = loaded
        with torch.no_grad(): val = model(torch.from_numpy(np.ascontiguousarray(x))[None, :], int(sr))
        return float(val.reshape(-1)[0].item())
    except Exception as exc:
        logger.debug("UTMOS infer failed: %s", exc)
        return None


def _score_nisqa(path: str, weight: str):
    if not os.path.isfile(weight) or not os.path.isfile(path): return None
    try:
        import contextlib, io
        from nisqa.NISQA_model import nisqaModel
    except Exception as exc:
        logger.debug("NISQA import failed: %s", exc); return None
    out_dir = tempfile.mkdtemp(prefix="dfy_nisqa_", dir=_temp_root())
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            df = nisqaModel(dict(mode="predict_file", pretrained_model=weight, deg=path, output_dir=out_dir, ms_channel=0)).predict()
        return float(df.iloc[0]["mos_pred"])
    except Exception as exc:
        logger.debug("NISQA infer failed: %s", exc); return None
    finally: shutil.rmtree(out_dir, ignore_errors=True)


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None


def compute_mos_details(
    path: str, *, backend: str | None = None, model_dir: str | None = None,
    nisqa_weight: str | None = None, utmos_weight: str | None = None,
    max_duration_sec: float | None = 30.0, mos_scorer: Callable | None = None,
) -> dict[str, Any]:
    """单文件 MOS 明细；未安装/失败 score=None。"""
    p = os.fspath(path) if path else ""
    base = {"path": p, "score": None, "utmos": None, "nisqa": None, "backends_used": [], "error": None}
    if not p or not os.path.isfile(p): return {**base, "error": "missing_file"}
    if mos_scorer is not None:
        try: val = _num(mos_scorer(p))
        except Exception: val = None
        return {**base, "score": val, "backends_used": ["injected"] if val is not None else []}
    mode, ut, sm, ni = _mos_weights(backend, model_dir, nisqa_weight, utmos_weight)
    u = _score_utmos(p, ut, sm, max_duration_sec) if mode != "nisqa" else None
    n = _score_nisqa(p, ni) if mode != "utmos" else None
    vals = [v for v in (u, n) if v is not None]
    return {**base, "score": float(np.mean(vals)) if vals else None, "utmos": u, "nisqa": n,
            "backends_used": [k for k, v in (("utmos", u), ("nisqa", n)) if v is not None],
            "error": None if vals else "unavailable"}


def compute_mos(path: str, **kwargs: Any) -> float | None:
    """预测 MOS（1~5 尺度）；未安装/权重缺失/失败返回 None，不抛异常。"""
    return compute_mos_details(path, **kwargs).get("score")


# ------------------------------------------------------------------ rank -----

def _norm_weights(weights: dict[str, float] | None) -> dict[str, float]:
    if isinstance(weights, dict):
        out = {}
        for key in ("speaker_sim", "f0_naturalness", "mos"):
            try: val = float(weights.get(key, 0.0))
            except (TypeError, ValueError): val = 0.0
            if math.isfinite(val) and val > 0.0: out[key] = val
        if out: return out
    return dict(DEFAULT_WEIGHTS)


def _combine_scores(weights: dict[str, float], comps: dict[str, float | None]):
    active = {k: v for k, v in comps.items() if v is not None and weights.get(k, 0.0) > 0.0}
    total_w = sum(weights.get(k, 0.0) for k in active)
    if total_w <= 0.0:
        return 0.0, {k: 0.0 for k in weights}
    eff = {k: (weights[k] / total_w if k in active else 0.0) for k in weights}
    return max(0.0, min(1.0, sum(eff[k] * float(active[k]) for k in active))), eff


def _mos_unit(mos: float | None) -> float | None:
    return None if mos is None or not math.isfinite(mos) else max(0.0, min(1.0, float(mos) / 5.0))


def _reasons(f0, sim, sim_score, mos_detail, need_mos, eff):
    if f0.get("available"):
        out = ["F0 %.3f(MIDI %.2f/音域 %.2f/抖动 %.3f/八度 %.2f%%/锚点 %.2f)" % (
            f0["score"], f0["median_midi"], f0["range_semitones"], f0["jitter_semitones"],
            f0["octave_jump_rate"] * 100.0, f0["anchor_deviation_semitones"])]
    else:
        out = ["F0不可用:%s" % f0.get("reason", "?")]
    if sim is not None: out.append("声纹 %.4f(归一化 %.4f)" % (sim, sim_score or 0.0))
    elif eff.get("speaker_sim", 0.0) > 0.0: out.append("声纹不可用")
    if mos_detail and mos_detail.get("score") is not None:
        out.append("MOS %.4f→%.4f(%s)" % (mos_detail["score"], _mos_unit(mos_detail["score"]) or 0.0,
                                         "+".join(mos_detail.get("backends_used") or []) or "mos"))
    elif need_mos: out.append("MOS不可用，权重已重归一化")
    w = " / ".join("%s=%.3f" % (k, v) for k, v in eff.items() if v > 0.0)
    if w: out.append("权重:" + w)
    return out


def _build_entry(path: str, mos_detail: dict[str, Any] | None, ctx: dict[str, Any]) -> dict[str, Any]:
    base_w = ctx["base_w"]
    if not path or not os.path.isfile(path):
        return {"path": path, "score": 0.0, "reasons": ["文件不存在或不可读"], "metrics": {
            "speaker_sim": None, "speaker_sim_score": None, "f0_naturalness": None,
            "f0": {"score": 0.0, "available": False, "source": "none", "reason": "missing_file"},
            "mos": None, "mos_score": None, "mos_detail": mos_detail, "available": False,
            "effective_weights": {k: 0.0 for k in base_w}}}
    f0 = compute_f0_naturalness(path, target_center_midi=ctx["target_center_midi"], prefer_rmvpe=ctx["prefer_rmvpe"],
                                max_duration_sec=ctx["max_duration_sec"], f0_provider=ctx["f0_provider"])
    f0_s = float(f0["score"]) if f0.get("available") else None
    sim = compute_speech_similarity(path, ctx["ref_paths"], embedder=ctx["embedder"], model_path=ctx["speaker_model_path"],
                                    max_duration_sec=ctx["max_duration_sec"]) if ctx["has_refs"] else None
    sim_s = max(0.0, min(1.0, float(sim))) if sim is not None and math.isfinite(sim) else None
    mos_raw = mos_detail.get("score") if mos_detail is not None else None
    mos_s = _mos_unit(mos_raw)
    comps = {"speaker_sim": sim_s, "f0_naturalness": f0_s, "mos": mos_s}
    score, eff = _combine_scores(base_w, comps)
    return {"path": path, "score": float(score), "reasons": _reasons(f0, sim, sim_s, mos_detail, ctx["need_mos"], eff),
            "metrics": {"speaker_sim": sim, "speaker_sim_score": sim_s, "f0_naturalness": f0_s, "f0": f0,
                        "mos": mos_raw, "mos_score": mos_s, "mos_detail": mos_detail,
                        "available": any(v is not None for v in comps.values()), "effective_weights": eff}}


def rank_candidates(
    paths: Sequence[str], *, ref_paths: Sequence[str] | str | None = None, weights: dict[str, float] | None = None,
    include_mos: bool = True, target_center_midi: float | None = DEFAULT_TARGET_CENTER_MIDI,
    prefer_rmvpe: bool = True, max_duration_sec: float | None = 30.0, f0_provider: Callable | None = None,
    embedder: Callable | None = None, speaker_model_path: str | None = None, mos_scorer: Callable | None = None,
    mos_backend: str | None = None, model_dir: str | None = None,
) -> list[dict[str, Any]]:
    """计算候选指标并按综合分降序返回 list[dict]（path/score/metrics/reasons）。"""
    items = [os.fspath(p) if p else "" for p in (paths or [])]
    if not items: return []
    base_w = _norm_weights(weights)
    need_mos = bool(include_mos and base_w.get("mos", 0.0) > 0.0)
    ctx = {"base_w": base_w, "need_mos": need_mos, "has_refs": bool(ref_paths), "ref_paths": ref_paths,
           "target_center_midi": target_center_midi, "prefer_rmvpe": prefer_rmvpe, "max_duration_sec": max_duration_sec,
           "f0_provider": f0_provider, "embedder": embedder, "speaker_model_path": speaker_model_path}
    entries = []
    for path in items:
        detail = compute_mos_details(path, backend=mos_backend, model_dir=model_dir,
                                     max_duration_sec=max_duration_sec, mos_scorer=mos_scorer) if need_mos else None
        entries.append(_build_entry(path, detail, ctx))
    order = sorted(range(len(entries)), key=lambda i: (-entries[i]["score"], i))
    return [entries[i] for i in order]


def select_best(paths: Sequence[str], **kwargs: Any) -> str | None:
    """返回综合分最高的可用候选路径；无可用候选返回 None。"""
    if not paths: return None
    for item in rank_candidates(paths, **kwargs):
        if item.get("metrics", {}).get("available"): return item["path"]
    return None
