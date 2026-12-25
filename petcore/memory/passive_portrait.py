"""Deterministic passive behavior-to-portrait distillation module.

Converts low-risk local user activity signals (music playback/favorites,
foreground app categories, late-night interaction hours) into structured
portrait observations submitted via ``petcore.memory.user_portrait.observe_portrait``.
Zero LLM calls, zero external dependencies, pure Python standard library.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from petcore.memory.user_portrait import observe_portrait

# Generic placeholder artist names that should not generate portrait observations.
_IGNORED_ARTISTS: Final[frozenset[str]] = frozenset(
    {
        "folia 音乐",
        "folia音乐",
        "folia",
        "未知",
        "未知歌手",
        "unknown",
        "unknown artist",
        "various artists",
        "群星",
    }
)

# Foreground / screen-focus category rules: (tag, keywords, dim, safe_text).
_FOCUS_RULES: Final[tuple[tuple[str, tuple[str, ...], str, str], ...]] = (
    (
        "coding",
        (
            "code",
            "vscode",
            "pycharm",
            "cursor",
            "antigravity",
            "powershell",
            "terminal",
            "wt",
            "git",
        ),
        "current_focus",
        "近期经常在电脑前写代码和调试项目",
    ),
    (
        "media",
        (
            "bilibili",
            "youtube",
            "folia",
            "spotify",
            "cloudmusic",
        ),
        "likes_dislikes",
        "平时喜欢边用电脑边听歌或看视频",
    ),
    (
        "study_docs",
        (
            "word",
            "notion",
            "obsidian",
            "pdf",
            "考试",
            "论文",
        ),
        "current_focus",
        "近期有学习和整理文档的安排",
    ),
)

_LATE_NIGHT_HOURS: Final[frozenset[int]] = frozenset({23, 0, 1, 2})
_LATE_NIGHT_TAG: Final[str] = "late_night_routine"
_LATE_NIGHT_TEXT: Final[str] = "经常熬夜到深夜还在电脑前"

# Module-level in-memory daily deduplication set: {(app_dir, date_str, tag)}.
_daily_dedup: set[tuple[str, str, str]] = set()


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _truncate_text(text: str, limit: int = 60) -> str:
    cleaned = text.strip()
    return cleaned if len(cleaned) <= limit else cleaned[:limit]


def _normalize_artist(artist: str) -> str:
    cleaned = artist.strip()
    if not cleaned or cleaned.casefold() in _IGNORED_ARTISTS:
        return ""
    return cleaned


def _mark_daily_seen(app_dir: str, tag: str, date_str: str | None = None) -> bool:
    """Return True if newly marked for today, False if already submitted today."""
    key = (str(app_dir), date_str or _today_str(), tag)
    if key in _daily_dedup:
        return False
    _daily_dedup.add(key)
    return True


def reset_daily_dedup() -> None:
    """Clear the in-memory daily deduplication set (intended for unit tests)."""
    _daily_dedup.clear()


def record_music_preference(
    app_dir: str,
    title: str,
    artist: str = "",
    *,
    favorite: bool = False,
) -> list[dict]:
    """Record a music favorite or playback signal into the user portrait."""
    clean_title = title.strip()
    clean_artist = _normalize_artist(artist)

    if favorite:
        if not clean_title:
            return []
        if clean_artist:
            text = f"喜欢听{clean_artist}的《{clean_title}》"
        else:
            text = f"喜欢听《{clean_title}》"
        obs = [{"dim": "likes_dislikes", "text": _truncate_text(text)}]
        promoted, _ = observe_portrait(app_dir, obs, force=True)
        return promoted

    if not clean_artist:
        return []
    text = f"常听{clean_artist}的歌"
    obs = [{"dim": "likes_dislikes", "text": _truncate_text(text)}]
    promoted, _ = observe_portrait(app_dir, obs, force=False)
    return promoted


def record_screen_focus(
    app_dir: str,
    app_name: str,
    window_title: str = "",
) -> list[dict]:
    """Classify foreground app/window into a safe high-level focus observation."""
    haystack = f"{app_name} {window_title}".casefold()
    if not haystack.strip():
        return []

    for tag, keywords, dim, text in _FOCUS_RULES:
        if any(kw in haystack for kw in keywords):
            if not _mark_daily_seen(app_dir, f"focus:{tag}"):
                return []
            obs = [{"dim": dim, "text": text}]
            promoted, _ = observe_portrait(app_dir, obs, force=False)
            return promoted

    return []


def record_late_night_routine(
    app_dir: str,
    hour: int | None = None,
) -> list[dict]:
    """Record a late-night active routine when hour is within 23:00-02:59."""
    current_hour = datetime.now().hour if hour is None else hour
    if current_hour not in _LATE_NIGHT_HOURS:
        return []
    if not _mark_daily_seen(app_dir, _LATE_NIGHT_TAG):
        return []

    obs = [{"dim": "routine", "text": _LATE_NIGHT_TEXT}]
    promoted, _ = observe_portrait(app_dir, obs, force=False)
    return promoted
