# -*- coding: utf-8 -*-
"""流式 TTS 音频拼接与跨句响度锚定。

纯 Python + numpy，不依赖 Qt/PySide6，可在后台线程安全调用。

提供：
  1. active_rms_pcm16：活跃帧门控 RMS（剔除静音段，避免静音占比拉低响度）
  2. generate_breath_room_tone：极微弱环境底噪 / 气口缓冲（非全零，首尾淡入淡出）
  3. overlap_add_pcm16：汉宁窗（raised-cosine）Overlap-Add 拼接，消除接缝咔哒声
  4. StreamingAudioAssembler：跨句滑动窗口活跃 RMS 状态机 + 增益限幅 + 气口填充
"""
from __future__ import annotations

import numpy as np

__all__ = [
    "active_rms_pcm16",
    "generate_breath_room_tone",
    "overlap_add_pcm16",
    "StreamingAudioAssembler",
]

# 活跃帧门控阈值（线性幅值，约 -40 dBFS）
_VAD_FLOOR = 0.01
# 重归一化目标峰值（留约 1 dB 余量防削波）
_PEAK_CEIL = 0.89
# 滑窗长度（句数）
_RMS_WINDOW = 4
# 单步增益变化上限（相对上句）
_MAX_GAIN_RATIO = 2.0
# 无显著语音时向 target 缓慢回落
_NOISE_RELAX = 0.05
# 帧长（秒）
_FRAME_SEC = 0.02
# 滑窗增益步长的原始上限（对 RMS 估计的阻尼 1 + k，越小越稳）
_SOFTNESS = 0.7


def _to_mono_float(pcm_bytes: bytes | bytearray | memoryview) -> np.ndarray:
    """将 16-bit 小端 PCM 字节解码为 [-1, 1] 浮点单声道数组。"""
    if not pcm_bytes:
        return np.zeros(0, dtype=np.float64)
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    raw = np.frombuffer(memoryview(pcm_bytes)[:usable], dtype="<i2")
    return raw.astype(np.float64) / 32768.0


def _to_pcm16(samples: np.ndarray) -> bytes:
    """将浮点数组限幅并编码为 16-bit 小端 PCM 字节。"""
    if samples.size == 0:
        return b""
    clipped = np.clip(samples, -1.0, 1.0) * 32767.0
    return np.rint(clipped).astype("<i2").tobytes()


