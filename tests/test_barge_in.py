# -*- coding: utf-8 -*-
"""80ms 平滑淡出打断（Barge-in）与流式语音队列控制器测试。

覆盖：
  1. 余弦淡出波形单调衰减、尾样本为 0、无爆音
  2. WAV 字节淡出（含 24-bit 不支持时原样返回）
  3. barge_in 清空未播队列 + 递增 generation
  4. 过期 turn_id 自动丢弃（不播）
  5. 无播放时 barge_in 安全无异常
  6. 并发 enqueue + barge_in 线程安全
"""
import array
import io
import math
import os
import sys
import threading
import time
import wave

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.voice.barge_in import (  # noqa: E402
    DEFAULT_FADE_MS,
    VoicePlaybackQueue,
    apply_fade_out_pcm16,
    build_fade_out_wav,
    fade_out_curve,
)


def _tone_pcm16(n_samples=32000 * 2, freq=440.0, sr=32000, amp=0.6):
    """生成 16-bit PCM 波形（相位偏移 0.7 弧度，避免整周期回绕干扰包络判定）。"""
    t = np.arange(n_samples, dtype=np.float64) / float(sr)
    x = amp * np.sin(2 * math.pi * freq * t + 0.7)
    return np.rint(x * 32767.0).astype(np.int16)


def _pcm_bytes(samples, little_endian=True):
    out = array.array("h", samples.tolist())
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def _wav_bytes(samples, sr=32000, channels=1):
    raw = _pcm_bytes(samples)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(raw)
    return buf.getvalue()


def _decode(pcm):
    a = array.array("h")
    a.frombytes(pcm)
    if sys.byteorder != "little":
        a.byteswap()
    return np.asarray(a, dtype=np.int16)


# ---------------------------------------------------------------- 淡出曲线


