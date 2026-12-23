# -*- coding: utf-8 -*-
"""fish_ws_client.py — Fish Audio 双向 WebSocket 实时合成客户端（MessagePack + 1.5s 首包超时 + 60s 熔断，零 Qt）。"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, Optional

from petcore.voice.fish_tts import (
    DEFAULT_FISH_SAMPLE_RATE,
    FALLBACK_FISH_MODEL,
    _S3_FALLBACK_MODELS,
    fish_tts_stream,
    inject_fish_emotion_tags,
    mark_fish_model_fallback,
    pcm_to_wav,
    resolve_fish_model,
    resolve_fish_sampling,
)

DEFAULT_FISH_WS_URL = "wss://api.fish.audio/v1/tts/live"
DEFAULT_FIRST_CHUNK_TIMEOUT_SEC = 1.5
DEFAULT_NEXT_CHUNK_TIMEOUT_SEC = 8.0
DEFAULT_CIRCUIT_OPEN_SEC = 60.0
DEFAULT_WS_OPEN_TIMEOUT_SEC = 1.5


class FishWsCircuitBreaker:
    """线程安全的 60s 熔断器：WS 超时/断连/429 时立即熔断并无感回退 HTTP Keep-Alive。"""

    def __init__(
        self,
        *,
        open_sec: float = DEFAULT_CIRCUIT_OPEN_SEC,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._open_sec = max(1.0, float(open_sec))
        self._clock = clock or time.monotonic
        self._open_until: float = 0.0
        self._last_reason: str = ""
        self._trip_count: int = 0
        self._lock = threading.Lock()

    def is_open(self) -> bool:
        now = self._clock()
        with self._lock:
            return now < self._open_until

    def remaining_sec(self) -> float:
        now = self._clock()
        with self._lock:
            return max(0.0, self._open_until - now)

    @property
    def last_reason(self) -> str:
        with self._lock:
            return self._last_reason

    @property
    def trip_count(self) -> int:
        with self._lock:
            return self._trip_count

    def trip(self, reason: str = "") -> None:
        now = self._clock()
        with self._lock:
            self._open_until = now + self._open_sec
            self._last_reason = str(reason or "ws_error")
            self._trip_count += 1

    def record_success(self) -> None:
        with self._lock:
            self._open_until = 0.0
            self._last_reason = ""

    def reset(self) -> None:
        with self._lock:
            self._open_until = 0.0
            self._last_reason = ""
            self._trip_count = 0


_DEFAULT_CIRCUIT = FishWsCircuitBreaker(open_sec=DEFAULT_CIRCUIT_OPEN_SEC)


def get_fish_ws_circuit() -> FishWsCircuitBreaker:
    return _DEFAULT_CIRCUIT


def _build_ws_start_payload(
    cfg: dict,
    *,
    sample_rate: int,
    speed: float | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    chunk_length: int | None = None,
) -> dict:
    c = cfg or {}
    ref_id = (c.get("fish_reference_id") or os.environ.get("FISH_AUDIO_REF_ID") or "").strip()
    temp, tp, cl = resolve_fish_sampling(
        c, streaming=True, temperature=temperature, top_p=top_p, chunk_length=chunk_length,
    )
    req: dict = {
        "text": "",
        "format": "pcm",
        "sample_rate": int(sample_rate),
        "normalize": True,
        "latency": "balanced",
        "temperature": temp,
        "top_p": tp,
        "chunk_length": cl,
    }
    if ref_id:
        req["reference_id"] = ref_id
    if speed is not None:
        try:
            sp = max(0.75, min(1.35, float(speed)))
            req["prosody"] = {"speed": round(sp, 2), "volume": 0}
        except (TypeError, ValueError):
            pass
    return {"event": "start", "request": req}


def _pack_msg(obj: dict) -> bytes:
    import ormsgpack
    return bytes(ormsgpack.packb(obj))


def _unpack_msg(raw) -> dict:
    import ormsgpack
    if isinstance(raw, (bytes, bytearray, memoryview)):
        data = ormsgpack.unpackb(bytes(raw))
        return data if isinstance(data, dict) else {}
    return {}


def _open_ws_connection(url: str, headers: dict, open_timeout: float, ws_connect=None):
    if callable(ws_connect):
        return ws_connect(url, additional_headers=headers, open_timeout=open_timeout)
    from websockets.sync.client import connect
    return connect(url, additional_headers=headers, open_timeout=open_timeout)


def _receive_ws_pcm_chunks(
    ws,
    *,
    first_chunk_timeout: float,
    next_chunk_timeout: float,
    should_stop: Callable[[], bool] | None,
    on_pcm_chunk: Callable[[bytes], None] | None,
) -> tuple[bytes, str]:
    pcm_parts: list[bytes] = []
    carry = b""
    got_first = False
    while True:
        if callable(should_stop) and should_stop():
            return b"", "stopped"
        wait_s = first_chunk_timeout if not got_first else next_chunk_timeout
        try:
            raw = ws.recv(timeout=wait_s)
        except TimeoutError:
            return b"", "first_chunk_timeout" if not got_first else "chunk_timeout"
        except Exception as ex:
            if got_first and pcm_parts:
                break
            return b"", "ws_recv_error: %s" % ex

        msg = _unpack_msg(raw)
        ev = str(msg.get("event") or "").strip().lower()
        if ev == "audio":
            audio = msg.get("audio")
            if not audio:
                continue
            data = carry + bytes(audio)
            if len(data) & 1:
                carry, data = data[-1:], data[:-1]
            else:
                carry = b""
            if not data:
                continue
            got_first = True
            pcm_parts.append(data)
            if callable(on_pcm_chunk):
                on_pcm_chunk(data)
        elif ev == "finish":
            break
        elif ev == "error":
            detail = str(msg.get("message") or msg.get("error") or "server_error")
            return b"", "ws_server_error: %s" % detail
    return b"".join(pcm_parts), ""


def fish_ws_tts_stream(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed: float | None = None,
    sample_rate: int = DEFAULT_FISH_SAMPLE_RATE,
    on_pcm_chunk: Optional[Callable[[bytes], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    first_chunk_timeout: float = DEFAULT_FIRST_CHUNK_TIMEOUT_SEC,
    next_chunk_timeout: float = DEFAULT_NEXT_CHUNK_TIMEOUT_SEC,
    circuit: FishWsCircuitBreaker | None = None,
    ws_connect=None,
) -> tuple[bytes | None, str]:
    """通过 wss://api.fish.audio/v1/tts/live (MessagePack) 流式合成 PCM 并封装 WAV。"""
    cb = circuit or _DEFAULT_CIRCUIT
    if cb.is_open():
        return None, "ws_circuit_open"

    c = cfg or {}
    api_key = (c.get("fish_api_key") or os.environ.get("FISH_AUDIO_API_KEY") or "").strip()
    if not api_key:
        return None, "未配置 Fish Audio API Key"
    tagged = inject_fish_emotion_tags(text, emotion=emotion, instruct=instruct)
    if not tagged:
        return None, "空文本"

    sr = max(8000, int(sample_rate or DEFAULT_FISH_SAMPLE_RATE))
    url = (c.get("fish_ws_url") or DEFAULT_FISH_WS_URL).strip()
    model, _req_model = resolve_fish_model(c)
    open_t = max(0.2, min(float(first_chunk_timeout), DEFAULT_WS_OPEN_TIMEOUT_SEC))
    start_payload = _build_ws_start_payload(c, sample_rate=sr, speed=speed)

    def _run_once(cur_model: str) -> tuple[bytes, str, bool]:
        emitted = [False]

        def _cb_chunk(chunk: bytes) -> None:
            emitted[0] = True
            if callable(on_pcm_chunk):
                on_pcm_chunk(chunk)

        headers = {"Authorization": "Bearer %s" % api_key, "model": cur_model}
        try:
            conn = _open_ws_connection(url, headers, open_t, ws_connect=ws_connect)
        except Exception as ex:
            return b"", "ws_connect_error: %s" % ex, False
        try:
            with conn as ws:
                ws.send(_pack_msg(start_payload))
                ws.send(_pack_msg({"event": "text", "text": tagged}))
                ws.send(_pack_msg({"event": "stop"}))
                pcm_bytes, recv_err = _receive_ws_pcm_chunks(
                    ws,
                    first_chunk_timeout=max(0.1, float(first_chunk_timeout)),
                    next_chunk_timeout=max(0.5, float(next_chunk_timeout)),
                    should_stop=should_stop,
                    on_pcm_chunk=_cb_chunk,
                )
                return pcm_bytes, recv_err, emitted[0]
        except Exception as ex:
            return b"", "ws_session_error: %s" % ex, emitted[0]

    pcm_raw, err, emitted_any = _run_once(model)
    if (
        err
        and err not in ("stopped", "first_chunk_timeout", "chunk_timeout")
        and not emitted_any
        and model in _S3_FALLBACK_MODELS
    ):
        mark_fish_model_fallback(model)
        pcm_raw, err, _emitted2 = _run_once(FALLBACK_FISH_MODEL)

    if err == "stopped":
        return None, "stopped"
    if err or len(pcm_raw) < 100:
        cb.trip(err or "ws_empty_audio")
        return None, err or "Fish WS 返回空音频"

    cb.record_success()
    return pcm_to_wav(pcm_raw, sample_rate=sr, channels=1, sample_width=2), ""


