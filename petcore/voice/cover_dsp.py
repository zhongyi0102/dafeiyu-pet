# -*- coding: utf-8 -*-
r"""cover_dsp.py — AI 翻唱纯音频 DSP 与 MIDI 定调模块（无 Qt 依赖）。"""
import math
import os


# MIDI 空间 P10/P50/P92 安全定调参数（李诗雅舒适唱歌音域）
AUTO_PITCH_SAFE_LOW_MIDI = 55.0       # G3 (~196Hz)
AUTO_PITCH_TARGET_CENTER_MIDI = 63.0  # Eb4 (~311Hz)
AUTO_PITCH_SAFE_HIGH_MIDI = 73.0      # C#5 (~554Hz)
AUTO_PITCH_MAX_BACKING_SHIFT = 5      # 伴奏最多移 ±5 半音，防编曲失真

# 活跃帧门控响度基准（人声/伴奏精确对齐 +4.4 dB 净差）
TARGET_VOCAL_RMS = 0.125
TARGET_INST_RMS = 0.075
TARGET_LUFS = -14.0
REVERB_TAIL_SEC = 2.5
REVERB_TAIL_MIN_SONG_SEC = 5.0


def _read_wav(path):
    """读 WAV -> (samples(float list), sr, channels)。纯标准库。"""
    import array
    import wave

    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        n = w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        a = array.array("h")
        a.frombytes(raw)
        scale = 32768.0
    elif sw == 4:
        a = array.array("i")
        a.frombytes(raw)
        scale = 2147483648.0
    else:
        raise RuntimeError("不支持的位深: %d" % sw)
    samples = [x / scale for x in a]
    return samples, sr, ch


def _read_wav_np(path):
    """读 WAV -> (float32 ndarray [N, ch], sr)。"""
    import wave
    import numpy as np

    with wave.open(path, "rb") as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise RuntimeError("不支持的位深: %d" % sw)
    return a.reshape(-1, ch if ch > 1 else 1), sr


