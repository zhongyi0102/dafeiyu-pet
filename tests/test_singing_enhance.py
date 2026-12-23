# -*- coding: utf-8 -*-
"""singing_enhance 回归测试（合成音频 + tmp_path 隔离，不碰真实数据）。"""
import os

import numpy as np
import pytest

import petcore.voice.singing_enhance as se

SR = 16000


def _tone(freq, dur_s, sr=SR, amp=0.4, harmonics=(1.0, 0.5, 0.33, 0.25, 0.2, 0.16, 0.14), fade_ms=20.0):
    n = int(round(sr * dur_s))
    t = np.arange(n, dtype=np.float64) / float(sr)
    y = np.zeros(n, dtype=np.float64)
    for h, g in enumerate(harmonics, 1):
        y += g * np.sin(2.0 * np.pi * freq * h * t)
    y = y / (float(np.max(np.abs(y))) or 1.0) * amp
    k = min(n // 2, int(sr * fade_ms / 1000.0))
    if k > 1:
        ramp = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, k)))
        y[:k] *= ramp
        y[-k:] *= ramp[::-1]
    return y.astype(np.float32)


def _rms_env(x, hop=160):
    n = x.size // hop
    if n <= 0:
        return np.zeros(1, dtype=np.float32)
    return np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)


def test_load_save_wav_roundtrip(tmp_path):
    y = _tone(220.0, 0.3)
    p1 = str(tmp_path / "mono.wav")
    se.save_wav(p1, y, SR)
    ym, sr, ch = se.load_wav(p1)
    assert sr == SR and ch == 1 and ym.size == y.size
    assert float(np.max(np.abs(ym - y))) < 0.003
    p2 = str(tmp_path / "stereo.wav")
    se.save_wav(p2, y, SR, channels=2)
    ys, sr2, ch2 = se.load_wav(p2)
    assert sr2 == SR and ch2 == 2 and ys.size == y.size
    assert float(np.corrcoef(ys, y)[0, 1]) > 0.999
    with pytest.raises(FileNotFoundError):
        se.load_wav(str(tmp_path / "missing.wav"))


def test_align_vocals_tail_and_leading_shift():
    sr_s, sr_c = 22050, 16000
    src = np.zeros(int(sr_s * 2.0), dtype=np.float32)
    s_tone = _tone(330.0, 1.2, sr=sr_s, fade_ms=10.0)
    src[int(0.2 * sr_s): int(0.2 * sr_s) + s_tone.size] = s_tone
    conv = np.zeros(int(sr_c * 2.6), dtype=np.float32)
    c_tone = _tone(330.0 * 2.0 ** (-3.0 / 12.0), 1.2, sr=sr_c, fade_ms=10.0)
    conv[int(0.2 * sr_c): int(0.2 * sr_c) + c_tone.size] = c_tone

    s_al, c_al, sr, info = se.align_vocals(src, sr_s, conv, sr_c, crossfade_ms=5.0)
    assert sr == sr_c and s_al.size == c_al.size
    assert info["length"] == s_al.size
    assert info["trimmed_samples"] == int(round((2.6 - 2.0) * sr_c))
    assert abs(info["align_shift_ms"]) < 1.0
    es = _rms_env(s_al, hop=800)
    ec = _rms_env(c_al, hop=800)
    n_e = min(es.size, ec.size)
    assert float(np.corrcoef(es[:n_e], ec[:n_e])[0, 1]) > 0.9
    assert abs(float(s_al[0])) < 0.05 * float(np.max(np.abs(s_al)))

    src2 = np.zeros(int(16000 * 1.6), dtype=np.float32)
    src2[int(0.1 * 16000): int(0.1 * 16000) + int(16000 * 1.0)] = _tone(300.0, 1.0)
    conv2 = np.zeros(int(16000 * 1.9), dtype=np.float32)
    conv2[int(0.4 * 16000): int(0.4 * 16000) + int(16000 * 1.0)] = _tone(300.0, 1.0)
    s2, c2, sr2, info2 = se.align_vocals(src2, 16000, conv2, 16000, crossfade_ms=0.0)
    assert sr2 == 16000 and s2.size == c2.size
    assert -320.0 <= info2["align_shift_ms"] <= -280.0
    a1 = int(np.argmax(np.abs(s2) > 0.05))
    a2 = int(np.argmax(np.abs(c2) > 0.05))
    assert abs(a1 - a2) < int(0.02 * 16000)


