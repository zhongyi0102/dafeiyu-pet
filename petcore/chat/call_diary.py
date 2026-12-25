"""Pure-logic voice call utilities: fast TTS splitting, diary persistence, and callback scheduling."""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

_FIRST_PUNCT_RE = re.compile(r"[，,、。！？!?；;…~～\n]")
_STRONG_PUNCT_RE = re.compile(r"[。！？!?；;\n]")
_NON_CONTENT_RE = re.compile(r"[\s，,、。！？!?；;…~～\"'“”‘’()（）\[\]【】]+")

_PORTRAIT_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("current_focus", "写代码", ("写代码", "编程", "调试", "debug", "refactor", "项目")),
    ("current_focus", "备考", ("考试", "复习", "刷题", "备考", "作业", "论文")),
    ("likes_dislikes", "喜欢听歌", ("听歌", "音乐", "歌单", "单曲循环")),
    ("routine", "容易熬夜", ("熬夜", "通宵", "太晚睡", "两点才睡", "三点才睡")),
    ("comfort_style", "疲惫时想被温柔陪伴", ("好累", "累了", "疲惫", "疲倦", "撑不住", "有点累")),
)

_MISSED_NOTE = "刚刚给你打了通电话没接上，忙完记得找我呀～"


def _effective_len(text: str) -> int:
    return len(_NON_CONTENT_RE.sub("", text))


def _format_duration(duration_sec: float) -> str:
    total = max(0, int(round(duration_sec)))
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}小时{minutes}分{seconds}秒"
    if minutes > 0:
        return f"{minutes}分{seconds}秒"
    return f"{seconds}秒"


class FastFirstSentenceSplitter:
    """Split streaming call text quickly for the first TTS chunk, then cleanly by sentence."""

    FIRST_MIN_CHARS = 4
    FIRST_MAX_NO_PUNCT = 14
    NEXT_MIN_CHARS = 8

    def __init__(self) -> None:
        self._buf = ""
        self._emitted_first = False

    def feed(self, chunk: str) -> list[str]:
        if not chunk:
            return []
        self._buf += chunk
        emitted: list[str] = []

        while self._buf:
            if not self._emitted_first:
                cut = self._find_first_cut(self._buf)
                if cut is None:
                    break
                segment = self._buf[:cut].strip()
                self._buf = self._buf[cut:]
                if segment:
                    emitted.append(segment)
                    self._emitted_first = True
                continue

            cut = self._find_strong_cut(self._buf)
            if cut is None:
                break
            segment = self._buf[:cut].strip()
            self._buf = self._buf[cut:]
            if segment:
                emitted.append(segment)

        return emitted

    def flush(self) -> list[str]:
        rest = self._buf.strip()
        self._buf = ""
        if not rest:
            return []
        self._emitted_first = True
        return [rest]

    def _find_first_cut(self, text: str) -> int | None:
        for match in _FIRST_PUNCT_RE.finditer(text):
            end = match.end()
            if _effective_len(text[:end]) >= self.FIRST_MIN_CHARS:
                return end
        if _effective_len(text) >= self.FIRST_MAX_NO_PUNCT:
            eff = 0
            for idx, ch in enumerate(text):
                if not _NON_CONTENT_RE.fullmatch(ch):
                    eff += 1
                if eff >= self.FIRST_MAX_NO_PUNCT:
                    return idx + 1
        return None

    def _find_strong_cut(self, text: str) -> int | None:
        for match in _STRONG_PUNCT_RE.finditer(text):
            end = match.end()
            if _effective_len(text[:end]) >= self.NEXT_MIN_CHARS:
                return end
        return None


def _extract_topics(turns: list[dict[str, Any]], limit: int = 3) -> list[str]:
    topics: list[str] = []
    seen: set[str] = set()
    for turn in turns:
        if turn.get("role") != "user":
            continue
        raw = str(turn.get("text", "")).strip()
        if not raw:
            continue
        snippet = raw[:28] + ("…" if len(raw) > 28 else "")
        if snippet not in seen:
            seen.add(snippet)
            topics.append(snippet)
        if len(topics) >= limit:
            break
    if not topics:
        topics.append("彼此安静待了一会儿")
    return topics


def _extract_portrait_observations(turns: list[dict[str, Any]]) -> list[dict[str, str]]:
    user_text = "\n".join(
        str(turn.get("text", "")).strip()
        for turn in turns
        if turn.get("role") == "user" and str(turn.get("text", "")).strip()
    )
    if not user_text:
        return []
    lowered = user_text.lower()
    observations: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for dim, label, keywords in _PORTRAIT_RULES:
        if any(kw.lower() in lowered for kw in keywords):
            key = (dim, label)
            if key not in seen:
                seen.add(key)
                observations.append({"dim": dim, "value": label, "source": "call_diary"})
    return observations


def build_call_diary_entry(
    turns: list[dict[str, Any]],
    duration_sec: float,
    *,
    emotion: str = "",
    companion_name: str = "大肥鱼",
) -> dict[str, Any]:
    """Build a warm markdown voice-call diary entry and structured metadata."""
    ts = time.time()
    duration_label = _format_duration(duration_sec)
    topics = _extract_topics(turns, limit=3)
    mood = emotion.strip() or "温和又放松"
    topic_lines = "\n".join(f"- {topic}" for topic in topics)
    diary_text = (
        f"### {companion_name}的语音日记\n\n"
        f"- **通话时长**：{duration_label}\n"
        f"- **情绪氛围**：{mood}\n\n"
        f"**今天聊到的小片段**\n"
        f"{topic_lines}\n\n"
        f"挂断前心里还是暖暖的，能听见你的声音真好，{companion_name}会一直在这里陪着你呀。"
    )
    return {
        "ts": ts,
        "duration_sec": max(0.0, float(duration_sec)),
        "emotion": mood,
        "companion_name": companion_name,
        "topics": topics,
        "turn_count": len(turns),
        "diary_text": diary_text,
    }


