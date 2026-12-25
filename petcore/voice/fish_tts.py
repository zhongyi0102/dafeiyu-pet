# -*- coding: utf-8 -*-
"""fish_tts.py — Fish Audio 云端高拟真语音引擎（支持 s2.1-pro-free / s3-pro + 专属克隆音色，无 Qt）。

特点：
  - 原生行内副语言与情绪标签（[soft tone] / [sigh] / [chuckle] / [pause] / [sad] 等）
  - 自动修复 Fish Audio 流式 WAV 响应的 0xFFFFFFFF 长度占位头
  - 断网 / 402 欠费 / 超时时由调用方无感回退本地离线 GPT-SoVITS v2Pro
"""
from __future__ import annotations

import io
import os
import re
import struct
import threading
import wave

from petcore.timeouts import LOOK_VISION
from petcore.voice.prosody_prep import prepare_fish_prosody
from petcore.voice.fish_policy import (
    DEFAULT_FISH_MODEL,  # noqa: F401
    DEFAULT_FISH_SAMPLE_RATE,
    DEFAULT_FISH_URL,
    FALLBACK_FISH_MODEL,
    _FALLBACK_STATUS_CODES,
    _S3_FALLBACK_MODELS,
    mark_fish_model_fallback,
    normalize_fish_cfg,  # noqa: F401
    reset_fish_model_fallback,  # noqa: F401
    resolve_fish_model,
    resolve_fish_sampling,
)

_SESSION_LOCK = threading.Lock()
_FISH_SESSION = None


def _get_fish_session():
    """模块级线程安全 requests.Session（复用 HTTP Keep-Alive 连接池，消除每句 TLS 握手）。"""
    global _FISH_SESSION
    with _SESSION_LOCK:
        if _FISH_SESSION is None:
            import requests
            from requests.adapters import HTTPAdapter

            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            _FISH_SESSION = sess
        return _FISH_SESSION


def _http_post(url: str, *, headers: dict, json: dict, timeout: float, stream: bool = False):
    """通过模块级 Session 发 POST；若单测 monkeypatch 了 requests.post 则自动兼容。"""
    import requests
    import requests.api as _req_api

    if getattr(requests, "post", None) is not _req_api.post:
        return requests.post(url, headers=headers, json=json, timeout=timeout, stream=stream)
    return _get_fish_session().post(
        url, headers=headers, json=json, timeout=timeout, stream=stream,
    )

_EMO_TO_TAG = {
    "sad": "[soft tone]",
    "gentle": "[soft tone]",
    "shy": "[soft tone]",
    "sleepy": "[soft tone]",
    "happy": "[happy]",
    "excited": "[excited]",
    "angry": "[angry]",
}
_FISH_TAG_RE = re.compile(r"\[[a-zA-Z][a-zA-Z0-9 _-]{0,28}\]|</?whisper>")


def strip_fish_tags(text: str) -> str:
    """回退本地离线引擎前剥离 Fish Audio 专用行内标记，防止被本地 TTS 念出英文。"""
    s = _FISH_TAG_RE.sub("", str(text or ""))
    return re.sub(r"\s{2,}", " ", s).strip()


def fix_streaming_wav_header(wav_bytes: bytes) -> bytes:
    """修复 Fish Audio 流式 WAV 响应中的 0xFFFFFFFF 长度占位符，确保播放器时长准确。"""
    if not wav_bytes or len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF":
        return wav_bytes
    idx = wav_bytes.find(b"data")
    if idx == -1 or idx + 8 > len(wav_bytes):
        return wav_bytes
    pcm_len = len(wav_bytes) - (idx + 8)
    fixed = bytearray(wav_bytes)
    struct.pack_into("<I", fixed, 4, len(fixed) - 8)
    struct.pack_into("<I", fixed, idx + 4, pcm_len)
    return bytes(fixed)


