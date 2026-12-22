# -*- coding: utf-8 -*-
"""tests/test_speaker_verify.py — 3D-Speaker 声纹锁单元测试与真实 ONNX 基准验证。"""
from __future__ import annotations

import json
import math
import os
import time
import wave

import numpy as np
import pytest

from petcore.voice.speaker_verify import (
    SpeakerVoiceprintLock,
    cosine_similarity,
    default_speaker_model_path,
    default_voiceprint_store_path,
    pcm16_to_float32,
)


class _FakeStream:
    def __init__(self) -> None:
        self.samples: np.ndarray | None = None
        self.sample_rate: int = 0
        self.finished: bool = False

    def accept_waveform(self, sample_rate: int, samples: np.ndarray) -> None:
        self.sample_rate = int(sample_rate)
        self.samples = np.asarray(samples, dtype=np.float32)

    def input_finished(self) -> None:
        self.finished = True


class _FakeExtractor:
    """按输入均值符号区分两类说话人的可控 mock 提取器。"""

    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.calls = 0

    def create_stream(self) -> _FakeStream:
        return _FakeStream()

    def is_ready(self, stream: _FakeStream) -> bool:
        return self.ready and stream.finished and stream.samples is not None

    def compute(self, stream: _FakeStream) -> list[float]:
        self.calls += 1
        assert stream.samples is not None
        mean_val = float(np.mean(stream.samples))
        if mean_val >= 0.0:
            return [3.0, 4.0, 0.0, 0.0]
        return [0.0, 0.0, 3.0, 4.0]


def _make_pcm16(duration_sec: float, sample_rate: int = 16000, value: int = 1000) -> bytes:
    n = int(round(duration_sec * sample_rate))
    arr = np.full(n, value, dtype="<i2")
    return arr.tobytes()


