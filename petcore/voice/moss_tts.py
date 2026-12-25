# -*- coding: utf-8 -*-
"""moss_tts.py — MOSS 语音合成客户端（api.moss.cn /v1/audio/speech，纯 Python 零 Qt）。"""
from __future__ import annotations

import logging
import os
import re
import threading
import time

import requests

from petcore.voice.fish_tts import strip_fish_tags

_logger = logging.getLogger("dafeiyu")

DEFAULT_MOSS_URL = "https://api.moss.cn/v1/audio/speech"
DEFAULT_MOSS_MODEL = "moss-tts-2.0-flash-preview"
DEFAULT_MOSS_TIMEOUT = 30
MOSS_TIMEOUT_MAX = 45
MOSS_CB_THRESHOLD = 2
MOSS_CB_COOLDOWN_SEC = 120.0

_MOSS_SESSION_LOCK = threading.Lock()
_MOSS_SESSION: requests.Session | None = None
_MOSS_CB_LOCK = threading.Lock()
_MOSS_CB_FAILS = 0
_MOSS_CB_OPEN_UNTIL = 0.0

_RE_PAUSE_TAG = re.compile(r"\[pause\s+[\d.]+s\]", re.IGNORECASE)
_RE_NON_PAUSE_BRACKET = re.compile(
    r"\[(?!pause\s+[\d.]+s\])[a-zA-Z][a-zA-Z0-9 _-]{0,28}\]|</?whisper>",
    re.IGNORECASE,
)
_RE_PAREN_EMO_TAG = re.compile(r"\([a-zA-Z][a-zA-Z0-9 _-]{1,24}\)")
_RE_ELLIPSIS = re.compile(r"(?:……+|\.{3,}|。{2,})")
_RE_DASH = re.compile(r"(?:——+|--+)")
_RE_MULTI_PAUSE = re.compile(r"(?:\s*\[pause\s+[\d.]+s\]\s*){2,}", re.IGNORECASE)


def _get_moss_session() -> requests.Session:
    """复用 HTTP 连接池，降低 TLS 握手延迟。"""
    global _MOSS_SESSION
    with _MOSS_SESSION_LOCK:
        if _MOSS_SESSION is None:
            s = requests.Session()
            s.trust_env = True
            _MOSS_SESSION = s
        return _MOSS_SESSION


def _http_post(url: str, *, headers: dict, json_body: dict, timeout: float):
    """封装 POST 请求，便于单测 monkeypatch。"""
    return _get_moss_session().post(
        url, headers=headers, json=json_body, timeout=timeout,
    )


def _http_get(url: str, *, timeout: float):
    """封装 URL 音频下载兜底请求，便于单测 monkeypatch。"""
    return _get_moss_session().get(url, timeout=timeout)


def _extract_error_msg(resp) -> str:
    """解析 MOSS API 错误响应，绝不包含 API Key。"""
    code = getattr(resp, "status_code", 0)
    detail = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("code") or "").strip()
            elif err:
                detail = str(err).strip()
            elif data.get("message"):
                detail = str(data.get("message")).strip()
    except Exception:
        try:
            detail = (resp.text or "").strip()[:180]
        except Exception:
            detail = ""
    if detail:
        return "MOSS HTTP %s: %s" % (code, detail[:180])
    return "MOSS HTTP %s" % code


def prepare_moss_text(text: str, *, prosody_prep: bool = True) -> str:
    """轻度韵律适配：屏蔽 Fish 情感标签，保留 [pause Xs]，并将自然长停顿映射为 MOSS 原生停顿。"""
    raw = str(text or "")
    cleaned = _RE_NON_PAUSE_BRACKET.sub("", raw)
    cleaned = _RE_PAREN_EMO_TAG.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    if not cleaned:
        return ""
    if not prosody_prep:
        return cleaned

    out = _RE_ELLIPSIS.sub(" [pause 0.5s] ", cleaned)
    out = _RE_DASH.sub(" [pause 0.35s] ", out)
    out = _RE_MULTI_PAUSE.sub(" [pause 0.5s] ", out)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    # 去掉句首或句尾孤立的 [pause ...] 避免开头/结尾尴尬静音
    out = re.sub(r"^(?:\[pause\s+[\d.]+s\]\s*)+", "", out, flags=re.IGNORECASE)
    out = re.sub(r"(?:\s*\[pause\s+[\d.]+s\])+$", "", out, flags=re.IGNORECASE)
    out = out.strip()
    return out or cleaned


