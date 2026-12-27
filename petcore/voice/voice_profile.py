# -*- coding: utf-8 -*-
"""voice_profile.py — 统一主音色档案、降级提示、播放电平包络与声画微同步运动学。

纯 Python + numpy/标准库，零 Qt；严禁导入 PySide6/PyQt 或 petcore.app/chat/pet/settings。
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

__all__ = [
    "ENGINE_LABELS",
    "SpeechEnvelopeTracker",
    "VoiceProfileSnapshot",
    "build_fallback_notice",
    "compute_speech_motion",
    "f32_rms_level",
    "pcm16_rms_level",
    "resolve_voice_profile",
]

ENGINE_LABELS = {
    "yin1": "本地李诗雅",
    "fish": "Fish Audio",
    "edge": "Edge-TTS",
    "voxcpm": "VoxCPM",
    "cosyvoice": "CosyVoice",
    "indextts": "IndexTTS",
}

_RMS_GAIN = 3.5
_REASON_MAX_LEN = 40


def _engine_label(engine: str) -> str:
    key = str(engine or "").strip()
    return ENGINE_LABELS.get(key, key or "主音色")


def _clean_reason(err: str) -> str:
    text = " ".join(str(err or "").split())
    if len(text) > _REASON_MAX_LEN:
        text = text[:_REASON_MAX_LEN]
    return text


@dataclass(frozen=True)
class VoiceProfileSnapshot:
    """主音色档案快照（供托盘/设置/灵动岛统一展示）。"""

    enabled: bool
    engine: str
    engine_label: str
    voice_label: str
    autoplay: bool
    chat_voice_reply: bool
    volume: int
    fallback_engine: str
    fallback_label: str
    is_fallback: bool
    fallback_notice: str

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "engine": self.engine,
            "engine_label": self.engine_label,
            "voice_label": self.voice_label,
            "autoplay": self.autoplay,
            "chat_voice_reply": self.chat_voice_reply,
            "volume": self.volume,
            "fallback_engine": self.fallback_engine,
            "fallback_label": self.fallback_label,
            "is_fallback": self.is_fallback,
            "fallback_notice": self.fallback_notice,
        }


def build_fallback_notice(primary_engine: str, fallback_engine: str = "", err: str = "") -> str:
    """生成降级提示文案：主音色切换提示优先，其次文字降级提示；无降级返回空串。"""
    pe = str(primary_engine or "").strip()
    fe = str(fallback_engine or "").strip()
    if fe and fe != pe:
        return "主音色（%s）暂不可用，已自动切到%s" % (_engine_label(pe), _engine_label(fe))
    reason = _clean_reason(err)
    if reason:
        return "语音合成暂不可用，已转为文字显示（%s）" % reason
    return ""


def resolve_voice_profile(
    vcfg: dict | None,
    *,
    fallback_engine: str = "",
    fallback_ts: float = 0.0,
    now_ts: float | None = None,
    fallback_ttl_sec: float = 600.0,
) -> VoiceProfileSnapshot:
    """由语音配置与最近一次降级记录解析统一主音色档案。"""
    cfg = vcfg if isinstance(vcfg, dict) else {}
    engine = str(cfg.get("engine") or "edge").strip() or "edge"
    engine_label = _engine_label(engine)
    fe = str(fallback_engine or "").strip()
    try:
        ts = float(fallback_ts or 0.0)
    except (TypeError, ValueError):
        ts = 0.0
    now = time.time() if now_ts is None else float(now_ts)
    fresh = ts <= 0.0 or (now - ts) <= float(fallback_ttl_sec)
    is_fallback = bool(fe) and fe != engine and fresh
    fallback_label = _engine_label(fe) if fe else ""
    voice_label = (fallback_label + "（降级）") if is_fallback else engine_label
    notice = build_fallback_notice(engine, fe) if is_fallback else ""
    try:
        volume = max(0, min(100, int(cfg.get("volume", 80))))
    except (TypeError, ValueError):
        volume = 80
    return VoiceProfileSnapshot(
        enabled=bool(cfg.get("enabled", False)),
        engine=engine,
        engine_label=engine_label,
        voice_label=voice_label,
        autoplay=bool(cfg.get("chat_voice_autoplay", cfg.get("autoplay", True))),
        chat_voice_reply=bool(cfg.get("chat_voice_reply", False)),
        volume=volume,
        fallback_engine=fe,
        fallback_label=fallback_label,
        is_fallback=is_fallback,
        fallback_notice=notice,
    )


def pcm16_rms_level(pcm16_bytes: bytes) -> float:
    """16-bit PCM 字节块归一化 RMS 电平，返回 [0.0, 1.0]。"""
    if not pcm16_bytes:
        return 0.0
    try:
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return 0.0
        raw = pcm16_bytes[:usable]
        try:
            import numpy as np
            arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
            rms = float(np.sqrt(np.mean(arr * arr)))
        except ImportError:
            import array
            arr_py = array.array("h")
            arr_py.frombytes(raw)
            if not len(arr_py):
                return 0.0
            acc = 0.0
            for v in arr_py:
                f = v / 32768.0
                acc += f * f
            rms = math.sqrt(acc / len(arr_py))
        if not math.isfinite(rms):
            return 0.0
        return min(1.0, max(0.0, rms * _RMS_GAIN))
    except Exception:
        return 0.0


def f32_rms_level(samples) -> float:
    """float32 [-1, 1] 采样序列归一化 RMS 电平，返回 [0.0, 1.0]。"""
    if samples is None:
        return 0.0
    try:
        try:
            import numpy as np
            arr = np.asarray(samples, dtype=np.float64).ravel()
            if arr.size == 0:
                return 0.0
            rms = float(np.sqrt(np.mean(arr * arr)))
        except ImportError:
            acc = 0.0
            n = 0
            for v in samples:
                f = float(v)
                acc += f * f
                n += 1
            if n == 0:
                return 0.0
            rms = math.sqrt(acc / n)
        if not math.isfinite(rms):
            return 0.0
        return min(1.0, max(0.0, rms * _RMS_GAIN))
    except Exception:
        return 0.0


class SpeechEnvelopeTracker:
    """线程安全的音频电平包络追踪器：快升慢落 + 停播自动衰减归零。"""

    def __init__(
        self,
        *,
        clock: Optional[Callable[[], float]] = None,
        stale_sec: float = 0.35,
        stale_zero_sec: float = 0.8,
        attack: float = 0.55,
        release: float = 0.22,
    ) -> None:
        self._clock = clock or time.monotonic
        self._stale_sec = float(stale_sec)
        self._stale_zero_sec = float(stale_zero_sec)
        self._attack = float(attack)
        self._release = float(release)
        self._lock = threading.Lock()
        self._level = 0.0
        self._updated_at = 0.0

    def _now(self, now_ts: Optional[float]) -> float:
        if now_ts is not None:
            return float(now_ts)
        try:
            return float(self._clock())
        except Exception:
            return 0.0

    def set_level(self, level: float, now_ts: float | None = None) -> float:
        """喂入目标电平并按上升/回落系数平滑，返回平滑后的当前电平。"""
        try:
            target = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            target = 0.0
        now = self._now(now_ts)
        with self._lock:
            if self._updated_at > 0.0 and (now - self._updated_at) > self._stale_zero_sec:
                self._level = 0.0
            alpha = self._attack if target >= self._level else self._release
            self._level = max(0.0, min(1.0, self._level + alpha * (target - self._level)))
            self._updated_at = now
            return self._level

    def feed_pcm16(self, pcm16_bytes: bytes, now_ts: float | None = None) -> float:
        """从 16-bit PCM 字节块计算电平并喂入包络。"""
        return self.set_level(pcm16_rms_level(pcm16_bytes), now_ts=now_ts)

    def reset(self) -> None:
        """立刻归零（停播/打断时调用）。"""
        with self._lock:
            self._level = 0.0
            self._updated_at = 0.0

    def current_level(self, now_ts: float | None = None) -> float:
        """读取当前包络电平；停播超过 stale_sec 后指数衰减，超过 stale_zero_sec 直接归零。"""
        now = self._now(now_ts)
        with self._lock:
            lvl = self._level
            if lvl <= 0.0:
                return 0.0
            dt = now - self._updated_at
            if dt <= self._stale_sec:
                return lvl
            if dt > self._stale_zero_sec:
                return 0.0
            decay = math.exp(-(dt - self._stale_sec) * 8.0)
            return max(0.0, min(1.0, lvl * decay))


def compute_speech_motion(
    level: float,
    now_sec: float,
    *,
    enabled: bool = True,
) -> tuple[float, float, float, float]:
    """声画微同步运动学：返回 (rot_deg, sx_delta, sy_delta, dy_px)。"""
    if not enabled:
        return (0.0, 0.0, 0.0, 0.0)
    try:
        raw = float(level)
    except (TypeError, ValueError):
        return (0.0, 0.0, 0.0, 0.0)
    if not math.isfinite(raw) or raw <= 0.02:
        return (0.0, 0.0, 0.0, 0.0)
    lvl = max(0.0, min(1.0, raw))
    t = float(now_sec or 0.0)
    sy_delta = (0.012 + 0.022 * lvl) * (0.5 + 0.5 * math.sin(t * 6.5))
    sx_delta = -0.35 * sy_delta
    rot_deg = math.sin(t * 4.2) * (0.6 + 1.4 * lvl)
    dy_px = -1.6 * lvl * abs(math.sin(t * 5.2))
    return (rot_deg, sx_delta, sy_delta, dy_px)
