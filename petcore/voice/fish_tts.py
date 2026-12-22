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
import wave

from petcore.timeouts import LOOK_VISION

DEFAULT_FISH_URL = "https://api.fish.audio/v1/tts"
DEFAULT_FISH_MODEL = "s2.1-pro-free"
DEFAULT_FISH_SAMPLE_RATE = 44100

_EMO_TO_TAG = {
    "sad": "[sad] [soft tone]",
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

    prefixes = []
    inst = str(instruct or "").strip()
    emo = str(emotion or "").strip().lower()
    if any(k in inst for k in ("低声", "轻声", "耳语", "悄悄")):
        prefixes.append("[soft tone]")
    if any(k in inst for k in ("哽咽", "叹息", "叹气", "难过", "伤感")):
        prefixes.append("[sigh]")
    elif any(k in inst for k in ("轻笑", "笑", "调皮", "开心")):
        prefixes.append("[chuckle]")
    elif emo in _EMO_TO_TAG:
        prefixes.append(_EMO_TO_TAG[emo])

    if not prefixes:
        return s
    return " ".join(dict.fromkeys(prefixes)) + " " + s


def normalize_fish_cfg(raw: dict, dst: dict) -> dict:
    """将 Fish Audio 相关配置项规范化写入 voice_cfg。"""
    if not isinstance(raw, dict):
        return dst
    for k, default in (
        ("fish_api_key", ""),
        ("fish_model", DEFAULT_FISH_MODEL),
        ("fish_reference_id", ""),
        ("fish_url", DEFAULT_FISH_URL),
    ):
        v = raw.get(k)
        dst[k] = v.strip() if isinstance(v, str) and v.strip() else default
    return dst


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
) -> tuple[dict | None, str]:
    c = cfg or {}
    api_key = (c.get("fish_api_key") or os.environ.get("FISH_AUDIO_API_KEY") or "").strip()
    if not api_key:
        return None, "未配置 Fish Audio API Key"
    ref_id = (c.get("fish_reference_id") or os.environ.get("FISH_AUDIO_REF_ID") or "").strip()
    model = (c.get("fish_model") or DEFAULT_FISH_MODEL).strip()
    url = (c.get("fish_url") or DEFAULT_FISH_URL).strip()

    tagged = inject_fish_emotion_tags(text, emotion=emotion, instruct=instruct)
    if not tagged:
        return None, "空文本"

    payload: dict = {
        "text": tagged,
        "format": fmt,
        "normalize": True,
        "latency": latency,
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


def _strip_wav_header_prefix(buf: bytearray) -> tuple[bytes, bool]:
    """剥离流式 WAV 响应头，返回 (待输出 PCM 字节, 头是否已判定完成)。"""
    if len(buf) < 4:
        return b"", False
    if buf[:4] != b"RIFF":
        out = bytes(buf)
        buf.clear()
        return out, True
    idx = buf.find(b"data")
    if idx == -1 or idx + 8 > len(buf):
        return b"", False
    out = bytes(buf[idx + 8:])
    buf.clear()
    return out, True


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
    import requests

    req, err = _build_fish_request(
        cfg, text, emotion=emotion, instruct=instruct, speed=speed, fmt="wav",
    )
    if err or req is None:
        return None, err

    try:
        r = requests.post(
            req["url"], headers=req["headers"], json=req["payload"], timeout=timeout,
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
    import requests

    sr = max(8000, int(sample_rate or DEFAULT_FISH_SAMPLE_RATE))
    use_fmt = "wav" if str(fmt or "").strip().lower() == "wav" else "pcm"
    req, err = _build_fish_request(
        cfg, text, emotion=emotion, instruct=instruct, speed=speed,
        fmt=use_fmt, sample_rate=sr if use_fmt == "pcm" else None, latency="balanced",
    )
    if err or req is None:
        return None, err

    try:
        r = requests.post(
            req["url"], headers=req["headers"], json=req["payload"],
            timeout=timeout, stream=True,
        )
    except Exception as ex:
        return None, "Fish Audio 请求异常: %s" % ex

    if r.status_code in (400, 422) and use_fmt == "pcm":
        _close_response(r)
        req_wav, err_wav = _build_fish_request(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            fmt="wav", latency="balanced",
        )
        if err_wav or req_wav is None:
            return None, err_wav
        try:
            r = requests.post(
                req_wav["url"], headers=req_wav["headers"], json=req_wav["payload"],
                timeout=timeout, stream=True,
            )
        except Exception as ex:
            return None, "Fish Audio 请求异常: %s" % ex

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
                data, header_done = _strip_wav_header_prefix(head_buf)
                if not header_done or not data:
                    continue
            else:
                data = bytes(raw)
            if carry:
                data = carry + data
                carry = b""
            if len(data) & 1:
                carry = data[-1:]
                data = data[:-1]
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
    wav_bytes = pcm_to_wav(pcm_raw, sample_rate=sr, channels=1, sample_width=2)
    return wav_bytes, ""