def test_estimate_pitch_shift_robust():
    src = np.full(200, 220.0, dtype=np.float32)
    conv = (src * 2.0 ** (-3.0 / 12.0)).astype(np.float32)
    assert abs(se.estimate_pitch_shift(src, conv) - (-3.0)) < 0.02
    bad = conv.copy()
    bad[:40] *= 2.0
    assert abs(se.estimate_pitch_shift(src, bad) - (-3.0)) < 0.05
    assert se.estimate_pitch_shift(np.zeros(50), np.zeros(50)) == 0.0


def test_map_f0_fixes_octave_and_blend():
    n = 200
    src = np.full(n, 220.0, dtype=np.float32)
    src[175:] = 0.0
    conv = (src * 2.0 ** (-3.0 / 12.0)).astype(np.float32)
    conv[30:90] *= 2.0  # +12 st octave jump error on 60/175 frames
    out, info = se.map_f0_to_target(conv, src, pitch_shift=None, f0_source_mix=0.45, fix_jumps=True)
    assert abs(info["pitch_shift"] + 3.0) < 0.05
    assert info["octave_frames"] >= 50
    m_src = se._f0_to_midi(src) - 3.0
    e_before = float(np.mean(np.abs(se._f0_to_midi(conv)[45:75] - m_src[45:75])))
    e_after = float(np.mean(np.abs(se._f0_to_midi(out)[45:75] - m_src[45:75])))
    assert e_before > 8.0
    assert e_after < e_before * 0.2 and e_after < 0.15
    assert np.all(out[178:] == 0.0)

    same, _ = se.map_f0_to_target(conv, src, f0_source_mix=0.0, fix_jumps=False, smooth=False)
    assert np.allclose(same, conv, atol=1e-3)

    conv2 = (src * 2.0 ** (2.0 / 12.0)).astype(np.float32)
    out2, info2 = se.map_f0_to_target(conv2, src, pitch_shift=2.0, f0_source_mix=0.5,
                                      fix_jumps=False, smooth=False)
    assert abs(info2["pitch_shift"] - 2.0) < 1e-6
    assert float(np.mean(np.abs(se._f0_to_midi(out2[:100]) - se._f0_to_midi(conv2[:100])))) < 0.02


def test_apply_vibrato_long_and_short():
    tpos = np.arange(600, dtype=np.float64) * 0.005
    f0 = np.zeros(600, dtype=np.float32)
    f0[40:440] = 220.0   # 2.0s long voiced run
    f0[470:510] = 330.0  # 0.2s short voiced run
    out = se.apply_vibrato(f0, tpos, depth_cents=25.0, rate_hz=5.5, min_duration_ms=450.0)
    d_mid = (se._f0_to_midi(out[100:380]) - se._f0_to_midi(f0[100:380])) * 100.0
    assert 24.0 < float(np.max(np.abs(d_mid))) < 26.0
    assert float(np.mean(np.abs(d_mid))) > 5.0
    assert np.allclose(out[470:510], f0[470:510], atol=1e-4)
    assert np.array_equal(se.apply_vibrato(f0, tpos, depth_cents=0.0), f0)


def test_apply_tail_fade():
    y = np.ones(1000, dtype=np.float32)
    out = se.apply_tail_fade(y, 1000, fade_ms=100.0)
    assert np.allclose(out[:900], 1.0)
    assert abs(float(out[-1])) < 1e-4
    assert 0.4 < float(out[949]) < 0.6
    assert np.array_equal(se.apply_tail_fade(y, 1000, fade_ms=0.0), y)
    assert se.apply_tail_fade(np.zeros(0, dtype=np.float32), 1000, 50.0).size == 0


def test_enhance_ap_and_formant():
    ap = np.full((6, 16), 0.1, dtype=np.float64)
    out = se.enhance_ap(ap, breath=0.5)
    assert out.shape == ap.shape
    assert float(out[:, -1].mean()) > float(out[:, 0].mean()) > 0.1
    assert float(out.max()) <= 0.98 + 1e-9
    assert np.allclose(se.enhance_ap(ap, breath=0.0), ap)
    src_ap = np.full((4, 8), 0.6, dtype=np.float64)
    mixed = se.enhance_ap(ap, src_ap, breath=0.0, breath_mix=0.5)
    assert mixed.shape == ap.shape
    assert abs(float(mixed[0, 0]) - 0.35) < 1e-6

    sp = np.zeros((2, 128), dtype=np.float64)
    sp[:, 40] = 1.0
    w = se.warp_spectral_envelope(sp, 1.2)
    assert w.flags["C_CONTIGUOUS"]
    assert int(np.argmax(w[0])) == 48
    assert np.allclose(se.warp_spectral_envelope(sp, 1.0), sp)


