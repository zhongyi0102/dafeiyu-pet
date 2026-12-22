# -*- coding: utf-8 -*-
"""speaker_verify.py — 3D-Speaker ONNX 声纹锁（纯 Python + numpy + 可选 sherpa_onnx，无 Qt 依赖）。"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from typing import Any, Sequence

import numpy as np

__all__ = [
    "SpeakerVoiceprintLock",
    "cosine_similarity",
    "default_speaker_model_path",
    "default_voiceprint_store_path",
    "pcm16_to_float32",
]

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_MIN_ENROLL_SEC = 1.5
DEFAULT_VERIFY_THRESHOLD = 0.52
DEFAULT_NUM_THREADS = 2
_MODEL_FILENAME = "3dspeaker_zh.onnx"
_STORE_REL_PATH = os.path.join("data", "voice", "owner_voiceprint.json")


def _repo_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(here))


def default_speaker_model_path() -> str:
    """默认 3D-Speaker ONNX 模型路径：<bundle_or_repo>/voice-server/models/asr/3dspeaker_zh.onnx。"""
    base = os.environ.get("DFY_BUNDLE_DIR") or _repo_root()
    return os.path.join(base, "voice-server", "models", "asr", _MODEL_FILENAME)


def default_voiceprint_store_path(app_dir: str = "") -> str:
    """默认主人声纹存储路径：<app_dir>/data/voice/owner_voiceprint.json。"""
    base = app_dir or os.environ.get("DFY_APP_DIR") or _repo_root()
    return os.path.join(base, _STORE_REL_PATH)


def pcm16_to_float32(pcm_bytes: bytes | bytearray | memoryview) -> np.ndarray:
    """将 16-bit 小端 PCM 字节流转为 [-1.0, 1.0] float32 一维数组。"""
    if not pcm_bytes:
        return np.empty(0, dtype=np.float32)
    raw = memoryview(pcm_bytes)
    usable = (raw.nbytes // 2) * 2
    if usable <= 0:
        return np.empty(0, dtype=np.float32)
    arr = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32)
    return arr * (1.0 / 32768.0)


def _l2_normalize(vec: Sequence[float] | np.ndarray) -> np.ndarray | None:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    norm = float(np.linalg.norm(arr))
    if not math.isfinite(norm) or norm <= 1e-12:
        return None
    return (arr / norm).astype(np.float32)


def cosine_similarity(a: Sequence[float] | np.ndarray, b: Sequence[float] | np.ndarray) -> float:
    """计算两个向量的余弦相似度，异常/零向量/维度不匹配时安全返回 0.0。"""
    va = np.asarray(a, dtype=np.float32).reshape(-1)
    vb = np.asarray(b, dtype=np.float32).reshape(-1)
    if va.size == 0 or va.size != vb.size:
        return 0.0
    if not (np.all(np.isfinite(va)) and np.all(np.isfinite(vb))):
        return 0.0
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    sim = float(np.dot(va, vb) / (na * nb))
    if not math.isfinite(sim):
        return 0.0
    return max(-1.0, min(1.0, sim))


class SpeakerVoiceprintLock:
    """基于 sherpa-onnx 3D-Speaker 的主人声纹注册与核验锁。

    - 懒加载 `sherpa_onnx.SpeakerEmbeddingExtractor`（支持单测注入 `extractor`）。
    - 未注册声纹或模型不可用时 fail-open 返回 `(True, 1.0)`。
    """

    def __init__(
        self,
        model_path: str = "",
        store_path: str = "",
        *,
        app_dir: str = "",
        num_threads: int = DEFAULT_NUM_THREADS,
        min_enroll_sec: float = DEFAULT_MIN_ENROLL_SEC,
        default_threshold: float = DEFAULT_VERIFY_THRESHOLD,
        extractor: Any = None,
    ) -> None:
        self.model_path = model_path or default_speaker_model_path()
        self.store_path = store_path or default_voiceprint_store_path(app_dir)
        self.num_threads = max(1, int(num_threads or DEFAULT_NUM_THREADS))
        self.min_enroll_sec = max(0.1, float(min_enroll_sec))
        self.default_threshold = float(default_threshold)
        self._lock = threading.RLock()
        self._extractor = extractor
        self._load_attempted = extractor is not None
        self._owner_embedding: np.ndarray | None = None
        self._store_loaded = False

    def _ensure_extractor(self) -> Any:
        with self._lock:
            if self._load_attempted:
                return self._extractor
            self._load_attempted = True
            if not self.model_path or not os.path.isfile(self.model_path):
                logger.warning("speaker_verify: model not found at %s", self.model_path)
                return None
            try:
                import sherpa_onnx

                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=self.model_path,
                    num_threads=self.num_threads,
                    provider="cpu",
                )
                if not cfg.validate():
                    logger.warning("speaker_verify: invalid sherpa_onnx config for %s", self.model_path)
                    return None
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
            except Exception as exc:
                logger.warning("speaker_verify: failed to load extractor: %s", exc)
                self._extractor = None
            return self._extractor

    def available(self) -> bool:
        """返回声纹提取器是否可用。"""
        return self._ensure_extractor() is not None

    def _load_owner_embedding(self) -> np.ndarray | None:
        with self._lock:
            if self._store_loaded:
                return self._owner_embedding
            self._store_loaded = True
            if not self.store_path or not os.path.isfile(self.store_path):
                self._owner_embedding = None
                return None
            try:
                with open(self.store_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                raw = data.get("embedding") if isinstance(data, dict) else data
                self._owner_embedding = _l2_normalize(raw) if raw is not None else None
            except Exception as exc:
                logger.warning("speaker_verify: failed to load voiceprint %s: %s", self.store_path, exc)
                self._owner_embedding = None
            return self._owner_embedding

    def _save_owner_embedding(self, embedding: np.ndarray, sample_rate: int) -> None:
        parent = os.path.dirname(os.path.abspath(self.store_path))
        os.makedirs(parent, exist_ok=True)
        payload = {
            "version": 1,
            "dim": int(embedding.size),
            "sample_rate": int(sample_rate),
            "updated_at": time.time(),
            "embedding": [float(x) for x in embedding.tolist()],
        }
        tmp_path = f"{self.store_path}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp_path, self.store_path)

    def has_voiceprint(self) -> bool:
        """是否已存在有效的主人声纹。"""
        return self._load_owner_embedding() is not None

    def get_voiceprint(self) -> list[float] | None:
        """返回当前主人声纹向量副本（未注册返回 None）。"""
        emb = self._load_owner_embedding()
        return [float(x) for x in emb.tolist()] if emb is not None else None

    def _extract_embedding(self, samples: np.ndarray, sample_rate: int) -> np.ndarray | None:
        ext = self._ensure_extractor()
        if ext is None or samples.size == 0:
            return None
        sr = int(sample_rate or DEFAULT_SAMPLE_RATE)
        if sr <= 0:
            return None
        if hasattr(ext, "create_stream"):
            stream = ext.create_stream()
            stream.accept_waveform(sr, samples)
            stream.input_finished()
            if not ext.is_ready(stream):
                return None
            raw = ext.compute(stream)
        elif callable(ext):
            raw = ext(samples, sr)
        else:
            return None
        return _l2_normalize(raw)

    def enroll_pcm16(
        self,
        pcm_bytes: bytes | bytearray | memoryview,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> list[float]:
        """从 >=1.5s 的 16-bit PCM 语音提取 L2 归一化声纹并持久化。"""
        sr = int(sample_rate or 0)
        if sr <= 0:
            raise ValueError("sample_rate must be positive")
        samples = pcm16_to_float32(pcm_bytes)
        duration = float(samples.size) / float(sr)
        if duration < self.min_enroll_sec:
            raise ValueError(
                f"enrollment audio too short: {duration:.2f}s < {self.min_enroll_sec:.2f}s"
            )
        ext = self._ensure_extractor()
        if ext is None:
            raise RuntimeError("speaker embedding extractor unavailable")
        emb = self._extract_embedding(samples, sr)
        if emb is None:
            raise ValueError("failed to extract valid speaker embedding")
        with self._lock:
            self._save_owner_embedding(emb, sr)
            self._owner_embedding = emb
            self._store_loaded = True
        return [float(x) for x in emb.tolist()]

    def verify_pcm16(
        self,
        pcm_bytes: bytes | bytearray | memoryview,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        threshold: float = DEFAULT_VERIFY_THRESHOLD,
    ) -> tuple[bool, float]:
        """核验 16-bit PCM 语音是否匹配主人声纹。

        未注册主人声纹或模型不可用时 fail-open 返回 `(True, 1.0)`。
        """
        owner = self._load_owner_embedding()
        if owner is None:
            return True, 1.0
        ext = self._ensure_extractor()
        if ext is None:
            return True, 1.0
        sr = int(sample_rate or 0)
        if sr <= 0:
            return False, 0.0
        samples = pcm16_to_float32(pcm_bytes)
        if samples.size == 0:
            return False, 0.0
        try:
            probe = self._extract_embedding(samples, sr)
        except Exception as exc:
            logger.warning("speaker_verify: verify extraction error: %s", exc)
            return True, 1.0
        if probe is None:
            return False, 0.0
        sim = cosine_similarity(owner, probe)
        return sim >= float(threshold), sim

    def clear_voiceprint(self) -> bool:
        """清除内存与磁盘上的主人声纹。"""
        with self._lock:
            self._owner_embedding = None
            self._store_loaded = True
            if self.store_path and os.path.isfile(self.store_path):
                try:
                    os.remove(self.store_path)
                except OSError as exc:
                    logger.warning("speaker_verify: failed to remove %s: %s", self.store_path, exc)
                    return False
        return True
