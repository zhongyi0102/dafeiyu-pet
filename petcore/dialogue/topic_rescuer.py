# -*- coding: utf-8 -*-
"""topic_rescuer.py — 主动带节奏与冷场救场引擎（纯 Python，零 Qt）。

职责：
1. 冷场判定 (`detect_awkward_silence`)：基于最近消息、连续极短回复、
   单轮无后续追问、空闲时长或主动搭话被冷落，判断是否需要轻救场；
2. 轻话题生成 (`build_rescue_topic`)：聚合 DailyLivingEngine（日程/小剧场/
   天气季节情绪/专属梗）、天气快照与本地歌单，生成温柔不尴尬的轻话题
   (`prompt_line <= 80` 字) 及 2–3 个可直接点击的短选项 (`<= 10` 字)。

所有外部文件与模块读取均异常隔离，仅记录 debug 日志，绝不向上抛。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

LOG = logging.getLogger(__name__)

MAX_PROMPT_CHARS = 80
MAX_CHIP_CHARS = 10
DEFAULT_IDLE_THRESHOLD_SEC = 180.0
DEFAULT_SHORT_REPLY_THRESHOLD = 2

_SHORT_FILLERS = frozenset(
    {
        "嗯",
        "嗯嗯",
        "嗯哼",
        "哦",
        "哦哦",
        "噢",
        "好",
        "好的",
        "好吧",
        "行",
        "行吧",
        "哈哈",
        "哈哈哈",
        "呵呵",
        "嘿嘿",
        "ok",
        "okay",
        "k",
        "唔",
        "额",
        "呃",
        "没啥",
        "还好",
        "一般",
        "随便",
        "都可以",
        "知道了",
    }
)
_AUDIO_EXTS = frozenset({".mp3", ".flac", ".wav", ".m4a", ".ogg", ".aac"})
_PUNCT_RE = re.compile(r"[\s，。！？,.!?~～…、]+")
_SECRET_RE = re.compile(
    r"(?i)(?:sk-[a-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{10,}|ghp_[0-9A-Za-z]{10,}|Bearer\s+[A-Za-z0-9._-]{8,})"
)


def _redact(text: str) -> str:
    if not text:
        return ""
    return _SECRET_RE.sub("***", str(text))


def _trim_text(text: str, limit: int) -> str:
    cleaned = _redact(" ".join(str(text or "").split()))
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip("，。、；： ") + "…"


def _sanitize_chips(options: Sequence[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in options:
        chip = _redact(" ".join(str(raw or "").split()))
        if not chip:
            continue
        if len(chip) > MAX_CHIP_CHARS:
            chip = chip[:MAX_CHIP_CHARS]
        if chip not in seen:
            seen.add(chip)
            result.append(chip)
        if len(result) >= 3:
            break
    for fallback in ("随便聊聊", "听首歌吧", "先歇会儿"):
        if len(result) >= 2:
            break
        if fallback not in seen:
            seen.add(fallback)
            result.append(fallback)
    return result[:3]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
        return num if num == num else default
    except (TypeError, ValueError):
        return default


def _normalize_messages(
    recent_messages: Sequence[Mapping[str, Any] | str] | None,
) -> list[tuple[str, str]]:
    """将输入消息规整为 [(role, text), ...]。"""
    if not recent_messages:
        return []
    items: list[tuple[str, str]] = []
    for raw in recent_messages:
        if isinstance(raw, str):
            text = raw.strip()
            if text:
                items.append(("user", text))
        elif isinstance(raw, Mapping):
            role = str(raw.get("role") or "user").strip().lower()
            text = str(raw.get("content") or raw.get("text") or "").strip()
            if text:
                items.append((role, text))
    return items


def _is_short_reply(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if "?" in stripped or "？" in stripped:
        return False
    core = _PUNCT_RE.sub("", stripped).lower()
    if not core:
        return True
    if core in _SHORT_FILLERS:
        return True
    return len(core) <= 3


def detect_awkward_silence(
    recent_messages: Sequence[Mapping[str, Any] | str] | None = None,
    *,
    idle_sec: float = 0.0,
    idle_threshold_sec: float = DEFAULT_IDLE_THRESHOLD_SEC,
    proactive_ignored: bool = False,
    short_reply_threshold: int = DEFAULT_SHORT_REPLY_THRESHOLD,
) -> dict[str, Any]:
    """判断是否出现冷场或适合轻救场的信号。

    返回:
        {"needed": bool, "reason": str, "intensity": str}
    """
    idle = max(0.0, _safe_float(idle_sec, 0.0))
    threshold = max(1.0, _safe_float(idle_threshold_sec, DEFAULT_IDLE_THRESHOLD_SEC))
    short_limit = max(1, int(short_reply_threshold))

    if proactive_ignored:
        return {"needed": True, "reason": "proactive_ignored", "intensity": "light"}

    msgs = _normalize_messages(recent_messages)
    user_msgs = [text for role, text in msgs if role == "user"]

    consecutive_short = 0
    for text in reversed(user_msgs):
        if _is_short_reply(text):
            consecutive_short += 1
        else:
            break
    if consecutive_short >= short_limit:
        return {"needed": True, "reason": "consecutive_short_replies", "intensity": "medium"}

    if user_msgs:
        last_user = user_msgs[-1]
        last_role, last_text = msgs[-1]
        has_question = ("?" in last_text) or ("？" in last_text)
        user_has_question = ("?" in last_user) or ("？" in last_user)
        if not user_has_question and not has_question:
            if _is_short_reply(last_user) and (last_role != "user" or len(user_msgs) == 1):
                return {"needed": True, "reason": "single_turn_no_followup", "intensity": "light"}
            if idle >= min(60.0, threshold):
                return {"needed": True, "reason": "single_turn_no_followup", "intensity": "light"}

    if idle >= threshold:
        return {"needed": True, "reason": "idle_timeout", "intensity": "light"}

    return {"needed": False, "reason": "active_conversation", "intensity": "none"}


def _extract_weather_text(
    weather_snap: Mapping[str, Any] | None,
    signals: Mapping[str, Any] | None,
) -> str:
    snap = weather_snap
    if snap is None and isinstance(signals, Mapping):
        cand = signals.get("weather_snap")
        if isinstance(cand, Mapping):
            snap = cand
        elif isinstance(cand, str) and cand.strip():
            return cand.strip()
    if not isinstance(snap, Mapping):
        return ""
    desc = str(snap.get("description") or snap.get("text") or snap.get("weather") or "").strip()
    temp = snap.get("temperature") if snap.get("temperature") is not None else snap.get("temp")
    if desc and temp not in (None, ""):
        return f"{desc} {temp}°C"
    return desc


def _load_local_songs(app_dir: str, signals: Mapping[str, Any] | None) -> list[str]:
    """安全提取歌单标题：优先 signals['songs']，否则扫描 <app_dir>/data/music。"""
    songs: list[str] = []
    if isinstance(signals, Mapping):
        raw_songs = signals.get("songs")
        if isinstance(raw_songs, (list, tuple)):
            for item in raw_songs:
                title = (
                    str(item.get("title") or item.get("name") or "").strip()
                    if isinstance(item, Mapping)
                    else str(item or "").strip()
                )
                if title:
                    songs.append(title)
    if songs or not app_dir:
        return songs[:20]

    music_dir = os.path.join(app_dir, "data", "music")
    if not os.path.isdir(music_dir):
        return []
    try:
        for name in sorted(os.listdir(music_dir)):
            full = os.path.join(music_dir, name)
            if not os.path.isfile(full):
                continue
            stem, ext = os.path.splitext(name)
            ext_low = ext.lower()
            if ext_low in _AUDIO_EXTS and stem.strip():
                songs.append(stem.strip())
            elif ext_low == ".json":
                songs.extend(_parse_playlist_json(full))
            if len(songs) >= 20:
                break
    except Exception as exc:
        LOG.debug("[topic_rescuer] 扫描本地歌单失败 (%s): %s", music_dir, exc)
    return songs[:20]


def _parse_playlist_json(path: str) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:
        LOG.debug("[topic_rescuer] 读取歌单 JSON 失败 (%s): %s", path, exc)
        return []
    raw_list = data if isinstance(data, list) else (data.get("songs") if isinstance(data, Mapping) else [])
    if not isinstance(raw_list, list):
        return []
    titles: list[str] = []
    for item in raw_list:
        title = (
            str(item.get("title") or item.get("name") or "").strip()
            if isinstance(item, Mapping)
            else str(item or "").strip()
        )
        if title:
            titles.append(title)
    return titles


def _collect_living_candidates(
    app_dir: str,
    day: str,
    hour: int,
    weather_text: str,
) -> list[dict[str, Any]]:
    """从 DailyLivingEngine 安全聚合日程/小剧场/天气心情/专属梗候选。"""
    candidates: list[dict[str, Any]] = []
    if not app_dir:
        return candidates
    try:
        from petcore.life.daily_living import DailyLivingEngine

        engine = DailyLivingEngine(app_dir)
        arc = engine.get_or_advance_arc(day)
        schedule = engine.get_today_schedule(day)
        mood = engine.weather_season_mood(weather_text=weather_text, date_str=day, hour=hour)
        jokes = engine.list_inside_jokes()
    except Exception as exc:
        LOG.debug("[topic_rescuer] 读取 DailyLivingEngine 失败: %s", exc)
        return candidates

    if isinstance(arc, Mapping) and arc.get("title"):
        title = str(arc.get("title") or "").strip()
        update = str(arc.get("today_update") or "").strip()
        line = f"对了，我这边「{title}」今天有新进展：{update}，想听我碎碎念吗？"
        candidates.append(
            {
                "source": "daily_arc",
                "topic_key": f"arc:{arc.get('arc_id', title)}:{day}",
                "prompt_line": line,
                "quick_options": ["听听看", "然后呢", "换个话题"],
            }
        )

    if isinstance(schedule, Mapping):
        act = str(
            schedule.get("afternoon_activity" if hour < 18 else "evening_activity")
            or schedule.get("lunch")
            or ""
        ).strip()
        if act:
            line = f"刚想到我今天打算{act}，你待会儿有什么轻松的小安排吗？"
            candidates.append(
                {
                    "source": "daily_schedule",
                    "topic_key": f"schedule:{day}:{hour // 6}",
                    "prompt_line": line,
                    "quick_options": ["聊聊今天", "推荐吃啥", "先摸会儿鱼"],
                }
            )

    if jokes:
        idx = int(hashlib.md5(f"{day}:joke".encode("utf-8")).hexdigest()[:8], 16) % len(jokes)
        joke = jokes[idx]
        trigger = str(joke.get("trigger") or "").strip()
        if trigger:
            line = f"突然想起咱们那个「{trigger}」的专属梗，忍不住乐了一下，忙完没呀？"
            candidates.append(
                {
                    "source": "inside_joke",
                    "topic_key": f"joke:{trigger}",
                    "prompt_line": line,
                    "quick_options": ["哈哈记得", "再讲讲", "先歇会儿"],
                }
            )

    if weather_text or mood:
        prefix = f"外面{weather_text}，" if weather_text else ""
        mood_part = mood or "气氛挺适合慢下来喘口气"
        line = f"{prefix}{mood_part}，要不要一起发会儿呆？"
        candidates.append(
            {
                "source": "weather_mood",
                "topic_key": f"weather:{day}:{weather_text or 'season'}",
                "prompt_line": line,
                "quick_options": ["聊聊天气", "放首歌听", "先歇会儿"],
            }
        )
    return candidates


def build_rescue_topic(
    app_dir: str = "",
    *,
    weather_snap: Mapping[str, Any] | None = None,
    signals: Mapping[str, Any] | None = None,
    recent_topics: Sequence[str] | None = None,
    date_str: str = "",
    hour: int | None = None,
) -> dict[str, Any]:
    """聚合多源生活素材，生成不尴尬的轻话题与 2–3 个短点击选项。"""
    now_dt = datetime.now()
    day = (date_str or "").strip() or now_dt.strftime("%Y-%m-%d")
    resolved_hour = int(hour) if hour is not None else now_dt.hour
    weather_text = _extract_weather_text(weather_snap, signals)

    candidates = _collect_living_candidates(app_dir, day, resolved_hour, weather_text)

    if weather_text and not any(c["source"] == "weather_mood" for c in candidates):
        candidates.append(
            {
                "source": "weather_mood",
                "topic_key": f"weather:{day}:{weather_text}",
                "prompt_line": f"看天气是{weather_text}，要不要趁着这会儿一起放松一下？",
                "quick_options": ["聊聊天气", "放首歌听", "先歇会儿"],
            }
        )

    songs = _load_local_songs(app_dir, signals)
    if songs:
        s_idx = int(hashlib.md5(f"{day}:{resolved_hour}:song".encode("utf-8")).hexdigest()[:8], 16) % len(songs)
        song = songs[s_idx]
        candidates.append(
            {
                "source": "music_playlist",
                "topic_key": f"music:{song}",
                "prompt_line": f"有点安静呀，要不要一起听首《{song}》换换心情？",
                "quick_options": ["来一首", "换一首歌", "聊点别的"],
            }
        )

    candidates.append(
        {
            "source": "fallback",
            "topic_key": f"fallback:{day}",
            "prompt_line": "安安静静待着也挺舒服的，如果想找点轻松的话题，我随时都在呀～",
            "quick_options": ["随便聊聊", "听首歌吧", "先歇会儿"],
        }
    )

    if len(candidates) > 1:
        offset = int(hashlib.md5(f"{day}:{resolved_hour}".encode("utf-8")).hexdigest()[:8], 16) % len(candidates)
        rotated = candidates[offset:] + candidates[:offset]
    else:
        rotated = candidates

    recent_set = {str(x).strip() for x in (recent_topics or ()) if str(x).strip()}
    chosen = rotated[0]
    for cand in rotated:
        prompt_preview = _trim_text(cand["prompt_line"], MAX_PROMPT_CHARS)
        if (
            cand["topic_key"] not in recent_set
            and cand["source"] not in recent_set
            and prompt_preview not in recent_set
        ):
            chosen = cand
            break

    return {
        "source": str(chosen["source"]),
        "topic_key": str(chosen["topic_key"]),
        "prompt_line": _trim_text(chosen["prompt_line"], MAX_PROMPT_CHARS),
        "quick_options": _sanitize_chips(chosen["quick_options"]),
    }


__all__ = [
    "MAX_CHIP_CHARS",
    "MAX_PROMPT_CHARS",
    "build_rescue_topic",
    "detect_awkward_silence",
]
