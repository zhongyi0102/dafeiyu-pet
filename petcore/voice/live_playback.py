# -*- coding: utf-8 -*-
"""live_playback.py — LiveVoiceSession 真实声卡播放、80ms 余弦淡出、连续分句合成与听觉截断。

纯 Python + numpy/标准库 + 可选 sounddevice，严禁导入 PySide6/Qt 或上层 UI 模块。
"""
from __future__ import annotations

import io
import math
import os
import queue
import re
import threading
import wave
from typing import Callable, Optional

import numpy as np

from petcore.timeouts import PORT_CHECK, PROC_SHORT
from petcore.voice.barge_in import DEFAULT_FADE_MS

__all__ = [
    "LiveAudioPlayer",
    "LiveTurnSynthWorker",
    "concat_wav_chunks",
    "has_spoken_content",
    "stream_fish_to_player",
    "truncate_last_assistant_message",
]

_BLOCK_FRAMES = 512
_NOISE_STRIP_RE = re.compile(r"[\s\W_]+")


def has_spoken_content(text: str) -> bool:
    """过滤仅含空白/标点的噪声识别结果（如 '.' / '。'），至少含一个汉字/字母/数字才返回 True。"""
    return bool(_NOISE_STRIP_RE.sub("", text or ""))


def _extract_wav_bytes(item) -> bytes:
    """从 bytes / dict(wav_bytes/path) / 文件路径提取 WAV 字节。"""
    if isinstance(item, (bytes, bytearray, memoryview)):
        return bytes(item)
    if isinstance(item, dict):
        raw = item.get("wav_bytes")
        if raw:
            return bytes(raw)
        path = item.get("path") or ""
        if path and os.path.isfile(path):
            with open(path, "rb") as f:
                return f.read()
        return b""
    if isinstance(item, str) and os.path.isfile(item):
        with open(item, "rb") as f:
            return f.read()
    return b""


def _decode_wav_f32(wav_bytes: bytes) -> tuple[np.ndarray, int, int]:
    """将 16-bit PCM WAV 解码为 float32 (n_frames, channels)、sample_rate、channels。"""
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        ch = max(1, int(w.getnchannels() or 1))
        sw = int(w.getsampwidth() or 2)
        sr = max(1, int(w.getframerate() or 32000))
        raw = w.readframes(w.getnframes())
    if sw != 2 or not raw:
        return np.zeros((0, ch), dtype=np.float32), sr, ch
    usable = len(raw) - (len(raw) % (2 * ch))
    if usable <= 0:
        return np.zeros((0, ch), dtype=np.float32), sr, ch
    arr = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
    return arr.reshape(-1, ch), sr, ch


def _apply_pcm16_gain(
    raw_pcm: bytes, channels: int, vol: float, fade: dict,
) -> tuple[bytes, int, bool]:
    """对 16-bit PCM 块施加音量与可选余弦淡出，返回 (处理后字节, 帧数, 是否已淡出结束)。"""
    arr = np.frombuffer(raw_pcm, dtype="<i2").astype(np.float32).reshape(-1, channels)
    n_frames = int(arr.shape[0])
    if n_frames <= 0:
        return b"", 0, False
    if vol != 1.0:
        arr = arr * np.float32(vol)
    finished = False
    if fade["active"]:
        flen = fade["len"]
        fpos = fade["pos"]
        use = min(n_frames, max(0, flen - fpos))
        if use > 0:
            idx = np.arange(fpos, fpos + use, dtype=np.float32)
            gain = 0.5 * (1.0 + np.cos(math.pi * (idx / float(max(1, flen - 1)))))
            if fpos + use >= flen:
                gain[-1] = 0.0
            arr = arr[:use] * gain[:, None]
            fade["pos"] = fpos + use
            n_frames = use
        else:
            arr = arr[:0]
            n_frames = 0
        if fade["pos"] >= flen:
            finished = True
    if n_frames <= 0:
        return b"", 0, finished
    out = np.clip(np.rint(arr), -32768.0, 32767.0).astype("<i2").tobytes()
    return out, n_frames, finished


