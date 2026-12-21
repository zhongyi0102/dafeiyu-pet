# -*- coding: utf-8 -*-
"""barge_in.py — 80ms 平滑淡出打断（Barge-in）与流式语音播放队列控制器。

纯 Python + numpy/标准库，**禁止导入 PySide6/Qt**（可在任意线程/无 GUI 环境加载）。

三件事：
  1. ``apply_fade_out_pcm16`` 对 16-bit PCM 尾部做 80ms 余弦淡出到 0（无爆音）；
  2. ``build_fade_out_wav`` 对整段 WAV 字节做同样处理；
  3. ``VoicePlaybackQueue`` 线程安全的播放队列：打断时递增 generation、
     立刻清空未播队列、对正在播的调用 ``stop_fn(fade_ms=80.0)``。

设计要点（打断语义）：
  - ``generation`` 单调递增，是「轮次令牌」。异步 TTS 合成线程在把结果交给
    播放队列前先比对 ``current_generation()``，过期的直接丢弃不播。
  - ``barge_in()`` 先在锁内完成 generation++ / 清队列 / 取走当前播放句柄，
    再在锁外调用 ``stop_fn``——避免用户回调里再进锁造成死锁。
  - 无播放时 ``barge_in()`` 是安全空操作（不抛异常、不调 stop_fn）。
"""
import array
import io
import math
import sys
import threading
import wave

from petcore.timeouts import PORT_CHECK, PROC_SHORT

DEFAULT_FADE_MS = 80.0


def fade_out_curve(n_samples, fade_len):
    """余弦淡出增益曲线（float64 ndarray，长度 n_samples）。

    前 n_samples - fade_len 个采样增益恒为 1.0，最后 fade_len 个采样按
    半余弦从 1.0 单调衰减到 0.0，**最后一个采样严格等于 0.0**（保证尾音归零，
    拼接/切断处无直流跳变，不产生爆音）。
    """
    import numpy as np

    n = int(n_samples)
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    gain = np.ones(n, dtype=np.float64)
    k = min(max(int(fade_len), 0), n)
    if k > 1:
        t = np.arange(k, dtype=np.float64) / float(k - 1)
        # 半余弦：t=0 -> 1.0；t=1 -> 0.0；中点 0.5（比线性衰减更顺滑，听感无台阶）
        curve = 0.5 * (1.0 + np.cos(math.pi * t))
        curve[-1] = 0.0
        gain[n - k:] = curve
    elif k == 1:
        gain[n - 1] = 0.0
    return gain


def _fade_samples(samples, channels=1):
    """int16 采样序列级淡出：返回 array('h')（末尾恒为 0）。

    增益曲线**按帧**（channels 个采样一帧）计算，同帧内所有声道共享同一增益，
    这样交错立体声的左右声道不会因相邻采样增益不同而错开。
    入参兼容 array('h') / list / ndarray。
    """
    import numpy as np

    if isinstance(samples, array.array):
        # 注意：不能直接 np.asarray(array) —— numpy 会把 array 当成裸缓冲区重新
        # 解释字节，切片起始偏移非 4 的倍数时会按错位元素类型读，产生伪造的波形。
        if samples.typecode != "h":
            a = np.asarray(samples.tolist(), dtype=np.int16)
        else:
            a = np.frombuffer(samples.tobytes(), dtype=np.int16)
    else:
        a = np.asarray(samples, dtype=np.int16)
    out = array.array("h")
    if a.size == 0:
        return out
    ch = max(1, int(channels or 1))
    n = a.size
    if n % ch:
        # 非整帧：把最后一帧补齐后再算（正常调用不会走到这里）
        n -= n % ch
        if n <= 0:
            return out
        a = a[:n]
    n_frames = n // ch
    curve = fade_out_curve(n_frames, n_frames)
    if ch > 1:
        curve = np.repeat(curve, ch)
    faded = np.rint(a.astype(np.float64) * curve).astype(np.int16)
    faded[-1] = 0
    out.fromlist([int(v) for v in faded.tolist()])
    return out


