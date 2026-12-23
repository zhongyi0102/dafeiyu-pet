# -*- coding: utf-8 -*-
"""life_scheduler.py — 确定性因果作息引擎（纯 Python 零 Qt）。

结合当前时段、真实天气、节日与昨日情绪/熬夜记录计算状态权重，
真实推进 `LifeLedger` 中的阅读/听歌/受频控联网轻浏览，并输出紧凑 `LifeSnapshot`
供 `runtime_hooks.py` 尾段 `<runtime_context>` 注入（≤220 字，绝不污染静态 system 前缀）。
"""
from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from petcore.dialogue.web_tools import CircuitBreaker
from petcore.life.life_ledger import (
    DEFAULT_BOOK_ID,
    DEFAULT_WEB_COOLDOWN_SEC,
    JournalEntry,
    LifeLedger,
)

_RAIN_SNOW_WORDS = ("雨", "雪", "雷", "阵雨", "rain", "snow", "storm", "drizzle")
_COLD_WORDS = ("冷", "寒", "冻", "霜", "cold", "chill", "frost")

_MOOD_TRACKS: Dict[str, Tuple[str, str, str]] = {
    "rainy": ("rain_piano_01", "雨夜钢琴曲", "窗外淅淅沥沥，正好放一首慢歌"),
    "calm": ("late_lofi_01", "午后轻爵士", "旋律慢悠悠的，很适合发会儿呆"),
    "cozy": ("warm_acoustic_01", "暖灯吉他", "弦音暖呼呼的，听着心里稳当"),
    "upbeat": ("sunny_citypop_01", "晴天散步曲", "鼓点轻快，感觉今天运气不错"),
}

_DEFAULT_BROWSE_QUERIES: Tuple[str, ...] = (
    "今日 天文 趣闻 冷知识",
    "近期 热门 新番 动漫 口碑",
    "今日 节气 天气 冷知识",
    "科学 发现 趣闻 近期",
)


@dataclass(frozen=True)
class LifeContextInput:
    now_ts: Optional[float] = None
    hour: Optional[int] = None
    weather: str = ""
    temp_c: Optional[float] = None
    festival: str = ""
    stayed_up_late: bool = False
    yesterday_mood: str = "steady"
    user_idle_sec: float = 0.0
    yesterday_dialogue_anchor: str = ""


@dataclass(frozen=True)
class LifeSnapshot:
    activity: str
    pet_pose: str
    island_tag: str
    excerpt: str
    web_note: str
    unread_journals: int
    causal_reason: str
    book_title: str = ""
    music_title: str = ""
    updated_at: float = 0.0

    def format_runtime_context(self, max_chars: int = 220) -> str:
        """格式化为 ≤220 字紧凑文本，专供 `<runtime_context>` 尾段注入。"""
        parts: List[str] = [f"[生活状态] {self.island_tag}"]
        if self.causal_reason:
            parts.append(f"缘由:{self.causal_reason}")
        if self.excerpt:
            snippet = " ".join(self.excerpt.split())[:72]
            parts.append(f"刚读原文:「{snippet}」")
        if self.web_note:
            parts.append(f"刚刷到:{self.web_note[:64]}")
        if self.unread_journals > 0:
            parts.append(f"未读日记/小信:{self.unread_journals}封")
        text = " | ".join(parts)
        limit = max(60, int(max_chars))
        if len(text) > limit:
            text = text[: limit - 1] + "…"
        return text


def _resolve_hour(ctx: LifeContextInput) -> int:
    if ctx.hour is not None:
        return int(ctx.hour) % 24
    ts = time.time() if ctx.now_ts is None else float(ctx.now_ts)
    return datetime.datetime.fromtimestamp(ts).hour


def _is_rain_or_snow(weather: str) -> bool:
    w = (weather or "").lower()
    return any(k in w for k in _RAIN_SNOW_WORDS)


def _is_cold(weather: str, temp_c: Optional[float]) -> bool:
    if temp_c is not None and float(temp_c) <= 8.0:
        return True
    w = (weather or "").lower()
    return any(k in w for k in _COLD_WORDS)


