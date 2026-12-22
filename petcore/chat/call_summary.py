# -*- coding: utf-8 -*-
"""call_summary.py — 语音通话零延迟本地纪要卡生成器（纯 Python，无 Qt 依赖）。

职责：
  在语音通话过程中零开销记录对话轮次、顺手执行的本地动作、看屏窗口与情绪状态，
  通话结束时纯本地提取并生成 <=280 字的通话纪要卡（不额外调用 LLM，0ms 延迟）。
"""
from __future__ import annotations

from collections import Counter
import re
import time

MAX_SUMMARY_CHARS = 280

_EDGE_PUNCT = " \t\r\n，,。.!！?？:：;；~～、\"'「」『』()（）[]【】…·-"
_SPACE_RE = re.compile(r"\s+")
_NORM_KEY_RE = re.compile(r"[\s\W_]+", re.UNICODE)
_REPEATED_FILLER_RE = re.compile(
    r"^[嗯哦噢啊呃额哈嘿呵呀哇呢嘛吧啦哟喂~～]+$"
)

_FILLER_WORDS = frozenset({
    "嗯", "嗯嗯", "嗯哼", "哦", "哦哦", "噢", "啊", "啊啊", "呃", "额",
    "好", "好的", "好呀", "好吧", "好嘞", "行", "行吧", "行呀",
    "可以", "没问题", "对", "对对", "对呀", "是的", "是呀", "是吗",
    "哈哈", "哈哈哈", "呵呵", "嘿嘿", "谢谢", "谢啦",
    "知道", "知道了", "明白", "明白了", "收到",
    "拜拜", "再见", "晚安", "早安", "喂", "喂喂", "在吗",
    "ok", "okay", "yes", "no", "yeah", "yep", "hmm", "uh", "um",
})

_ACTION_LABELS = {
    "reminder": "定提醒",
    "voice_ctrl": "调语音",
    "quick_sing": "快唱",
    "web_search": "查资料",
    "todo": "记待办",
    "screen": "看屏幕",
}

_NEUTRAL_EMOTIONS = frozenset({
    "", "neutral", "calm", "normal", "default", "平静", "中性", "默认",
})

_EMOTION_LABELS = {
    "happy": "开心轻快",
    "excited": "兴奋期待",
    "gentle": "温柔舒缓",
    "sad": "低落需安抚",
    "angry": "略显急躁",
    "shy": "害羞轻柔",
    "sleepy": "犯困慵懒",
    "tired": "有些疲惫",
    "anxious": "略微焦虑",
    "surprised": "惊喜意外",
    "playful": "俏皮活跃",
    "warm": "温暖贴心",
}


def _clean_text(text: str) -> str:
    raw = _SPACE_RE.sub(" ", str(text or "")).strip()
    return raw.strip(_EDGE_PUNCT)


def _truncate(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1].rstrip(_EDGE_PUNCT) + "…"


def _is_filler(text: str) -> bool:
    cleaned = _clean_text(text)
    if not cleaned or len(cleaned) <= 1:
        return True
    low = cleaned.lower()
    if low in _FILLER_WORDS:
        return True
    if _REPEATED_FILLER_RE.match(cleaned):
        return True
    return False


def _norm_key(text: str) -> str:
    return _NORM_KEY_RE.sub("", text.lower())


def _format_duration(seconds: int) -> str:
    secs_total = max(0, int(seconds))
    mins, secs = divmod(secs_total, 60)
    return "%d分%d秒" % (mins, secs)


def _format_action(kind: str, detail: str) -> str:
    k = str(kind or "").strip().lower()
    label = _ACTION_LABELS.get(k, str(kind or "").strip() or "操作")
    d = _clean_text(detail)
    if not d:
        return label
    if d.startswith(label):
        return _truncate(d, 18)
    return "%s（%s）" % (label, _truncate(d, 14))


def _format_emotion(raw_emotion: str) -> str:
    emo = str(raw_emotion or "").strip()
    low = emo.lower()
    if low in _NEUTRAL_EMOTIONS:
        return ""
    if low in _EMOTION_LABELS:
        return _EMOTION_LABELS[low]
    return _truncate(emo, 10)


