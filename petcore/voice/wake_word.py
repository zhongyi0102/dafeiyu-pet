# -*- coding: utf-8 -*-
"""wake_word.py — 离线中文唤醒词检测器（sherpa-onnx KWS，纯 Python，零 Qt 依赖）。"""
from __future__ import annotations

import array
import os
import sys
import tempfile
import time
from typing import Any

__all__ = [
    "DEFAULT_COOLDOWN_SEC",
    "DEFAULT_KEYWORDS",
    "DEFAULT_SAMPLE_RATE",
    "OfflineWakeWordDetector",
    "default_kws_model_dir",
    "should_suspend_wake_word",
]

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_COOLDOWN_SEC = 2.5
DEFAULT_KEYWORDS = "d à f éi y ú @大肥鱼\n"

_PREFERRED_MODELS = {
    "encoder": "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    "decoder": "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    "joiner": "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
}


def _repo_root() -> str:
    bundle_dir = os.environ.get("DFY_BUNDLE_DIR", "").strip()
    if bundle_dir and os.path.isdir(bundle_dir):
        return bundle_dir
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(here))


def default_kws_model_dir() -> str:
    """默认中文 KWS 模型目录：<repo>/voice-server/models/asr/kws-zh。"""
    return os.path.join(_repo_root(), "voice-server", "models", "asr", "kws-zh")


def should_suspend_wake_word(
    *,
    in_dnd: bool = False,
    meeting_paused: bool = False,
    call_active: bool = False,
    singing: bool = False,
) -> bool:
    """免打扰、会议/全屏游戏暂停、通话中或翻唱中自动暂停唤醒词监听。"""
    return bool(in_dnd or meeting_paused or call_active or singing)


def _pick_onnx(model_dir: str, role: str) -> str:
    preferred = os.path.join(model_dir, _PREFERRED_MODELS[role])
    if os.path.isfile(preferred):
        return preferred
    try:
        entries = sorted(os.listdir(model_dir))
    except OSError:
        return ""
    int8_match = [f for f in entries if f.startswith(role) and f.endswith(".int8.onnx")]
    if int8_match:
        return os.path.join(model_dir, int8_match[0])
    fp32_match = [f for f in entries if f.startswith(role) and f.endswith(".onnx")]
    if fp32_match:
        return os.path.join(model_dir, fp32_match[0])
    return ""


def _resolve_model_files(model_dir: str) -> tuple[dict[str, str], list[str]]:
    files = {
        "tokens": os.path.join(model_dir, "tokens.txt"),
        "encoder": _pick_onnx(model_dir, "encoder"),
        "decoder": _pick_onnx(model_dir, "decoder"),
        "joiner": _pick_onnx(model_dir, "joiner"),
    }
    missing = [k for k, p in files.items() if not p or not os.path.isfile(p)]
    return files, missing


def _pcm16_to_float_samples(pcm_bytes: bytes) -> list[float]:
    if not pcm_bytes or len(pcm_bytes) < 2:
        return []
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    arr = array.array("h")
    arr.frombytes(pcm_bytes[:usable])
    if sys.byteorder != "little":
        arr.byteswap()
    scale = 1.0 / 32768.0
    return [sample * scale for sample in arr]


def _extract_keyword(raw_result: Any) -> str:
    if raw_result is None:
        return ""
    if isinstance(raw_result, str):
        return raw_result.strip()
    kw = getattr(raw_result, "keyword", "")
    return str(kw).strip() if kw else ""