def concat_wav_chunks(chunks: list[bytes]) -> bytes:
    """将多段同格式 16-bit PCM WAV 拼接为单段完整 WAV（单段直接原样返回）。"""
    valid = [bytes(c) for c in (chunks or []) if c]
    if not valid:
        return b""
    if len(valid) == 1:
        return valid[0]
    params = None
    pcm_parts = []
    for data in valid:
        try:
            with wave.open(io.BytesIO(data), "rb") as w:
                p = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                frames = w.readframes(w.getnframes())
            if params is None:
                params = p
                pcm_parts.append(frames)
            elif p == params:
                pcm_parts.append(frames)
        except Exception:
            continue
    if params is None or not pcm_parts:
        return valid[0]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(params[0])
        out.setsampwidth(params[1])
        out.setframerate(params[2])
        out.writeframes(b"".join(pcm_parts))
    return buf.getvalue()


class LiveAudioPlayer:
    """基于 sounddevice 的阻塞式分句播放器，支持跨线程 80ms 余弦淡出打断与进度追踪。"""

    def __init__(
        self,
        volume_getter: Optional[Callable[[], float]] = None,
        sd_module=None,
    ) -> None:
        self._volume_getter = volume_getter or (lambda: 80.0)
        self._sd = sd_module
        self._lock = threading.Lock()
        self._playing = False
        self._played_frames = 0
        self._total_frames = 0
        self._last_ratio = 0.0
        self._fade_requested = False
        self._fade_ms = float(DEFAULT_FADE_MS)
        self._done_ev: Optional[threading.Event] = None
        self._pcm_observer: Optional[Callable[[bytes, int], None]] = None

    def set_pcm_observer(self, fn: Optional[Callable[[bytes, int], None]]) -> None:
        """注册/注销扬声器参考 PCM 回调 fn(pcm16_bytes, sample_rate)。"""
        with self._lock:
            self._pcm_observer = fn if callable(fn) else None

    def _notify_pcm_observer(self, pcm16: bytes, sample_rate: int) -> None:
        obs = self._pcm_observer
        if obs is None or not pcm16:
            return
        try:
            obs(pcm16, sample_rate)
        except Exception:
            pass

    def _get_sd(self):
        if self._sd is not None:
            return self._sd
        try:
            import sounddevice as sd
            self._sd = sd
            return sd
        except Exception:
            return None

    def _volume_scale(self, override=None) -> float:
        try:
            v = float(self._volume_getter() if override is None else override)
        except Exception:
            v = 80.0
        return max(0.0, min(1.0, v / 100.0))

    def is_playing(self) -> bool:
        with self._lock:
            return bool(self._playing)

    def played_ratio(self) -> float:
        """返回当前（或刚结束/刚被打断）话语的已播放比例 [0.0, 1.0]。"""
        with self._lock:
            if self._total_frames > 0:
                return max(0.0, min(1.0, self._played_frames / float(self._total_frames)))
            return max(0.0, min(1.0, self._last_ratio))

    def _make_callback(self, samples, sr, n_frames, done_ev, cb_stop):
        state = {"pos": 0, "fading": False, "fade_pos": 0, "fade_len": 1}

        def callback(outdata, frames, _time_info, _status):
            outdata.fill(0.0)
            pos = state["pos"]
            if pos >= n_frames:
                done_ev.set()
                raise cb_stop()
            with self._lock:
                req_fade = self._fade_requested
                req_ms = self._fade_ms
            if req_fade and not state["fading"]:
                state["fading"] = True
                state["fade_pos"] = 0
                state["fade_len"] = max(1, int(round(sr * max(0.0, req_ms) / 1000.0)))

            take = min(frames, n_frames - pos)
            chunk = samples[pos:pos + take]
            finished = False
            written_n = 0
            if state["fading"]:
                flen, fpos = state["fade_len"], state["fade_pos"]
                use = min(take, max(0, flen - fpos))
                if use > 0:
                    idx = np.arange(fpos, fpos + use, dtype=np.float32)
                    gain = 0.5 * (1.0 + np.cos(math.pi * (idx / float(max(1, flen - 1)))))
                    if fpos + use >= flen:
                        gain[-1] = 0.0
                    outdata[:use] = chunk[:use] * gain[:, None]
                    state["fade_pos"] = fpos + use
                    pos += use
                    written_n = use
                if state["fade_pos"] >= flen or pos >= n_frames:
                    finished = True
            else:
                outdata[:take] = chunk
                pos += take
                written_n = take
                if pos >= n_frames:
                    finished = True

            if written_n > 0 and self._pcm_observer is not None:
                blk = outdata[:written_n]
                mono = blk[:, 0] if blk.shape[1] == 1 else np.mean(blk, axis=1)
                pcm16 = np.round(np.clip(mono, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                self._notify_pcm_observer(pcm16, sr)

            state["pos"] = pos
            with self._lock:
                self._played_frames = pos
                self._last_ratio = min(1.0, pos / float(n_frames))
            if finished:
                done_ev.set()
                raise cb_stop()

        return callback

    def play(self, item) -> bool:
        """播放一段 WAV（在 dfy-voice-queue 线程内同步等待至播完或淡出停止）。"""
        if os.environ.get("DFY_TEST_MODE") == "1":
            return False
        wav_bytes = _extract_wav_bytes(item)
        if not wav_bytes:
            return False
        sd = self._get_sd()
        if sd is None:
            return False
        try:
            samples, sr, ch = _decode_wav_f32(wav_bytes)
        except Exception:
            return False
        n_frames = int(samples.shape[0])
        if n_frames <= 0:
            return False

        vol_override = item.get("volume") if isinstance(item, dict) else None
        vol = self._volume_scale(override=vol_override)
        if vol != 1.0:
            samples = samples * np.float32(vol)

        done_ev = threading.Event()
        with self._lock:
            self._playing = True
            self._played_frames = 0
            self._total_frames = n_frames
            self._last_ratio = 0.0
            self._fade_requested = False
            self._fade_ms = float(DEFAULT_FADE_MS)
            self._done_ev = done_ev

        cb_stop = getattr(sd, "CallbackStop", StopIteration)
        callback = self._make_callback(samples, sr, n_frames, done_ev, cb_stop)
        try:
            with sd.OutputStream(
                samplerate=sr,
                channels=ch,
                dtype="float32",
                blocksize=_BLOCK_FRAMES,
                callback=callback,
                finished_callback=done_ev.set,
            ):
                done_ev.wait()
            return self._played_frames > 0
        except Exception as ex:
            try:
                from petcore.consts import log as _log
                _log("[语音] LiveAudioPlayer 播放失败: %s: %s" % (type(ex).__name__, ex))
            except Exception:
                pass
            return False
        finally:
            with self._lock:
                if self._total_frames > 0:
                    self._last_ratio = min(
                        1.0, self._played_frames / float(self._total_frames))
                self._playing = False
                if self._done_ev is done_ev:
                    self._done_ev = None

    def _write_pcm_blocks(
        self, stream, buf: bytearray, ch: int, sr: int, vol: float, fade: dict, *, flush_all: bool,
    ) -> bool:
        """从 buf 按小块写入 RawOutputStream；若触发淡出并完成返回 True。"""
        frame_bytes = 2 * ch
        block_bytes = _BLOCK_FRAMES * frame_bytes
        while len(buf) >= (frame_bytes if flush_all else block_bytes):
            take_bytes = min(len(buf) - (len(buf) % frame_bytes), block_bytes)
            if take_bytes <= 0:
                break
            raw_block = bytes(buf[:take_bytes])
            del buf[:take_bytes]
            with self._lock:
                req_fade = self._fade_requested
                req_ms = self._fade_ms
            if req_fade and not fade["active"]:
                fade["active"] = True
                fade["pos"] = 0
                fade["len"] = max(1, int(round(sr * max(0.0, req_ms) / 1000.0)))
            out_bytes, n_written, done = _apply_pcm16_gain(raw_block, ch, vol, fade)
            if out_bytes:
                stream.write(out_bytes)
                if self._pcm_observer is not None:
                    ref_bytes = out_bytes
                    if ch > 1:
                        arr = np.frombuffer(out_bytes, dtype="<i2").reshape(-1, ch)
                        ref_bytes = np.mean(arr, axis=1).astype("<i2").tobytes()
                    self._notify_pcm_observer(ref_bytes, sr)
                with self._lock:
                    self._played_frames += n_written
            if done:
                return True
        return False

    def play_pcm_stream(
        self,
        chunk_iter,
        sample_rate: int = 44100,
        volume: float | None = 80,
        *,
        channels: int = 1,
        prebuffer_ms: float = 150.0,
    ) -> bool:
        """流式播放 s16le PCM 迭代器：攒够首 ~150ms 立即开播，支持 80ms 余弦淡出打断。"""
        if os.environ.get("DFY_TEST_MODE") == "1":
            return False
        sd = self._get_sd()
        if sd is None or chunk_iter is None:
            return False

        sr = max(8000, int(sample_rate or 44100))
        ch = max(1, int(channels or 1))
        frame_bytes = 2 * ch
        prebuf_bytes = max(
            frame_bytes,
            int(round(sr * max(0.0, float(prebuffer_ms)) / 1000.0)) * frame_bytes,
        )
        vol = self._volume_scale(override=volume)
        it = iter(chunk_iter)
        buf = bytearray()
        done_ev = threading.Event()
        with self._lock:
            self._playing = True
            self._played_frames = 0
            self._total_frames = 0
            self._last_ratio = 0.0
            self._fade_requested = False
            self._fade_ms = float(DEFAULT_FADE_MS)
            self._done_ev = done_ev

        fade = {"active": False, "pos": 0, "len": 1}
        played_any = False
        try:
            # 预缓冲首 ~150ms，无需等待完整音频下载即可开播
            exhausted = False
            while len(buf) < prebuf_bytes:
                with self._lock:
                    if self._fade_requested:
                        return False
                try:
                    chunk = next(it)
                except StopIteration:
                    exhausted = True
                    break
                if chunk:
                    buf.extend(chunk)

            if len(buf) < frame_bytes:
                return False

            with sd.RawOutputStream(
                samplerate=sr,
                channels=ch,
                dtype="int16",
                blocksize=_BLOCK_FRAMES,
            ) as stream:
                played_any = True
                if self._write_pcm_blocks(stream, buf, ch, sr, vol, fade, flush_all=exhausted):
                    return True
                if not exhausted:
                    for chunk in it:
                        if chunk:
                            buf.extend(chunk)
                        if self._write_pcm_blocks(stream, buf, ch, sr, vol, fade, flush_all=False):
                            return True
                    self._write_pcm_blocks(stream, buf, ch, sr, vol, fade, flush_all=True)
            return played_any
        except Exception:
            return False
        finally:
            close_it = getattr(it, "close", None)
            if callable(close_it):
                try:
                    close_it()
                except Exception:
                    pass
            with self._lock:
                self._playing = False
                if played_any and self._last_ratio == 0.0:
                    self._last_ratio = 1.0
                if self._done_ev is done_ev:
                    self._done_ev = None
            done_ev.set()

    def play_file_async(self, path: str, volume: float = 80.0) -> bool:
        """在后台线程播放本地 WAV 文件（线程安全，可从任意工作线程调用）。"""
        if os.environ.get("DFY_TEST_MODE") == "1":
            return False
        if not path or not os.path.isfile(path):
            return False
        if self._get_sd() is None:
            return False
        self.stop(fade_ms=25.0)
        threading.Thread(
            target=self.play,
            args=({"path": path, "volume": volume},),
            name="dfy-voice-file",
            daemon=True,
        ).start()
        return True

    def stop(self, fade_ms: float = DEFAULT_FADE_MS) -> bool:
        """触发余弦淡出停止，并短暂等待淡出完成（绝不长时间阻塞调用线程）。"""
        ms = float(fade_ms if fade_ms is not None else DEFAULT_FADE_MS)
        with self._lock:
            if not self._playing:
                return False
            self._fade_ms = max(0.0, ms)
            self._fade_requested = True
            ev = self._done_ev
        if ev is not None:
            wait_sec = min(PROC_SHORT, max(PORT_CHECK * 0.2, ms / 1000.0 + 0.12))
            ev.wait(timeout=wait_sec)
        with self._lock:
            self._playing = False
        return True


def stream_fish_to_player(
    cfg: dict, text: str, player: Optional[LiveAudioPlayer],
    should_stop: Optional[Callable[[], bool]] = None, *,
    sample_rate: int = 44100, prebuffer_ms: float = 150.0, fish_stream_fn=None,
) -> tuple[Optional[bytes], str, bool]:
    """Fish PCM 直通 LiveAudioPlayer：首包即播并返回完整 WAV。"""
    if os.environ.get("DFY_TEST_MODE") == "1" or player is None:
        return None, "", False
    stop_cb = should_stop if callable(should_stop) else (lambda: False)
    if stop_cb():
        return None, "stale", False
    if fish_stream_fn is None:
        from petcore.voice.fish_tts import fish_tts_stream
        fish_stream_fn = fish_tts_stream
    sr = max(8000, int(sample_rate or 44100))
    pcm_q: queue.Queue[Optional[bytes]] = queue.Queue()
    play_done, played = threading.Event(), [False]

    def _iter():
        while not stop_cb():
            try:
                c = pcm_q.get(timeout=PORT_CHECK * 0.05)
            except queue.Empty:
                continue
            if c is None:
                return
            yield c

    def _play():
        try:
            if player.is_playing():
                player.stop(fade_ms=25.0)
            played[0] = bool(player.play_pcm_stream(
                _iter(), sample_rate=sr, volume=cfg.get("volume", 80), prebuffer_ms=prebuffer_ms))
        except Exception:
            played[0] = False
        finally:
            play_done.set()

    threading.Thread(target=_play, name="dfy-fish-pcm-play", daemon=True).start()
    try:
        wav, err = fish_stream_fn(
            cfg, text, sample_rate=sr, on_pcm_chunk=pcm_q.put,
            should_stop=lambda: bool(stop_cb() or play_done.is_set()),
        )
    except Exception as ex:
        wav, err = None, "Fish Audio 流式异常: %s" % ex
    finally:
        pcm_q.put(None)
    while not play_done.wait(timeout=PORT_CHECK * 0.05):
        if stop_cb():
            try:
                player.stop(fade_ms=DEFAULT_FADE_MS)
            except Exception:
                pass
            play_done.wait(timeout=PORT_CHECK)
            break
    if stop_cb():
        return None, "stale", False
    return (bytes(wav), "", bool(played[0])) if (wav and not err) else (None, str(err or "empty"), False)


class LiveTurnSynthWorker:
    """单轮串行流式分句合成队列：按序合成全部句子、自动过滤过期轮次并缓存整轮 WAV。"""

    def __init__(
        self, turn_id: int, live_bridge,
        synth_fn: Callable[[str], tuple[Optional[bytes], str]],
        stream_synth_fn: Optional[Callable[[str, Callable[[], bool]], tuple[Optional[bytes], str, bool]]] = None,
    ) -> None:
        self.turn_id = int(turn_id)
        self._lb = live_bridge
        self._synth_fn = synth_fn
        self._stream_synth_fn = stream_synth_fn
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._wavs: list[bytes] = []
        self._enqueued = 0
        self._failed = False
        self._started = False
        self._finished = False
        self._done_ev = threading.Event()

    def _ensure_started_locked(self) -> None:
        if self._started:
            return
        self._started = True
        threading.Thread(
            target=self._run, name="dfy-live-synth", daemon=True).start()

    def enqueue(self, sentences: list[str]) -> int:
        added = 0
        with self._lock:
            if self._finished:
                return 0
            for s in sentences or []:
                txt = (s or "").strip()
                if not txt:
                    continue
                self._enqueued += 1
                self._q.put(txt)
                added += 1
            if added > 0:
                self._ensure_started_locked()
        return added

    def finish(self, tail_sentences: Optional[list[str]] = None) -> None:
        with self._lock:
            if self._finished:
                return
            for s in tail_sentences or []:
                txt = (s or "").strip()
                if not txt:
                    continue
                self._enqueued += 1
                self._q.put(txt)
            self._finished = True
            if self._enqueued == 0 and not self._started:
                self._done_ev.set()
                return
            self._ensure_started_locked()
            self._q.put(None)

    def _mark_failed(self) -> None:
        with self._lock:
            self._failed = True

    def _run(self) -> None:
        try:
            while True:
                item = self._q.get()
                if item is None:
                    return
                if self._lb.is_stale(self.turn_id):
                    return self._mark_failed()
                wav, err, already_played = None, "", False
                if callable(self._stream_synth_fn):
                    try:
                        res = self._stream_synth_fn(item, lambda: bool(self._lb.is_stale(self.turn_id)))
                        if isinstance(res, tuple) and len(res) >= 3:
                            wav, err = res[0], str(res[1] or "")
                            already_played = bool(res[2]) and not err and bool(wav)
                    except Exception:
                        wav, err, already_played = None, "stream_synth_error", False
                    if self._lb.is_stale(self.turn_id):
                        return self._mark_failed()
                if not already_played and (err or not wav):
                    try:
                        wav, err = self._synth_fn(item)
                    except Exception:
                        wav, err = None, "synth_error"
                if self._lb.is_stale(self.turn_id):
                    return self._mark_failed()
                if err or not wav:
                    self._mark_failed()
                    continue
                wav_bytes = bytes(wav)
                with self._lock:
                    self._wavs.append(wav_bytes)
                if not already_played:
                    try:
                        self._lb.submit_synthesized_wav(self.turn_id, wav_bytes)
                    except Exception:
                        pass
        finally:
            self._done_ev.set()

    def wait_and_collect(self, timeout: float = PROC_SHORT) -> tuple[bytes, bool]:
        """等待本轮全部分句合成完毕，返回 (拼接后完整 WAV, 是否完整无错且未过期)。"""
        if not self._done_ev.wait(timeout=timeout):
            return b"", False
        with self._lock:
            ok = (
                not self._failed
                and self._enqueued > 0
                and len(self._wavs) == self._enqueued
                and not self._lb.is_stale(self.turn_id)
            )
            chunks = list(self._wavs) if ok else []
        if not ok:
            return b"", False
        return concat_wav_chunks(chunks), True


def truncate_last_assistant_message(messages, played_ratio: float) -> bool:
    """打断时按已播放比例截断当前会话中最后一条 assistant 回复。返回是否修改了消息。"""
    if not messages:
        return False
    try:
        ratio = float(played_ratio)
    except (TypeError, ValueError):
        return False
    if not (0.0 < ratio < 0.95):
        return False
    from petcore.voice.voice_input import DEFAULT_MARKER, truncate_spoken_history
    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "user":
            return False
        if role != "assistant":
            continue
        content = (msg.get("content") or "").strip()
        if not content:
            continue
        if content.endswith(DEFAULT_MARKER):
            return False
        new_content = truncate_spoken_history(content, ratio)
        if new_content != content:
            msg["content"] = new_content
            return True
        return False
    return False