class LivingLifeScheduler:
    """确定性因果作息引擎：根据时段、天气、节日与昨日状态决定当前生活态。"""

    def __init__(
        self,
        ledger: LifeLedger,
        *,
        web_cooldown_sec: float = DEFAULT_WEB_COOLDOWN_SEC,
        search_fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
        breaker: Optional[CircuitBreaker] = None,
    ) -> None:
        self.ledger = ledger
        self.web_cooldown_sec = float(web_cooldown_sec)
        self.search_fetcher = search_fetcher
        self.breaker = breaker
        self._last_snapshot: Optional[LifeSnapshot] = None

    def compute_state_weights(self, ctx: LifeContextInput) -> Tuple[Dict[str, float], Dict[str, str]]:
        """确定性计算各活动权重与因果理由。"""
        hour = _resolve_hour(ctx)
        ts = time.time() if ctx.now_ts is None else float(ctx.now_ts)
        rainy = _is_rain_or_snow(ctx.weather)
        cold = _is_cold(ctx.weather, ctx.temp_c)
        mood = (ctx.yesterday_mood or "steady").strip().lower()

        weights: Dict[str, float] = {
            "napping": 0.15,
            "reading": 0.45,
            "listening_music": 0.35,
            "web_browse": 0.25,
            "sleeping": 0.05,
        }
        reasons: Dict[str, str] = {
            "napping": "窝着打个盹",
            "reading": "安静翻两页书",
            "listening_music": "戴上耳机听会儿歌",
            "web_browse": "随手刷点新鲜趣闻",
            "sleeping": "夜深了钻进被窝",
        }

        # 1) 深夜睡眠
        if hour >= 23 or hour < 6:
            weights["sleeping"] += 0.95
            reasons["sleeping"] = "深夜时分，缩进被窝休息"

        # 2) 昨日熬夜 -> 上午补觉因果
        if ctx.stayed_up_late and 6 <= hour < 12:
            weights["napping"] += 0.90
            reasons["napping"] = "昨晚熬夜有点困，上午在被窝补会儿觉"

        # 3) 雨雪天 + 傍晚/夜晚 -> 听慢歌或翻古诗
        if rainy and (hour >= 18 or hour < 6):
            weights["listening_music"] += 0.55
            weights["reading"] += 0.42
            reasons["listening_music"] = f"外面{ctx.weather or '雨夜'}，放首慢歌陪着"
            reasons["reading"] = f"外面{ctx.weather or '雨夜'}，正适合翻几页古诗"
        elif rainy:
            weights["reading"] += 0.30
            reasons["reading"] = f"外面{ctx.weather}，窝屋里看书最舒服"

        # 4) 寒冷天 / 低落情绪 -> 偏向窝被窝听歌或看书
        if cold:
            weights["listening_music"] += 0.18
            reasons["listening_music"] = "天冷缩手缩脚，听首暖调歌"
        if mood in ("tired", "sad", "low", "anxious"):
            weights["listening_music"] += 0.25
            weights["napping"] += 0.20

        # 5) 节日加成
        if (ctx.festival or "").strip():
            weights["web_browse"] += 0.25
            reasons["web_browse"] = f"今天{ctx.festival.strip()}，顺手刷点应景趣闻"

        # 6) 空闲且联网冷却就绪 -> 优先推进轻浏览或阅读
        if ctx.user_idle_sec >= 180.0 and 8 <= hour <= 22:
            if self.ledger.can_browse_web(now=ts, cooldown_sec=self.web_cooldown_sec):
                weights["web_browse"] += 0.60
                reasons["web_browse"] = "趁空闲刷一条实时趣闻"
            else:
                weights["reading"] += 0.45
                reasons["reading"] = "趁安静继续往下翻几百字原文"

        return weights, reasons

    def _pick_browse_query(self, ctx: LifeContextInput, ts: float) -> str:
        if (ctx.festival or "").strip():
            return f"{ctx.festival.strip()} 习俗 趣闻"
        if (ctx.weather or "").strip():
            return f"{ctx.weather.strip()} 天气 冷知识 趣闻"
        idx = int(ts // 3600) % len(_DEFAULT_BROWSE_QUERIES)
        return _DEFAULT_BROWSE_QUERIES[idx]

    def tick(
        self,
        ctx: Optional[LifeContextInput] = None,
        *,
        allow_web_browse: bool = True,
        book_id: str = DEFAULT_BOOK_ID,
    ) -> LifeSnapshot:
        """执行一次作息推进：落盘真实阅读/听歌/轻浏览状态并返回 `LifeSnapshot`。"""
        c = ctx or LifeContextInput()
        ts = time.time() if c.now_ts is None else float(c.now_ts)
        weights, reasons = self.compute_state_weights(c)
        activity = max(weights.items(), key=lambda kv: kv[1])[0]
        causal_reason = reasons.get(activity, "")

        excerpt = ""
        web_note_text = ""
        book_title = ""
        music_title = ""

        if activity == "web_browse":
            if allow_web_browse:
                q = self._pick_browse_query(c, ts)
                res = self.ledger.browse_web_once(
                    q,
                    now=ts,
                    cooldown_sec=self.web_cooldown_sec,
                    search_fetcher=self.search_fetcher,
                    breaker=self.breaker,
                )
                if res.get("status") == "ok" and res.get("note") is not None:
                    note = res["note"]
                    web_note_text = f"{note.title}（{note.summary[:48]}）"
                else:
                    # 断网或频控冷却自动回落本地阅读
                    activity = "reading"
                    causal_reason = "联网暂不可用，转回本地继续翻书"
            else:
                activity = "reading"

        if activity == "reading":
            prog = self.ledger.advance_reading(book_id=book_id, now=ts)
            excerpt = prog.last_excerpt
            book_title = prog.title
        elif activity == "listening_music":
            mood_key = "rainy" if _is_rain_or_snow(c.weather) else ("cozy" if _is_cold(c.weather, c.temp_c) else "calm")
            tid, title, hook = _MOOD_TRACKS[mood_key]
            st = self.ledger.update_music_state(tid, title, mood_tag=mood_key, lyric_hook=hook, now=ts)
            music_title = st.title

        pose, island_tag = self._map_pose_and_tag(activity, book_title, music_title, c.stayed_up_late)
        snap = LifeSnapshot(
            activity=activity,
            pet_pose=pose,
            island_tag=island_tag,
            excerpt=excerpt,
            web_note=web_note_text,
            unread_journals=self.ledger.unread_count(),
            causal_reason=causal_reason,
            book_title=book_title,
            music_title=music_title,
            updated_at=ts,
        )
        self._last_snapshot = snap
        return snap

    def _map_pose_and_tag(
        self,
        activity: str,
        book_title: str,
        music_title: str,
        stayed_up_late: bool,
    ) -> Tuple[str, str]:
        if activity == "napping":
            return ("under_blanket" if stayed_up_late else "yawning"), "被窝补觉中"
        if activity == "sleeping":
            return "under_blanket", "安睡中"
        if activity == "reading":
            short_book = (book_title or "古诗文")[:8]
            return "reading_book", f"翻书·《{short_book}》"
        if activity == "listening_music":
            short_song = (music_title or "轻音乐")[:10]
            return "headphones_sway", f"听歌·{short_song}"
        if activity == "web_browse":
            return "curious_peek", "刷到条新鲜事"
        return "idle", "发呆中"

    def maybe_generate_morning_dream(
        self,
        ctx: LifeContextInput,
        *,
        force: bool = False,
    ) -> Optional[JournalEntry]:
        """晨间生成梦境日记，强制引用 ≥2 个昨日真实锚点（阅读/联网/天气/昨日对话）。"""
        hour = _resolve_hour(ctx)
        if not force and not (6 <= hour <= 11):
            return None
        ts = time.time() if ctx.now_ts is None else float(ctx.now_ts)

        anchors: List[str] = []
        latest_read = self.ledger.get_latest_reading()
        if latest_read is not None and latest_read.last_excerpt:
            anchors.append(f"阅读:《{latest_read.title}》「{latest_read.last_excerpt[:18]}」")
        latest_web = self.ledger.get_latest_web_note()
        if latest_web is not None:
            anchors.append(f"联网:{latest_web.title[:22]}")
        if (ctx.weather or "").strip():
            anchors.append(f"天气:{ctx.weather.strip()}")
        if (ctx.yesterday_dialogue_anchor or "").strip():
            anchors.append(f"昨日对话:{ctx.yesterday_dialogue_anchor.strip()[:24]}")
        if ctx.stayed_up_late:
            anchors.append("作息:昨晚熬夜")

        if len(anchors) < 2:
            return None

        chosen = anchors[:3]
        title = "晨间梦境碎片"
        content = f"昨晚做了个奇怪又温柔的梦，把「{chosen[0]}」和「{chosen[1]}」串在了一起，醒来还记得一点余温。"
        return self.ledger.create_journal_entry("dream", title, content, chosen, now=ts)

    def create_time_capsule(
        self,
        title: str,
        content: str,
        *,
        extra_anchors: Sequence[str] = (),
        now: Optional[float] = None,
    ) -> JournalEntry:
        """写入时间胶囊小信（自动补齐真实账本锚点，保证 ≥2 个锚点）。"""
        anchors: List[str] = [str(a).strip() for a in extra_anchors if str(a).strip()]
        latest_read = self.ledger.get_latest_reading()
        if latest_read is not None:
            anchors.append(f"阅读:《{latest_read.title}》")
        latest_web = self.ledger.get_latest_web_note()
        if latest_web is not None:
            anchors.append(f"联网:{latest_web.title[:20]}")
        latest_music = self.ledger.get_latest_music_state()
        if latest_music is not None:
            anchors.append(f"听歌:{latest_music.title[:16]}")
        return self.ledger.create_journal_entry("capsule", title, content, anchors, now=now)

    def get_readonly_snapshot(self, now_ts: Optional[float] = None) -> LifeSnapshot:
        """零网络、只读组装当前生活快照（<3ms，供 `runtime_hooks.py` 调用）。"""
        if self._last_snapshot is not None:
            unread = self.ledger.unread_count()
            if unread == self._last_snapshot.unread_journals:
                return self._last_snapshot
            s = self._last_snapshot
            return LifeSnapshot(
                activity=s.activity,
                pet_pose=s.pet_pose,
                island_tag=s.island_tag,
                excerpt=s.excerpt,
                web_note=s.web_note,
                unread_journals=unread,
                causal_reason=s.causal_reason,
                book_title=s.book_title,
                music_title=s.music_title,
                updated_at=s.updated_at,
            )

        latest_read = self.ledger.get_latest_reading()
        latest_web = self.ledger.get_latest_web_note()
        latest_music = self.ledger.get_latest_music_state()
        unread = self.ledger.unread_count()
        ts = time.time() if now_ts is None else float(now_ts)

        if latest_read is not None:
            return LifeSnapshot(
                activity="reading",
                pet_pose="reading_book",
                island_tag=f"翻书·《{latest_read.title[:8]}》",
                excerpt=latest_read.last_excerpt,
                web_note=latest_web.title if latest_web else "",
                unread_journals=unread,
                causal_reason="刚在安静翻书",
                book_title=latest_read.title,
                music_title=latest_music.title if latest_music else "",
                updated_at=latest_read.updated_at,
            )
        if latest_web is not None:
            return LifeSnapshot(
                activity="web_browse",
                pet_pose="curious_peek",
                island_tag="刷到条新鲜事",
                excerpt="",
                web_note=f"{latest_web.title}（{latest_web.summary[:40]}）",
                unread_journals=unread,
                causal_reason="刚刷到一条实时趣闻",
                updated_at=latest_web.fetched_at,
            )
        if latest_music is not None:
            return LifeSnapshot(
                activity="listening_music",
                pet_pose="headphones_sway",
                island_tag=f"听歌·{latest_music.title[:10]}",
                excerpt="",
                web_note="",
                unread_journals=unread,
                causal_reason="在听歌放松",
                music_title=latest_music.title,
                updated_at=latest_music.updated_at,
            )
        return LifeSnapshot(
            activity="idle",
            pet_pose="idle",
            island_tag="发呆中",
            excerpt="",
            web_note="",
            unread_journals=unread,
            causal_reason="",
            updated_at=ts,
        )


def build_life_runtime_context(app_dir: str, *, max_chars: int = 220) -> str:
    """只读读取 `<app_dir>/memory/life_ledger.sqlite3`，拼装 ≤220 字生活上下文。"""
    ledger = LifeLedger(app_dir)
    try:
        snap = LivingLifeScheduler(ledger).get_readonly_snapshot()
        if (
            snap.activity == "idle"
            and not snap.excerpt
            and not snap.web_note
            and snap.unread_journals == 0
        ):
            return ""
        return snap.format_runtime_context(max_chars=max_chars)
    finally:
        ledger.close()