class OfflineWakeWordDetector:
    """基于 sherpa-onnx KeywordSpotter 的离线中文唤醒词检测器。"""

    def __init__(
        self,
        model_dir: str = "",
        *,
        keywords: str = DEFAULT_KEYWORDS,
        keywords_file: str = "",
        num_threads: int = 2,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        keywords_score: float = 1.0,
        keywords_threshold: float = 0.25,
        cooldown_sec: float = DEFAULT_COOLDOWN_SEC,
        spotter: Any = None,
        clock=None,
    ) -> None:
        self.model_dir = model_dir or default_kws_model_dir()
        self.keywords = keywords if keywords is not None else DEFAULT_KEYWORDS
        self.keywords_file = keywords_file
        self.num_threads = max(1, int(num_threads or 2))
        self.sample_rate = max(8000, int(sample_rate or DEFAULT_SAMPLE_RATE))
        self.keywords_score = float(keywords_score)
        self.keywords_threshold = float(keywords_threshold)
        self.cooldown_sec = max(0.0, float(cooldown_sec))
        self._spotter = spotter
        self._stream: Any = None
        self._load_attempted = spotter is not None
        self._load_error = ""
        self._clock = clock or time.monotonic
        self._last_trigger_ts: float | None = None
        self._temp_keywords_path = ""

    def availability(self) -> tuple[bool, str]:
        """检查离线唤醒词检测器是否就绪，返回 (ok, reason)。"""
        if self._spotter is not None:
            return True, "ok"
        if self._load_error:
            return False, self._load_error
        try:
            import sherpa_onnx  # noqa: F401
        except Exception as exc:
            return False, f"sherpa_onnx 不可用: {exc}"
        if not self.model_dir or not os.path.isdir(self.model_dir):
            return False, f"KWS 模型目录不存在: {self.model_dir}"
        _, missing = _resolve_model_files(self.model_dir)
        if missing:
            return False, f"缺少 KWS 模型文件: {', '.join(missing)}"
        return True, "ok"

    def _ensure_keywords_file(self) -> str:
        if self.keywords_file and os.path.isfile(self.keywords_file):
            return self.keywords_file
        text = self.keywords if self.keywords.endswith("\n") else f"{self.keywords}\n"
        target = os.path.join(self.model_dir, ".dfy_keywords.txt")
        try:
            existing = ""
            if os.path.isfile(target):
                with open(target, "r", encoding="utf-8") as fh:
                    existing = fh.read()
            if existing != text:
                with open(target, "w", encoding="utf-8") as fh:
                    fh.write(text)
            return target
        except OSError:
            if not self._temp_keywords_path or not os.path.isfile(self._temp_keywords_path):
                fd, path = tempfile.mkstemp(prefix="dfy_kws_", suffix=".txt")
                os.close(fd)
                self._temp_keywords_path = path
            with open(self._temp_keywords_path, "w", encoding="utf-8") as fh:
                fh.write(text)
            return self._temp_keywords_path

    def _ensure_spotter(self) -> Any:
        if self._spotter is not None:
            if self._stream is None:
                self._stream = self._spotter.create_stream()
            return self._spotter
        if self._load_attempted:
            return None
        self._load_attempted = True
        ok, reason = self.availability()
        if not ok:
            self._load_error = reason
            return None
        try:
            import sherpa_onnx

            files, _ = _resolve_model_files(self.model_dir)
            kw_path = self._ensure_keywords_file()
            spotter = sherpa_onnx.KeywordSpotter(
                tokens=files["tokens"],
                encoder=files["encoder"],
                decoder=files["decoder"],
                joiner=files["joiner"],
                keywords_file=kw_path,
                num_threads=self.num_threads,
                sample_rate=self.sample_rate,
                keywords_score=self.keywords_score,
                keywords_threshold=self.keywords_threshold,
            )
            self._spotter = spotter
            self._stream = spotter.create_stream()
            self._load_error = ""
        except Exception as exc:
            self._spotter = None
            self._stream = None
            self._load_error = f"加载 KWS 模型失败: {exc}"
        return self._spotter

    def feed_pcm16(self, pcm_bytes: bytes, sample_rate: int = DEFAULT_SAMPLE_RATE) -> str:
        """喂入 16kHz PCM16 音频帧；命中唤醒词时返回词条（带 2.5s 冷却防重复），否则返回空串。"""
        samples = _pcm16_to_float_samples(pcm_bytes)
        if not samples:
            return ""
        spotter = self._ensure_spotter()
        if spotter is None or self._stream is None:
            return ""
        sr = max(8000, int(sample_rate or self.sample_rate))
        self._stream.accept_waveform(sr, samples)
        while spotter.is_ready(self._stream):
            spotter.decode_stream(self._stream)
        matched = _extract_keyword(spotter.get_result(self._stream))
        if not matched:
            return ""
        self.reset()
        now = float(self._clock())
        if self._last_trigger_ts is not None and (now - self._last_trigger_ts) < self.cooldown_sec:
            return ""
        self._last_trigger_ts = now
        return matched

    def reset(self) -> None:
        """重置 KWS 流状态。"""
        if self._spotter is None:
            return
        if self._stream is not None and hasattr(self._spotter, "reset_stream"):
            self._spotter.reset_stream(self._stream)
            return
        if hasattr(self._spotter, "create_stream"):
            self._stream = self._spotter.create_stream()