def inject_fish_emotion_tags(text: str, emotion: str = "", instruct: str = "") -> str:
    """按情绪与中文语气指令为文本注入克制的 Fish Audio 行内标记（已有标记则不重复加）。"""
    s = str(text or "").strip()
    if not s:
        return ""
    if _FISH_TAG_RE.search(s):
        return s

    tag = ""
    inst = str(instruct or "").strip()
    emo = str(emotion or "").strip().lower()
    if any(k in inst for k in ("哽咽", "叹息", "叹气", "难过", "伤感")):
        tag = "[sigh]"
    elif any(k in inst for k in ("轻笑", "笑", "调皮", "开心")):
        tag = "[chuckle]"
    elif any(k in inst for k in ("低声", "轻声", "耳语", "悄悄")):
        tag = "[soft tone]"
    elif emo in _EMO_TO_TAG:
        tag = _EMO_TO_TAG[emo]

    return f"{tag} {s}" if tag else s


def pcm_to_wav(
    pcm_bytes: bytes,
    sample_rate: int = DEFAULT_FISH_SAMPLE_RATE,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    """将原始 s16le PCM 字节封装为标准 WAV 字节缓冲（默认 44.1kHz 单声道 16-bit）。"""
    if not pcm_bytes:
        return b""
    ch = max(1, int(channels or 1))
    sw = max(1, int(sample_width or 2))
    sr = max(1, int(sample_rate or DEFAULT_FISH_SAMPLE_RATE))
    frame_bytes = ch * sw
    usable = len(pcm_bytes) - (len(pcm_bytes) % frame_bytes)
    if usable <= 0:
        return b""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sw)
        w.setframerate(sr)
        w.writeframes(pcm_bytes[:usable])
    return buf.getvalue()


def _build_fish_request(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed: float | None = None,
    fmt: str = "wav",
    sample_rate: int | None = None,
    latency: str = "normal",
    temperature: float | None = None,
    top_p: float | None = None,
    chunk_length: int | None = None,
    model_override: str | None = None,
) -> tuple[dict | None, str]:
    c = cfg or {}
    api_key = (c.get("fish_api_key") or os.environ.get("FISH_AUDIO_API_KEY") or "").strip()
    if not api_key:
        return None, "未配置 Fish Audio API Key"
    ref_id = (c.get("fish_reference_id") or os.environ.get("FISH_AUDIO_REF_ID") or "").strip()
    model = str(model_override).strip() if model_override else resolve_fish_model(c)[0]
    url = (c.get("fish_url") or DEFAULT_FISH_URL).strip()

    streaming = latency == "balanced"
    use_prosody = bool(c.get("fish_prosody_prep", False))
    if use_prosody:
        tagged = inject_fish_emotion_tags(text, emotion=emotion, instruct=instruct)
        if not tagged:
            return None, "空文本"
        tagged = prepare_fish_prosody(
            tagged, emotion=emotion, enabled=True, streaming=streaming,
        )
    else:
        tagged = str(text or "").strip()
    if not tagged:
        return None, "空文本"

    temp, tp, cl = resolve_fish_sampling(
        c, streaming=streaming,
        temperature=temperature, top_p=top_p, chunk_length=chunk_length,
    )
    payload: dict = {
        "text": tagged,
        "format": fmt,
        "normalize": True,
        "latency": latency,
        "temperature": temp,
        "top_p": tp,
        "chunk_length": cl,
    }
    if sample_rate is not None and fmt == "pcm":
        payload["sample_rate"] = int(sample_rate)
    if ref_id:
        payload["reference_id"] = ref_id
    if speed is not None:
        try:
            sp = max(0.75, min(1.35, float(speed)))
            payload["prosody"] = {"speed": round(sp, 2), "volume": 0}
        except (TypeError, ValueError):
            pass

    headers = {
        "Authorization": "Bearer %s" % api_key,
        "Content-Type": "application/json",
        "model": model,
    }
    return {"url": url, "headers": headers, "payload": payload}, ""


