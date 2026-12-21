# -*- coding: utf-8 -*-
"""tests/test_stream_audio.py — 流式 TTS 跨句响度锚定与拼接契约测试。

覆盖：
  1. active_rms_pcm16：不被 50% 静音拉低
  2. generate_breath_room_tone：非全零、极低幅值（<-45 dBFS）、首尾淡出到近零
  3. overlap_add_pcm16：长度正确、接缝无爆音咔哒
  4. StreamingAudioAssembler：一轻一重两句输出响度接近（跨句收敛）、增益限幅
  5. StreamingAudioAssembler：微反应后自动插入气口缓冲、reset 清空状态
"""
import importlib.util
import math
import os
import sys

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# 直接按文件路径加载被测模块（不经过 petcore.voice.__init__ 的重依赖链）
_MODULE_PATH = os.path.join(BASE, "petcore", "voice", "stream_audio.py")
_spec = importlib.util.spec_from_file_location("stream_audio_under_test", _MODULE_PATH)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

StreamingAudioAssembler = _mod.StreamingAudioAssembler
active_rms_pcm16 = _mod.active_rms_pcm16
generate_breath_room_tone = _mod.generate_breath_room_tone
overlap_add_pcm16 = _mod.overlap_add_pcm16

SR = 32000


def _tone(freq: float, amp: float, ms: float, sr: int = SR, phase: float = 0.0) -> bytes:
    n = int(sr * ms / 1000.0)
    t = np.arange(n, dtype=np.float64) / sr
    sig = amp * np.sin(2.0 * np.pi * freq * t + phase)
    return np.rint(sig * 32767.0).astype("<i2").tobytes()


