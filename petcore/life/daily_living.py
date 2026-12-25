# -*- coding: utf-8 -*-
"""大肥鱼每日生活引擎 — 纯标准库、零 Qt 依赖。"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import logging
import os
import re
import tempfile
from typing import Any

_log = logging.getLogger(__name__)

MAX_JOKES = 20

_BREAKFAST_POOL: tuple[str, ...] = (
    "重庆小面加煎蛋", "红糖糍粑配白粥", "微辣红油抄手", "现磨豆浆配油条",
    "糯米团配豆奶", "清汤酸辣粉", "鲜肉包子配小米粥", "葱油拌面加卤蛋",
    "鸡蛋灌饼配绿豆汤", "豆花饭配油辣子",
)
_LUNCH_POOL: tuple[str, ...] = (
    "辣子鸡丁盖饭", "回锅肉配米饭", "番茄炒蛋加排骨汤", "微辣水煮肉片",
    "一人食小份毛血旺", "鱼香肉丝盖饭", "干锅土豆片配米饭", "豌杂面加煎蛋",
    "酸菜鱼配时蔬", "青椒肉丝拌饭",
)
_DINNER_POOL: tuple[str, ...] = (
    "软糯芋儿鸡", "烤苕皮配豆干", "老妈蹄花汤配米饭", "蒜蓉油麦菜加煎带鱼",
    "菌菇鸡汤面", "炒河粉配冰粉", "酸萝卜老鸭汤", "红烧牛肉面加泡菜",
    "莲藕排骨汤", "口水鸡配白米饭",
)
_AFTERNOON_ACTIVITIES: tuple[str, ...] = (
    "窝在窗边晒太阳听轻音乐", "翻歌单挑新歌练嗓子", "整理桌面贴纸和手账",
    "泡杯花茶发呆看云", "伸懒腰做几分钟拉伸", "哼一段刚想到的旋律",
    "看两集轻松下饭短片", "给窗台小绿植浇水擦叶子",
)
_EVENING_ACTIVITIES: tuple[str, ...] = (
    "泡热水脚顺便听播客", "窝在椅子上看治愈老番", "写两句今日碎碎念日记",
    "裹毯子听白噪音发呆", "挑几首安静歌单曲循环", "理一理明天想做的小清单",
    "轻声练气息和副歌", "喝杯热牛奶准备早睡",
)

_STORY_ARCS: tuple[dict[str, Any], ...] = (
    {
        "arc_id": "sing_new_song", "title": "练一首新歌",
        "steps": (
            "挑了首慢歌，先把原唱反复听熟了",
            "顺了遍旋律，副歌高音还有点飘，多练了两遍",
            "完整唱下来稳多了，换气也顺手不少",
            "录了版自己还算满意的清唱，这首总算练顺了",
        ),
    },
    {
        "arc_id": "make_ciba", "title": "试做红糖糍粑",
        "steps": (
            "备好糯米粉和红糖，翻了个看着最省事的方子",
            "搓条煎到两面金黄，红糖汁差点熬稠还好救回来",
            "撒上黄豆粉趁热尝了一口，外脆里糯，这次居然没翻车",
        ),
    },
    {
        "arc_id": "rewatch_anime", "title": "重温一部老番",
        "steps": (
            "翻出压箱底的老番，第一集还是挺耐看",
            "追到日常回，在椅子上乐得直晃",
            "看到熟悉的名场面，配乐一响还是有点起鸡皮疙瘩",
            "进度条快见底了，倒真有点舍不得点下一集",
            "片尾曲放完那一刻有点空落落的，好在结尾挺温柔",
        ),
    },
    {
        "arc_id": "curate_playlist", "title": "整理私藏歌单",
        "steps": (
            "把收藏夹积灰的歌翻出来，按心情分成了几堆",
            "拼了个深夜听歌单，顺手重温了好几首老歌",
            "给每个歌单起了顺眼名字，终于整理清爽了",
        ),
    },
    {
        "arc_id": "grow_mint", "title": "窗台养一盆薄荷",
        "steps": (
            "挑了盆精神小薄荷摆窗边，浇了透水",
            "晒完太阳叶子舒展好多，轻碰一下满手清香",
            "枝头冒出两片嫩绿新芽，忍不住多看几眼",
            "掐两片嫩叶泡凉白开，清爽得像把风装进杯里",
        ),
    },
)

_SOLAR_FESTIVALS: dict[str, str] = {
    "01-01": "新年第一天，窗外比平时安静些，倒也不错",
    "02-14": "街上拎花的人变多了，连风里都飘着点甜味",
    "05-01": "五一总算不用赶早，能光明正大赖会儿床",
    "06-01": "六一嘛，就算长大了今天也可以理直气壮吃颗糖",
    "10-01": "国庆长假第一天，连窗外的车声都慢了半拍",
    "12-24": "平安夜街角亮起暖黄的灯，天黑得早反倒挺好看",
    "12-25": "圣诞节冷风里混着烤红薯味，路过橱窗多看了两眼",
}

_CHUXI_DATES = frozenset({
    "2024-02-09", "2025-01-28", "2026-02-16", "2027-02-05",
    "2028-01-25", "2029-02-12", "2030-02-02",
})
_CNY_DATES = frozenset({
    "2024-02-10", "2025-01-29", "2026-02-17", "2027-02-06",
    "2028-01-26", "2029-02-13", "2030-02-03",
})
_MID_AUTUMN_DATES = frozenset({
    "2024-09-17", "2025-10-06", "2026-09-25", "2027-09-15",
    "2028-10-03", "2029-09-22", "2030-09-12",
})

_RE_SK = re.compile(r"sk-[A-Za-z0-9_-]{6,}")
_RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RE_TEMP = re.compile(r"(-?\d{1,2})\s*(?:°C|°|℃|度)")


def _normalize_date(date_str: str = "") -> str:
    text = (date_str or "").strip()
    if text:
        return text[:10]
    return datetime.now().strftime("%Y-%m-%d")


def _det_pick(seed_key: str, pool: tuple[str, ...]) -> str:
    digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
    idx = int.from_bytes(digest[:8], "big") % len(pool)
    return pool[idx]


def _redact_sensitive(text: str) -> str:
    cleaned = _RE_SK.sub("***", text)
    cleaned = _RE_EMAIL.sub("***", cleaned)
    cleaned = _RE_PHONE.sub("***", cleaned)
    return cleaned


def _arc_by_id(arc_id: str) -> dict[str, Any] | None:
    for item in _STORY_ARCS:
        if item["arc_id"] == arc_id:
            return item
    return None


def _pick_next_arc(completed_ids: list[str], date_str: str) -> dict[str, Any]:
    done = set(completed_ids)
    candidates = [a for a in _STORY_ARCS if a["arc_id"] not in done]
    if not candidates:
        candidates = list(_STORY_ARCS)
    digest = hashlib.sha256(f"arc:{date_str}:{len(completed_ids)}".encode("utf-8")).digest()
    idx = int.from_bytes(digest[:8], "big") % len(candidates)
    return candidates[idx]


def _parse_month(date_str: str) -> int:
    try:
        parts = date_str.split("-")
        if len(parts) >= 2:
            m = int(parts[1])
            if 1 <= m <= 12:
                return m
    except Exception as exc:
        _log.debug("daily_living: parse month failed for %r: %s", date_str, exc)
    return datetime.now().month


def _match_weather_mood(weather_text: str) -> str:
    w = (weather_text or "").strip()
    if not w:
        return ""
    if any(k in w for k in ("雷", "暴雨", "大雨")):
        return "外面雨砸在窗玻璃上啪啪响，躲在屋里反倒踏实"
    if any(k in w for k in ("雨", "阵雨", "毛毛雨")):
        return "窗外飘着细雨，潮气漫进来，听着雨声人也跟着静下来"
    if "雪" in w:
        return "外面飘雪了，屋檐白了一层，连马路声都像被按了静音"
    temps = [int(m.group(1)) for m in _RE_TEMP.finditer(w)]
    if any(k in w for k in ("高温", "酷热", "闷热", "暴晒")) or (temps and max(temps) >= 35):
        return "外面晒得柏油路发烫，这时候离了空调真不行"
    if any(k in w for k in ("寒潮", "大风", "严寒", "霜冻", "好冷")) or (temps and min(temps) <= 5):
        return "风刮得窗户直响，只想把袖子拉长捧杯热茶"
    if any(k in w for k in ("雾", "霾", "阴")):
        return "天灰蒙蒙的像没睡醒，开盏桌边小灯才顺眼些"
    if any(k in w for k in ("晴", "阳光", "暖阳")):
        return "太阳照在桌角暖烘烘的，连影子都看着懒洋洋的"
    return ""


def _match_festival_mood(date_str: str, weather_text: str) -> str:
    if date_str in _CHUXI_DATES:
        return "除夕夜厨房锅气一直没停，满屋子都是年夜饭香味"
    if date_str in _CNY_DATES:
        return "春节街上红灯笼挂成一排，难得听见这么热闹的声儿"
    if date_str in _MID_AUTUMN_DATES:
        return "中秋夜风凉丝丝的，抬头看月亮有点想掰块月饼"
    mmdd = date_str[5:10] if len(date_str) >= 10 else ""
    if mmdd in _SOLAR_FESTIVALS:
        return _SOLAR_FESTIVALS[mmdd]
    hint = weather_text or ""
    if "春节" in hint or "过年" in hint:
        return "春节街上红灯笼挂成一排，难得听见这么热闹的声儿"
    if "中秋" in hint:
        return "中秋夜风凉丝丝的，抬头看月亮有点想掰块月饼"
    if "圣诞" in hint:
        return "圣诞节冷风里混着烤红薯味，路过橱窗多看了两眼"
    return ""


def _match_time_or_season_mood(date_str: str, hour: int) -> str:
    if hour >= 23 or hour < 5:
        return "夜深了周围静得只剩键盘声，说话都忍不住放轻"
    if 5 <= hour < 9:
        return "刚醒还有点发懵，靠着椅背慢慢醒神"
    if 17 <= hour < 20:
        return "傍晚天边泛灰，忙完一阵总算能把肩膀松下来"
    month = _parse_month(date_str)
    if month in (3, 4, 5):
        return "春风吹过来软软的，窗边待久了都有点犯困"
    if month in (6, 7, 8):
        return "夏天白昼拉得好长，傍晚总惦记着喝口冰水"
    if month in (9, 10, 11):
        return "秋风凉得刚好，穿件薄外套走路上挺舒服"
    return "天冷下来了，还是缩在屋里喝口热的实在"


class DailyLivingEngine:
    """大肥鱼每日生活线、连续小剧场、情绪联动与专属梗管理器。"""

    MAX_JOKES = MAX_JOKES

    def __init__(self, data_dir: str) -> None:
        self.data_dir = os.path.abspath(data_dir)
        self.state_path = os.path.join(self.data_dir, "daily_living.json")

    def _default_state(self) -> dict[str, Any]:
        return {"arc": None, "completed_arcs": [], "inside_jokes": []}

    def _load_state(self) -> dict[str, Any]:
        if not os.path.isfile(self.state_path):
            return self._default_state()
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return self._default_state()
            state = self._default_state()
            state["arc"] = data.get("arc") if isinstance(data.get("arc"), dict) else None
            done = data.get("completed_arcs")
            state["completed_arcs"] = [str(x) for x in done] if isinstance(done, list) else []
            jokes = data.get("inside_jokes")
            state["inside_jokes"] = [j for j in jokes if isinstance(j, dict)] if isinstance(jokes, list) else []
            return state
        except Exception as exc:
            _log.debug("daily_living: load state failed (%s): %s", self.state_path, exc)
            return self._default_state()

    def _save_state(self, state: dict[str, Any]) -> None:
        os.makedirs(self.data_dir, exist_ok=True)
        tmp_path = ""
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".dl_", suffix=".tmp", dir=self.data_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.state_path)
            tmp_path = ""
        except Exception as exc:
            _log.debug("daily_living: save failed (%s): %s", self.state_path, exc)
            raise
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception as exc:
                    _log.debug("daily_living: cleanup failed (%s): %s", tmp_path, exc)

    def get_today_schedule(self, date_str: str = "") -> dict[str, str]:
        day = _normalize_date(date_str)
        return {
            "date": day,
            "breakfast": _det_pick(f"{day}:breakfast", _BREAKFAST_POOL),
            "lunch": _det_pick(f"{day}:lunch", _LUNCH_POOL),
            "dinner": _det_pick(f"{day}:dinner", _DINNER_POOL),
            "afternoon_activity": _det_pick(f"{day}:afternoon", _AFTERNOON_ACTIVITIES),
            "evening_activity": _det_pick(f"{day}:evening", _EVENING_ACTIVITIES),
        }

    def get_or_advance_arc(self, date_str: str = "") -> dict[str, Any]:
        day = _normalize_date(date_str)
        state = self._load_state()
        arc = state.get("arc")
        completed: list[str] = list(state.get("completed_arcs") or [])
        changed = False
        spec = _arc_by_id(str(arc.get("arc_id", ""))) if isinstance(arc, dict) else None
        if spec is None:
            spec = _pick_next_arc(completed, day)
            arc = {
                "arc_id": spec["arc_id"], "title": spec["title"],
                "day_index": 1, "total_days": len(spec["steps"]), "last_date": day,
            }
            changed = True
        else:
            last_date = str(arc.get("last_date") or "")
            day_idx = int(arc.get("day_index") or 1)
            total = len(spec["steps"])
            if day > last_date:
                day_idx += 1
                if day_idx > total:
                    completed.append(spec["arc_id"])
                    if len(completed) >= len(_STORY_ARCS):
                        completed = completed[-1:]
                    spec = _pick_next_arc(completed, day)
                    day_idx, total = 1, len(spec["steps"])
                arc = {
                    "arc_id": spec["arc_id"], "title": spec["title"],
                    "day_index": day_idx, "total_days": total, "last_date": day,
                }
                changed = True
        if changed:
            state["arc"], state["completed_arcs"] = arc, completed
            self._save_state(state)
        idx = max(1, min(int(arc["day_index"]), len(spec["steps"])))
        return {
            "arc_id": spec["arc_id"], "title": spec["title"],
            "day_index": idx, "total_days": len(spec["steps"]),
            "today_update": spec["steps"][idx - 1], "date": day,
        }

    def weather_season_mood(
        self, weather_text: str = "", date_str: str = "", hour: int = 12
    ) -> str:
        day = _normalize_date(date_str)
        parts: list[str] = []
        for piece in (_match_festival_mood(day, weather_text), _match_weather_mood(weather_text)):
            if piece:
                parts.append(piece)
        if (hour >= 23 or hour < 5) and len(parts) < 2:
            parts.append(_match_time_or_season_mood(day, hour))
        if not parts:
            parts.append(_match_time_or_season_mood(day, hour))
        return "，".join(parts[:2])

    def add_inside_joke(
        self, trigger: str, meaning: str, *, origin: str = ""
    ) -> dict[str, str]:
        trig = _redact_sensitive((trigger or "").strip())
        mean = _redact_sensitive((meaning or "").strip())
        orig = _redact_sensitive((origin or "").strip())
        if not trig or not mean:
            raise ValueError("trigger and meaning must be non-empty")
        state = self._load_state()
        jokes = [
            j for j in (state.get("inside_jokes") or [])
            if str(j.get("trigger", "")).lower() != trig.lower()
        ]
        entry = {
            "trigger": trig, "meaning": mean, "origin": orig,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        jokes.append(entry)
        state["inside_jokes"] = jokes[-self.MAX_JOKES :]
        self._save_state(state)
        return dict(entry)

    def remove_inside_joke(self, trigger: str) -> bool:
        key = (trigger or "").strip().lower()
        if not key:
            return False
        state = self._load_state()
        jokes = list(state.get("inside_jokes") or [])
        kept = [j for j in jokes if str(j.get("trigger", "")).lower() != key]
        if len(kept) == len(jokes):
            return False
        state["inside_jokes"] = kept
        self._save_state(state)
        return True

    def list_inside_jokes(self) -> list[dict[str, str]]:
        return [dict(j) for j in self._load_state().get("inside_jokes") or []]

    def match_inside_jokes(self, user_text: str, limit: int = 2) -> list[dict[str, str]]:
        text = (user_text or "").strip().lower()
        if not text or limit <= 0:
            return []
        hits: list[tuple[int, int, dict[str, str]]] = []
        for idx, joke in enumerate(self.list_inside_jokes()):
            trig = str(joke.get("trigger", "")).strip()
            if trig and trig.lower() in text:
                hits.append((len(trig), idx, joke))
        hits.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [dict(item[2]) for item in hits[:limit]]


def _select_meal_line(schedule: dict[str, str], query: str, hour: int) -> str:
    if any(k in query for k in ("早饭", "早餐", "早上吃")):
        return f"早餐：{schedule['breakfast']}"
    if any(k in query for k in ("午饭", "午餐", "中午吃")):
        return f"午饭：{schedule['lunch']}"
    if any(k in query for k in ("晚饭", "晚餐", "晚上吃", "夜宵")):
        return f"晚饭：{schedule['dinner']}"
    if hour < 11:
        return f"早餐：{schedule['breakfast']}"
    if hour < 17:
        return f"午饭：{schedule['lunch']}"
    return f"晚饭：{schedule['dinner']}"


def _trim_chars(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars == 1:
        return "…"
    return text[: max_chars - 1].rstrip("；;，, ") + "…"


def build_living_context(
    app_dir: str,
    user_query: str = "",
    weather_text: str = "",
    now: float | None = None,
    max_chars: int = 360,
) -> str:
    """生成供末尾 <runtime_context> 注入的大肥鱼日常状态精简中文块。"""
    if max_chars <= 0:
        return ""
    dt = datetime.fromtimestamp(now) if now is not None else datetime.now()
    date_str = dt.strftime("%Y-%m-%d")
    hour = dt.hour
    query = (user_query or "").strip()

    engine = DailyLivingEngine(app_dir)
    schedule = engine.get_today_schedule(date_str)
    arc = engine.get_or_advance_arc(date_str)
    mood = engine.weather_season_mood(weather_text=weather_text, date_str=date_str, hour=hour)
    jokes = engine.match_inside_jokes(query, limit=2) if query else []

    ask_meal = any(k in query for k in ("吃", "早饭", "早餐", "午饭", "午餐", "晚饭", "晚餐", "饿", "夜宵"))
    ask_act = any(k in query for k in ("干嘛", "在干什么", "做什么", "忙什么", "安排", "计划", "最近"))
    activity = schedule["afternoon_activity"] if hour < 18 else schedule["evening_activity"]
    meal_line = _select_meal_line(schedule, query, hour)
    arc_line = f"小剧场「{arc['title']}」({arc['day_index']}/{arc['total_days']}天)：{arc['today_update']}"

    segments: list[str] = []
    if jokes:
        joke_str = "；".join(f"「{j['trigger']}」指{j['meaning']}" for j in jokes)
        segments.append(f"专属梗命中：{joke_str}")
    if ask_meal:
        segments.append(f"今日{meal_line}")
        segments.append(arc_line)
    elif ask_act:
        segments.append(f"此刻在：{activity}")
        segments.append(arc_line)
        segments.append(f"今日{meal_line}")
    else:
        segments.append(f"今日{meal_line}，打算{activity}")
        segments.append(arc_line)
    if mood:
        segments.append(f"心情：{mood}")

    return _trim_chars(" | ".join(segments), max_chars)
