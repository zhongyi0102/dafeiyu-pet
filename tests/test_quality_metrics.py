# -*- coding: utf-8 -*-
"""tests/test_quality_metrics.py — 质量指标与 best-of-N 排序单元测试（隔离合成短音频）。"""
from __future__ import annotations

import os
import wave

import numpy as np
import pytest

from petcore.voice import quality_metrics as qm


def _write_wav(path: str, samples: np.ndarray, sr: int = 16000) -> str:
    x = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes((x * 32767.0).astype("<i2").tobytes())
    return path


def _sine(freq: float, dur: float = 1.5, amp: float = 0.3, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(dur * sr), dtype=np.float64) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _harmonic(base: float = 220.0, dur: float = 1.5, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(dur * sr), dtype=np.float64) / sr
    return (0.25 * np.sin(2 * np.pi * base * t) + 0.12 * np.sin(2 * np.pi * 2 * base * t)
            + 0.06 * np.sin(2 * np.pi * 3 * base * t)).astype(np.float32)


def _midi_to_hz(midi: np.ndarray) -> np.ndarray:
    return np.atleast_1d(440.0 * (2.0 ** ((np.asarray(midi, dtype=np.float64) - 69.0) / 12.0))).astype(np.float32)


def _provider(f0_hz: np.ndarray, source: str = "mock"):
    arr = np.asarray(f0_hz, dtype=np.float32)
    rms = np.full(arr.size, 0.2, dtype=np.float32)
    return lambda _path: (arr, rms, source)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """隔离真实模型/数据/缓存，确保不碰仓库真实数据与大权重。"""
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_BUNDLE_DIR", str(tmp_path))
    monkeypatch.setenv("DFY_RMVPE_MODEL", str(tmp_path / "missing_rmvpe.pt"))
    monkeypatch.setenv("RVC_RMVPE_MODEL", str(tmp_path / "missing_rmvpe.pt"))
    monkeypatch.setenv("DFY_VOICE_METRICS_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("DFY_VOICE_METRICS_TMP_DIR", str(tmp_path / "tmp"))
    for key in ("VOICE_METRICS_MODEL_DIR", "DFY_VOICE_METRICS_MOS_BACKEND",
                "DFY_VOICE_METRICS_UTMOS_WEIGHT", "DFY_VOICE_METRICS_NISQA_WEIGHT",
                "DFY_VOICE_METRICS_SPEECHMOS_DIR"):
        monkeypatch.delenv(key, raising=False)
    qm.clear_caches()
    yield
    qm.clear_caches()


def test_default_model_dir_prefers_env(monkeypatch, tmp_path) -> None:
    assert qm.default_model_dir() == str(tmp_path / "models")
    monkeypatch.setenv("DFY_VOICE_METRICS_MODEL_DIR", str(tmp_path / "custom"))
    assert qm.default_model_dir() == str(tmp_path / "custom")


def test_f0_clean_sine_librosa_fallback(tmp_path) -> None:
    sine = _write_wav(str(tmp_path / "sine220.wav"), _sine(220.0, 1.5))
    res = qm.compute_f0_naturalness(sine, prefer_rmvpe=False, max_duration_sec=5.0)
    assert res["available"] is True
    assert res["source"].startswith("librosa")
    assert res["score"] >= 0.9
    assert 56.0 <= res["median_midi"] <= 58.0
    assert res["median_f0_hz"] == pytest.approx(220.0, abs=5.0)
    assert res["jitter_semitones"] < 0.1
    assert res["octave_jump_rate"] == 0.0
    assert 0.2 <= res["voiced_ratio"] <= 1.0


def test_f0_provider_clean_vs_octave_jitter_vibrato(tmp_path) -> None:
    dummy = str(tmp_path / "dummy.wav")
    clean_hz = np.full(200, _midi_to_hz(58.0)[0], dtype=np.float32)
    clean = qm.compute_f0_naturalness(dummy, f0_provider=_provider(clean_hz))
    assert clean["available"] is True
    assert clean["score"] == pytest.approx(1.0, abs=1e-6)
    assert clean["octave_jumps"] == 0
    assert clean["anchor_deviation_semitones"] == pytest.approx(0.0, abs=1e-3)

    octave = clean_hz.copy()
    octave[50:52] *= 2.0
    octave[120:122] /= 2.0
    res_oct = qm.compute_f0_naturalness(dummy, f0_provider=_provider(octave))
    assert res_oct["octave_jumps"] >= 4
    assert res_oct["octave_jump_rate"] > 0.01
    assert res_oct["score"] < clean["score"] - 0.05

    rng = np.random.default_rng(42)
    jitter_hz = rng.uniform(150.0, 700.0, 200).astype(np.float32)
    res_jit = qm.compute_f0_naturalness(dummy, f0_provider=_provider(jitter_hz))
    assert res_jit["jitter_semitones"] > 1.0
    assert res_jit["score"] < 0.3

    midi_vib = 58.0 + 0.8 * np.sin(2 * np.pi * 6.0 * np.arange(200) * 0.01)
    res_vib = qm.compute_f0_naturalness(dummy, f0_provider=_provider(_midi_to_hz(midi_vib)))
    assert res_vib["score"] >= 0.95
    assert res_vib["octave_jumps"] == 0
    assert res_vib["jitter_semitones"] < 0.14

    midi_glide = np.linspace(54.0, 62.0, 200)
    res_glide = qm.compute_f0_naturalness(dummy, f0_provider=_provider(_midi_to_hz(midi_glide)))
    assert res_glide["score"] >= 0.95


def test_f0_unavailable_and_anchor_range_penalty(tmp_path) -> None:
    dummy = str(tmp_path / "dummy.wav")
    zero = qm.compute_f0_naturalness(dummy, f0_provider=_provider(np.zeros(120, dtype=np.float32)))
    assert zero["available"] is False
    assert zero["score"] == 0.0
    assert zero["reason"] == "insufficient_voiced"

    missing = qm.compute_f0_naturalness(str(tmp_path / "missing.wav"), prefer_rmvpe=False)
    assert missing["available"] is False
    assert missing["reason"] == "no_audio_or_extractor"

    midi_70 = np.full(120, _midi_to_hz(70.0)[0], dtype=np.float32)
    r_anchor = qm.compute_f0_naturalness(dummy, f0_provider=_provider(midi_70))
    r_free = qm.compute_f0_naturalness(dummy, target_center_midi=None, f0_provider=_provider(midi_70))
    assert r_anchor["anchor_deviation_semitones"] == pytest.approx(12.0, abs=0.05)
    assert r_anchor["score"] < 0.9
    assert r_free["score"] == pytest.approx(1.0, abs=1e-6)

    midi_wide = np.linspace(46.0, 80.0, 200)
    r_wide = qm.compute_f0_naturalness(dummy, f0_provider=_provider(_midi_to_hz(midi_wide)))
    r_nowide = qm.compute_f0_naturalness(dummy, target_center_midi=None, safe_low_midi=None,
                                         safe_high_midi=None, f0_provider=_provider(_midi_to_hz(midi_wide)))
    assert r_wide["pitch_fit_score"] < r_nowide["pitch_fit_score"]


def test_speech_similarity_mfcc_spectral_and_embedder(tmp_path, monkeypatch) -> None:
    harm = _write_wav(str(tmp_path / "harm_a.wav"), _harmonic(220.0, 1.0))
    harm_b = _write_wav(str(tmp_path / "harm_b.wav"), _harmonic(220.0, 1.0) * 0.97)
    hi = _write_wav(str(tmp_path / "sine_1500.wav"), _sine(1500.0, 1.0))

    qm.clear_caches()
    same = qm.compute_speech_similarity(harm, [harm_b], method="mfcc", max_duration_sec=5.0)
    diff = qm.compute_speech_similarity(harm, [hi], method="mfcc", max_duration_sec=5.0)
    assert same is not None and diff is not None
    assert same > 0.95
    assert same > diff + 0.05

    # 强制 librosa MFCC 不可用，验证纯 numpy 频谱包络兜底
    qm.clear_caches()
    monkeypatch.setattr(qm, "_mfcc_vec", lambda *_a, **_k: None)
    spec_same = qm.compute_speech_similarity(harm, [harm_b], method="mfcc", max_duration_sec=5.0)
    spec_diff = qm.compute_speech_similarity(harm, [hi], method="mfcc", max_duration_sec=5.0)
    assert spec_same is not None and spec_diff is not None
    assert spec_same > spec_diff + 0.05

    # 注入 embedder：正常返回向量；失败(None) 时 auto 回退 MFCC，speaker 模式返回 None
    same_emb = qm.compute_speech_similarity(harm, [harm_b], embedder=lambda _x, _sr: [1.0, 2.0, 3.0])
    assert same_emb == pytest.approx(1.0, abs=1e-5)
    fallback = qm.compute_speech_similarity(harm, [harm_b], embedder=lambda _x, _sr: None, method="auto",
                                            max_duration_sec=5.0)
    assert fallback is not None and fallback > 0.8
    strict = qm.compute_speech_similarity(harm, [harm_b], embedder=lambda _x, _sr: None, method="speaker")
    assert strict is None

    # 默认声纹模型路径在隔离目录中不存在 -> method="speaker" 返回 None
    assert qm.compute_speech_similarity(harm, [harm_b], method="speaker") is None

    # 异常输入
    assert qm.compute_speech_similarity("", [harm]) is None
    assert qm.compute_speech_similarity(harm, []) is None
    assert qm.compute_speech_similarity(str(tmp_path / "missing.wav"), [harm]) is None
    assert qm.compute_speech_similarity(harm, [str(tmp_path / "missing.wav")], method="mfcc") is None


def _rank_ctx(tmp_path):
    harm = _write_wav(str(tmp_path / "harm220.wav"), _sine(220.0, 1.2, 0.3))
    harm_b = _write_wav(str(tmp_path / "harm220_ref.wav"), _sine(220.0, 1.2, 0.3))
    hi = _write_wav(str(tmp_path / "hi1500.wav"), _sine(1500.0, 1.2, 0.08))
    noise = _write_wav(str(tmp_path / "noise.wav"), 0.05 * np.random.default_rng(1).standard_normal(19200))
    clean_hz = np.full(150, _midi_to_hz(58.0)[0], dtype=np.float32)
    rng = np.random.default_rng(7)
    jitter_hz = rng.uniform(150.0, 700.0, 150).astype(np.float32)

    def f0_provider(path):
        arr = jitter_hz if "noise" in path else clean_hz
        return arr, np.full(arr.size, 0.2, np.float32), "mock"

    def embedder(samples, _sr):
        return [1.0, 0.0] if float(np.mean(np.abs(samples))) > 0.15 else [0.0, 1.0]

    mos_map = {harm: 4.5, hi: 2.0, noise: 1.0}
    return harm, harm_b, hi, noise, f0_provider, embedder, (lambda p: mos_map.get(p)), str(tmp_path / "no_spk.onnx")


def test_rank_candidates_mock_mos_and_weight_renormalization(tmp_path) -> None:
    harm, harm_b, hi, noise, f0_provider, embedder, mos_scorer, no_spk = _rank_ctx(tmp_path)
    ranked = qm.rank_candidates(
        [hi, noise, harm], ref_paths=[harm_b], f0_provider=f0_provider, embedder=embedder,
        speaker_model_path=no_spk, mos_scorer=mos_scorer, max_duration_sec=5.0,
    )
    assert [os.path.basename(r["path"]) for r in ranked] == ["harm220.wav", "hi1500.wav", "noise.wav"]
    w = qm.DEFAULT_WEIGHTS
    assert ranked[0]["score"] == pytest.approx(
        w["speaker_sim"] * 1.0 + w["f0_naturalness"] * 1.0 + w["mos"] * (4.5 / 5.0), abs=1e-6
    )
    for item in ranked:
        assert set(item) >= {"path", "score", "metrics", "reasons"}
        eff = item["metrics"]["effective_weights"]
        assert sum(eff.values()) == pytest.approx(1.0, abs=1e-9)
        assert eff == pytest.approx(qm.DEFAULT_WEIGHTS, abs=1e-9)
        assert isinstance(item["reasons"], list) and item["reasons"]
    # 可复现
    again = qm.rank_candidates(
        [hi, noise, harm], ref_paths=[harm_b], f0_provider=f0_provider, embedder=embedder,
        speaker_model_path=no_spk, mos_scorer=mos_scorer, max_duration_sec=5.0,
    )
    assert [r["path"] for r in again] == [r["path"] for r in ranked]
    assert [r["score"] for r in again] == pytest.approx([r["score"] for r in ranked], abs=1e-12)

    # MOS 不可用 -> 权重在 speaker/f0 间重归一化
    no_mos = qm.rank_candidates(
        [hi, harm], ref_paths=[harm_b], f0_provider=f0_provider, embedder=embedder,
        speaker_model_path=no_spk, mos_scorer=lambda _p: None, include_mos=True, max_duration_sec=5.0,
    )
    assert no_mos[0]["path"] == harm
    eff = no_mos[0]["metrics"]["effective_weights"]
    assert eff["mos"] == pytest.approx(0.0)
    rem = w["speaker_sim"] + w["f0_naturalness"]
    assert eff["speaker_sim"] == pytest.approx(w["speaker_sim"] / rem, abs=1e-9)
    assert eff["f0_naturalness"] == pytest.approx(w["f0_naturalness"] / rem, abs=1e-9)
    assert no_mos[0]["metrics"]["mos"] is None

    # 无参考且关闭 MOS -> 仅 f0 参与
    only_f0 = qm.rank_candidates([noise, harm], ref_paths=None, include_mos=False, f0_provider=f0_provider)
    assert [r["path"] for r in only_f0] == [harm, noise]
    assert only_f0[0]["metrics"]["effective_weights"] == pytest.approx(
        {"speaker_sim": 0.0, "f0_naturalness": 1.0, "mos": 0.0}
    )

    # 自定义权重只保留给定非零项
    custom = qm.rank_candidates(
        [hi, harm], ref_paths=[harm_b], weights={"speaker_sim": 2.0, "f0_naturalness": 1.0, "mos": 0.0},
        f0_provider=f0_provider, embedder=embedder, speaker_model_path=no_spk, mos_scorer=mos_scorer,
        max_duration_sec=5.0,
    )
    eff_c = custom[0]["metrics"]["effective_weights"]
    assert eff_c == pytest.approx({"speaker_sim": 2.0 / 3.0, "f0_naturalness": 1.0 / 3.0})


def test_select_best_and_abnormal_inputs(tmp_path) -> None:
    harm, harm_b, hi, noise, f0_provider, embedder, mos_scorer, no_spk = _rank_ctx(tmp_path)
    best = qm.select_best(
        [hi, noise, harm], ref_paths=[harm_b], f0_provider=f0_provider, embedder=embedder,
        speaker_model_path=no_spk, mos_scorer=mos_scorer, max_duration_sec=5.0,
    )
    assert best == harm
    assert qm.select_best([]) is None
    assert qm.select_best([str(tmp_path / "missing.wav")], include_mos=False) is None

    missing = str(tmp_path / "missing.wav")
    ranked = qm.rank_candidates([missing, harm], f0_provider=f0_provider, include_mos=False)
    assert ranked[-1]["path"] == missing
    assert ranked[-1]["score"] == 0.0
    assert ranked[-1]["metrics"]["available"] is False
    assert "文件不存在" in ranked[-1]["reasons"][0]

    # 过短/空音频/损坏文件安全降级
    short = _write_wav(str(tmp_path / "short.wav"), _sine(220.0, 0.03))
    silence = _write_wav(str(tmp_path / "silence.wav"), np.zeros(16000, dtype=np.float32))
    corrupt = tmp_path / "corrupt.wav"
    corrupt.write_text("not-a-wav", encoding="utf-8")
    assert qm.compute_f0_naturalness(short, prefer_rmvpe=False)["available"] is False
    assert qm.compute_f0_naturalness(silence, prefer_rmvpe=False)["available"] is False
    assert qm.compute_speech_similarity(short, [harm], method="mfcc") is None
    assert qm.compute_speech_similarity(harm, harm_b, method="mfcc") is not None  # 单字符串 ref 也接受
    assert qm.compute_f0_naturalness(str(corrupt), prefer_rmvpe=False)["available"] is False
    assert qm.compute_speech_similarity(str(corrupt), [harm], method="mfcc") is None
    bad_entry = qm.rank_candidates([str(corrupt)], prefer_rmvpe=False, include_mos=False)[0]
    assert bad_entry["score"] == 0.0 and bad_entry["metrics"]["available"] is False
    assert qm.rank_candidates([], f0_provider=f0_provider) == []


def test_compute_mos_optional_injection_and_unavailable(tmp_path) -> None:
    harm = _write_wav(str(tmp_path / "harm.wav"), _sine(220.0, 1.0))
    assert qm.compute_mos(harm, mos_scorer=lambda _p: 3.7) == pytest.approx(3.7)
    detail = qm.compute_mos_details(harm, mos_scorer=lambda _p: 2.5)
    assert detail["score"] == pytest.approx(2.5)
    assert detail["backends_used"] == ["injected"]
    assert qm.compute_mos(harm, mos_scorer=lambda _p: None) is None
    assert qm.compute_mos(harm, mos_scorer=lambda _p: 1 / 0) is None

    # 权重/模型目录缺失 -> 不崩溃、不加载重依赖，直接返回 None
    empty_models = str(tmp_path / "empty_models")
    assert qm.compute_mos(harm, model_dir=empty_models) is None
    d2 = qm.compute_mos_details(harm, model_dir=empty_models)
    assert d2["score"] is None and d2["error"] == "unavailable"
    assert qm.compute_mos(str(tmp_path / "missing.wav"), model_dir=empty_models) is None
    assert qm.compute_mos_details(str(tmp_path / "missing.wav"), model_dir=empty_models)["error"] == "missing_file"
