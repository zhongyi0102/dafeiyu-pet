# -*- coding: utf-8 -*-
"""petcore.proactive.watch_along_companion — 「陪我看 / 陪我听」共时陪伴助手（纯 Python 零 Qt）。

支持 3 档可控模式（默认轻量无截图，全部受全屏/游戏/免打扰/专注/语音通话硬门禁保护）：
  - `music_only`: 仅监听音乐/歌单标题；
  - `light`（默认）: 读音乐标题 + 前台视频/浏览器标题（0 截图、0 视觉 API 费用）；
  - `hybrid`: 默认走轻量，仅当视频页停留达到阈值（默认 >= 120s）且看屏白名单放行
    （`vision_allowed=True`）时标记 `suggest_vision_boost=True`（可选融入 `visual_hint`）。
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from petcore.dialogue.text_polish import clean_pet_text, redact_sensitive
from petcore.life.media_observer import detect_media_platform

LOG = logging.getLogger(__name__)

CAP_WATCH_ALONG = "watch_along"

MODE_MUSIC_ONLY = "music_only"
MODE_LIGHT = "light"
MODE_HYBRID = "hybrid"
VALID_MODES = frozenset((MODE_MUSIC_ONLY, MODE_LIGHT, MODE_HYBRID))

HYBRID_VISION_DWELL_SEC = 120.0

_HARD_GUARD_KEYS: tuple[str, ...] = (
    "quiet",
    "fullscreen",
    "is_fullscreen",
    "privacy_blocked",
    "boot_guard",
    "in_dnd",
    "dnd",
    "is_focus_mode",
    "focus_mode",
    "is_voice_call",
    "voice_call",
    "is_gaming",
    "gaming",
    "game_mode",
)

_INACTIVE_PLAYBACK_STATUSES = frozenset(("stopped", "closed", "paused"))
_MUSIC_PLATFORMS = frozenset(("netease", "qqmusic", "spotify"))
_VIDEO_PLATFORMS = frozenset(("bilibili", "youtube", "potplayer"))

_MUSIC_APP_KEYWORDS: tuple[str, ...] = (
    "cloudmusic",
    "netease",
    "qqmusic",
    "spotify",
    "kugou",
    "kuwo",
    "foobar",
    "musicbee",
    "lx-music",
    "apple music",
    "网易云",
    "qq音乐",
    "酷狗",
    "酷我",
    "汽水音乐",
    "洛雪音乐",
)

_VIDEO_APP_OR_TITLE_KEYWORDS: tuple[str, ...] = (
    "bilibili",
    "哔哩哔哩",
    "youtube",
    "potplayer",
    "vlc",
    "mpv",
    "iqiyi",
    "爱奇艺",
    "腾讯视频",
    "优酷",
    "youku",
    "芒果tv",
    "netflix",
    "twitch",
    "抖音",
    "douyin",
    "番剧",
    "电影",
)

_READING_KEYWORDS: tuple[str, ...] = (
    "微信读书",
    "weread",
    "kindle",
    "知乎",
    "豆瓣",
    "起点中文",
    "晋江文学",
    "番茄小说",
    "calibre",
    "阅读器",
)

_SENSITIVE_KEYWORDS: tuple[str, ...] = (
    "银行",
    "网银",
    "支付宝",
    "微信支付",
    "收银台",
    "转账",
    "付款",
    "账单",
    "信用卡",
    "证券",
    "密码",
    "密保",
    "登录",
    "登陆",
    "验证码",
    "身份验证",
    "二次验证",
    "隐私",
    "无痕",
    "隐身",
    "私密",
    "身份证",
    "护照",
    "医保",
    "病历",
    "体检报告",
    "工资单",
    "个税",
    "密钥",
    "password",
    "passwd",
    "sign in",
    "signin",
    "passkey",
    "oauth",
    "incognito",
    "inprivate",
    "private browsing",
    "1password",
    "bitwarden",
    "keepass",
    "checkout",
)

_SENSITIVE_WORD_RE = re.compile(
    r"(?<![a-z0-9])(?:login|2fa|otp|totp|bank|banking)(?![a-z0-9])",
    re.I,
)

_TITLE_SUFFIX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\s*[-–—|_]\s*(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Opera|Safari)\s*$", re.I),
    re.compile(r"\s*[-–—|_]\s*(?:哔哩哔哩_bilibili|哔哩哔哩|bilibili|YouTube|爱奇艺|腾讯视频|优酷|芒果TV)\s*$", re.I),
    re.compile(r"\s*[-–—|_]\s*(?:网易云音乐|QQ音乐|Spotify|酷狗音乐|酷我音乐|PotPlayer|VLC media player)\s*$", re.I),
    re.compile(r"\s*[-–—|_]\s*(?:微信读书|知乎|豆瓣)\s*$", re.I),
)

_GENERIC_TITLES = frozenset((
    "哔哩哔哩",
    "bilibili",
    "youtube",
    "网易云音乐",
    "qq音乐",
    "spotify",
    "potplayer",
    "首页",
    "新标签页",
    "new tab",
    "发现音乐",
    "播放列表",
    "视频播放",
))

_NORM_PUNCT_RE = re.compile(r"[\s《》「」『』【】\[\]()（）<>·•\-_—–,:;，。！？!?\.'\"]+")
_EPISODE_RE = re.compile(r"(?:第\s*\d+\s*[集话期]|ep\.?\s*\d+|s\d+e\d+)", re.I)

_QUICK_OPTIONS_BY_KIND: dict[str, tuple[str, ...]] = {
    "music": ("挺上头的", "换首听听", "陪我听会儿"),
    "video": ("挺有意思", "顺手刷到的", "一起吐槽"),
    "reading": ("写得不错", "随便翻翻", "待会再看"),
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_mode(mode: Any) -> str:
    raw = str(mode or MODE_LIGHT).strip().lower()
    return raw if raw in VALID_MODES else MODE_LIGHT


def _normalize_title_key(title: str) -> str:
    return _NORM_PUNCT_RE.sub("", str(title or "").strip().lower())


def is_sensitive_title(title: str, app_name: str = "") -> bool:
    """检测银行/密码/隐私/验证码/密钥等敏感页面标题（短英文词严格词边界匹配防误杀 PotPlayer）。"""
    combined = f"{title or ''} {app_name or ''}".strip()
    if not combined:
        return False
    lowered = combined.lower()
    if any(kw in lowered for kw in _SENSITIVE_KEYWORDS):
        return True
    if _SENSITIVE_WORD_RE.search(lowered):
        return True
    redacted = redact_sensitive(combined)
    return redacted != combined


def _clean_media_title(raw_title: str) -> str:
    text = str(raw_title or "").strip()
    if not text:
        return ""
    for _ in range(3):
        prev = text
        for pat in _TITLE_SUFFIX_PATTERNS:
            text = pat.sub("", text).strip()
        if text == prev:
            break
    text = text.strip(" -–—|_")
    if len(text) < 2 or text.lower() in _GENERIC_TITLES:
        return ""
    return text


def _classify_media_kind(app_name: str, title: str, artist: str = "", platform: str = "") -> str:
    plat = (platform or detect_media_platform(app_name, title=title, artist=artist)).strip().lower()
    if plat in _MUSIC_PLATFORMS:
        return "music"
    if plat in _VIDEO_PLATFORMS:
        return "video"
    meta = f"{app_name or ''} {title or ''}".lower()
    if any(kw in meta for kw in _MUSIC_APP_KEYWORDS):
        return "music"
    if any(kw in meta for kw in _VIDEO_APP_OR_TITLE_KEYWORDS) or _EPISODE_RE.search(title or ""):
        return "video"
    if any(kw in meta for kw in _READING_KEYWORDS):
        return "reading"
    if artist and title:
        return "music"
    return ""


def _extract_media_info(signals: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """从 signals['music_title'] 或 signals['media_info'] 提取 (media_kind, title, artist, app_name)。"""
    music_title = str(signals.get("music_title") or "").strip()
    if music_title:
        artist = str(signals.get("music_artist") or signals.get("artist") or "").strip()
        app_name = str(signals.get("music_app") or signals.get("app_name") or "").strip()
        return "music", music_title, artist, app_name

    media = signals.get("media_info")
    if media is None:
        return "", "", "", ""

    if isinstance(media, Mapping):
        status = str(media.get("status") or "").strip().lower()
        title = str(media.get("title") or "").strip()
        artist = str(media.get("artist") or "").strip()
        app_name = str(media.get("app_name") or media.get("app_id") or media.get("platform") or "").strip()
        platform = str(media.get("platform") or "").strip()
        explicit_kind = str(media.get("media_kind") or "").strip().lower()
    else:
        status = str(getattr(media, "status", "") or "").strip().lower()
        title = str(getattr(media, "title", "") or "").strip()
        artist = str(getattr(media, "artist", "") or "").strip()
        app_name = str(
            getattr(media, "app_name", "")
            or getattr(media, "app_id", "")
            or getattr(media, "platform", "")
            or ""
        ).strip()
        platform = str(getattr(media, "platform", "") or "").strip()
        explicit_kind = str(getattr(media, "media_kind", "") or "").strip().lower()

    if status in _INACTIVE_PLAYBACK_STATUSES or not title:
        return "", "", "", ""
    if explicit_kind in ("music", "video", "reading"):
        kind = explicit_kind
    else:
        kind = _classify_media_kind(app_name, title, artist=artist, platform=platform)
    return kind, title, artist, app_name


def _has_watch_along_guard(signals: Mapping[str, Any]) -> bool:
    return any(bool(signals.get(k)) for k in _HARD_GUARD_KEYS)


def detect_watch_along_candidate(
    signals: Mapping[str, Any],
    *,
    mode: str = MODE_LIGHT,
    recent_titles: Sequence[str] = (),
) -> dict[str, Any] | None:
    """识别当前可搭话的听歌/看视频/阅读候选；命中门禁、敏感页或已聊过时返回 None。"""
    if not isinstance(signals, Mapping):
        return None
    if signals.get("watch_along_enabled") is False:
        return None
    if _has_watch_along_guard(signals):
        return None

    norm_mode = _normalize_mode(mode)
    # 前台窗口命中敏感页面（银行/密码/隐私）时，一律拦截共时陪伴（即使后台在播歌）
    fg_win_title = str(signals.get("window_title") or "").strip()
    fg_win_app = str(signals.get("app_name") or signals.get("proc") or "").strip()
    if fg_win_title and is_sensitive_title(fg_win_title, fg_win_app):
        return None

    kind, raw_title, artist, app_name = _extract_media_info(signals)

    if not raw_title and norm_mode != MODE_MUSIC_ONLY and fg_win_title:
        win_kind = _classify_media_kind(fg_win_app, fg_win_title)
        if win_kind:
            kind, raw_title, artist, app_name = win_kind, fg_win_title, "", fg_win_app

    if not kind or not raw_title:
        return None
    if norm_mode == MODE_MUSIC_ONLY and kind != "music":
        return None
    if is_sensitive_title(raw_title, app_name):
        return None

    title = _clean_media_title(raw_title)
    if not title or is_sensitive_title(title, app_name):
        return None

    seen_keys = {_normalize_title_key(t) for t in (recent_titles or ()) if _normalize_title_key(t)}
    sig_recent = signals.get("recent_titles")
    if isinstance(sig_recent, (list, tuple)):
        seen_keys.update(_normalize_title_key(str(t)) for t in sig_recent if _normalize_title_key(str(t)))
    title_key = _normalize_title_key(title)
    if not title_key or title_key in seen_keys:
        return None

    dwell_sec = _safe_float(
        signals.get("dwell_sec")
        if signals.get("dwell_sec") is not None
        else signals.get("media_dwell_sec"),
        0.0,
    )
    vision_allowed = bool(signals.get("vision_allowed", False))
    suggest_vision_boost = (
        norm_mode == MODE_HYBRID
        and kind == "video"
        and dwell_sec >= HYBRID_VISION_DWELL_SEC
        and vision_allowed
    )

    visual_hint = ""
    if norm_mode == MODE_HYBRID and vision_allowed:
        raw_hint = str(signals.get("visual_hint") or "").strip()
        if raw_hint and not is_sensitive_title(raw_hint):
            visual_hint = clean_pet_text(raw_hint, max_chars=36)

    return {
        "media_kind": kind,
        "title": title,
        "artist": clean_pet_text(artist, max_chars=24) if artist else "",
        "app_name": app_name,
        "mode": norm_mode,
        "visual_hint": visual_hint,
        "suggest_vision_boost": suggest_vision_boost,
    }


def _short_quote_title(title: str, max_chars: int = 18) -> str:
    clean = clean_pet_text(title, max_chars=max_chars).strip("《》「」 ")
    return clean or title[:max_chars]


def _pick_variant(seed: str, variants: Sequence[str]) -> str:
    if not variants:
        return ""
    digest = hashlib.md5(seed.encode("utf-8", errors="ignore")).digest()
    return variants[digest[0] % len(variants)]


def _sanitize_options(raw: Any, fallback: tuple[str, ...], max_chars: int = 10) -> list[str]:
    out: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            txt = clean_pet_text(str(item or ""), max_chars=max_chars).strip("，。！？~～ ")
            if txt and len(txt) <= max_chars and txt not in out:
                out.append(txt)
            if len(out) >= 3:
                break
    return out if len(out) >= 2 else list(fallback)


def build_watch_along_message(params: Mapping[str, Any]) -> dict[str, Any]:
    """生成活人微信感的共时陪伴短句与 2–3 条 ≤10 字短选项，绝不抛异常。"""
    try:
        media_kind = str(params.get("media_kind") or "music").strip().lower()
        if media_kind not in _QUICK_OPTIONS_BY_KIND:
            media_kind = "music"
        title = str(params.get("title") or "").strip()
        artist = str(params.get("artist") or "").strip()
        app_name = str(params.get("app_name") or "").strip()
        mode = _normalize_mode(params.get("mode"))
        if is_sensitive_title(title, app_name):
            title = ""
        if is_sensitive_title(artist):
            artist = ""
        raw_hint = str(params.get("visual_hint") or "").strip()
        visual_hint = (
            raw_hint
            if (mode == MODE_HYBRID and raw_hint and not is_sensitive_title(raw_hint))
            else ""
        )
        suggest_vision_boost = bool(params.get("suggest_vision_boost", False))

        quoted = _short_quote_title(title) if title else ""
        if media_kind == "music":
            if quoted and artist:
                raw_msg = _pick_variant(
                    f"m:{quoted}:{artist}",
                    (
                        f"在听{artist}的《{quoted}》呀，旋律挺抓耳的，最近老循环这首？",
                        f"这首《{quoted}》挺耐听的，你平时也常听{artist}的歌吗？",
                    ),
                )
            elif quoted:
                raw_msg = _pick_variant(
                    f"m:{quoted}",
                    (
                        f"这首《{quoted}》旋律挺抓耳的，你最近老循环这首？",
                        f"耳机里在放《{quoted}》呀，听着挺舒服的。",
                    ),
                )
            else:
                raw_msg = "这首旋律听着挺舒服的，你最近老循环它吗？"
        elif media_kind == "video":
            hint_clean = clean_pet_text(visual_hint, max_chars=28).strip("，。！？ ") if visual_hint else ""
            if quoted and hint_clean:
                raw_msg = f"看你盯着《{quoted}》好一会儿了，{hint_clean}，这段好玩吗？"
            elif quoted:
                raw_msg = _pick_variant(
                    f"v:{quoted}",
                    (
                        f"看你盯着《{quoted}》好一会儿了，这段好玩吗？",
                        f"在看《{quoted}》呀，演到精彩的地方了？",
                    ),
                )
            else:
                raw_msg = "看你盯这段视频好一会儿了，挺有意思吗？"
        else:
            if quoted:
                raw_msg = f"在看《{quoted}》呀，写得怎么样，值不值得追？"
            else:
                raw_msg = "看你读得挺投入的，这篇有意思吗？"

        msg = clean_pet_text(raw_msg, max_chars=96) or "在听什么看什么呢，我也跟着凑个热闹。"
        opts = _sanitize_options(params.get("quick_options"), _QUICK_OPTIONS_BY_KIND[media_kind])
        return {
            "kind": CAP_WATCH_ALONG,
            "message": msg,
            "quick_options": opts,
            "media_kind": media_kind,
            "title": title,
            "artist": artist,
            "app_name": app_name,
            "mode": mode,
            "visual_hint": visual_hint,
            "suggest_vision_boost": suggest_vision_boost,
            "preserve_facts": [title] if title else [],
        }
    except Exception as exc:
        LOG.debug("[watch_along_companion] 生成共时陪伴文案异常: %s", exc)
        return {
            "kind": CAP_WATCH_ALONG,
            "message": "看你挺投入的，我也跟着凑个热闹。",
            "quick_options": list(_QUICK_OPTIONS_BY_KIND["video"]),
            "media_kind": "video",
            "title": "",
            "artist": "",
            "app_name": "",
            "mode": MODE_LIGHT,
            "visual_hint": "",
            "suggest_vision_boost": False,
            "preserve_facts": [],
        }