def _build_moss_request(cfg: dict, text: str) -> tuple[str, dict, dict, str]:
    """组装 MOSS 请求 (url, headers, payload, err)。"""
    c = cfg or {}
    api_key = str(c.get("moss_api_key") or "").strip()
    if not api_key:
        return "", {}, {}, "未配置 MOSS API Key"
    voice_id = str(c.get("moss_voice_id") or "").strip()
    if not voice_id:
        return "", {}, {}, "未配置 MOSS 音色 ID（moss_voice_id）"

    url = str(c.get("moss_url") or DEFAULT_MOSS_URL).strip().rstrip("/") or DEFAULT_MOSS_URL
    model = str(c.get("moss_model") or DEFAULT_MOSS_MODEL).strip() or DEFAULT_MOSS_MODEL
    prosody_prep = c.get("moss_prosody_prep", True)
    prepared = prepare_moss_text(text, prosody_prep=bool(prosody_prep))
    if not prepared:
        return "", {}, {}, "合成文本为空"

    headers = {
        "Authorization": "Bearer " + api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "input": prepared,
        "voice_id": voice_id,
        "response_format": "wav",
        "delivery_method": "audio",
    }
    return url, headers, payload, ""


def moss_tts(
    cfg: dict,
    text: str,
    *,
    emotion: str = "",
    instruct: str = "",
    speed: float | None = None,
    timeout: int | float = DEFAULT_MOSS_TIMEOUT,
) -> tuple[bytes | None, str]:
    """调用 MOSS /v1/audio/speech 同步合成 WAV，返回 (wav_bytes, err)。"""
    del emotion, instruct, speed  # MOSS 当前接口暂不接受独立 speed/emotion 字段
    url, headers, payload, err = _build_moss_request(cfg, text)
    if err:
        return None, err

    try:
        eff_to = max(5.0, min(float(MOSS_TIMEOUT_MAX), float(timeout or DEFAULT_MOSS_TIMEOUT)))
    except (ValueError, TypeError):
        eff_to = float(DEFAULT_MOSS_TIMEOUT)

    try:
        resp = _http_post(url, headers=headers, json_body=payload, timeout=eff_to)
    except requests.Timeout:
        return None, "MOSS 请求超时（%.0fs）" % eff_to
    except requests.RequestException as ex:
        return None, "MOSS 网络异常: %s" % type(ex).__name__
    except Exception as ex:
        return None, "MOSS 调用异常: %s" % type(ex).__name__

    if getattr(resp, "status_code", 0) != 200:
        return None, _extract_error_msg(resp)

    raw = getattr(resp, "content", b"") or b""
    if len(raw) >= 44 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return raw, ""

    # 兼容服务端回退返回 JSON（含音频下载 url）的场景
    audio_url = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            audio_url = str(data.get("url") or data.get("audio_url") or "").strip()
    except Exception:
        audio_url = ""

    if audio_url:
        try:
            dl = _http_get(audio_url, timeout=eff_to)
            if getattr(dl, "status_code", 0) == 200:
                dl_raw = getattr(dl, "content", b"") or b""
                if len(dl_raw) >= 44 and dl_raw[:4] == b"RIFF" and dl_raw[8:12] == b"WAVE":
                    return dl_raw, ""
                return None, "MOSS 返回的下载音频不是有效 WAV"
            return None, "MOSS 音频下载失败 HTTP %s" % getattr(dl, "status_code", 0)
        except Exception as ex:
            return None, "MOSS 音频下载异常: %s" % type(ex).__name__

    _logger.warning("[语音] MOSS 返回非 WAV 响应（%d bytes）", len(raw))
    return None, "MOSS 返回数据不是有效 WAV 音频"


def _env_int(name: str, default: int, lo: int = 1) -> int:
    try:
        v = int(os.environ.get(name) or default)
    except (ValueError, TypeError):
        v = default
    return max(lo, v)


def _env_float(name: str, default: float, lo: float = 5.0) -> float:
    try:
        v = float(os.environ.get(name) or default)
    except (ValueError, TypeError):
        v = default
    return max(lo, v)


def moss_circuit_open(now: float | None = None) -> bool:
    """MOSS 是否处于熔断冷却期内（冷却期走两级降级：Fish -> 本地 GPT-SoVITS）。"""
    t = time.monotonic() if now is None else float(now)
    with _MOSS_CB_LOCK:
        return t < _MOSS_CB_OPEN_UNTIL


def record_moss_success() -> None:
    """记录 MOSS 合成成功，重置连续失败计数与熔断状态。"""
    global _MOSS_CB_FAILS, _MOSS_CB_OPEN_UNTIL
    with _MOSS_CB_LOCK:
        _MOSS_CB_FAILS = 0
        _MOSS_CB_OPEN_UNTIL = 0.0