class TestFadeCurve:
    def test_80ms_余弦曲线单调衰减且尾值严格为0(self):
        sr = 32000
        n = 32000
        fade_len = int(round(sr * 80.0 / 1000.0))
        curve = fade_out_curve(n, fade_len)
        assert curve.shape == (n,)
        body = curve[:n - fade_len]
        tail = curve[n - fade_len:]

        # 1) 淡出区之前增益恒为 1.0
        assert np.allclose(body, 1.0, atol=1e-9)
        # 2) 淡出区首值为 1.0，逐点单调非增
        assert abs(float(tail[0]) - 1.0) < 1e-6
        assert np.all(np.diff(tail) <= 1e-7), "余弦淡出曲线必须单调衰减"
        # 3) 尾样本严格为 0
        assert float(curve[-1]) == 0.0
        # 4) 曲线在中点约 0.5（余弦而非线性）
        mid = float(curve[n - fade_len + fade_len // 2])
        assert 0.4 < mid < 0.6

    def test_淡出长度由_ms_决定(self):
        sr = 32000
        n = sr * 2
        c80 = fade_out_curve(n, int(round(sr * 80.0 / 1000.0)))
        c20 = fade_out_curve(n, int(round(sr * 20.0 / 1000.0)))
        # 80ms 淡出的起始点比 20ms 更早（受影响样本更多）
        assert int(np.argmax(c80 < 1.0)) < int(np.argmax(c20 < 1.0))


class TestApplyFadeOutPcm16:
    def test_淡出区单调衰减_尾样本为0_无爆音(self):
        sr = 32000
        samples = _tone_pcm16(n_samples=sr * 2, sr=sr)
        pcm = _pcm_bytes(samples)
        out = apply_fade_out_pcm16(pcm, sample_rate=sr, channels=1, fade_ms=80.0)
        assert len(out) == len(pcm), "淡出不能改变字节长度"

        y = _decode(out)
        fade_len = int(round(sr * 80.0 / 1000.0))
        head, tail = y[:-fade_len], y[-fade_len:]

        # 1) 淡出区之前的采样原样保留
        assert np.array_equal(head, samples[:-fade_len])
        # 2) 末尾严格为 0
        assert y[-1] == 0
        # 3) 淡出区包络单调衰减：绝对值逐点不比前一采样高（余弦增益天然满足）
        env = np.abs(tail.astype(np.int64))
        src_env = np.abs(samples[-fade_len:].astype(np.int64))
        assert np.all(env <= src_env + 1), "淡出后的绝对值不能超过原始波形"
        # 只在信号幅值足够大的点上验证增益单调衰减（小数值处取整噪声无意义）
        big = src_env >= 2048
        gain = env[big] / src_env[big]
        assert np.all(np.diff(gain) <= 1e-3), "淡出增益必须单调衰减"
        assert gain[0] > gain[len(gain) // 2] > gain[-1]
        # 4) 无爆音：相邻采样差分不超过原始信号本身的最大差分，且尾部几乎为静音
        assert int(np.max(np.abs(np.diff(y.astype(np.int32))))) <= int(
            np.max(np.abs(np.diff(samples.astype(np.int32)))) + 1)
        assert int(np.max(np.abs(y[-16:]))) <= 2
        # 5) 淡出区整体能量显著下降（半余弦窗能量约为原始的一半）
        tail_rms = float(np.sqrt(np.mean(tail.astype(np.float64) ** 2)))
        src_rms = float(np.sqrt(np.mean(samples[-fade_len:].astype(np.float64) ** 2)))
        assert tail_rms < src_rms * 0.8, "淡出区能量应明显下降"

    def test_淡出是幂等的且可重复调用(self):
        samples = _tone_pcm16(n_samples=32000, sr=32000)
        pcm = _pcm_bytes(samples)
        once = apply_fade_out_pcm16(pcm, sample_rate=32000)
        twice = apply_fade_out_pcm16(once, sample_rate=32000)
        assert _decode(twice)[-1] == 0
        # 再次淡出只会更小或相等，不会把尾音抬回去
        y1, y2 = _decode(once), _decode(twice)
        assert np.all(np.abs(y2.astype(np.int32)) <= np.abs(y1.astype(np.int32)))

    def test_淡出时长短于整段_只影响尾部(self):
        samples = _tone_pcm16(n_samples=32000 * 3, sr=32000)
        pcm = _pcm_bytes(samples)
        short = apply_fade_out_pcm16(pcm, sample_rate=32000, fade_ms=20.0)
        long_ = apply_fade_out_pcm16(pcm, sample_rate=32000, fade_ms=80.0)
        assert len(short) == len(long_) == len(pcm)
        y_short, y_long = _decode(short), _decode(long_)
        # 20ms 淡出影响范围更小：更靠前的部分保持原值
        assert np.array_equal(y_short[:-640], samples[:-640])
        assert not np.array_equal(y_long[:-640], samples[:-640])

    def test_立体声按帧淡出_声道同步(self):
        sr = 32000
        mono = _tone_pcm16(n_samples=sr, sr=sr)
        stereo = np.empty(mono.size * 2, dtype=np.int16)
        stereo[0::2] = mono
        stereo[1::2] = mono
        out = apply_fade_out_pcm16(_pcm_bytes(stereo), sample_rate=sr, channels=2)
        y = _decode(out)
        assert len(y) == stereo.size
        # 最后一个立体声帧两声道都必须归零（逐采样取整允许上下 1 LSB 差）
        assert int(abs(y[-1])) <= 1 and int(abs(y[-2])) <= 1
        # 左右声道淡出增益同步（同增益 + 取整，最多 1 LSB 差）
        left = y[0::2].astype(np.int32)
        right = y[1::2].astype(np.int32)
        assert int(np.max(np.abs(left - right))) <= 1

    def test_空输入与脏输入原样返回不抛异常(self):
        assert apply_fade_out_pcm16(b"") == b""
        assert apply_fade_out_pcm16(None) == b""
        odd = b"\x01\x00\x02"       # 3 字节 = 非整帧
        assert apply_fade_out_pcm16(odd) == odd
        # fade_ms <= 0 时不做淡出
        samples = _tone_pcm16(n_samples=1000, sr=32000)
        pcm = _pcm_bytes(samples)
        assert apply_fade_out_pcm16(pcm, sample_rate=32000, fade_ms=0.0) == pcm

    def test_短于淡出时长_整段淡出(self):
        samples = _tone_pcm16(n_samples=200, sr=32000)
        pcm = _pcm_bytes(samples)
        y = _decode(apply_fade_out_pcm16(pcm, sample_rate=32000, fade_ms=80.0))
        assert len(y) == 200
        assert y[-1] == 0
        assert abs(int(y[0])) < abs(int(samples[0])) or int(y[0]) == int(samples[0])


class TestBuildFadeOutWav:
    def test_wav字节淡出后仍是合法wav且尾部为0(self):
        sr = 32000
        samples = _tone_pcm16(n_samples=sr * 2, sr=sr)
        wav = _wav_bytes(samples, sr=sr)
        out = build_fade_out_wav(wav, fade_ms=80.0)
        assert len(out) == len(wav)

        buf = io.BytesIO(out)
        with wave.open(buf, "rb") as w:
            assert w.getframerate() == sr
            assert w.getnchannels() == 1
            assert w.getsampwidth() == 2
            frames = w.readframes(w.getnframes())
        y = _decode(frames)
        assert len(y) == samples.size
        assert y[-1] == 0
        assert np.array_equal(y[:-2560], samples[:-2560])
        assert abs(int(y[-2560 // 2])) < abs(int(samples[-2560 // 2]))

    def test_立体声wav淡出(self):
        sr = 32000
        mono = _tone_pcm16(n_samples=sr, sr=sr)
        stereo = np.empty(mono.size * 2, dtype=np.int16)
        stereo[0::2] = mono
        stereo[1::2] = mono
        wav = _wav_bytes(stereo, sr=sr, channels=2)
        out = build_fade_out_wav(wav, fade_ms=80.0)
        with wave.open(io.BytesIO(out), "rb") as w:
            assert w.getnchannels() == 2
            y = _decode(w.readframes(w.getnframes()))
        assert int(abs(y[-1])) <= 1 and int(abs(y[-2])) <= 1
        left = y[0::2].astype(np.int32)
        right = y[1::2].astype(np.int32)
        assert int(np.max(np.abs(left - right))) <= 1

    def test_非wav与24bit原样返回(self):
        assert build_fade_out_wav(b"") == b""
        assert build_fade_out_wav(b"not a wav file at all") == b"not a wav file at all"
        # 24-bit（sampwidth=3）不支持淡出 → 原样返回
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(3)
            w.setframerate(32000)
            w.writeframes(b"\x10\x20\x30" * 100)
        src = buf.getvalue()
        assert build_fade_out_wav(src, fade_ms=80.0) == src


# ---------------------------------------------------------------- 队列


class _Recorder:
    """记录 play/stop 回调，配合可选阻塞释放播放。"""

    def __init__(self):
        self.played = []
        self.stops = []
        self.lock = threading.Lock()
        self.block = threading.Event()
        self.block.set()
        self.started = threading.Event()

    def play(self, item):
        with self.lock:
            self.played.append(item)
        self.started.set()
        self.block.wait(timeout=2.0)

    def stop(self, fade_ms=80.0):
        with self.lock:
            self.stops.append(fade_ms)


class TestVoicePlaybackQueue:
    def test_enqueue后播放并计入pending与playing(self):
        rec = _Recorder()
        q = VoicePlaybackQueue(rec.play, rec.stop)
        try:
            assert q.pending_count() == 0
            assert q.is_playing() is False
            assert q.enqueue("a.wav") is True
            deadline = time.monotonic() + 2.0
            while not rec.played and time.monotonic() < deadline:
                time.sleep(0.01)
            assert rec.played == ["a.wav"]
            # 播放结束后 is_playing 回到 False
            deadline = time.monotonic() + 2.0
            while q.is_playing() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert q.is_playing() is False
        finally:
            q.close()

    def test_barge_in清空未播队列并递增generation(self):
        rec = _Recorder()
        rec.block.clear()          # 让 play 卡住，模拟「正在播」
        q = VoicePlaybackQueue(rec.play, rec.stop)
        try:
            g0 = q.current_generation()
            q.enqueue("a.wav")
            assert rec.started.wait(timeout=2.0), "播放未开始"
            # 正在播 + 再塞 3 个待播
            for i in range(3):
                q.enqueue("p%d.wav" % i)
            assert q.pending_count() == 3
            assert q.is_playing() is True

            g1 = q.barge_in()
            assert g1 == g0 + 1, "barge_in 必须递增 generation"
            assert q.current_generation() == g1
            assert q.pending_count() == 0, "barge_in 必须立刻清空所有未播队列"
            assert rec.stops == [80.0], "正在播时必须调用 stop_fn(fade_ms=80.0)"
            assert q.is_playing() is False
        finally:
            rec.block.set()
            q.close()

    def test_未播完的旧轮次项被打断后不再播(self):
        rec = _Recorder()
        rec.block.clear()
        q = VoicePlaybackQueue(rec.play, rec.stop)
        try:
            q.enqueue("a.wav")
            assert rec.started.wait(timeout=2.0)
            q.enqueue("b.wav")
            q.enqueue("c.wav")
            q.barge_in()
            rec.block.set()      # 放行那次被打断的播放
            time.sleep(0.2)
            assert rec.played == ["a.wav"], "被打断后旧队列项不能再播: %r" % (rec.played,)
        finally:
            q.close()

    def test_过期turn_id自动丢弃不播(self):
        rec = _Recorder()
        q = VoicePlaybackQueue(rec.play, rec.stop)
        try:
            g = q.current_generation()
            # 当前 generation 的项可以入队
            assert q.enqueue("cur.wav", turn_id=g) is True
            # 模拟异步合成线程：入队前 generation 已被推进
            q.barge_in()
            stale = q.enqueue("stale.wav", turn_id=g)
            assert stale is False, "过期 turn_id 必须被丢弃"
            assert q.pending_count() == 0
            time.sleep(0.15)
            assert "stale.wav" not in rec.played, "过期结果绝不能播"
            # is_stale 供合成线程自查
            assert q.is_stale(g) is True
            assert q.is_stale(q.current_generation()) is False
            assert q.is_stale(None) is False
        finally:
            q.close()

    def test_enqueue_if_current拒绝过期结果(self):
        rec = _Recorder()
        q = VoicePlaybackQueue(rec.play, rec.stop)
        try:
            g = q.current_generation()
            q.barge_in()
            assert q.enqueue_if_current("late.wav", turn_id=g) is False
            assert q.enqueue_if_current("ok.wav", turn_id=q.current_generation()) is True
            deadline = time.monotonic() + 2.0
            while "ok.wav" not in rec.played and time.monotonic() < deadline:
                time.sleep(0.01)
            assert rec.played == ["ok.wav"]
        finally:
            q.close()

    def test_无播放时barge_in安全无异常(self):
        stops = []
        q = VoicePlaybackQueue(lambda item: None, lambda fade_ms=80.0: stops.append(fade_ms))
        try:
            assert q.is_playing() is False
            assert q.pending_count() == 0
            g0 = q.current_generation()
            g1 = q.barge_in()
            g2 = q.barge_in(fade_ms=120.0)
            assert g1 == g0 + 1 and g2 == g0 + 2
            assert stops == [], "没在播就不该调 stop_fn"
            # 没有 stop_fn / play_fn 抛错时也不能把打断路径炸掉
            q2 = VoicePlaybackQueue(lambda item: (_ for _ in ()).throw(RuntimeError("boom")))
            assert q2.barge_in() == 1
            q2.close()
            q3 = VoicePlaybackQueue(lambda item: None, lambda fade_ms=80.0: (_ for _ in ()).throw(OSError("x")))
            assert q3.barge_in() == 1
            q3.close()
        finally:
            q.close()

    def test_barge_in回调里可重入本对象不死锁(self):
        q_holder = {}

        def stop(fade_ms=80.0):
            q_holder["q"].is_playing()
            q_holder["q"].pending_count()
            q_holder["q"].current_generation()

        rec = _Recorder()
        rec.block.clear()
        q = VoicePlaybackQueue(rec.play, stop)
        q_holder["q"] = q
        try:
            q.enqueue("a.wav")
            assert rec.started.wait(timeout=2.0)
            done = threading.Event()

            def do_barge():
                q.barge_in()
                done.set()

            th = threading.Thread(target=do_barge, daemon=True)
            th.start()
            assert done.wait(timeout=2.0), "barge_in 在回调重入时死锁"
        finally:
            rec.block.set()
            q.close()

    def test_并发enqueue与barge_in线程安全(self):
        played = []
        stops = []
        lock = threading.Lock()

        def play(item):
            with lock:
                played.append(item)

        def stop(fade_ms=80.0):
            with lock:
                stops.append(fade_ms)

        q = VoicePlaybackQueue(play, stop)
        errors = []
        errors_lock = threading.Lock()
        stop_flag = threading.Event()

        def producer(idx):
            try:
                for i in range(200):
                    q.enqueue(("p%d-%d" % (idx, i),), turn_id=None)
            except Exception as ex:  # pragma: no cover
                with errors_lock:
                    errors.append(ex)

        def barge_runner():
            try:
                while not stop_flag.is_set():
                    q.barge_in()
                    time.sleep(0.001)
            except Exception as ex:  # pragma: no cover
                with errors_lock:
                    errors.append(ex)

        def observer():
            try:
                while not stop_flag.is_set():
                    q.pending_count()
                    q.is_playing()
                    q.current_generation()
                    time.sleep(0.001)
            except Exception as ex:  # pragma: no cover
                with errors_lock:
                    errors.append(ex)

        threads = [
            threading.Thread(target=producer, args=(i,), daemon=True) for i in range(4)
        ]
        barge_th = threading.Thread(target=barge_runner, daemon=True)
        obs_th = threading.Thread(target=observer, daemon=True)
        for t in threads:
            t.start()
        barge_th.start()
        obs_th.start()
        for t in threads:
            t.join(timeout=10.0)
        stop_flag.set()
        barge_th.join(timeout=5.0)
        obs_th.join(timeout=5.0)
        try:
            assert not errors, "并发下出现异常: %r" % (errors,)
            # 最终状态一致：generation 单调推进，队列不卡死
            g = q.current_generation()
            assert g > 0
            q.barge_in()
            assert q.current_generation() == g + 1
            assert q.pending_count() == 0
        finally:
            q.close()

    def test_默认fade_ms为80(self):
        assert DEFAULT_FADE_MS == 80.0
        rec = _Recorder()
        q = VoicePlaybackQueue(rec.play, rec.stop)
        try:
            assert q.fade_ms() == 80.0
        finally:
            q.close()
        # play_fn 必须可调用
        import pytest
        with pytest.raises(TypeError):
            VoicePlaybackQueue(None)