def _frame_rms(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """按 20 ms 帧切分并返回每帧 RMS；尾部不足帧长时若占比 >=30% 则单独成帧。"""
    if samples.size == 0:
        return np.zeros(0, dtype=np.float64)
    frame_len = max(1, int(sample_rate * _FRAME_SEC))
    n_frames = samples.size // frame_len
    if n_frames == 0:
        return np.array([float(np.sqrt(np.mean(samples * samples)))], dtype=np.float64)
    frames = samples[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    tail = samples[n_frames * frame_len:]
    if tail.size * 100 >= frame_len * 30:
        rms = np.append(rms, float(np.sqrt(np.mean(tail * tail))))
    return rms


def active_rms_pcm16(pcm_bytes: bytes, sample_rate: int = 32000) -> float:
    """活跃帧门控 RMS。

    按 20 ms 帧计算 RMS，剔除低于门限的静音帧，
    返回 sqrt(活跃帧均方功率 × 活跃帧占比)：纯语音不被静音稀释，
    但同时保留活跃占比权重，避免少量噪声帧虚高。全静音返回 0.0。
    """
    samples = _to_mono_float(pcm_bytes)
    if samples.size == 0:
        return 0.0
    rms = _frame_rms(samples, sample_rate)
    active = rms[rms > _VAD_FLOOR]
    if active.size == 0:
        return 0.0
    active_power = float(np.mean(active * active))
    duty = float(active.size) / float(rms.size)
    return float(np.sqrt(active_power * duty))


def generate_breath_room_tone(
    duration_ms: float = 150.0,
    sample_rate: int = 32000,
    noise_db: float = -58.0,
    seed: int = 42,
) -> bytes:
    """生成极微弱自然环境底噪 / 气口缓冲（16-bit PCM）。

    - 非绝对零值：白噪经一阶低通近似粉噪（更接近房间空气感），再叠加 -120 dB 打底
    - 幅值按 noise_db（dBFS）精确锚定
    - 首尾各 10 ms 线性淡入淡出，接缝无爆音
    """
    n = max(1, int(round(sample_rate * duration_ms / 1000.0)))
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n)
    # 一阶低通（向量化循环）近似粉噪，高频更柔和
    alpha, coeff = 0.35, 0.65
    smoothed = np.empty(n, dtype=np.float64)
    smoothed[0] = white[0]
    for i in range(1, n):
        smoothed[i] = alpha * white[i] + coeff * smoothed[i - 1]
    energy = float(np.sqrt(np.mean(smoothed * smoothed)))
    target_rms = 10.0 ** (noise_db / 20.0)
    if energy > 0.0:
        smoothed *= target_rms / energy
    # -120 dB 白噪打底，确保任何情况下字节不全为 0
    smoothed += white * (10.0 ** (-120.0 / 20.0))
    fade = min(max(1, int(sample_rate * 0.01)), n // 2)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, endpoint=False)
        smoothed[:fade] *= ramp
        smoothed[-fade:] *= ramp[::-1]
    return _to_pcm16(smoothed)


def overlap_add_pcm16(
    prev_pcm: bytes,
    next_pcm: bytes,
    sample_rate: int = 32000,
    xfade_ms: float = 50.0,
) -> bytes:
    """汉宁窗（raised-cosine）Overlap-Add 拼接。

    输出长度 = len(prev) + len(next) - len(xfade_bytes)。
    接缝区 prev 权重 1 - w、next 权重 w，w 为余弦上升 0→1，
    即互补的 raised-cosine 交叉淡化，一阶连续、无咔哒声。
    任一句为空时原样返回另一句；过短时自动缩短交叉区。
    """
    prev = _to_mono_float(prev_pcm)
    nxt = _to_mono_float(next_pcm)
    if prev.size == 0:
        return _to_pcm16(nxt)
    if nxt.size == 0:
        return _to_pcm16(prev)
    xfade = min(int(sample_rate * xfade_ms / 1000.0), prev.size, nxt.size)
    if xfade <= 0:
        return _to_pcm16(np.concatenate([prev, nxt]))
    t = (np.arange(xfade, dtype=np.float64) + 0.5) / xfade
    w_in = 0.5 * (1.0 - np.cos(np.pi * t))
    w_out = 1.0 - w_in
    out = np.empty(prev.size + nxt.size - xfade, dtype=np.float64)
    body = prev.size - xfade
    out[:body] = prev[:body]
    out[body : body + xfade] = prev[body:] * w_out + nxt[:xfade] * w_in
    out[body + xfade :] = nxt[xfade:]
    return _to_pcm16(out)


class StreamingAudioAssembler:
    """流式 TTS 跨句响度锚定 + 拼接 + 气口填充装配器。

    状态机：维护滑动窗口（最多 8 句）活跃 RMS 均值 + 平滑增益估计 `_est_gain`。
    每句理想增益 = target / 滑窗均值；实际增益向理想值按步长逼近，
    单步变化被限制（约 1.25x~2.5x 的理想差距），最终夹在 [0.5x, 2.0x]，
    使流式多句朗读的响度平滑收敛、不忽大忽小。

    push_chunk 返回可即时追加播出的 PCM 片段：
    - 首句：归一化后的整句
    - 后续正文句：与上一句做 xfade_ms 汉宁窗 Overlap-Add 后的拼接片段
    - 微反应：保持原增益，不污染正文响度基准，并标记「待填气口」
    - 微反应后的首句正文：自动插入 pause_ms 气口缓冲并 Overlap-Add 衔接
    """

    MIN_GAIN = 0.5
    MAX_GAIN = 2.0
    NOISE_FLOOR = 0.02

    def __init__(
        self,
        sample_rate: int = 32000,
        target_rms: float = 0.14,
        xfade_ms: float = 50.0,
        pause_ms: float = 150.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.target_rms = target_rms
        self.xfade_ms = xfade_ms
        self.pause_ms = pause_ms
        self.reset()

    def reset(self) -> None:
        """清空跨句 RMS 状态、增益与尾音缓存。"""
        self._window: list[float] = []
        self._est_gain: float = 1.0
        self._gain: float = 1.0
        self._tail: bytes = b""
        self._awaiting_pause: bool = False

    # ------------------------------------------------------------------ 属性
    @property
    def estimated_rms(self) -> float:
        """滑动窗口活跃 RMS 均值（0 表示尚未建立基准）。"""
        return float(np.mean(self._window)) if self._window else 0.0

    @property
    def current_gain(self) -> float:
        """最近一次正文句应用的增益系数。"""
        return float(self._gain)

    @property
    def pending_breath(self) -> bool:
        """是否处于「微反应后待填气口」状态。"""
        return self._awaiting_pause

    # ------------------------------------------------------------------ 内部
    def _step_gain(self, rms: float) -> float:
        """根据滑窗均值更新平滑增益估计并返回本句受限增益。"""
        if rms >= self.NOISE_FLOOR:
            self._window.append(rms)
            if len(self._window) > _RMS_WINDOW:
                self._window.pop(0)
        if not self._window:
            self._gain = self._est_gain
            return self._gain
        mean_rms = float(np.mean(self._window))
        ideal = self.target_rms / mean_rms
        # 阻尼步进：对理想/当前估计比按 _SOFTNESS 收缩
        ratio = ideal / self._est_gain
        ratio = min(_MAX_GAIN_RATIO, max(1.0 / _MAX_GAIN_RATIO, ratio))
        self._est_gain *= 1.0 + (ratio - 1.0) * _SOFTNESS
        # 最终增益取理想值的受限版本，并保证与上一句的跳变不超上限
        g = min(self.MAX_GAIN, max(self.MIN_GAIN, ideal))
        prior = self._gain
        g = min(g, prior * _MAX_GAIN_RATIO)
        g = max(g, prior / _MAX_GAIN_RATIO)
        return min(self.MAX_GAIN, max(self.MIN_GAIN, g))

    def _apply_gain(self, samples: np.ndarray, gain: float) -> bytes:
        scaled = samples * gain
        peak = float(np.max(np.abs(scaled))) if scaled.size else 0.0
        if peak > _PEAK_CEIL:
            scaled = scaled * (_PEAK_CEIL / peak)
        return _to_pcm16(scaled)

    # ------------------------------------------------------------------ 公共
    def push_chunk(self, pcm_bytes: bytes, is_reaction: bool = False) -> bytes:
        """归一化本句并返回可即时播出的 PCM 片段。"""
        if not pcm_bytes:
            return b""
        samples = _to_mono_float(pcm_bytes)
        rms = active_rms_pcm16(pcm_bytes, self.sample_rate)

        if is_reaction:
            # 微反应保持原增益（自然小声的「嗯/啊」），不污染正文响度基准
            out = self._apply_gain(samples, self._gain)
            if self._tail:
                out = overlap_add_pcm16(self._tail, out, self.sample_rate, self.xfade_ms)
            self._tail = out
            self._awaiting_pause = True
            return out

        self._gain = self._step_gain(rms)
        out = self._apply_gain(samples, self._gain)

        if self._awaiting_pause:
            fill = generate_breath_room_tone(self.pause_ms, self.sample_rate)
            lead = overlap_add_pcm16(self._tail, fill, self.sample_rate, self.xfade_ms)
            out = overlap_add_pcm16(lead, out, self.sample_rate, self.xfade_ms)
            self._awaiting_pause = False
            self._tail = out
            return out
        if self._tail:
            out = overlap_add_pcm16(self._tail, out, self.sample_rate, self.xfade_ms)
        self._tail = out
        return out

    def flush(self) -> bytes:
        """取出当前尾音缓存并清空拼接缓存（不重置跨句 RMS 状态）。"""
        out = self._tail
        self._tail = b""
        self._awaiting_pause = False
        return out