def fish_dual_track_stream(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed: float | None = None,
    sample_rate: int = DEFAULT_FISH_SAMPLE_RATE,
    on_pcm_chunk: Optional[Callable[[bytes], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    first_chunk_timeout: float = DEFAULT_FIRST_CHUNK_TIMEOUT_SEC,
    circuit: FishWsCircuitBreaker | None = None,
    ws_connect=None,
    http_stream_fn=None,
) -> tuple[bytes | None, str]:
    """双轨合成：优先 Fish WS（受 1.5s 首包超时 + 60s 熔断保护），失败无感回退 HTTP Keep-Alive。"""
    c = cfg or {}
    cb = circuit or _DEFAULT_CIRCUIT
    use_ws = bool(c.get("fish_ws_enabled", True)) and not cb.is_open()
    if use_ws:
        ws_chunks_emitted = [False]

        def _ws_chunk(chunk: bytes) -> None:
            ws_chunks_emitted[0] = True
            if callable(on_pcm_chunk):
                on_pcm_chunk(chunk)

        wav, err = fish_ws_tts_stream(
            c, text, emotion=emotion, instruct=instruct, speed=speed,
            sample_rate=sample_rate, on_pcm_chunk=_ws_chunk, should_stop=should_stop,
            first_chunk_timeout=first_chunk_timeout, circuit=cb, ws_connect=ws_connect,
        )
        if wav and not err:
            return wav, ""
        if err == "stopped" or (callable(should_stop) and should_stop()):
            return None, "stopped"
        if ws_chunks_emitted[0]:
            return None, err

    fallback = http_stream_fn or fish_tts_stream
    return fallback(
        c, text, emotion=emotion, instruct=instruct, speed=speed,
        sample_rate=sample_rate, on_pcm_chunk=on_pcm_chunk, should_stop=should_stop,
    )


__all__ = [
    "DEFAULT_CIRCUIT_OPEN_SEC",
    "DEFAULT_FIRST_CHUNK_TIMEOUT_SEC",
    "DEFAULT_FISH_WS_URL",
    "FishWsCircuitBreaker",
    "fish_dual_track_stream",
    "fish_ws_tts_stream",
    "get_fish_ws_circuit",
]