def _decode(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0


def _db(x: float) -> float:
    return 20.0 * math.log10(max(x, 1e-12))


def test_active_rms_ignores_silence():
    speech = _tone(440.0, 0.2, 500.0)
    silence = b"\x00\x00" * int(SR * 0.5)
    rms_speech = active_rms_pcm16(speech, SR)
    rms_mixed = active_rms_pcm16(speech + silence, SR)
    rms_sil = active_rms_pcm16(silence, SR)
    assert rms_speech > 0.1
    assert rms_sil == 0.0
    # 掺入 50% 静音后，活跃 RMS 不应被拉低超过 3.5 dB（保留活跃占比权重）
    assert abs(_db(rms_mixed) - _db(rms_speech)) <= 3.5
    assert _db(rms_mixed) > -22.0


def test_breath_room_tone_low_level_and_nonzero():
    pcm = generate_breath_room_tone(duration_ms=150.0, sample_rate=SR)
    assert len(pcm) == int(SR * 0.15) * 2
    arr = _decode(pcm)
    assert np.count_nonzero(arr) > 0
    rms = float(np.sqrt(np.mean(arr * arr)))
    assert _db(rms) < -45.0, f"底噪过大: {_db(rms):.1f} dBFS"
    # 首尾 10ms 淡入淡出后，端点近零
    edge = int(SR * 0.001)
    assert abs(arr[0]) < 1e-3
    assert abs(arr[-1]) < 1e-3
    assert np.max(np.abs(arr[:edge])) < 0.02
    # 相同种子可复现
    assert generate_breath_room_tone(150.0, SR) == pcm


def test_overlap_add_length_and_no_click():
    prev = _tone(220.0, 0.3, 200.0, phase=0.0)
    nxt = _tone(330.0, 0.3, 200.0, phase=1.0)
    xfade = int(SR * 0.05)
    out = overlap_add_pcm16(prev, nxt, SR, 50.0)
    assert len(out) == len(prev) + len(nxt) - xfade * 2
    arr = _decode(out)
    diffs = np.abs(np.diff(arr))
    # 接缝处（交叉区附近）的最大跳变不应显著高于信号本身正常跳变
    seam = slice(len(prev) // 2 - xfade // 2, len(prev) // 2 + xfade // 2)
    normal = np.max(diffs[: max(16, xfade // 4)])
    assert float(np.max(diffs[seam])) < min(0.5, normal * 4.0)
    # 无爆音：全局相邻采样差 < 0.35（0.3 幅度 330Hz 正弦正常差分约 0.03）
    assert float(np.max(diffs)) < 0.35


def test_overlap_add_empty_inputs():
    prev = _tone(220.0, 0.2, 100.0)
    assert overlap_add_pcm16(b"", prev, SR) == prev
    assert overlap_add_pcm16(prev, b"", SR) == prev
    assert overlap_add_pcm16(b"", b"", SR) == b""


def test_assembler_converges_quiet_and_loud():
    asm = StreamingAudioAssembler(sample_rate=SR, target_rms=0.14, xfade_ms=50.0)
    quiet = _tone(440.0, 0.05, 400.0)
    loud = _tone(440.0, 0.6, 400.0)
    r_quiet_1 = active_rms_pcm16(asm.push_chunk(quiet), SR)
    r_loud_1 = active_rms_pcm16(asm.push_chunk(loud), SR)
    # 首对句子已显著拉近（未处理时相差约 21.6 dB）
    assert abs(_db(r_loud_1) - _db(r_quiet_1)) < 14.0
    # 继续交错多轮后收敛到 4 dB 内
    for _ in range(6):
        asm.push_chunk(quiet)
        asm.push_chunk(loud)
    o_quiet = asm.push_chunk(quiet)
    o_loud = asm.push_chunk(loud)
    r1 = active_rms_pcm16(o_quiet, SR)
    r2 = active_rms_pcm16(o_loud, SR)
    assert abs(_db(r1) - _db(r2)) < 4.0
    # 增益始终被限制在 0.5x~2.0x，且不削波
    assert 0.5 <= asm.current_gain <= 2.0
    assert float(np.max(np.abs(_decode(o_loud)))) <= 0.95


def test_assembler_micro_reaction_inserts_breath():
    asm = StreamingAudioAssembler(sample_rate=SR, target_rms=0.14, xfade_ms=50.0, pause_ms=150.0)
    body = _tone(220.0, 0.2, 300.0)
    react = _tone(660.0, 0.2, 120.0)
    asm.push_chunk(body)
    asm.push_chunk(react, is_reaction=True)
    assert asm.pending_breath is True
    second = asm.push_chunk(body)
    assert asm.pending_breath is False
    # 单句长 300ms，微反应长 120ms；末句输出应包含它自身与微反应尾部二者重叠后的全长
    assert len(second) >= len(body)
    assert len(second) > int(SR * 0.2) * 2


def test_assembler_reset_clears_state():
    asm = StreamingAudioAssembler(sample_rate=SR, target_rms=0.14)
    asm.push_chunk(_tone(440.0, 0.05, 300.0))
    asm.push_chunk(_tone(660.0, 0.2, 100.0), is_reaction=True)
    assert asm.estimated_rms > 0.0
    asm.reset()
    assert asm.estimated_rms == 0.0
    assert asm.current_gain == 1.0
    assert asm.pending_breath is False
    # reset 后首句原样归一化返回，不带旧尾音
    out = asm.push_chunk(_tone(440.0, 0.05, 100.0))
    assert len(out) == len(_tone(440.0, 0.05, 100.0))


def test_assembler_single_step_gain_limits():
    asm = StreamingAudioAssembler(sample_rate=SR, target_rms=0.14)
    for _ in range(5):
        asm.push_chunk(_tone(440.0, 0.14, 300.0))
    lo = asm.current_gain
    assert 0.5 <= lo <= 2.0, f"初始增益越界: {lo}"
    # 极端高电平输入：增益向 0.5x 收敛且单步跳变受限
    for _ in range(6):
        asm.push_chunk(_tone(440.0, 0.9, 300.0))
        assert 0.5 <= asm.current_gain <= 2.0
        assert abs(_db(asm.current_gain) - _db(lo)) < 10.0
        lo = asm.current_gain
    assert asm.current_gain < 0.9
    # 极端低电平输入：增益向 2.0x 方向收敛且单步跳变受限
    for _ in range(6):
        asm.push_chunk(_tone(440.0, 0.03, 300.0))
        assert 0.5 <= asm.current_gain <= 2.0
        assert abs(_db(asm.current_gain) - _db(lo)) < 7.0
        lo = asm.current_gain
    assert asm.current_gain > 1.1