def _resample(samples, src_sr, dst_sr, ch=1):
    """线性插值重采样（兜底混音使用，避免依赖 librosa）。"""
    if src_sr == dst_sr or not samples:
        return samples
    ratio = float(dst_sr) / float(src_sr)
    n_out = int(len(samples) / ch * ratio) * ch
    out = [0.0] * n_out
    src_n = len(samples) // ch
    for i in range(n_out // ch):
        pos = i / ratio
        i0 = int(pos)
        i1 = min(i0 + 1, src_n - 1)
        frac = pos - i0
        for c in range(ch):
            out[i * ch + c] = (samples[i0 * ch + c] * (1 - frac)
                               + samples[i1 * ch + c] * frac)
    return out


def _active_rms(x, sr, frame_ms=25.0, min_floor=0.008):
    """计算活跃帧门控 RMS，避免 35-45% 前奏/间奏静音拉低均值导致虚抬 +3~5dB。"""
    import numpy as np

    a = np.asarray(x, dtype=np.float32)
    if a.size == 0:
        return 0.0
    mono = a.mean(axis=1) if a.ndim == 2 else a.reshape(-1)
    win = max(1, int(sr * frame_ms / 1000.0))
    if mono.size <= win:
        return float(np.sqrt(np.mean(mono ** 2)))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    env = np.sqrt(np.convolve(mono ** 2, kernel, mode="same") + 1e-12)
    p85 = float(np.percentile(env, 85))
    thr = max(float(min_floor), p85 * 0.15)
    mask = env > thr
    if int(np.sum(mask)) >= max(1, win // 2):
        return float(np.sqrt(np.mean(env[mask] ** 2)))
    return float(np.sqrt(np.mean(mono ** 2)))


def _median_filter_1d(arr, size=5):
    """5 帧中值滤波去毛刺（优先 scipy.ndimage，兜底纯 numpy）。"""
    import numpy as np

    if arr.size < size:
        return arr
    try:
        from scipy.ndimage import median_filter
        return median_filter(arr, size=size)
    except Exception:
        half = size // 2
        padded = np.pad(arr, (half, half), mode="edge")
        out = np.empty_like(arr)
        for i in range(arr.size):
            out[i] = np.median(padded[i:i + size])
        return out


def _detect_f0_stats(vocals_path, log_fn=None):
    """估算活跃段基频统计，返回 (p10_midi, p50_midi, p92_midi, med_hz)，失败返回全 0。"""
    try:
        import librosa
        import numpy as np

        arr, sr = _read_wav_np(vocals_path)
        mono = arr.mean(axis=1).astype(np.float32)
        if mono.size < sr:
            return 0.0, 0.0, 0.0, 0.0
        if sr != 16000:
            step = max(1, int(round(sr / 16000.0)))
            mono = mono[::step]
            sr = sr / float(step)
        max_n = int(90 * sr)
        if mono.size > max_n:
            mid = mono.size // 2
            mono = mono[mid - max_n // 2:mid + max_n // 2]
        f0 = librosa.yin(mono, fmin=70.0, fmax=820.0, sr=sr,
                         frame_length=2048, hop_length=512)
        rms = librosa.feature.rms(y=mono, frame_length=2048, hop_length=512)[0]
        n = min(len(f0), len(rms))
        f0, rms = f0[:n], rms[:n]
        rms_thr = max(0.015, float(np.percentile(rms, 60)) * 0.5)
        active = (rms > rms_thr) & (f0 >= 75.0) & (f0 <= 800.0)
        if int(np.sum(active)) < 10:
            return 0.0, 0.0, 0.0, 0.0
        f0_clean = _median_filter_1d(f0[active].astype(np.float32), size=5)
        f0_clean = np.clip(f0_clean, 75.0, 800.0)
        midi = 69.0 + 12.0 * np.log2(f0_clean / 440.0)
        return (
            float(np.percentile(midi, 10)),
            float(np.percentile(midi, 50)),
            float(np.percentile(midi, 92)),
            float(np.median(f0_clean)),
        )
    except Exception as ex:
        if log_fn:
            log_fn("[翻唱] 自动音高检测跳过（默认 pitch=0）: %s" % ex)
        return 0.0, 0.0, 0.0, 0.0


def _choose_midi_pitch_plan(
    p10_midi, p50_midi, p92_midi,
    safe_low=AUTO_PITCH_SAFE_LOW_MIDI, target_center=AUTO_PITCH_TARGET_CENTER_MIDI,
    safe_high=AUTO_PITCH_SAFE_HIGH_MIDI, max_backing_shift=AUTO_PITCH_MAX_BACKING_SHIFT,
):
    """MIDI 空间 P10/P50/P92 代价函数，返回最优 (vocal_pitch, inst_shift)。"""
    best, best_cost = (0, 0), float("inf")
    for oct_shift in (0, 12, -12):
        for inst_shift in range(-max_backing_shift, max_backing_shift + 1):
            vp = oct_shift + inst_shift
            over_hi = max(0.0, p92_midi + vp - safe_high)
            under_lo = max(0.0, safe_low - (p10_midi + vp))
            cost = (
                12.0 * over_hi + 2.5 * over_hi ** 2
                + 6.0 * under_lo + 1.5 * under_lo ** 2
                + abs(p50_midi + vp - target_center)
                + 0.45 * abs(inst_shift) + 0.35 * abs(vp)
                + 3.0 * max(0, abs(vp) - 12) + (0.30 if oct_shift else 0.0)
            )
            if cost < best_cost - 1e-9:
                best_cost, best = cost, (vp, inst_shift)
    return best


def _biquad_peaking(sr, freq, q, gain_db):
    """二阶参量均衡滤波器系数。"""
    a_amp = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / float(sr)
    alpha, c = math.sin(w0) / (2.0 * q), math.cos(w0)
    a0 = 1.0 + alpha / a_amp
    return [(1.0 + alpha * a_amp) / a0, -2.0 * c / a0, (1.0 - alpha * a_amp) / a0], [
        1.0, -2.0 * c / a0, (1.0 - alpha / a_amp) / a0
    ]


def _make_bandpass_reverb_ir(sr, rt60=0.45, predelay_ms=12.0,
                             hp_hz=300.0, lp_hz=7000.0, seed=42, gain=0.035):
    """生成带通立体声混响脉冲响应（Room / Plate 通用，固定种子可复现）。"""
    import numpy as np
    from scipy import signal

    rng = np.random.default_rng(seed)
    n_pre = int(sr * predelay_ms / 1000.0)
    n_tail = max(1, int(sr * rt60 * 1.15))
    t = np.arange(n_tail, dtype=np.float32) / float(sr)
    decay = np.exp(-6.9078 * t / max(0.05, float(rt60))).astype(np.float32)
    atk = np.minimum(1.0, t / 0.015).astype(np.float32)
    env_ir = decay * atk
    nyq = sr * 0.45
    sos_lp = signal.butter(2, min(lp_hz, nyq), btype="low", fs=sr, output="sos")
    sos_hp = signal.butter(2, min(hp_hz, nyq * 0.5), btype="high", fs=sr, output="sos")
    ir = np.zeros((n_pre + n_tail, 2), dtype=np.float32)
    for ch in range(2):
        noise = rng.standard_normal(n_tail).astype(np.float32) * env_ir
        noise = signal.sosfilt(sos_lp, noise)
        noise = signal.sosfilt(sos_hp, noise)
        rms = float(np.sqrt(np.mean(noise ** 2))) + 1e-8
        ir[n_pre:, ch] = (noise / rms) * float(gain)
    return ir


def _make_studio_plate_ir(sr, rt60=0.65, predelay_ms=15.0, damp_hz=4000.0):
    """兼容旧名：生成轻度立体声板式混响脉冲响应。"""
    return _make_bandpass_reverb_ir(
        sr, rt60=rt60, predelay_ms=predelay_ms, hp_hz=250.0, lp_hz=damp_hz, seed=42
    )


def _soft_limit(x, knee=0.80, ceil=0.92):
    """透明软拐点限幅：knee 以下完全线性不染色，超出部分平滑压向 ceil，杜绝高音瞬态破音。"""
    import numpy as np

    a = np.asarray(x, dtype=np.float32)
    mag = np.abs(a)
    over = mag > knee
    if not np.any(over):
        return a
    head = max(1e-4, float(ceil - knee))
    out = a.copy()
    excess = (mag[over] - knee) / head
    out[over] = np.sign(a[over]) * (knee + head * np.tanh(excess))
    return out


def _dynamic_deess_zero_phase(v, sr, ref_rms=TARGET_VOCAL_RMS):
    """5.5-9.5kHz 零相位 sosfiltfilt 减法互补动态去齿音（替代静态砍 6.2k）。"""
    import numpy as np
    from scipy import signal

    if sr < 12000 or v.size < 64:
        return v
    lo = 5500.0
    hi = min(9500.0, sr * 0.45)
    if hi <= lo + 200.0:
        return v
    sos_bp = signal.butter(2, [lo, hi], btype="bandpass", fs=sr, output="sos")
    band = signal.sosfiltfilt(sos_bp, v).astype(np.float32)
    rest = (v - band).astype(np.float32)

    win = max(1, int(sr * 0.010))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    env = np.sqrt(np.convolve(band ** 2, kernel, mode="same") + 1e-12).astype(np.float32)
    thr = max(0.015, float(ref_rms) * 0.35)
    over = np.maximum(env / thr, 1.0)
    gain = np.maximum(0.398, np.power(over, (1.0 / 3.5) - 1.0)).astype(np.float32)
    return (rest + band * gain).astype(np.float32)


def _two_stage_compress(v, sr, ref_rms=TARGET_VOCAL_RMS):
    """两级串联压缩（快抓瞬态 4:1 + 慢稳托底 2:1），阈值基于活跃 RMS 相对偏置。"""
    import numpy as np

    if v.size < 16:
        return v
    w1 = max(1, int(sr * 0.010))
    e1 = np.sqrt(
        np.convolve(v ** 2, np.ones(w1, dtype=np.float32) / float(w1), mode="same") + 1e-12
    ).astype(np.float32)
    t1 = max(0.05, float(ref_rms) * 1.90)
    g1 = np.power(np.maximum(e1 / t1, 1.0), (1.0 / 4.0) - 1.0).astype(np.float32)
    v = (v * g1).astype(np.float32)

    w2 = max(1, int(sr * 0.060))
    e2 = np.sqrt(
        np.convolve(v ** 2, np.ones(w2, dtype=np.float32) / float(w2), mode="same") + 1e-12
    ).astype(np.float32)
    t2 = max(0.04, float(ref_rms) * 1.15)
    g2 = np.power(np.maximum(e2 / t2, 1.0), (1.0 / 2.0) - 1.0).astype(np.float32)
    return (v * g2).astype(np.float32)


def _true_peak_limit_chunked(mix, sr, ceil_db=-1.0, oversample=4, chunk_sec=10.0):
    """分块 float32 4x 真峰值限幅（默认 -1.0 dBTP）。"""
    import numpy as np
    from scipy import signal

    a = np.asarray(mix, dtype=np.float32)
    if a.size == 0:
        return a
    ceil, n = float(10.0 ** (ceil_db / 20.0)), a.shape[0]
    chunk, pad = max(int(sr * chunk_sec), 4096), min(2048, max(64, n // 16))
    win = max(1, int(sr * 0.008))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    out = np.empty_like(a, dtype=np.float32)
    for start in range(0, n, chunk):
        end = min(n, start + chunk)
        p0, p1 = max(0, start - pad), min(n, end + pad)
        blk = a[p0:p1]
        if blk.shape[0] >= 16 and oversample > 1:
            up = signal.resample_poly(blk, oversample, 1, axis=0).astype(np.float32)
            up_n = (up.shape[0] // oversample) * oversample
            tp = np.max(np.abs(up[:up_n]).reshape(-1, oversample, blk.shape[1]), axis=(1, 2))
            tp = np.pad(tp, (0, blk.shape[0] - tp.size), mode="edge") if tp.size < blk.shape[0] else tp[:blk.shape[0]]
        else:
            tp = np.max(np.abs(blk), axis=1)
        rg = np.minimum(1.0, ceil / np.maximum(tp, 1e-8)).astype(np.float32)
        sg = np.minimum(rg, np.convolve(rg, kernel, mode="same").astype(np.float32)) if rg.size > win else rg
        limited = np.clip(blk * sg[:, None], -ceil, ceil)
        off0 = start - p0
        out[start:end] = limited[off0:off0 + (end - start)]
    return out


def _polish_vocal_pedalboard(v, sr1, out_n):
    """可选 C++ pedalboard 加速链（Highpass + Compressor + 轻短混响）；不可用返回 None。"""
    try:
        import numpy as np
        from pedalboard import Compressor, HighpassFilter, Pedalboard, Reverb
    except Exception:
        return None
    try:
        board = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=80.0),
            Compressor(threshold_db=-18.0, ratio=2.4, attack_ms=10.0, release_ms=90.0),
            Reverb(room_size=0.48, damping=0.62, wet_level=0.11, dry_level=0.92, width=0.88),
        ])
        padded = np.pad(v, (0, max(0, out_n - v.size)))[:out_n].astype(np.float32)
        st = np.stack([padded, padded], axis=0)
        proc = board(st, float(sr1))
        return np.asarray(proc.T, dtype=np.float32)
    except Exception:
        return None


def _polish_vocal_stereo(v, sr1, return_dry=False):
    """极简纯净人声链：80Hz 高通 + 柔和两段压缩 + 零相位去齿音 + 极克制短房间混响。"""
    import numpy as np
    from scipy import signal

    v = np.asarray(v, dtype=np.float32)
    orig_n = v.size
    if sr1 > 400 and orig_n > 32:
        sos_hp = signal.butter(2, 80.0, btype="high", fs=sr1, output="sos")
        v = signal.sosfiltfilt(sos_hp, v).astype(np.float32)

    rms_v = _active_rms(v, sr1)
    if rms_v > 1e-6:
        v = (v * (TARGET_VOCAL_RMS / rms_v)).astype(np.float32)
        v = _two_stage_compress(v, sr1, ref_rms=TARGET_VOCAL_RMS)
        v = _dynamic_deess_zero_phase(v, sr1, ref_rms=TARGET_VOCAL_RMS)
        v = _soft_limit(v, knee=0.80, ceil=0.90)

    dry = v
    if sr1 >= 8000 and orig_n > 64:
        tail_n = int(sr1 * REVERB_TAIL_SEC) if orig_n >= int(sr1 * REVERB_TAIL_MIN_SONG_SEC) else 0
        out_n = orig_n + tail_n
        v_st = _polish_vocal_pedalboard(v, sr1, out_n)
        if v_st is None:
            ir_room = _make_bandpass_reverb_ir(
                sr1, rt60=0.35, predelay_ms=22.0, hp_hz=300.0, lp_hz=6000.0,
                seed=42, gain=0.016,
            )

            def _fit_len(arr, target_n):
                if arr.size >= target_n:
                    return arr[:target_n].astype(np.float32)
                return np.pad(arr.astype(np.float32), (0, target_n - arr.size))

            room_l = _fit_len(signal.oaconvolve(v, ir_room[:, 0], mode="full"), out_n)
            room_r = _fit_len(signal.oaconvolve(v, ir_room[:, 1], mode="full"), out_n)
            dry_pad = _fit_len(v, out_n)
            v_st = np.stack([dry_pad + room_l, dry_pad + room_r], axis=-1).astype(np.float32)
        if tail_n > 0:
            fade = min(tail_n, int(sr1 * 0.25))
            if fade > 1:
                v_st[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
    else:
        v_st = np.stack([v, v], axis=-1).astype(np.float32)

    return (v_st, dry) if return_dry else v_st


def _prepare_inst_stereo(inst, sr1):
    """读取并重采样立体声伴奏（动态避让交由 M/S 中置侧链完成）。"""
    import numpy as np
    from scipy import signal

    b_raw, sr2 = _read_wav_np(inst)
    b_st = np.repeat(b_raw, 2, axis=1) if b_raw.shape[1] == 1 else b_raw[:, :2]
    if sr2 != sr1 and b_st.shape[0] > 0:
        g = math.gcd(int(sr1), int(sr2))
        b_st = signal.resample_poly(
            b_st, int(sr1) // g, int(sr2) // g, axis=0).astype(np.float32)
    return b_st.astype(np.float32)


def _ms_sidechain_duck_inst(b_st, vocal_dry, sr, ref_vocal_rms=TARGET_VOCAL_RMS):
    """零相位 sosfiltfilt 减法互补拓扑：对伴奏 Mid 声道 1.0-4.5kHz 做人声驱动动态侧链避让。"""
    import numpy as np
    from scipy import signal

    n = min(b_st.shape[0], vocal_dry.size)
    if n < 64 or sr < 10000:
        return b_st
    hi = min(4500.0, sr * 0.45)
    lo = 1000.0
    if hi <= lo + 200.0:
        return b_st

    mid = 0.5 * (b_st[:n, 0] + b_st[:n, 1])
    side = 0.5 * (b_st[:n, 0] - b_st[:n, 1])

    sos_bp = signal.butter(2, [lo, hi], btype="bandpass", fs=sr, output="sos")
    mid_band = signal.sosfiltfilt(sos_bp, mid).astype(np.float32)
    mid_rest = (mid - mid_band).astype(np.float32)

    win = max(1, int(sr * 0.035))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    env_v = np.sqrt(np.convolve(vocal_dry[:n] ** 2, kernel, mode="same") + 1e-12).astype(np.float32)
    thr = max(0.015, float(ref_vocal_rms) * 0.35)
    depth = np.clip((env_v - thr) / max(1e-6, float(ref_vocal_rms) * 1.4), 0.0, 1.0)
    sc_gain = (1.0 - 0.369 * depth).astype(np.float32)

    mid_out = mid_rest + mid_band * sc_gain
    out = b_st.copy()
    out[:n, 0] = mid_out + side
    out[:n, 1] = mid_out - side
    return out


def _detect_chorus_mask(inst_st, sr, win_sec=2.0):
    """伴奏滑窗 RMS -> 副歌平滑掩膜(0~1)；<5s 全 0。"""
    import numpy as np

    a = np.asarray(inst_st, dtype=np.float32)
    a = a[:, None] if a.ndim == 1 else a
    n = int(a.shape[0])
    if n <= 0 or sr <= 0 or n < int(sr * 5.0):
        return np.zeros(n, dtype=np.float32)
    mono = a[:, 0] if a.shape[1] == 1 else a.mean(axis=1)
    win, hop = max(1, int(sr * float(win_sec))), max(1, int(sr * 0.25))
    env = np.sqrt(np.convolve(
        mono ** 2, np.ones(win, dtype=np.float32) / float(win), mode="same") + 1e-12)
    p25, p50, p75 = np.percentile(env, [25.0, 50.0, 75.0])
    iqr = float(p75 - p25)
    if float(p50) <= 1e-9 or iqr <= 1e-9:
        return np.zeros(n, dtype=np.float32)
    lo, hi = float(p50) + 0.10 * iqr, float(p50) + 0.25 * iqr
    idx = np.arange(0, n, hop)
    f = np.clip((env[idx] - lo) / max(1e-6, hi - lo), 0.0, 1.0).astype(np.float32)
    f = _median_filter_1d(np.clip(f / max(float(f.max()), 1e-6), 0.0, 1.0), size=5)
    s = np.clip((f - 0.15) / 0.70, 0.0, 1.0)
    s = (s * s * (3.0 - 2.0 * s)).astype(np.float32)
    return np.interp(np.arange(n, dtype=np.float32), np.minimum(idx + hop // 2, n - 1), s).astype(np.float32)


def _apply_chorus_adt(vocal_dry, chorus_mask, sr):
    """副歌微距双轨加厚（保留供单测兼容）。"""
    import numpy as np
    from scipy import signal

    v = np.asarray(vocal_dry, dtype=np.float32).reshape(-1)
    n = int(v.size)
    z = np.zeros(n, dtype=np.float32)
    if n < 128 or sr < 1000 or not np.any(chorus_mask > 0.05):
        return z, z.copy()
    m = np.clip(np.asarray(chorus_mask, dtype=np.float32), 0.0, 1.0)
    m = np.pad(m, (0, n - m.size), mode="edge")[:n] if m.size < n else m[:n]
    g = (0.18 * m).astype(np.float32)

    def _shift(sig, ms):
        d = max(1, int(round(sr * ms / 1000.0)))
        out = np.zeros(n, dtype=np.float32)
        if d < n:
            out[d:] = sig[:n - d]
        return out

    left = _shift(v, 14.0)
    left = np.concatenate([np.zeros(3, dtype=np.float32), left[:-3]]) if n > 4 else left
    right = _shift(v, 19.0)
    sos = signal.butter(1, min(4200.0, sr * 0.45), btype="low", fs=sr, output="sos")
    right = (signal.sosfiltfilt(sos, right).astype(np.float32) * 0.97).astype(np.float32)
    return (left * g).astype(np.float32), (right * g).astype(np.float32)


def _air_shelf_gain(x, sr, mask, max_db=1.2, lo=4000.0, hi=8000.0):
    """副歌空气感微提（保留供单测兼容）。"""
    import numpy as np
    from scipy import signal

    n, hi_b, lo_b = int(x.size), min(float(hi), sr * 0.45), min(float(lo), sr * 0.45)
    if n < 64 or sr < 12000 or hi_b <= lo_b + 200.0:
        return x.astype(np.float32)
    sos = signal.butter(2, [lo_b, hi_b], btype="bandpass", fs=sr, output="sos")
    band = signal.sosfiltfilt(sos, x).astype(np.float32)
    m = np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0)
    m = np.pad(m, (0, n - m.size), mode="edge")[:n] if m.size < n else m[:n]
    return (x + band * (np.power(10.0, (float(max_db) * m) / 20.0) - 1.0)).astype(np.float32)


def _apply_chorus_dynamics(mix, v_dry, b_st, orig_n, sr):
    """旧版副歌动态混音（保留供单测兼容，_mix_studio 已停用强推 1.35x 与 ADT）。"""
    import numpy as np

    cm = _detect_chorus_mask(b_st, sr) if b_st is not None else None
    if cm is None or cm.size < orig_n or float(np.max(cm[:orig_n])) <= 0.05:
        return mix
    m_full = np.zeros(mix.shape[0], dtype=np.float32)
    m_full[:orig_n] = cm[:orig_n]
    v_full = np.zeros(mix.shape[0], dtype=np.float32)
    nv = min(mix.shape[0], v_dry.size)
    v_full[:nv] = v_dry[:nv]
    adt_l, adt_r = _apply_chorus_adt(v_full, m_full, sr)
    out = (mix * (1.0 + 0.35 * m_full).astype(np.float32)[:, None]).astype(np.float32)
    out[:, 0] = _air_shelf_gain(out[:, 0] + adt_l, sr, m_full, hi=6000.0)
    out[:, 1] = _air_shelf_gain(out[:, 1] + adt_r, sr, m_full, hi=6000.0)
    return out.astype(np.float32)


def _presence_sidechain_duck_inst(b_st, vocal_dry, sr,
                                  ref_vocal_rms=TARGET_VOCAL_RMS, max_duck_db=1.5):
    """伴奏 2-4 kHz 动态 -1.5 dB 侧链避让，防止高潮鼓组挤压人声咬字。"""
    import numpy as np
    from scipy import signal

    n = min(b_st.shape[0], vocal_dry.size)
    hi = min(4000.0, sr * 0.45)
    if n < 64 or sr < 10000 or hi <= 2200.0:
        return b_st
    sos = signal.butter(2, [2000.0, hi], btype="bandpass", fs=sr, output="sos")
    band = signal.sosfiltfilt(sos, b_st[:n], axis=0).astype(np.float32)
    win = max(1, int(sr * 0.030))
    env = np.sqrt(np.convolve(
        vocal_dry[:n] ** 2, np.ones(win, dtype=np.float32) / float(win), mode="same"
    ) + 1e-12).astype(np.float32)
    thr = max(0.015, float(ref_vocal_rms) * 0.35)
    depth = np.clip((env - thr) / max(1e-6, float(ref_vocal_rms) * 1.4), 0.0, 1.0)
    atten = float(1.0 - 10.0 ** (-abs(max_duck_db) / 20.0))
    out = b_st.copy()
    out[:n] = b_st[:n] - band * (atten * depth)[:, None]
    return out


def _normalize_lufs(mix, sr, target_lufs=TARGET_LUFS):
    """若 pyloudnorm 可用，对立体声成品做 ITU-R BS.1770-4 -14.0 LUFS 标定；否则静默跳过。"""
    import numpy as np
    try:
        import pyloudnorm as pyln
    except Exception:
        return mix
    if mix.shape[0] < int(sr * 0.5):
        return mix
    try:
        meter = pyln.Meter(int(sr))
        loud = float(meter.integrated_loudness(mix.astype(np.float64)))
        if not math.isfinite(loud) or loud <= -70.0:
            return mix
        gain = min(6.0, float(10.0 ** ((float(target_lufs) - loud) / 20.0)))
        return (mix * gain).astype(np.float32)
    except Exception:
        return mix


def _mix_studio(converted, inst, out_path):
    """干净专业立体声混音：+4.4 dB 活跃 RMS 对齐 + M/S 与 2-4kHz 侧链避让 + -14 LUFS + 4x 真峰值限幅。"""
    import wave
    import numpy as np

    v_raw, sr1 = _read_wav_np(converted)
    v_mono = v_raw.mean(axis=1).astype(np.float32)
    v_st, v_dry = _polish_vocal_stereo(v_mono, sr1, return_dry=True)

    if inst and os.path.exists(inst):
        b_st = _prepare_inst_stereo(inst, sr1)
        rms_b = _active_rms(b_st, sr1)
        if rms_b > 1e-6:
            b_st = (b_st * (TARGET_INST_RMS / rms_b)).astype(np.float32)
        b_st = _ms_sidechain_duck_inst(b_st, v_dry, sr1, ref_vocal_rms=TARGET_VOCAL_RMS)
        b_st = _presence_sidechain_duck_inst(b_st, v_dry, sr1, ref_vocal_rms=TARGET_VOCAL_RMS)

        orig_n = min(v_mono.size, b_st.shape[0])
        tail_n = max(0, v_st.shape[0] - v_mono.size)
        out_n = orig_n + tail_n
        v_use = v_st[:out_n]
        b_use = np.zeros((out_n, 2), dtype=np.float32)
        copy_n = min(out_n, b_st.shape[0])
        b_use[:copy_n] = b_st[:copy_n]
        if tail_n > 0 and copy_n < out_n:
            fade = min(copy_n, int(sr1 * 0.15))
            if fade > 1:
                b_use[copy_n - fade:copy_n] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
        mix = v_use + b_use
    else:
        mix = v_st

    mix = _normalize_lufs(mix, sr1, target_lufs=TARGET_LUFS)
    mix = _true_peak_limit_chunked(mix, sr1, ceil_db=-1.0, oversample=4)
    pcm = np.clip(mix * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(out_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(int(sr1))
        w.writeframes(pcm.tobytes())
    return ""


def _mix_stdlib(converted, inst, out_path):
    """纯标准库兜底混音（无 numpy/scipy 时使用）。"""
    import array
    import wave

    v, sr1, ch1 = _read_wav(converted)
    if ch1 > 1:
        v = v[::ch1]
    if inst and os.path.exists(inst):
        b, sr2, ch2 = _read_wav(inst)
        if ch2 > 1:
            b = b[::ch2]
        if sr2 != sr1:
            b = _resample(b, sr2, sr1, 1)
        n = min(len(v), len(b))
        out = [v[i] * 0.8 + b[i] * 0.6 for i in range(n)]
    else:
        out = v
    peak = max(abs(x) for x in out) if out else 0.0
    if peak > 0:
        k = 0.95 / peak
        out = [x * k for x in out]
    pcm = array.array("h", [max(-32768, min(32767, int(x * 32767)))
                            for x in out])
    with wave.open(out_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr1)
        w.writeframes(pcm.tobytes())
    return ""
