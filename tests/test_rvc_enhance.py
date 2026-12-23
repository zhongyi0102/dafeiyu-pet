# -*- coding: utf-8 -*-
"""test_rvc_enhance.py — RVC 推理增强纯函数与 CLI 参数回归测试。

覆盖：
  - autotune_f0 严格 no-op、半音吸附、低强度保颤音、异常值保留
  - recompute_f0_coarse 255-bucket 量化边界
  - formant_shift_audio 严格 no-op、谱质心方向、基频峰值不变、静音安全
  - cleanup_audio off 严格 no-op、speech 拒绝、ffmpeg 缺失/失败回退 warning
  - CLI 新增参数/help/非法取值校验、_install_f0_smoother 接入
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys

import pytest

np = pytest.importorskip("numpy")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RVC_CLI = os.path.join(BASE, "tools", "rvc_convert_cli.py")
ENHANCE_PATH = os.path.join(BASE, "petcore", "voice", "rvc_enhance.py")


def _load_by_path(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def enh():
    return _load_by_path("_test_rvc_enhance", ENHANCE_PATH)


def _formant_signal(sr: int = 16000, sec: float = 1.0) -> np.ndarray:
    """150 Hz 谐波复合音，带 1 kHz / 2.5 kHz 共振峰包络，便于测谱质心方向。"""
    n = int(sr * sec)
    t = np.arange(n) / float(sr)
    sig = np.zeros(n, dtype=np.float32)
    for k in range(1, 55):
        f = 150.0 * k
        if f >= sr * 0.45:
            break
        amp = (
            np.exp(-((f - 1000.0) / 250.0) ** 2)
            + 0.5 * np.exp(-((f - 2500.0) / 400.0) ** 2)
            + 0.1 / k
        )
        sig += (amp * np.sin(2.0 * np.pi * f * t)).astype(np.float32)
    return (sig / max(float(np.abs(sig).max()), 1e-6) * 0.5).astype(np.float32)


def _spectral_centroid(x: np.ndarray, sr: int) -> float:
    n_fft = 2048
    hop = 1024
    w = np.hanning(n_fft)
    acc = np.zeros(n_fft // 2 + 1)
    for i in range(0, max(1, len(x) - n_fft + 1), hop):
        frame = x[i:i + n_fft]
        if len(frame) < n_fft:
            break
        acc += np.abs(np.fft.rfft(frame * w))
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    return float((acc * freqs).sum() / max(float(acc.sum()), 1e-12))


def _peak_freq(x: np.ndarray, sr: int, lo: float = 50.0, hi: float = 400.0) -> float:
    sp = np.abs(np.fft.rfft(x))
    freqs = np.fft.rfftfreq(len(x), 1.0 / sr)
    mask = (freqs >= lo) & (freqs <= hi)
    return float(freqs[mask][int(np.argmax(sp[mask]))])


class TestAutotuneF0:
    def test_strength_zero_is_strict_noop(self, enh):
        f0 = np.array([440.0, 445.0, 256.0], dtype=np.float32)
        out = enh.autotune_f0(f0, 0.0)
        assert out is f0
        assert np.array_equal(out, f0)
        empty = np.zeros(0, dtype=np.float32)
        assert enh.autotune_f0(empty, 0.5).size == 0

    def test_snaps_detuned_note_to_nearest_semitone(self, enh):
        f0 = np.array([445.0, 256.0], dtype=np.float64)
        out_full = enh.autotune_f0(f0, 1.0)
        assert abs(float(out_full[0]) - 440.0) < 1e-4
        assert abs(float(out_full[1]) - 261.625565) < 1e-3
        out_low = enh.autotune_f0(f0, 0.2)
        assert 440.0 < float(out_low[0]) < 445.0
        midi_445 = 69.0 + 12.0 * np.log2(445.0 / 440.0)
        midi_expect = midi_445 + (69.0 - midi_445) * 0.2
        expect_hz = 440.0 * 2.0 ** ((midi_expect - 69.0) / 12.0)
        assert abs(float(out_low[0]) - expect_hz) < 1e-4

    def test_low_strength_preserves_vibrato(self, enh):
        t = np.arange(100) / 100.0
        vib = (440.0 * 2.0 ** ((0.3 * np.sin(2.0 * np.pi * 5.0 * t)) / 12.0)).astype(np.float64)
        out = enh.autotune_f0(vib, 0.2)
        m0 = 69.0 + 12.0 * np.log2(vib / 440.0)
        m1 = 69.0 + 12.0 * np.log2(out / 440.0)
        ratio = float(np.std(m1) / np.std(m0))
        assert 0.75 <= ratio <= 0.85, f"0.2 强度应保留约 80% 颤音幅度，实测 {ratio:.3f}"

    def test_unvoiced_and_nonfinite_untouched(self, enh):
        f0 = np.array([0.0, -12.0, np.nan, 445.0], dtype=np.float64)
        out = enh.autotune_f0(f0, 1.0)
        assert float(out[0]) == 0.0
        assert float(out[1]) == -12.0
        assert np.isnan(out[2])
        assert abs(float(out[3]) - 440.0) < 1e-4

    def test_invalid_strength_raises(self, enh):
        with pytest.raises(ValueError):
            enh.autotune_f0(np.array([440.0]), float("nan"))
        with pytest.raises(ValueError):
            enh.autotune_f0(np.array([440.0]), float("inf"))

    def test_recompute_f0_coarse_bounds(self, enh):
        vals = np.array([0.0, -5.0, np.nan, 50.0, 440.0, 1100.0, 5000.0])
        buckets = enh.recompute_f0_coarse(vals)
        assert buckets.dtype == np.int32
        assert int(buckets[0]) == 1
        assert int(buckets[1]) == 1
        assert int(buckets[2]) == 1
        assert int(buckets[3]) == 1
        assert 1 < int(buckets[4]) < 255
        assert int(buckets[5]) == 255
        assert int(buckets[6]) == 255


class TestFormantShift:
    def test_zero_shift_is_strict_noop(self, enh):
        sig = _formant_signal(sr=16000, sec=0.2)
        out = enh.formant_shift_audio(sig, 16000, 0.0)
        assert out is sig

    def test_shift_direction_moves_spectral_centroid_and_keeps_f0(self, enh):
        sr = 16000
        sig = _formant_signal(sr=sr, sec=1.0)
        base_c = _spectral_centroid(sig, sr)
        up = enh.formant_shift_audio(sig, sr, 2.0)
        dn = enh.formant_shift_audio(sig, sr, -2.0)
        assert len(up) == len(sig) and len(dn) == len(sig)
        assert up.dtype == np.float32 and dn.dtype == np.float32
        assert np.isfinite(up).all() and np.isfinite(dn).all()
        assert _spectral_centroid(up, sr) > base_c > _spectral_centroid(dn, sr)
        assert _peak_freq(up, sr) == pytest.approx(150.0, abs=2.0)
        assert _peak_freq(dn, sr) == pytest.approx(150.0, abs=2.0)

    def test_half_semitone_shift_direction(self, enh):
        sr = 16000
        sig = _formant_signal(sr=sr, sec=0.8)
        base_c = _spectral_centroid(sig, sr)
        up = enh.formant_shift_audio(sig, sr, 0.5)
        dn = enh.formant_shift_audio(sig, sr, -0.5)
        assert _spectral_centroid(up, sr) > base_c > _spectral_centroid(dn, sr)

    def test_silence_stays_finite_and_silent(self, enh):
        z = np.zeros(4096, dtype=np.float32)
        out = enh.formant_shift_audio(z, 16000, 2.0)
        assert out.shape == z.shape
        assert np.isfinite(out).all()
        assert float(np.abs(out).max()) == 0.0

    def test_invalid_args_raise(self, enh):
        sig = np.ones(1024, dtype=np.float32)
        with pytest.raises(ValueError):
            enh.formant_shift_audio(sig, 16000, float("nan"))
        with pytest.raises(ValueError):
            enh.formant_shift_audio(sig, 16000, 20.0)
        with pytest.raises(ValueError):
            enh.formant_shift_audio(np.ones((2, 512), dtype=np.float32), 16000, 1.0)


class TestCleanupAudio:
    def test_off_is_strict_noop(self, enh):
        sig = np.ones(1600, dtype=np.float32) * 0.1
        out, warn = enh.cleanup_audio(sig, 16000, "off")
        assert out is sig
        assert warn == ""

    def test_speech_and_unknown_mode_rejected(self, enh):
        sig = np.ones(1600, dtype=np.float32) * 0.1
        with pytest.raises(ValueError):
            enh.cleanup_audio(sig, 16000, "speech")
        with pytest.raises(ValueError):
            enh.cleanup_audio(sig, 16000, "heavy")

    def test_missing_ffmpeg_falls_back_with_warning(self, enh, tmp_path):
        sig = _formant_signal(sr=16000, sec=0.2)
        missing = str(tmp_path / "no_such_ffmpeg.exe")
        out, warn = enh.cleanup_audio(
            sig, 16000, "light", ffmpeg_path=missing, work_dir=str(tmp_path)
        )
        assert out is sig
        assert "ffmpeg" in warn and "跳过降噪" in warn

    def test_failing_ffmpeg_falls_back_with_warning(self, enh, tmp_path):
        sig = _formant_signal(sr=16000, sec=0.2)
        out, warn = enh.cleanup_audio(
            sig, 16000, "light", ffmpeg_path=sys.executable, work_dir=str(tmp_path)
        )
        assert out is sig
        assert warn and "跳过降噪" in warn

    def test_light_cleanup_with_ffmpeg(self, enh, tmp_path):
        ffmpeg = shutil.which("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if not ffmpeg:
            pytest.skip("本机无 ffmpeg，跳过 light 实测")
        sr = 16000
        sig = _formant_signal(sr=sr, sec=0.5)
        rng = np.random.RandomState(0)
        noisy = (sig + rng.normal(0.0, 0.01, len(sig))).astype(np.float32)
        out, warn = enh.cleanup_audio(
            noisy, sr, "light", ffmpeg_path=ffmpeg, work_dir=str(tmp_path)
        )
        assert warn == ""
        assert isinstance(out, np.ndarray)
        assert out.shape == noisy.shape
        assert np.isfinite(out).all()
        assert float(np.sqrt(np.mean(out ** 2))) > 0.01
        assert float(np.abs(out - noisy).max()) > 1e-4

    def test_invalid_strength_or_shape(self, enh):
        sig = np.ones(1600, dtype=np.float32) * 0.1
        with pytest.raises(ValueError):
            enh.cleanup_audio(sig, 16000, "light", strength=0.0)
        with pytest.raises(ValueError):
            enh.cleanup_audio(sig, 16000, "light", strength=31.0)
        with pytest.raises(ValueError):
            enh.cleanup_audio(np.ones((2, 800), dtype=np.float32), 16000, "light")


class TestCliIntegration:
    def _run_cli(self, *args):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        return subprocess.run(
            [sys.executable, RVC_CLI, *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=30,
        )

    def test_help_lists_new_flags(self):
        res = self._run_cli("--help")
        assert res.returncode == 0, res.stderr
        for flag in ("--autotune-strength", "--formant-shift", "--cleanup-mode"):
            assert flag in res.stdout
        assert "light" in res.stdout and "off" in res.stdout

    def test_cleanup_speech_choice_rejected(self, tmp_path):
        res = self._run_cli(
            str(tmp_path / "in.wav"), str(tmp_path / "out.wav"),
            "--cleanup-mode", "speech",
        )
        assert res.returncode == 2
        assert "speech" in (res.stderr + res.stdout)

    def test_cleanup_light_choice_accepted(self, tmp_path):
        res = self._run_cli(
            str(tmp_path / "missing.wav"), str(tmp_path / "out.wav"),
            "--cleanup-mode", "light",
        )
        assert res.returncode == 1, res.stderr

    def test_invalid_ranges_rejected_before_loading_rvc(self, tmp_path):
        dummy_in = str(tmp_path / "missing.wav")
        dummy_out = str(tmp_path / "out.wav")
        r1 = self._run_cli(dummy_in, dummy_out, "--autotune-strength", "1.5")
        assert r1.returncode == 2 and "autotune-strength" in (r1.stderr + r1.stdout)
        r2 = self._run_cli(dummy_in, dummy_out, "--formant-shift", "20")
        assert r2.returncode == 2 and "formant-shift" in (r2.stderr + r2.stdout)

    def test_load_enhance_module_and_default_post_noop(self):
        cli = _load_by_path("_test_rvc_cli", RVC_CLI)
        mod = cli._load_enhance_module()
        assert mod is not None
        for fn in ("autotune_f0", "formant_shift_audio", "cleanup_audio"):
            assert callable(getattr(mod, fn, None))
        sig = np.ones(1600, dtype=np.float32) * 0.2
        out = cli._post_enhance(sig, 16000, 0.0, "off")
        assert out is sig

    def test_post_enhance_cleanup_unavailable_graceful(self, monkeypatch):
        cli = _load_by_path("_test_rvc_cli3", RVC_CLI)
        mod = cli._load_enhance_module()
        monkeypatch.setattr(mod, "_resolve_ffmpeg", lambda _p=None: "")
        sig = _formant_signal(sr=16000, sec=0.2)
        out = cli._post_enhance(sig, 16000, 0.0, "light")
        assert out is sig

    def test_install_f0_smoother_applies_autotune(self):
        pytest.importorskip("scipy")
        cli = _load_by_path("_test_rvc_cli2", RVC_CLI)
        f0_in = np.array([445.0] * 16, dtype=np.float32)
        coarse_in = np.ones(16, dtype=np.int32)

        class _Pipe:
            def get_f0(self, *_a, **_kw):
                return coarse_in, f0_in

        class _VC:
            def __init__(self):
                self.pipeline = _Pipe()

        vc_off = _VC()
        cli._install_f0_smoother(vc_off, filter_radius=3, autotune_strength=0.0)
        coarse0, bak0 = vc_off.pipeline.get_f0(None, 16, -3, "rmvpe")
        assert bak0.dtype == np.float32
        assert abs(float(bak0[0]) - 445.0) < 1e-3
        assert coarse0.dtype == np.int32

        vc_on = _VC()
        cli._install_f0_smoother(vc_on, filter_radius=3, autotune_strength=1.0)
        coarse1, bak1 = vc_on.pipeline.get_f0(None, 16, -3, "rmvpe")
        assert bak1.dtype == np.float32
        assert abs(float(bak1[0]) - 440.0) < 1e-2
        mod = cli._load_enhance_module()
        assert np.array_equal(coarse1, mod.recompute_f0_coarse(bak1))