def _fit_card_budget(lines: list[str], max_chars: int = MAX_SUMMARY_CHARS) -> str:
    card = "\n".join(lines)
    if len(card) <= max_chars:
        return card
    work = list(lines)
    while len("\n".join(work)) > max_chars and len(work) > 1:
        overflow = len("\n".join(work)) - max_chars
        idx = max(range(1, len(work)), key=lambda i: len(work[i]))
        line = work[idx]
        if len(line) <= 8:
            break
        cut = min(overflow, len(line) - 8)
        work[idx] = _truncate(line, len(line) - cut)
    card = "\n".join(work)
    if len(card) > max_chars:
        card = _truncate(card, max_chars)
    return card


class CallSummaryRecorder:
    """纯本地语音通话纪要记录器（0ms、零外部依赖、零 Qt）。"""

    def __init__(self) -> None:
        self._started_at: float | None = None
        self._turns: int = 0
        self._topics: list[str] = []
        self._topic_keys: set[str] = set()
        self._actions: list[str] = []
        self._action_keys: set[str] = set()
        self._screens: list[str] = []
        self._screen_keys: set[str] = set()
        self._emotions: list[str] = []

    @property
    def turn_count(self) -> int:
        return self._turns

    def reset(self) -> None:
        """清空当前通话记录状态。"""
        self._started_at = None
        self._turns = 0
        self._topics.clear()
        self._topic_keys.clear()
        self._actions.clear()
        self._action_keys.clear()
        self._screens.clear()
        self._screen_keys.clear()
        self._emotions.clear()

    def start_call(self, ts: float | None = None) -> None:
        """开始新一通语音通话，重置状态并记录起始时间戳。"""
        self.reset()
        self._started_at = time.time() if ts is None else float(ts)

    def record_turn(
        self,
        user_text: str,
        assistant_text: str = "",
        *,
        emotion: str = "",
        screen_window: str = "",
    ) -> None:
        """记录一轮通话交互（用户输入、可选回复、情绪、看屏窗口名）。"""
        if self._started_at is None:
            self._started_at = time.time()
        self._turns += 1
        _ = assistant_text  # 保留参数签名，纪要优先提炼用户话题以防冗长

        if not _is_filler(user_text):
            cleaned = _clean_text(user_text)
            key = _norm_key(cleaned)
            if key and key not in self._topic_keys:
                self._topic_keys.add(key)
                self._topics.append(_truncate(cleaned, 22))

        win = _clean_text(screen_window)
        if win:
            wkey = _norm_key(win)
            if wkey and wkey not in self._screen_keys:
                self._screen_keys.add(wkey)
                self._screens.append(_truncate(win, 16))

        emo_label = _format_emotion(emotion)
        if emo_label:
            self._emotions.append(emo_label)

    def record_action(self, kind: str, detail: str) -> None:
        """记录通话中顺手执行的动作（如 reminder/voice_ctrl/quick_sing/web_search）。"""
        item = _format_action(kind, detail)
        key = _norm_key(item)
        if key and key not in self._action_keys:
            self._action_keys.add(key)
            self._actions.append(item)

    def _build_action_screen_line(self) -> str:
        parts: list[str] = []
        if self._actions:
            parts.append("顺手办了：%s" % "、".join(self._actions[:3]))
        if self._screens:
            parts.append("看过屏幕：%s" % "、".join(self._screens[:2]))
        return "；".join(parts)

    def _build_emotion_line(self) -> str:
        if not self._emotions:
            return ""
        counts = Counter(self._emotions)
        last_pos = {emo: i for i, emo in enumerate(self._emotions)}
        ranked = sorted(
            counts.keys(),
            key=lambda e: (counts[e], last_pos[e]),
            reverse=True,
        )
        return "语气状态：%s" % "、".join(ranked[:2])

    def build_summary_card(self, min_turns: int = 4, ts: float | None = None) -> str:
        """生成 <=280 字的通话纪要卡；不足 min_turns 轮返回空串。"""
        if self._turns < max(1, int(min_turns)):
            return ""

        end_ts = time.time() if ts is None else float(ts)
        elapsed = int(round(end_ts - self._started_at)) if self._started_at is not None else 0
        header = "📞 通话纪要（%d 轮 · %s）" % (self._turns, _format_duration(elapsed))

        topic_body = "、".join(self._topics[:3]) if self._topics else "日常闲聊"
        lines = [header, "聊到：%s" % topic_body]

        act_line = self._build_action_screen_line()
        if act_line:
            lines.append(act_line)

        emo_line = self._build_emotion_line()
        if emo_line:
            lines.append(emo_line)

        return _fit_card_budget(lines, MAX_SUMMARY_CHARS)