def _try_append_growth_journal(app_dir: str, diary_text: str, ts: float) -> None:
    try:
        from petcore.memory.growth_journal import append_growth_entry

        append_growth_entry(app_dir, diary_text, kind="call_diary", ts=ts)
    except Exception as exc:
        LOG.debug("growth_journal unavailable, skipped call diary sync: %s", exc)


def _try_observe_portrait(app_dir: str, observations: list[dict[str, str]]) -> int:
    if not observations:
        return 0
    try:
        from petcore.memory.user_portrait import observe_portrait

        observe_portrait(app_dir, observations, force=False)
        return len(observations)
    except Exception as exc:
        LOG.debug("user_portrait unavailable, skipped call diary observations: %s", exc)
        return 0


def save_call_diary_and_portrait(
    app_dir: str,
    turns: list[dict[str, Any]],
    duration_sec: float,
    *,
    emotion: str = "",
) -> dict[str, Any]:
    """Persist call diary JSONL, sync growth journal if present, and update user portrait."""
    entry = build_call_diary_entry(turns, duration_sec, emotion=emotion)
    diary_path = Path(app_dir) / "data" / "memory" / "call_diaries.jsonl"
    saved = False
    try:
        diary_path.parent.mkdir(parents=True, exist_ok=True)
        with diary_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        saved = True
    except OSError as exc:
        LOG.warning("Failed to save call diary to %s: %s", diary_path, exc)

    if saved:
        _try_append_growth_journal(app_dir, entry["diary_text"], entry["ts"])

    observations = _extract_portrait_observations(turns)
    portrait_obs = _try_observe_portrait(app_dir, observations)
    return {
        "saved": saved,
        "diary_text": entry["diary_text"],
        "portrait_obs": portrait_obs,
    }


def _day_key(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


class CallBackScheduler:
    """Restrained proactive callback scheduler persisted under app_dir."""

    DEFAULT_MAX_DAILY = 2
    DEFAULT_MIN_GAP_SEC = 3 * 3600
    DECLINE_COOLDOWN_SEC = 4 * 3600

    def __init__(
        self,
        app_dir: str,
        *,
        max_daily: int = DEFAULT_MAX_DAILY,
        min_gap_sec: float = DEFAULT_MIN_GAP_SEC,
        decline_cooldown_sec: float = DECLINE_COOLDOWN_SEC,
    ) -> None:
        self._state_path = Path(app_dir) / "data" / "state" / "callback_state.json"
        self.max_daily = max(0, int(max_daily))
        self.min_gap_sec = max(0.0, float(min_gap_sec))
        self.decline_cooldown_sec = max(0.0, float(decline_cooldown_sec))

    def _load_state(self) -> dict[str, Any]:
        default: dict[str, Any] = {
            "date": "",
            "daily_count": 0,
            "last_attempt_ts": 0.0,
            "cooldown_until_ts": 0.0,
            "last_outcome": "",
            "last_reason": "",
        }
        if not self._state_path.exists():
            return default
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOG.warning("Failed to read callback state %s: %s", self._state_path, exc)
            return default
        if not isinstance(data, dict):
            return default
        default.update(data)
        return default

    def _save_state(self, state: dict[str, Any]) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            LOG.warning("Failed to save callback state %s: %s", self._state_path, exc)

    def _normalize_day(self, state: dict[str, Any], ts: float) -> dict[str, Any]:
        today = _day_key(ts)
        if state.get("date") != today:
            state["date"] = today
            state["daily_count"] = 0
        return state

    def can_callback(
        self,
        now_ts: float | None = None,
        *,
        in_dnd: bool = False,
        screen_locked: bool = False,
        fullscreen: bool = False,
    ) -> tuple[bool, str]:
        if in_dnd:
            return False, "dnd"
        if screen_locked:
            return False, "screen_locked"
        if fullscreen:
            return False, "fullscreen"

        ts = time.time() if now_ts is None else float(now_ts)
        state = self._normalize_day(self._load_state(), ts)

        cooldown_until = float(state.get("cooldown_until_ts") or 0.0)
        if ts < cooldown_until:
            return False, "cooldown"

        if int(state.get("daily_count") or 0) >= self.max_daily:
            return False, "daily_limit"

        last_attempt = float(state.get("last_attempt_ts") or 0.0)
        if last_attempt > 0.0 and (ts - last_attempt) < self.min_gap_sec:
            return False, "min_gap"

        return True, "ok"

    def record_attempt(self, reason: str, now_ts: float | None = None) -> dict[str, Any]:
        ts = time.time() if now_ts is None else float(now_ts)
        state = self._normalize_day(self._load_state(), ts)
        state["daily_count"] = int(state.get("daily_count") or 0) + 1
        state["last_attempt_ts"] = ts
        state["last_reason"] = str(reason)
        self._save_state(state)
        return dict(state)

    def record_outcome(self, outcome: str, now_ts: float | None = None) -> dict[str, Any]:
        if outcome not in {"accepted", "declined", "missed"}:
            raise ValueError(f"Unsupported callback outcome: {outcome}")

        ts = time.time() if now_ts is None else float(now_ts)
        state = self._normalize_day(self._load_state(), ts)
        state["last_outcome"] = outcome
        result: dict[str, Any] = {"outcome": outcome, "ts": ts}

        if outcome == "declined":
            cooldown_until = ts + self.decline_cooldown_sec
            state["cooldown_until_ts"] = cooldown_until
            result["cooldown_until_ts"] = cooldown_until
        elif outcome == "missed":
            result["message"] = _MISSED_NOTE

        self._save_state(state)
        return result