def _parse_wav_header_prefix(buf: bytearray) -> tuple[bytes, bool, dict | None]:
    """剥离流式 WAV 响应头并解析真实 fmt 参数，返回 (PCM 字节, 头判定完成, wav_meta|None)。"""
    if len(buf) < 4:
        return b"", False, None
    if buf[:4] != b"RIFF":
        out = bytes(buf)
        buf.clear()
        return out, True, None
    if len(buf) < 12:
        return b"", False, None

    meta: dict | None = None
    pos = 12
    data_start = -1
    while pos + 8 <= len(buf):
        chunk_id = bytes(buf[pos:pos + 4])
        chunk_size = struct.unpack_from("<I", buf, pos + 4)[0]
        if chunk_id == b"fmt ":
            if pos + 8 + 16 > len(buf):
                return b"", False, None
            _fmt_tag, ch, sr, _br, _ba, bits = struct.unpack_from("<HHIIHH", buf, pos + 8)
            meta = {
                "sample_rate": int(sr) if sr > 0 else DEFAULT_FISH_SAMPLE_RATE,
                "channels": max(1, int(ch or 1)),
                "sample_width": max(1, int(bits or 16) // 8),
            }
            step = chunk_size + (chunk_size & 1)
            if pos + 8 + step > len(buf):
                return b"", False, None
            pos += 8 + step
        elif chunk_id == b"data":
            data_start = pos + 8
            break
        else:
            step = chunk_size + (chunk_size & 1)
            if pos + 8 + step > len(buf):
                return b"", False, None
            pos += 8 + step

    if data_start == -1:
        return b"", False, None
    out = bytes(buf[data_start:])
    buf.clear()
    return out, True, meta


def _strip_wav_header_prefix(buf: bytearray) -> tuple[bytes, bool]:
    """剥离流式 WAV 响应头，返回 (待输出 PCM 字节, 头是否已判定完成)。"""
    out, done, _meta = _parse_wav_header_prefix(buf)
    return out, done


def _close_response(resp) -> None:
    close = getattr(resp, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def fish_tts(
    cfg: dict,
    text: str,
    emotion: str = "",
    instruct: str = "",
    speed: float | None = None,
    timeout: float = LOOK_VISION,
) -> tuple[bytes | None, str]:
    """调用 Fish Audio /v1/tts 合成 WAV，返回 (wav_bytes, err)。"""
    req, err = _build_fish_request(
        cfg, text, emotion=emotion, instruct=instruct, speed=speed, fmt="wav",
    )
    if err or req is None:
        return None, err

    try:
        r = _http_post(
            req["url"], headers=req["headers"], json=req["payload"], timeout=timeout,
        )
    except Exception as ex:
        return None, "Fish Audio 请求异常: %s" % ex

    used_model = req["headers"].get("model", "")
    if r.status_code in _FALLBACK_STATUS_CODES and used_model in _S3_FALLBACK_MODELS:
        mark_fish_model_fallback(used_model)
        req_fb, err_fb = _build_fish_request(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            fmt="wav", model_override=FALLBACK_FISH_MODEL,
        )
        if not err_fb and req_fb is not None:
            try:
                r = _http_post(
                    req_fb["url"], headers=req_fb["headers"], json=req_fb["payload"], timeout=timeout,
                )
            except Exception as ex:
                return None, "Fish Audio 请求异常: %s" % ex

    if r.status_code != 200:
        detail = (r.text or "")[:180].replace("\n", " ")
        return None, "Fish Audio HTTP %d: %s" % (r.status_code, detail)

    wav = fix_streaming_wav_header(r.content)
    if len(wav) < 100:
        return None, "Fish Audio 返回空音频"
    return wav, ""


def _open_fish_stream_response(
    cfg: dict, text: str, *, emotion: str, instruct: str, speed: float | None,
    timeout: float, sr: int, use_fmt: str,
):
    def _post(fmt_name: str, model_ov: str | None = None):
        req, err = _build_fish_request(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            fmt=fmt_name, sample_rate=sr if fmt_name == "pcm" else None,
            latency="balanced", model_override=model_ov,
        )
        if err or req is None:
            return None, "", err
        try:
            resp = _http_post(
                req["url"], headers=req["headers"], json=req["payload"],
                timeout=timeout, stream=True,
            )
            return resp, req["headers"].get("model", ""), ""
        except Exception as ex:
            return None, "", "Fish Audio 请求异常: %s" % ex

    r, used_model, err = _post(use_fmt)
    if err or r is None:
        return None, err
    if r.status_code in (400, 422) and use_fmt == "pcm":
        _close_response(r)
        r, used_model, err = _post("wav")
        if err or r is None:
            return None, err
    if r.status_code in _FALLBACK_STATUS_CODES and used_model in _S3_FALLBACK_MODELS:
        _close_response(r)
        mark_fish_model_fallback(used_model)
        r, _m, err = _post(use_fmt, model_ov=FALLBACK_FISH_MODEL)
        if err or r is None:
            return None, err
    return r, ""


def fish_tts_stream(
    cfg: dict,
    text: str,
    emotion: str = "",
    instruct: str = "",
    speed: float | None = None,
    timeout: float = LOOK_VISION,
    *,
    sample_rate: int = DEFAULT_FISH_SAMPLE_RATE,
    chunk_size: int = 4096,
    fmt: str = "pcm",
    on_pcm_chunk=None,
    should_stop=None,
) -> tuple[bytes | None, str]:
    """流式调用 Fish Audio /v1/tts（默认 PCM，400/422 自动回退 WAV），边收边回调 PCM 并在结束时封装 WAV。"""
    sr = max(8000, int(sample_rate or DEFAULT_FISH_SAMPLE_RATE))
    use_fmt = "wav" if str(fmt or "").strip().lower() == "wav" else "pcm"
    r, err = _open_fish_stream_response(
        cfg, text, emotion=emotion, instruct=instruct, speed=speed,
        timeout=timeout, sr=sr, use_fmt=use_fmt,
    )
    if err or r is None:
        return None, err

    actual_sr, actual_ch, actual_sw = sr, 1, 2
    try:
        if r.status_code != 200:
            detail = (r.text or "")[:180].replace("\n", " ")
            return None, "Fish Audio HTTP %d: %s" % (r.status_code, detail)

        pcm_parts: list[bytes] = []
        head_buf = bytearray()
        header_done = False
        carry = b""
        step = max(512, int(chunk_size or 4096))
        for raw in r.iter_content(chunk_size=step):
            if callable(should_stop) and should_stop():
                break
            if not raw:
                continue
            if not header_done:
                head_buf.extend(raw)
                data, header_done, wav_meta = _parse_wav_header_prefix(head_buf)
                if wav_meta is not None:
                    actual_sr = int(wav_meta.get("sample_rate") or sr)
                    actual_ch = max(1, int(wav_meta.get("channels") or 1))
                    actual_sw = max(1, int(wav_meta.get("sample_width") or 2))
                if not header_done or not data:
                    continue
            else:
                data = bytes(raw)
            frame_bytes = max(1, actual_ch * actual_sw)
            if carry:
                data, carry = carry + data, b""
            rem = len(data) % frame_bytes
            if rem:
                carry, data = data[-rem:], data[:-rem]
            if not data:
                continue
            pcm_parts.append(data)
            if callable(on_pcm_chunk):
                on_pcm_chunk(data)
    except Exception as ex:
        return None, "Fish Audio 流式读取异常: %s" % ex
    finally:
        _close_response(r)

    pcm_raw = b"".join(pcm_parts)
    if len(pcm_raw) < 100:
        return None, "Fish Audio 返回空音频"
    return pcm_to_wav(pcm_raw, sample_rate=actual_sr, channels=actual_ch, sample_width=actual_sw), ""