def test_cosine_similarity_edges() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([2.0, 0.0], [5.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert cosine_similarity([], []) == 0.0
    assert cosine_similarity([1.0, 2.0], [1.0]) == 0.0
    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert cosine_similarity([float("nan"), 1.0], [1.0, 1.0]) == 0.0
    assert cosine_similarity([float("inf"), 1.0], [1.0, 1.0]) == 0.0


def test_pcm16_to_float32() -> None:
    assert pcm16_to_float32(b"").size == 0
    assert pcm16_to_float32(b"\x01").size == 0
    arr = pcm16_to_float32(np.array([-32768, 0, 16384], dtype="<i2").tobytes() + b"\xff")
    assert arr.dtype == np.float32
    assert arr.tolist() == pytest.approx([-1.0, 0.0, 0.5])


def test_fail_open_when_unenrolled_or_model_missing(tmp_path) -> None:
    store = str(tmp_path / "voice" / "owner_voiceprint.json")
    lock = SpeakerVoiceprintLock(
        model_path=str(tmp_path / "missing.onnx"),
        store_path=store,
    )
    assert not lock.has_voiceprint()
    assert lock.verify_pcm16(_make_pcm16(2.0)) == (True, 1.0)

    # 即使磁盘已有声纹，模型不可用时也应 fail-open
    os.makedirs(os.path.dirname(store), exist_ok=True)
    with open(store, "w", encoding="utf-8") as fh:
        json.dump({"embedding": [1.0, 0.0, 0.0, 0.0]}, fh)
    lock2 = SpeakerVoiceprintLock(
        model_path=str(tmp_path / "missing.onnx"),
        store_path=store,
    )
    assert lock2.has_voiceprint()
    assert lock2.verify_pcm16(_make_pcm16(2.0)) == (True, 1.0)


def test_enroll_persist_verify_and_clear(tmp_path) -> None:
    store = str(tmp_path / "data" / "voice" / "owner_voiceprint.json")
    ext = _FakeExtractor()
    lock = SpeakerVoiceprintLock(store_path=store, extractor=ext)

    with pytest.raises(ValueError, match="too short"):
        lock.enroll_pcm16(_make_pcm16(1.0), sample_rate=16000)

    with pytest.raises(ValueError, match="sample_rate"):
        lock.enroll_pcm16(_make_pcm16(2.0), sample_rate=0)

    emb = lock.enroll_pcm16(_make_pcm16(1.6, value=1200), sample_rate=16000)
    assert len(emb) == 4
    assert math.isclose(float(np.linalg.norm(emb)), 1.0, rel_tol=1e-5)
    assert emb == pytest.approx([0.6, 0.8, 0.0, 0.0], abs=1e-5)
    assert os.path.isfile(store)

    # 新实例从磁盘恢复声纹
    reloaded = SpeakerVoiceprintLock(store_path=store, extractor=_FakeExtractor())
    assert reloaded.has_voiceprint()
    ok_same, sim_same = reloaded.verify_pcm16(_make_pcm16(1.0, value=500), threshold=0.52)
    assert ok_same is True
    assert sim_same == pytest.approx(1.0, abs=1e-5)

    ok_diff, sim_diff = reloaded.verify_pcm16(_make_pcm16(1.0, value=-500), threshold=0.52)
    assert ok_diff is False
    assert sim_diff == pytest.approx(0.0, abs=1e-5)

    # 清除后回到 fail-open
    assert reloaded.clear_voiceprint() is True
    assert not os.path.exists(store)
    assert not reloaded.has_voiceprint()
    assert reloaded.verify_pcm16(_make_pcm16(1.0, value=-500)) == (True, 1.0)


def test_corrupted_store_fails_open_and_env_store_path(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    expected = os.path.join(str(tmp_path), "data", "voice", "owner_voiceprint.json")
    assert default_voiceprint_store_path() == expected

    os.makedirs(os.path.dirname(expected), exist_ok=True)
    with open(expected, "w", encoding="utf-8") as fh:
        fh.write("{broken json")
    lock = SpeakerVoiceprintLock(extractor=_FakeExtractor())
    assert not lock.has_voiceprint()
    assert lock.verify_pcm16(_make_pcm16(1.0, value=-100)) == (True, 1.0)


def test_real_onnx_model_same_speaker_vs_noise(tmp_path) -> None:
    model_path = default_speaker_model_path()
    ref_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "voice-server",
        "refs",
        "emotion-refs-lisy",
    )
    happy_wav = os.path.join(ref_dir, "ref_happy.wav")
    gentle_wav = os.path.join(ref_dir, "ref_gentle.wav")
    if not (os.path.isfile(model_path) and os.path.isfile(happy_wav) and os.path.isfile(gentle_wav)):
        pytest.skip("3dspeaker_zh.onnx or reference wav not present")
    pytest.importorskip("sherpa_onnx")

    def _read_wav(path: str) -> tuple[bytes, int]:
        with wave.open(path, "rb") as wf:
            return wf.readframes(wf.getnframes()), wf.getframerate()

    happy_pcm, happy_sr = _read_wav(happy_wav)
    gentle_pcm, gentle_sr = _read_wav(gentle_wav)
    rng = np.random.default_rng(7)
    noise_pcm = (rng.normal(0.0, 0.25, 32000).clip(-1.0, 1.0) * 32767).astype("<i2").tobytes()

    lock = SpeakerVoiceprintLock(
        model_path=model_path,
        store_path=str(tmp_path / "owner_voiceprint.json"),
    )
    emb = lock.enroll_pcm16(happy_pcm, sample_rate=happy_sr)
    assert len(emb) == 512

    t0 = time.perf_counter()
    ok_same, sim_same = lock.verify_pcm16(gentle_pcm, sample_rate=gentle_sr, threshold=0.52)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    ok_noise, sim_noise = lock.verify_pcm16(noise_pcm, sample_rate=16000, threshold=0.52)

    assert ok_same is True
    assert sim_same >= 0.52
    assert ok_noise is False
    assert sim_noise < 0.30
    assert elapsed_ms < 1000.0