def apply_fade_out_pcm16(pcm_bytes, sample_rate=32000, channels=1, fade_ms=DEFAULT_FADE_MS):
    """对 16-bit LE PCM 的**末尾/剩余片段**做余弦淡出至 0，返回新字节串。

    pcm_bytes : 裸 PCM；字节数必须能被 (2 * channels) 整除（16-bit 帧对齐）。
    sample_rate/channels : 仅用于按帧长换算淡出帧数（帧 = channels 个采样）。
    fade_ms : 淡出时长；>= 整段时长时整段淡出，否则只淡出尾部这部分。
    异常输入（空、非整帧）按原样返回，绝不抛异常——打断路径必须永远可用。
    """
    try:
        raw = bytes(pcm_bytes or b"")
    except Exception:
        return b""
    if not raw:
        return b""
    ch = max(1, int(channels or 1))
    try:
        sr = max(1, int(sample_rate or 0))
    except Exception:
        sr = 32000
    frame_bytes = 2 * ch
    if len(raw) % frame_bytes:
        # 非整帧的脏数据：不做裁剪，原样返回，避免打断时抛异常打断调用方
        return raw
    try:
        samples = array.array("h")
        samples.frombytes(raw)
        if sys.byteorder != "little":
            samples.byteswap()
        ms = float(fade_ms if fade_ms is not None else DEFAULT_FADE_MS)
        if ms <= 0.0:
            return raw
        n_frames = len(samples) // ch
        fade_frames = int(round(sr * ms / 1000.0))
        if fade_frames <= 0:
            return raw
        if fade_frames >= n_frames:
            n_affected = n_frames
        else:
            n_affected = fade_frames
        n_affected_samples = n_affected * ch
        # 只对"剩余片段"= 尾部 n_affected_samples 个采样算增益，头部原样保留
        cut = len(samples) - n_affected_samples
        out = array.array("h", samples[:cut].tolist())
        out.extend(_fade_samples(samples[cut:], channels=ch))
        if sys.byteorder != "little":
            out.byteswap()
        return out.tobytes()
    except Exception:
        return raw


