# -*- coding: utf-8 -*-
"""voice_input_rules.py — SenseVoice 情绪标签解析与中文停顿防抢答策略（无 Qt 依赖）。"""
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