def test_analyze_and_compare_contours():
    y = np.zeros(SR, dtype=np.float32)
    tone = _tone(220.0, 0.6, sr=SR)
    y[int(0.2 * SR): int(0.2 * SR) + tone.size] = tone
    info = se.analyze_f0_contour(y, sr=SR, frame_period_ms=10.0, method="numpy")
    assert 0.35 < info["voiced_ratio"] < 0.9
    assert abs(info["median_hz"] - 220.0) < 10.0
    assert info["f0"].shape == info["tpos"].shape
    assert info["rms"] > 0.05 and info["peak"] <= 1.0

    src_f = np.full(60, 220.0, dtype=np.float32)
    conv_f = (src_f * 2.0 ** (2.0 / 12.0)).astype(np.float32)
    cmp = se.compare_f0_contours(src_f, conv_f)
    assert abs(cmp["pitch_shift"] - 2.0) < 0.02
    assert cmp["f0_err_mean_st"] < 0.01
    conv_bad = conv_f.copy()
    conv_bad[20:30] *= 2.0 ** (3.0 / 12.0)
    cmp_bad = se.compare_f0_contours(src_f, conv_bad)
    assert cmp_bad["f0_err_mean_st"] > 0.2
    assert cmp_bad["f0_err_p90_st"] > 1.0
    assert cmp_bad["jump_count"] >= 2

    stair = np.full(15, 220.0, dtype=np.float32)
    stair[8:] = 440.0
    st = se._f0_stats(stair)
    assert st["octave_jump_count"] == 1 and st["jump_count"] == 1

    sil = se.analyze_f0_contour(np.zeros(SR // 2, dtype=np.float32), sr=SR, method="numpy")
    assert sil["voiced_ratio"] == 0.0 and sil["median_hz"] == 0.0


def test_f0_backends_and_fallback(monkeypatch):
    tone = _tone(220.0, 0.6, sr=SR)
    f0_np, tpos_np = se.extract_f0_contour(tone, sr=SR, frame_period_ms=10.0, method="numpy")
    assert f0_np.shape == tpos_np.shape
    voiced = f0_np[f0_np > 0]
    assert voiced.size > 20
    assert abs(float(np.median(voiced)) - 220.0) < 5.0

    adapted = _tone(220.0, 0.5, sr=SR, amp=0.003)
    f0_q, _ = se.extract_f0_contour(adapted, sr=SR, frame_period_ms=10.0, method="numpy")
    assert abs(float(np.median(f0_q[f0_q > 0])) - 220.0) < 5.0

    sentinel = (np.ones(5, dtype=np.float32) * 222.0, np.arange(5, dtype=np.float64) * 0.01)
    monkeypatch.setattr(se, "_rmvpe_f0", lambda *a, **k: sentinel)
    f0_r, tp_r = se.extract_f0_contour(tone, sr=SR, frame_period_ms=10.0, method="auto")
    assert f0_r is sentinel[0] and tp_r is sentinel[1]

    monkeypatch.setattr(se, "_rmvpe_f0", lambda *a, **k: None)
    monkeypatch.setattr(se, "is_pyworld_available", lambda: False)
    f0_fb, _ = se.extract_f0_contour(tone, sr=SR, frame_period_ms=10.0, method="auto")
    assert abs(float(np.median(f0_fb[f0_fb > 0])) - 220.0) < 5.0
    with pytest.raises(ValueError):
        se.extract_f0_contour(tone, sr=SR, method="bogus")


def test_pyworld_harvest_backend():
    if not se.is_pyworld_available():
        pytest.skip("pyworld 未安装")
    tone = _tone(220.0, 0.5, sr=22050)
    f0, tpos = se.extract_f0_contour(tone, sr=22050, frame_period_ms=10.0, method="harvest")
    assert f0.shape == tpos.shape
    v = f0[f0 > 0]
    assert v.size > 10 and abs(float(np.median(v)) - 220.0) < 5.0


def test_resolve_params_presets():
    p_def = se.resolve_params()
    assert isinstance(p_def, se.EnhanceParams) and p_def.f0_source_mix == 0.45
    assert se.RECOMMENDED_PRESET in se.PRESETS
    assert se.resolve_params(preset=se.RECOMMENDED_PRESET).f0_source_mix == p_def.f0_source_mix
    g = se.resolve_params(preset="gentle")
    assert g.vibrato_depth_cents == 0.0 and g.breath == 0.0 and g.tail_fade_ms == 0.0
    e = se.resolve_params(preset="expressive")
    assert e.f0_source_mix > p_def.f0_source_mix
    assert e.vibrato_depth_cents > p_def.vibrato_depth_cents
    m = se.resolve_params({"breath": 0.33, "bogus": 123}, preset="gentle")
    assert m.breath == 0.33 and m.vibrato_depth_cents == 0.0
    custom = se.EnhanceParams(f0_source_mix=0.2)
    assert se.resolve_params(custom, preset="expressive") is custom
    with pytest.raises(ValueError):
        se.resolve_params(preset="no_such_preset")


def test_enhance_singing_vocal_end_to_end(tmp_path):
    if not se.is_pyworld_available():
        pytest.skip("pyworld 未安装")
    sr = 22050
    src = _tone(220.0, 1.5, sr=sr, amp=0.45)
    conv_tone = _tone(220.0 * 2.0 ** (-3.0 / 12.0), 1.5, sr=sr, amp=0.4)
    src_p = str(tmp_path / "src.wav")
    conv_p = str(tmp_path / "conv.wav")
    out_p = str(tmp_path / "out.wav")
    se.save_wav(src_p, src, sr, channels=1)
    conv_full = np.concatenate([conv_tone, np.zeros(int(sr * 0.4), dtype=np.float32)])
    se.save_wav(conv_p, conv_full, sr, channels=2)
    params = se.EnhanceParams(f0_method="numpy", f0_source_mix=0.45, vibrato_depth_cents=0.0,
                              breath=0.08, tail_fade_ms=80.0, high_keep=0.25)
    r = se.enhance_singing_vocal(conv_p, src_p, out_p, params=params)
    assert r.ok and not r.fallback_copy and r.error == ""
    assert os.path.isfile(out_p)
    ym, sr_o, ch_o = se.load_wav(out_p)
    assert sr_o == sr and ch_o == 2
    assert abs(ym.size - src.size) <= int(sr * 0.03)
    assert 0.01 < float(np.sqrt(np.mean(ym ** 2))) < 0.8
    assert float(np.max(np.abs(ym))) <= 0.951
    assert abs(float(r.metrics["pitch_shift"]) + 3.0) < 0.5
    vb, va = r.metrics["vs_source_before"], r.metrics["vs_source_after"]
    assert va["f0_err_mean_st"] <= vb["f0_err_mean_st"] + 0.02
    assert r.metrics["align"]["trimmed_samples"] >= int(sr * 0.35)
    assert abs(float(ym[-1])) < 0.05 * float(np.max(np.abs(ym)))

    an = se.analyze_f0_contour(out_p, method="numpy", frame_period_ms=10.0, source=src_p)
    assert "vs_source" in an and abs(an["vs_source"]["pitch_shift"] + 3.0) < 0.5


def test_enhance_singing_vocal_fallbacks(tmp_path, monkeypatch):
    src = _tone(220.0, 0.4)
    src_p = str(tmp_path / "src.wav")
    conv_p = str(tmp_path / "conv.wav")
    se.save_wav(src_p, src, SR)
    se.save_wav(conv_p, src, SR)

    r0 = se.enhance_singing_vocal(str(tmp_path / "missing.wav"), src_p, str(tmp_path / "o0.wav"))
    assert not r0.ok and not r0.fallback_copy and "不存在" in r0.error

    o1 = str(tmp_path / "o1.wav")
    r1 = se.enhance_singing_vocal(conv_p, str(tmp_path / "missing_src.wav"), o1)
    assert not r1.ok and r1.fallback_copy and os.path.isfile(o1)
    assert open(o1, "rb").read() == open(conv_p, "rb").read()

    o2 = str(tmp_path / "o2.wav")
    monkeypatch.setattr(se, "is_pyworld_available", lambda: False)
    r2 = se.enhance_singing_vocal(conv_p, src_p, o2)
    assert not r2.ok and r2.fallback_copy and "pyworld" in r2.error
    assert open(o2, "rb").read() == open(conv_p, "rb").read()
    monkeypatch.undo()

    o3 = str(tmp_path / "o3.wav")

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(se, "_synthesize_world", _boom)
    r3 = se.enhance_singing_vocal(conv_p, src_p, o3)
    assert not r3.ok and r3.fallback_copy and "boom" in r3.error and os.path.isfile(o3)
    monkeypatch.undo()

    short = np.zeros(100, dtype=np.float32)
    short_src = str(tmp_path / "short_src.wav")
    short_conv = str(tmp_path / "short_conv.wav")
    se.save_wav(short_src, short, SR)
    se.save_wav(short_conv, short, SR)
    o4 = str(tmp_path / "o4.wav")
    r4 = se.enhance_singing_vocal(short_conv, short_src, o4)
    assert not r4.ok and r4.fallback_copy and os.path.isfile(o4)
