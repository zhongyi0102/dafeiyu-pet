# -*- coding: utf-8 -*-
"""fish_policy.py — Fish Audio 模型回退缓存与锁音色采样参数解析（纯逻辑零 Qt）。"""
from __future__ import annotations

import threading
import time

DEFAULT_FISH_URL = "https://api.fish.audio/v1/tts"
DEFAULT_FISH_MODEL = "s3-pro-free"
FALLBACK_FISH_MODEL = "s2.1-pro-free"
DEFAULT_FISH_SAMPLE_RATE = 44100
_S3_FALLBACK_MODELS = frozenset({"s3-pro-free", "s3-pro"})
_FALLBACK_STATUS_CODES = frozenset({400, 402, 404, 422})
_MODEL_FALLBACK_TTL_SEC = 300.0

_MODEL_FALLBACK_LOCK = threading.Lock()
_MODEL_FALLBACK_UNTIL: dict[str, float] = {}


def resolve_fish_model(cfg: dict, *, now: float | None = None) -> tuple[str, str]:
    """解析生效 Fish 模型，返回 (effective_model, requested_model)。"""
    c = cfg or {}
    req = str(c.get("fish_model") or "").strip() or DEFAULT_FISH_MODEL
    if req in _S3_FALLBACK_MODELS:
        ts = time.monotonic() if now is None else float(now)
        with _MODEL_FALLBACK_LOCK:
            if _MODEL_FALLBACK_UNTIL.get(req, 0.0) > ts:
                return FALLBACK_FISH_MODEL, req
    return req, req


def mark_fish_model_fallback(
    model: str, *, ttl_sec: float = _MODEL_FALLBACK_TTL_SEC, now: float | None = None,
) -> None:
    """标记 s3 系列模型短暂回退 s2.1-pro-free，避免每句重复撞墙。"""
    m = str(model or "").strip()
    if m in _S3_FALLBACK_MODELS:
        ts = time.monotonic() if now is None else float(now)
        with _MODEL_FALLBACK_LOCK:
            _MODEL_FALLBACK_UNTIL[m] = ts + max(1.0, float(ttl_sec))


def reset_fish_model_fallback() -> None:
    with _MODEL_FALLBACK_LOCK:
        _MODEL_FALLBACK_UNTIL.clear()


def _clamp_f(val, default: float, lo: float, hi: float) -> float:
    try:
        return round(max(lo, min(hi, float(val))), 2) if val is not None else default
    except (TypeError, ValueError):
        return default


def _clamp_i(val, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(val))) if val is not None else default
    except (TypeError, ValueError):
        return default


def resolve_fish_sampling(
    cfg: dict,
    *,
    streaming: bool = False,
    temperature: float | None = None,
    top_p: float | None = None,
    chunk_length: int | None = None,
) -> tuple[float, float, int]:
    """按聊天/流式模式解析并钳制锁音色采样参数 (temperature, top_p, chunk_length)。"""
    c = cfg or {}
    # 聊天语音优先锁音色稳定性（D3 实测：0.68 / 0.78 / 300 整段不切块）；流式通话保持低延迟
    d_temp, d_top_p, d_chunk = (0.62, 0.72, 150) if streaming else (0.68, 0.78, 300)
    t = _clamp_f(temperature if temperature is not None else c.get("fish_temperature"), d_temp, 0.1, 1.0)
    p = _clamp_f(top_p if top_p is not None else c.get("fish_top_p"), d_top_p, 0.1, 1.0)
    cl = _clamp_i(chunk_length if chunk_length is not None else c.get("fish_chunk_length"), d_chunk, 100, 300)
    return t, p, cl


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
    if raw.get("fish_temperature") is not None:
        dst["fish_temperature"] = _clamp_f(raw.get("fish_temperature"), 0.68, 0.1, 1.0)
    if raw.get("fish_top_p") is not None:
        dst["fish_top_p"] = _clamp_f(raw.get("fish_top_p"), 0.78, 0.1, 1.0)
    if raw.get("fish_chunk_length") is not None:
        dst["fish_chunk_length"] = _clamp_i(raw.get("fish_chunk_length"), 300, 100, 300)
    if isinstance(raw.get("fish_prosody_prep"), bool):
        dst["fish_prosody_prep"] = raw["fish_prosody_prep"]
    return dst