def build_fade_out_wav(wav_bytes, fade_ms=DEFAULT_FADE_MS):
    """对 WAV 字节做末尾余弦淡出（支持 16-bit 单/多声道），返回新的 WAV 字节。

    非 WAV / 位深不支持 / 解析失败时原样返回，不抛异常。
    """
    try:
        data = bytes(wav_bytes or b"")
    except Exception:
        return b""
    if len(data) < 44:
        return data
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            ch = w.getnchannels()
            sw = w.getsampwidth()
            sr = w.getframerate()
            nframes = w.getnframes()
            params = (ch, sw, sr, nframes)
        if sw != 2 or nframes <= 0:
            return data
    except Exception:
        return data

    ch, sw, sr, nframes = params
    try:
        fade_frames = int(round(sr * float(fade_ms if fade_ms is not None else DEFAULT_FADE_MS) / 1000.0))
        frame_bytes = sw * ch
        total_frames = nframes
        if fade_frames <= 0 or total_frames <= 0:
            return data
        n_affected = min(fade_frames, total_frames)
        # 取 WAV 末尾对应的 PCM 区段（header 长度不固定，按尾部定位最稳）
        tail_start = len(data) - n_affected * frame_bytes
        if tail_start < 0:
            return data
        tail_pcm = data[tail_start:]
        if len(tail_pcm) % frame_bytes:
            return data
        samples = array.array("h")
        samples.frombytes(tail_pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        faded = _fade_samples(samples, channels=ch)
        tail_bytes = faded.tobytes()
        return data[:tail_start] + tail_bytes
    except Exception:
        return data


class VoicePlaybackQueue:
    """线程安全的语音播放队列管理器（barge-in 打断 / 过期轮次丢弃）。

    play_fn(item)      播放一项；item 即 enqueue 时传入的原对象。
    stop_fn(fade_ms=80.0)  打断正在播放的音频（触发 80ms 淡出）。
    fade_ms            淡出时长，barge_in 未显式指定时用它。

    队列只保留「最新一轮」的待播项：一旦 generation 递增，旧轮次的待播项全部作废。
    """

    def __init__(self, play_fn, stop_fn=None, fade_ms=DEFAULT_FADE_MS):
        if not callable(play_fn):
            raise TypeError("play_fn 必须是可调用对象")
        self._play_fn = play_fn
        self._stop_fn = stop_fn
        self._fade_ms = float(fade_ms if fade_ms is not None else DEFAULT_FADE_MS)
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._pending = []
        self._generation = 0
        self._playing = False
        self._play_token = 0
        self._worker = None
        self._closed = False

    # ---------- 查询 ----------
    def current_generation(self):
        """当前轮次令牌；异步 TTS 线程合成完应先比对它，过期则丢弃结果不播。"""
        with self._lock:
            return self._generation

    def is_stale(self, turn_id):
        """turn_id 是否已过期（None 表示「不带轮次」——任何时候都不算过期）。"""
        if turn_id is None:
            return False
        with self._lock:
            return turn_id != self._generation

    def is_playing(self):
        with self._lock:
            return bool(self._playing)

    def pending_count(self):
        with self._lock:
            return len(self._pending)

    def fade_ms(self):
        with self._lock:
            return self._fade_ms

    def set_play_fn(self, play_fn):
        """更换底层播放器（例如 Qt 播放器就绪后注入）。"""
        if not callable(play_fn):
            raise TypeError("play_fn 必须是可调用对象")
        with self._lock:
            self._play_fn = play_fn

    def set_stop_fn(self, stop_fn):
        with self._lock:
            self._stop_fn = stop_fn

    # ---------- 入队 ----------
    def enqueue(self, item, turn_id=None):
        """入队一个待播项（wav_path / wav_bytes 都支持，带 turn_id）。

        返回 True 表示已入队；返回 False 表示该项属于已被打断的过期轮次
        （由调用方按业务决定是否记录日志）。过期的 turn 不会唤醒播放线程。
        队列中的旧轮次待播项会被丢弃，只保留最新 generation 的项。
        """
        with self._lock:
            if self._closed:
                return False
            if turn_id is not None and turn_id != self._generation:
                return False
            if self._pending and self._pending[0][0] != self._generation:
                self._pending.clear()
            self._pending.append((self._generation, item))
            self._ensure_worker_locked()
            self._cond.notify()
            return True

    def enqueue_if_current(self, item, turn_id=None, faded=False):
        """同 enqueue，但要求调用方先确认 generation；faded=True 则对 wav 做淡出处理。"""
        with self._lock:
            cur = self._generation
        if turn_id is not None and turn_id != cur:
            return False
        if faded:
            item = self._fade_item(item)
        return self.enqueue(item, turn_id=turn_id)

    # ---------- 打断 ----------
    def barge_in(self, fade_ms=None):
        """打断：generation++、清空未播队列、对正在播的触发 stop_fn(fade_ms)。

        返回本次打断后的 generation（int）。无播放时是安全的空操作。
        """
        with self._lock:
            self._generation += 1
            gen = self._generation
            self._pending.clear()
            was_playing = self._playing
            stop_fn = self._stop_fn
            eff_ms = float(fade_ms if fade_ms is not None else self._fade_ms)
            # 立刻标记非播放：正在播的那次调用马上返回，其结果按 token 不匹配丢弃
            self._playing = False
            self._cond.notify_all()
        if was_playing and callable(stop_fn):
            # 锁外调用：用户回调里再调本对象方法不会死锁
            try:
                stop_fn(fade_ms=DEFAULT_FADE_MS if eff_ms <= 0 else eff_ms)
            except Exception:
                pass
        return gen

    # ---------- 生命周期 ----------
    def close(self):
        """停止队列（不递增 generation，只让后台线程退出）。"""
        with self._lock:
            self._closed = True
            self._pending.clear()
            self._cond.notify_all()
        w = self._worker
        self._worker = None
        if w is not None and w is not threading.current_thread():
            w.join(timeout=PROC_SHORT)

    # ---------- 内部 ----------
    def _fade_item(self, item):
        """对入队项做淡出预处理（bytes 直接处理，str/os.PathLike 读文件后处理）。"""
        try:
            if isinstance(item, (bytes, bytearray, memoryview)):
                return build_fade_out_wav(bytes(item), fade_ms=self._fade_ms)
            if isinstance(item, str):
                with open(item, "rb") as f:
                    return build_fade_out_wav(f.read(), fade_ms=self._fade_ms)
        except Exception:
            pass
        return item

    def _ensure_worker_locked(self):
        w = self._worker
        if w is not None and w.is_alive() and not self._closed:
            return
        self._worker = threading.Thread(
            target=self._run, name="dfy-voice-queue", daemon=True)
        self._worker.start()

    def _run(self):
        while True:
            with self._lock:
                while not self._pending and not self._closed:
                    self._cond.wait(timeout=PORT_CHECK * 0.5)
                if self._closed:
                    return
                gen, item = self._pending.pop(0)
                if gen != self._generation:
                    continue
                self._play_token += 1
                token = self._play_token
                self._playing = True
                play_fn = self._play_fn
            try:
                play_fn(item)
            except Exception:
                pass
            finally:
                with self._lock:
                    if self._playing and token == self._play_token:
                        self._playing = False
