# -*- coding: utf-8 -*-
"""voice_input.py — 本地全双工语音输入闭环核心（VAD + 回声抑制 + 轻量 ASR + 听觉截断历史）。

纯 Python，**禁止导入 PySide6/Qt**（任意线程/无 GUI 环境可用）。
``sherpa_onnx`` 与 ``sounddevice`` 均为可选依赖，按需延迟导入；缺失时
``availability()`` 给出明确提示，导入本模块本身不阻塞、不抛异常。

职责：
  1. ``VoiceInputConfig``  采样率、VAD 门限、静音/最短语音、打断抬升倍数、模型路径；
  2. ``EchoSuppressor``    联动播报状态，播报期间抬高门限防自打断，只放行用户插话；
  3. ``truncate_spoken_history``  按用户实际听到的比例截断回复历史（听觉截断）；
  4. ``LocalSpeechRecognizer``  可注入 VAD/ASR 引擎，默认懒加载 sherpa-onnx
     （Silero VAD + SenseVoice int8 ONNX），提供 availability/feed_pcm16/reset。

VAD 语义：0.0 静音 / 1.0 语音，每 512 采样（16 kHz 下 32 ms）一帧；
连续语音 >= min_speech_sec 记为一句，连续静音 >= min_silence_sec 收句；
无 VAD 引擎时退回 RMS 门限，行为保持可测。
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

__all__ = [
    "VoiceInputConfig",
    "EchoSuppressor",
    "LocalSpeechRecognizer",
    "truncate_spoken_history",
    "pcm16_rms",
    "DEFAULT_MARKER",
    "PUNCTUATION_BOUNDARY",
]

# 默认打断标记（标点本身已是自然边界，标记前不再补空格）
DEFAULT_MARKER = "…[被打断]"
# 自然边界：句末 / 逗号级 / 空白
PUNCTUATION_BOUNDARY = "。！？!?…，,；;：:、.~～\n"
# 无 VAD 引擎时的兜底电平上限（s16le RMS）
_FALLBACK_RMS_RANGE = 32768.0
# 帧长：512 采样 ≈ 32 ms（Silero VAD 训练帧长），s16le 单声道
_FRAME_SAMPLES = 512
_FRAME_BYTES = _FRAME_SAMPLES * 2


@dataclass
class VoiceInputConfig:
    """语音输入闭环配置（默认面向 16 kHz 单声道麦克风）。"""

    sample_rate: int = 16000
    vad_threshold: float = 0.5
    min_silence_sec: float = 0.35
    min_speech_sec: float = 0.25
    barge_in_rms_boost: float = 2.2
    vad_model_path: str = ""
    asr_model_dir: str = ""


def _clamp01(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.5
    if math.isnan(v):
        return 0.5
    return min(1.0, max(0.0, v))


def _s16le_samples(raw: bytes) -> list[int]:
    """s16le 字节 -> int16 采样列表（纯 Python，不依赖 numpy）。"""
    out = [0] * (len(raw) // 2)
    for i in range(len(out)):
        v = raw[2 * i] | (raw[2 * i + 1] << 8)
        out[i] = v - 0x10000 if v >= 0x8000 else v
    return out


def pcm16_rms(pcm_bytes) -> float:
    """s16le PCM 的 RMS 电平（0..32768）；空串/脏数据返回 0.0。"""
    try:
        raw = bytes(pcm_bytes or b"")
    except Exception:
        return 0.0
    n = len(raw) // 2
    if n <= 0:
        return 0.0
    total = 0
    for i in range(n):
        v = raw[2 * i] | (raw[2 * i + 1] << 8)
        v = v - 0x10000 if v >= 0x8000 else v
        total += v * v
    return math.sqrt(total / float(n))


class EchoSuppressor:
    """播报回声抑制：播报期间动态抬高门限，只放行用户明确插话。

    用法::
        sup = EchoSuppressor(cfg)
        sup.set_tts_playing(True, tts_rms=1200.0)   # 桌宠开始说话
        barge, rms = sup.measure(pcm)               # 每帧喂一次

    静音（未播报）按 ``base_threshold``；播报中有效门限抬高到
    ``max(1, tts_rms) * barge_in_rms_boost``，自己的回声永远够不着，
    用户插话（明显高于回声）才放行；``tts_rms <= 0`` 时退到兜底门限。
    """

    barge_in_rms_floor = 800.0

    def __init__(self, cfg: VoiceInputConfig | None = None) -> None:
        self.config = cfg or VoiceInputConfig()
        self._playing = False
        self._tts_rms = 0.0
        self._base_threshold = max(1.0, _clamp01(self.config.vad_threshold) * _FALLBACK_RMS_RANGE)
        self._boost = max(1.0, float(self.config.barge_in_rms_boost or 1.0))

    def set_tts_playing(self, playing: bool, tts_rms: float = 0.0) -> None:
        """联动桌宠播报状态；tts_rms 为当前播报片段电平（s16le RMS）。"""
        self._playing = bool(playing)
        try:
            self._tts_rms = max(0.0, float(tts_rms or 0.0))
        except (TypeError, ValueError):
            self._tts_rms = 0.0

    @property
    def is_tts_playing(self) -> bool:
        return self._playing

    @property
    def base_threshold(self) -> float:
        return self._base_threshold

    @property
    def active_threshold(self) -> float:
        """当前生效门限（播报期间自动抬高）。"""
        if not self._playing:
            return self._base_threshold
        if self._tts_rms > 0.0:
            return max(self._base_threshold, self._tts_rms * self._boost)
        return max(self._base_threshold, self.barge_in_rms_floor)

    def is_triggered(self, rms) -> bool:
        try:
            level = float(rms or 0.0)
        except (TypeError, ValueError):
            return False
        return level > self.active_threshold

    def should_barge_in(self, rms) -> bool:
        """用户明确插话：播报中电平超过抬高后的门限；未播报恒为 False。"""
        return self._playing and self.is_triggered(rms)

    def measure(self, pcm_bytes) -> tuple[bool, float]:
        """喂入一段 s16le PCM，返回 (should_barge_in, rms)。"""
        rms = pcm16_rms(pcm_bytes)
        return self.should_barge_in(rms), rms


def _last_boundary(text: str) -> int | None:
    for i in range(len(text) - 1, -1, -1):
        if text[i] in PUNCTUATION_BOUNDARY:
            return i + 1
    return None


def truncate_spoken_history(full_text, played_ratio, marker: str = DEFAULT_MARKER) -> str:
    """按用户实际听到的比例截断回复历史，避免 LLM 误以为自己说完了。

    Barge-in 打断时 LLM 已生成整段 ``full_text``，但 TTS 只播了前
    ``played_ratio``；整段写回历史会让模型下一轮说出「如前所述」这类鬼话。
    这里只保留真正听到的前缀 + ``marker``：截断点优先取最靠后的标点边界
    （句末/逗号/空白），没有边界时退到字边界。

    比例语义：空串 -> ""；>= 1.0 -> 原文（不加标记）；<= 0.0 -> 仅 marker；
    其余 -> 前缀 + marker。截断点已落在边界上时直接拼 marker，否则补空格。
    """
    text = full_text if isinstance(full_text, str) else str(full_text or "")
    if not text:
        return ""
    try:
        ratio = float(played_ratio)
    except (TypeError, ValueError):
        ratio = 0.0
    if math.isnan(ratio):
        ratio = 0.0
    if ratio >= 1.0:
        return text
    if ratio <= 0.0:
        return marker

    cut = max(1, min(len(text), int(round(len(text) * ratio))))
    head = text[:cut]
    boundary = _last_boundary(head)
    if boundary is None:
        boundary = cut  # 没有自然边界 -> 退到字边界
    head = head[:boundary].rstrip()
    if not head:
        return marker
    if head[-1] in PUNCTUATION_BOUNDARY:
        return head + marker
    return head + " " + marker


class LocalSpeechRecognizer:
    """本地语音输入闭环：VAD 切句 -> ASR 识别 -> 事件流。

    引擎可注入：``vad_engine`` 需实现 ``is_speech(frame, sample_rate=...)``
    或可调用；``asr_engine`` 需实现 ``recognize(samples, sample_rate=...)``
    或可调用。未注入时按需懒加载 sherpa_onnx（Silero VAD + SenseVoice int8）。
    依赖/模型缺失时 availability() 返回明确提示，feed_pcm16() 静默返回 []。
    """

    def __init__(self, config: VoiceInputConfig | None = None,
                 vad_engine=None, asr_engine=None) -> None:
        self.config = config or VoiceInputConfig()
        self._vad_engine = vad_engine
        self._asr_engine = asr_engine
        self._vad_external = vad_engine is not None
        self._asr_external = asr_engine is not None
        self._load_error = ""
        self._loaded = False
        self._pending = bytearray()   # 未满一帧的原始字节
        self._speech = bytearray()    # 当前语音段缓存
        self._in_speech = False
        self._speech_frames = 0       # 连续语音帧
        self._silence_frames = 0      # 连续静音帧

    def availability(self) -> tuple[bool, str]:
        """返回 (是否可用, 说明)；未就绪时先尝试懒加载。"""
        if not self._loaded:
            self._try_load()
        if self._load_error:
            return False, self._load_error
        if self._vad_engine is None or self._asr_engine is None:
            return False, "语音输入引擎未就绪（缺少 VAD 或 ASR 引擎）"
        return True, "ok"

    def _fail(self, msg: str) -> None:
        if not self._load_error:
            self._load_error = msg

    def _try_load(self) -> None:
        """按需懒加载 sherpa_onnx 引擎；两端都缺时把两件事都写进提示。"""
        self._loaded = True
        errors: list[str] = []
        if not self._vad_external:
            self._vad_engine = self._load_vad()
            if self._vad_engine is None:
                errors.append(self._load_error or "VAD 引擎不可用")
        if not self._asr_external:
            self._asr_engine = self._load_asr()
            if self._asr_engine is None:
                errors.append(self._load_error or "ASR 引擎不可用")
        if errors:
            # 两条都记下来：调用方一眼看清缺的是依赖还是模型
            self._load_error = "；".join(dict.fromkeys(errors))
        elif self._vad_engine is None or self._asr_engine is None:
            self._fail("语音输入引擎未就绪（缺少 VAD 或 ASR 引擎）")

    def _import_sherpa(self):
        try:
            import sherpa_onnx
        except Exception as ex:
            self._fail("未安装 sherpa_onnx（pip install sherpa-onnx），本地语音输入不可用: %s" % ex)
            return None
        return sherpa_onnx

    def _load_vad(self):
        path = self.config.vad_model_path
        if not path:
            self._load_error = "未配置 VAD 模型路径（VoiceInputConfig.vad_model_path 为空）"
            return None
        if not os.path.exists(path):
            self._load_error = "VAD 模型文件不存在: %s" % path
            return None
        sherpa = self._import_sherpa()
        if sherpa is None:
            return None
        try:
            vad = sherpa.VoiceActivityDetector(
                model_config=sherpa.SileroVadModelConfig(
                    model=path,
                    threshold=float(self.config.vad_threshold),
                    min_silence_duration=float(self.config.min_silence_sec),
                    min_speech_duration=float(self.config.min_speech_sec),
                ),
                sample_rate=int(self.config.sample_rate),
            )
            if not hasattr(vad, "is_speech"):
                self._load_error = "sherpa_onnx 版本不支持 VoiceActivityDetector"
                return None
            return vad
        except Exception as ex:
            self._load_error = "VAD 模型加载失败: %s" % ex
            return None

    def _load_asr(self):
        d = self.config.asr_model_dir
        if not d:
            self._load_error = "未配置 ASR 模型目录（VoiceInputConfig.asr_model_dir 为空）"
            return None
        if not os.path.isdir(d):
            self._load_error = "ASR 模型目录不存在: %s" % d
            return None
        sherpa = self._import_sherpa()
        if sherpa is None:
            return None
        try:
            return sherpa.OfflineRecognizer.from_sense_voice(
                model=os.path.join(d, "model.int8.onnx"),
                tokens=os.path.join(d, "tokens.txt"),
                num_threads=1,
                use_itn=True,
            )
        except Exception as ex:
            self._load_error = "ASR 模型加载失败: %s" % ex
            return None

    def feed_pcm16(self, pcm_bytes) -> list[dict]:
        """喂入 s16le PCM（任意长度），返回本轮 VAD 切出的识别事件。

        事件格式：{"text": 识别文本, "barge_in": 是否用户插话}；
        引擎不可用时返回 []（不抛异常，不阻塞调用方）。
        """
        if not self.availability()[0]:
            return []
        try:
            raw = bytes(pcm_bytes or b"")
        except Exception:
            return []
        if not raw:
            return []
        self._pending.extend(raw)
        events: list[dict] = []
        while len(self._pending) >= _FRAME_BYTES:
            frame = bytes(self._pending[:_FRAME_BYTES])
            del self._pending[:_FRAME_BYTES]
            ev = self._consume_frame(frame)
            if ev is not None:
                events.append(ev)
        return events

    def _consume_frame(self, frame: bytes) -> dict | None:
        if self._is_speech(frame):
            self._speech_frames += 1
            self._silence_frames = 0
            if self._speech_frames >= self._min_frames(self.config.min_speech_sec):
                self._in_speech = True
            self._speech.extend(frame)
            return None
        self._silence_frames += 1
        if not self._in_speech:
            if self._speech or self._speech_frames:
                self._speech = bytearray()
            self._speech_frames = 0
            return None
        self._speech.extend(frame)
        if self._silence_frames >= self._min_frames(self.config.min_silence_sec):
            return self._finalize()
        return None

    def _finalize(self) -> dict | None:
        speech_bytes = bytes(self._speech)
        self._speech = bytearray()
        self._speech_frames = 0
        self._silence_frames = 0
        self._in_speech = False
        if not speech_bytes:
            return None
        text = self._recognize(speech_bytes)
        if not text:
            return None
        return {"text": text, "barge_in": False}

    def _min_frames(self, seconds) -> int:
        sec = max(0.0, float(seconds or 0.0))
        return max(1, int(math.ceil(sec / _frame_sec(self.config.sample_rate))))

    def _is_speech(self, frame: bytes) -> bool:
        eng = self._vad_engine
        if eng is None:
            return pcm16_rms(frame) > self.config.vad_threshold * _FALLBACK_RMS_RANGE
        samples = [v / 32768.0 for v in _s16le_samples(frame)]
        try:
            fn = getattr(eng, "is_speech", None)
            if callable(fn):
                prob = fn(samples, sample_rate=int(self.config.sample_rate))
            elif callable(eng):
                prob = eng(samples)
            else:
                return False
            if isinstance(prob, (list, tuple)) and prob:
                prob = prob[0]
            return _clamp01(prob) >= _clamp01(self.config.vad_threshold)
        except Exception:
            return False

    def _recognize(self, speech_bytes: bytes) -> str:
        eng = self._asr_engine
        if eng is None:
            return ""
        samples = [v / 32768.0 for v in _s16le_samples(speech_bytes)]
        try:
            fn = getattr(eng, "recognize", None)
            if callable(fn):
                res = fn(samples, sample_rate=int(self.config.sample_rate))
            elif callable(eng):
                res = eng(samples)
            else:
                return ""
        except Exception:
            return ""
        return _extract_text(res)

    def reset(self) -> None:
        """清空 VAD 缓冲与未完成语音段（不卸载引擎）。"""
        self._pending = bytearray()
        self._speech = bytearray()
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0


def _frame_sec(sample_rate) -> float:
    try:
        sr = int(sample_rate or 16000)
    except (TypeError, ValueError):
        sr = 16000
    return _FRAME_SAMPLES / float(sr if sr > 0 else 16000)


def _extract_text(res) -> str:
    """从 ASR 返回值取文本（str / 带 text 属性对象 / dict / 列表）。"""
    if res is None:
        return ""
    if isinstance(res, str):
        return res.strip()
    if isinstance(res, dict):
        return str(res.get("text", "") or "").strip()
    if isinstance(res, (list, tuple)):
        return " ".join(t for t in (_extract_text(x) for x in res) if t).strip()
    text = getattr(res, "text", None)
    return "" if text is None else str(text).strip()