def record_moss_failure(now: float | None = None) -> bool:
    """记录 MOSS 失败；达到阈值时触发熔断并返回 True。"""
    global _MOSS_CB_FAILS, _MOSS_CB_OPEN_UNTIL
    t = time.monotonic() if now is None else float(now)
    thresh = _env_int("DFY_MOSS_CB_THRESHOLD", MOSS_CB_THRESHOLD, lo=1)
    cooldown = _env_float("DFY_MOSS_CB_COOLDOWN", MOSS_CB_COOLDOWN_SEC, lo=5.0)
    with _MOSS_CB_LOCK:
        if t < _MOSS_CB_OPEN_UNTIL:
            return True
        _MOSS_CB_FAILS += 1
        if _MOSS_CB_FAILS >= thresh:
            _MOSS_CB_OPEN_UNTIL = t + cooldown
            return True
        return False


def reset_moss_circuit() -> None:
    """重置 MOSS 熔断状态（供测试/手动恢复使用）。"""
    record_moss_success()


def _fallback_from_moss(
    cfg, text, *, emotion="", instruct="", speed=None, segments=None, primary_err="",
):
    """MOSS 异常或熔断时的两级降级：优先 Fish Audio，次选本地 GPT-SoVITS。"""
    from petcore.voice import tts_engines as te
    from petcore.voice.fish_tts import fish_tts

    c = cfg or {}
    fish_key = str(c.get("fish_api_key") or "").strip()
    if fish_key and not te.fish_circuit_open():
        fish_to = te._safe_int(
            c.get("fish_timeout") or c.get("timeout", 30) or 30,
            30, lo=10, hi=te.FISH_TIMEOUT_MAX,
        )
        t_fish = time.monotonic()
        fwav, ferr = fish_tts(
            c, text, emotion=emotion, instruct=instruct, speed=speed, timeout=fish_to,
        )
        fish_dt = time.monotonic() - t_fish
        if fwav and not ferr:
            te.record_fish_success()
            te._log("[语音] MOSS 降级 Fish Audio 成功(%.2fs)" % fish_dt)
            te._set_fallback_state("fish", time.time())
            return fwav, ""
        te.record_fish_failure()
        te._log("[语音] MOSS 降级 Fish Audio 失败(%.2fs): %s" % (fish_dt, ferr), logging.WARNING)

    if c.get("gpt_url"):
        t_gpt = time.monotonic()
        gwav, gerr = te._fallback_gptsovits(
            c, strip_fish_tags(text), emotion=emotion, speed=speed, segments=segments,
            allow_lazy_start=False,
        )
        gpt_dt = time.monotonic() - t_gpt
        if gwav and not gerr:
            te._log("[语音] MOSS 降级 GPT-SoVITS 成功(%.2fs)" % gpt_dt)
            te._set_fallback_state("yin1", time.time())
            return gwav, ""
        te._log("[语音] MOSS 降级 GPT-SoVITS 失败(%.2fs)" % gpt_dt, logging.WARNING)
        return None, primary_err or gerr or "MOSS 及其降级引擎均不可用"

    return None, primary_err or "MOSS 不可用且未配置降级引擎"


def synthesize_moss_with_fallback(
    cfg, text, *, emotion="", instruct="", speed=None, segments=None,
):
    """MOSS 合成入口（含独立熔断与 Fish -> GPT-SoVITS 两级降级）。"""
    from petcore.voice import tts_engines as te

    if moss_circuit_open():
        te._log("[语音] MOSS 熔断冷却中，执行两级降级（Fish → GPT-SoVITS）", logging.WARNING)
        return _fallback_from_moss(
            cfg, text, emotion=emotion, instruct=instruct,
            speed=speed, segments=segments, primary_err="MOSS 熔断冷却中",
        )
    moss_to = te._safe_int(
        (cfg or {}).get("moss_timeout") or (cfg or {}).get("timeout", 30) or 30,
        30, lo=10, hi=MOSS_TIMEOUT_MAX,
    )
    t_moss = time.monotonic()
    wav, err = moss_tts(
        cfg, text, emotion=emotion, instruct=instruct, speed=speed, timeout=moss_to,
    )
    moss_dt = time.monotonic() - t_moss
    if wav and not err:
        record_moss_success()
        te._set_fallback_state("", 0.0)
        return wav, ""
    tripped = record_moss_failure()
    te._log(
        "[语音] MOSS 失败(%.2fs)%s: %s，执行两级降级（Fish → GPT-SoVITS）"
        % (moss_dt, "（已熔断）" if tripped else "", err),
        logging.WARNING,
    )
    return _fallback_from_moss(
        cfg, text, emotion=emotion, instruct=instruct,
        speed=speed, segments=segments, primary_err=err,
    )
