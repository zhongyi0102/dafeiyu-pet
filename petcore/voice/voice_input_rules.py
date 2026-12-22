# -*- coding: utf-8 -*-
"""voice_input_rules.py — SenseVoice 标签解析、音频前端预处理与多引擎 ASR 加载（无 Qt 依赖）。"""
import math
import os
import re

_TAG_RE = re.compile(r"<\|([^<>|]+)\|>")

_EMOTION_TAGS = {
    "happy": "happy", "sad": "sad", "angry": "angry", "neutral": "neutral",
    "fearful": "fearful", "disgusted": "disgusted", "surprised": "surprised",
}
_EVENT_TAGS = {"laughter", "sigh", "bgm", "applause", "crying", "cough", "sneeze", "breath"}
_EMOTION_HINTS = {
    "happy": "[用户当前语气: 开心]",
    "sad": "[用户当前语气: 低落]",
    "angry": "[用户当前语气: 生气]",
    "fearful": "[用户当前语气: 害怕]",
    "disgusted": "[用户当前语气: 厌恶]",
    "surprised": "[用户当前语气: 惊讶]",
}


def parse_sensevoice_tags(raw_text: str) -> dict:
    """解析 SenseVoice 富文本里的情绪与非语音事件标签，剥离所有 <|...|> 标记。"""
    raw = raw_text if isinstance(raw_text, str) else ("" if raw_text is None else str(raw_text))
    emotion = ""
    events: list[str] = []
    for token in _TAG_RE.findall(raw):
        key = token.strip().lower()
        if key in _EMOTION_TAGS:
            if not emotion or (emotion == "neutral" and key != "neutral"):
                emotion = _EMOTION_TAGS[key]
        elif key in _EVENT_TAGS and key not in events:
            events.append(key)
    text = re.sub(r"\s+", " ", _TAG_RE.sub(" ", raw)).strip()
    return {
        "text": text,
        "emotion": emotion or "neutral",
        "events": events,
        "prompt_hint": _EMOTION_HINTS.get(emotion, ""),
    }


class ChineseEndOfTurnPolicy:
    """中文语义停顿策略：动态调整 VAD 静音等待门限，防止思考停顿被抢答。"""

    _BOUNDARY_SILENCE = 0.75
    _THINKING_TAILS = (
        "我觉得", "而且", "但是", "然后", "因为", "所以", "那个", "就是", "其实",
        "还有", "如果", "不过", "或者", "的话",
        "的", "了", "是", "在", "和", "但", "呃", "嗯",
    )
    _FINISHED_TAILS = (
        "是不是", "好不好", "了没",
        "吗", "呢", "吧", "啊", "呀", "哦", "啦", "哈",
        "？", "?", "！", "!", "。", "．", ".",
    )

    def __init__(self, base_silence_sec=0.45, thinking_silence_sec=1.20, peek_silence_sec=0.30) -> None:
        self.base_silence_sec = float(base_silence_sec)
        self.thinking_silence_sec = float(thinking_silence_sec)
        self.peek_silence_sec = float(peek_silence_sec)

    @staticmethod
    def _clean(partial_text) -> str:
        if not isinstance(partial_text, str):
            partial_text = "" if partial_text is None else str(partial_text)
        return _TAG_RE.sub("", partial_text).strip()

    def recommended_silence_sec(self, partial_text: str) -> float:
        text = self._clean(partial_text)
        if not text:
            return self.thinking_silence_sec
        if text.endswith(self._FINISHED_TAILS):
            return self.base_silence_sec
        if text.endswith(self._THINKING_TAILS) or len(text) <= 2:
            return self.thinking_silence_sec
        return self._BOUNDARY_SILENCE


def preprocess_asr_samples(samples, sample_rate: int = 16000) -> list[float]:
    """ASR 音频前端：80Hz 一阶高通去底噪/直流偏置 + 轻声软 AGC（不放大静音）。"""
    xs = [float(v) for v in samples]
    n = len(xs)
    if n == 0:
        return []
    sr = int(sample_rate or 16000)
    if sr <= 0:
        sr = 16000
    rc = 1.0 / (2.0 * math.pi * 80.0)
    dt = 1.0 / float(sr)
    a = rc / (rc + dt)
    out = [0.0] * n
    prev_x = xs[0]
    prev_y = 0.0
    for i in range(1, n):
        x = xs[i]
        y = a * (prev_y + x - prev_x)
        out[i] = y
        prev_x = x
        prev_y = y
    rms = math.sqrt(sum(v * v for v in out) / float(n))
    if 0.002 < rms < 0.12:
        gain = min(10.0, 0.12 / rms)
        out = [max(-0.92, min(0.92, v * gain)) for v in out]
    return out


def _resolve_asr_backend(backend: str, model_dir: str, default_sv_dir: str, default_pf_dir: str) -> str:
    bk = (backend or "sensevoice").strip().lower()
    if bk != "auto":
        return bk
    if model_dir:
        base = os.path.basename(os.path.normpath(model_dir)).lower()
        return "paraformer" if "paraformer" in base else "sensevoice"
    if os.path.isdir(default_sv_dir):
        return "sensevoice"
    if os.path.isdir(default_pf_dir):
        return "paraformer"
    return "sensevoice"


def load_sherpa_asr(
    sherpa,
    backend: str,
    model_dir: str,
    default_sv_dir: str,
    default_pf_dir: str,
) -> tuple[object | None, str]:
    """按 backend（sensevoice / paraformer / auto）加载 sherpa-onnx 离线识别器。"""
    bk = _resolve_asr_backend(backend, model_dir, default_sv_dir, default_pf_dir)
    if bk not in ("sensevoice", "paraformer"):
        return None, "不支持的 ASR 后端: %s" % backend
    d = model_dir or (default_pf_dir if bk == "paraformer" else default_sv_dir)
    if not d:
        return None, "未配置 ASR 模型目录（VoiceInputConfig.asr_model_dir 为空）"
    if not os.path.isdir(d):
        return None, "ASR 模型目录不存在: %s" % d
    tokens = os.path.join(d, "tokens.txt")
    model = os.path.join(d, "model.int8.onnx")
    if bk == "paraformer" and not os.path.exists(model):
        alt = os.path.join(d, "model.onnx")
        if os.path.exists(alt):
            model = alt
    try:
        if bk == "paraformer":
            rec = sherpa.OfflineRecognizer.from_paraformer(
                paraformer=model,
                tokens=tokens,
                num_threads=4,
            )
        else:
            rec = sherpa.OfflineRecognizer.from_sense_voice(
                model=model,
                tokens=tokens,
                language="zh",
                num_threads=4,
                use_itn=True,
            )
    except Exception as ex:
        return None, "ASR 模型加载失败: %s" % ex
    return rec, ""
