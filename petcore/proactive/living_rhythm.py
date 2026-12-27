"""伴侣日常小节律（零 Qt、纯本地确定性）。

根据本地日期、2 小时时间块、可选天气文本与桌宠动作状态，
生成自然、不重复、且同一 2 小时块内自洽的桌面日常状态片段，
供对话按需注入到动态用户侧提示中，避免前后 5 分钟自相矛盾。
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime

_SLOT_ACTIVITIES: dict[str, tuple[str, ...]] = {
    "dawn": (
        "刚醒神，靠在桌角慢慢伸了个懒腰，听窗外天一点点亮起来",
        "捧着一杯温水醒神，趁屋里还安静发了会儿小呆",
        "把小毯子叠好放在一边，看着晨光刚漫到桌面边沿",
        "揉了揉眼睛刚缓过劲，听见外头偶尔有早起的鸟叫",
        "安安静静趴在桌边透气，脑子还在慢慢开机",
    ),
    "morning": (
        "一边喝着热乎的茶，一边把桌面角落的小物件顺手摆齐",
        "靠在窗边晒着早上的光，随手翻了两页杂书",
        "刚泡好一杯热饮，坐在桌边慢悠悠看窗外晃过的树影",
        "听着屋里淡淡的动静，顺手理了理最近想听的歌单",
        "托着腮看窗外云飘过去，精神头刚好起来",
        "把今天想做的小事在心里过了一遍，节奏不紧不慢",
    ),
    "noon": (
        "刚歇下歇口气，琢磨着中午吃点清淡还是热乎的",
        "午间有点犯懒，捧着水杯靠在桌角慢慢晃神",
        "吃饱喝足后稍微犯困，正趴在桌边眯一会儿缓神",
        "躲开正午最亮的光，缩在桌面阴影里安静歇着",
        "慢悠悠喝了口水，顺便把上午攒的小念头翻出来想想",
    ),
    "afternoon": (
        "下午光线柔和，正窝在角落翻几页轻松的闲书",
        "端着下午茶小口抿着，偶尔抬头看看窗外天色变化",
        "靠在桌边放空了一小会儿，脑子里冒出几个奇奇怪怪的小点子",
        "顺手整理了一下桌面小玩意，准备再磨蹭着度过一下午",
        "午后有点惬意，托着腮发呆顺便活动了下肩膀",
        "拿小本子记了两句零碎想法，整个人松松软软的",
    ),
    "evening": (
        "看着天色一点点暗下来，屋里开着暖灯感觉挺安逸",
        "傍晚刚松快下来，靠在桌角慢悠悠歇着卸掉一天的劲",
        "窗外华灯初上，正端着温水听屋里安安静静的",
        "把晚上的小节奏放慢，窝在暖光里随便刷刷喜欢的东西",
        "趁着晚风舒服，趴在桌边发呆顺便盘算今晚怎么放松",
        "刚收拾完手边零碎，准备舒舒服服混过这阵傍晚时光",
    ),
    "late_night": (
        "夜深了屋里很安静，窝在暖黄的台灯边上慢悠悠放空",
        "披着小毯子缩在桌角，思绪比白天轻飘飘了不少",
        "喝了小半杯温水，听着夜里偶尔传来的远处动静",
        "把屏幕光调暗了些，安安静静靠在角落歇着不想折腾",
        "有点困意又还没完全睡，正懒洋洋地窝着发呆",
    ),
    "deep_night": (
        "凌晨屋里静悄悄的，缩在小毯子里半眯着眼养神",
        "夜色沉沉的，安安静静趴在桌角听着自己的呼吸节奏",
        "这个点基本进入省电模式了，窝在暖和角落迷迷糊糊歇着",
        "窗外一片安静，靠在桌边小憩，整个人软绵绵的",
        "趁着凌晨没人打扰，缩成一团安稳地待在桌角歇息",
    ),
}

_SLEEP_SLICES: tuple[str, ...] = (
    "正缩在桌角迷糊打盹，眼皮沉沉的但喊一声还能醒",
    "窝在小毯子里迷迷糊糊打盹，呼吸匀匀的挺香",
    "趴在桌边半睡半醒地打盹，整个人软绵绵的",
    "正闭着眼在角落迷糊打盹，顺便偷偷充会儿电",
)

_MUSIC_SLICES: tuple[str, ...] = (
    "正戴着耳机听歌，偶尔跟着旋律小声哼两句",
    "窝在桌角边听歌边轻轻打拍子，嘴里顺口哼着调子",
    "循环着喜欢的曲子，一边听歌一边慢悠悠晃神",
    "戴着耳机听歌解闷，碰到喜欢的副歌会小声跟着哼",
)

_WEATHER_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("雪", "snow", "sleet", "blizzard"),
        ("外头飘着雪，缩在暖和地方格外舒服", "看着外头下雪，屋里暖烘烘的不想挪窝"),
    ),
    (
        ("雨", "rain", "drizzle", "shower", "storm"),
        ("外头正下着雨，听着雨声屋里倒挺安逸", "窗外滴答下着雨，顺便听着白噪音发呆"),
    ),
    (
        ("冷", "寒", "冻", "霜", "降温", "cold", "chill", "freez"),
        ("天有点冷，裹紧小毯子窝着取暖", "外头凉飕飕的，缩在桌角图个暖和"),
    ),
    (
        ("热", "闷", "暑", "高温", "hot", "humid", "swelter"),
        ("天有点闷热，躲在阴凉处吹风懒洋洋歇着", "外头热烘烘的，只想慢吞吞待着不动"),
    ),
    (
        ("晴", "阳光", "太阳", "暖阳", "sun", "clear"),
        ("外头晴朗敞亮，顺便晒了会儿暖洋洋的太阳", "外面出了太阳，光线照进来挺让人放松"),
    ),
    (
        ("风", "阴", "多云", "雾", "wind", "cloud", "fog", "overcast"),
        ("外头天色淡淡的，屋里反倒适合安安静静待着", "外头有点起风，待在屋里觉得格外踏实"),
    ),
)

_HINT_PREFIX = "[你此刻的小日常状态："
_HINT_SUFFIX = "（仅在对方问你在干嘛或顺口闲聊时自然带出，不要强行播报）]"


def _local_datetime(now: float | None = None) -> datetime:
    ts = time.time() if now is None else float(now)
    return datetime.fromtimestamp(ts)


def _slot_from_hour(hour: int) -> str:
    if 5 <= hour < 7:
        return "dawn"
    if 7 <= hour < 11:
        return "morning"
    if 11 <= hour < 14:
        return "noon"
    if 14 <= hour < 18:
        return "afternoon"
    if 18 <= hour < 22:
        return "evening"
    if hour >= 22 or hour < 2:
        return "late_night"
    return "deep_night"


def _pick_deterministic(seed: str, options: tuple[str, ...]) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    idx = int.from_bytes(digest[:4], "big") % len(options)
    return options[idx]


def _weather_cue(weather: str, seed: str) -> str:
    text = (weather or "").strip().lower()
    if not text:
        return ""
    for keywords, phrases in _WEATHER_RULES:
        if any(kw in text for kw in keywords):
            return _pick_deterministic(f"{seed}|weather", phrases)
    return ""


def _normalize_action(pet_action: str) -> str:
    act = (pet_action or "").strip().lower()
    if not act or act in {"idle", "stand", "normal", "default"}:
        return ""
    if any(k in act for k in ("sleep", "nap", "doze", "睡", "盹")):
        return "sleep"
    if any(k in act for k in ("music", "sing", "song", "listen", "歌", "唱")):
        return "music"
    return ""


def time_slot_key(now: float | None = None) -> tuple[str, str]:
    """返回本地 `(date_str, slot_name)`，覆盖全天 7 个时段。"""
    dt = _local_datetime(now)
    return dt.strftime("%Y-%m-%d"), _slot_from_hour(dt.hour)


def _resolve_arc_hint(
    *,
    now: float | None = None,
    weather: str = "",
    app_dir: str | None = None,
    arc_hint: str = "",
) -> str:
    """解析连续生活故事线提示；无记录或失败时返回空串（无损回退）。"""
    hint = " ".join(str(arc_hint or "").split())
    if hint:
        return hint
    root = str(app_dir or "").strip()
    if not root:
        return ""
    try:
        from petcore.memory.life_arc import LifeArcStore

        return " ".join(LifeArcStore(root).build_arc_prompt_hint(now=now, weather=weather).split())
    except Exception:
        return ""


def describe_companion_slice(
    *,
    now: float | None = None,
    weather: str = "",
    pet_action: str = "",
    app_dir: str | None = None,
    arc_hint: str = "",
) -> str:
    """生成当前 2 小时块内稳定自洽的伴侣日常状态描述。"""
    dt = _local_datetime(now)
    date_str = dt.strftime("%Y-%m-%d")
    slot = _slot_from_hour(dt.hour)
    bucket = dt.hour // 2
    seed = f"{date_str}|{slot}|{bucket}"

    action = _normalize_action(pet_action)
    if action == "sleep":
        base = _pick_deterministic(f"{seed}|sleep", _SLEEP_SLICES)
    elif action == "music":
        base = _pick_deterministic(f"{seed}|music", _MUSIC_SLICES)
    else:
        base = _pick_deterministic(seed, _SLOT_ACTIVITIES[slot])

    cue = _weather_cue(weather, seed)
    arc_part = _resolve_arc_hint(now=now, weather=weather, app_dir=app_dir, arc_hint=arc_hint)
    if cue and arc_part:
        return f"{base}，{cue}，{arc_part}"
    if cue:
        return f"{base}，{cue}"
    if arc_part:
        return f"{base}，{arc_part}"
    return base


def build_living_rhythm_hint(
    *,
    now: float | None = None,
    weather: str = "",
    pet_action: str = "",
    app_dir: str | None = None,
    arc_hint: str = "",
) -> str:
    """构建单行动态用户侧小日常提示。"""
    slice_text = describe_companion_slice(
        now=now,
        weather=weather,
        pet_action=pet_action,
        app_dir=app_dir,
        arc_hint=arc_hint,
    )
    slice_text = " ".join(slice_text.split())
    max_body = 140 - len(_HINT_PREFIX) - len(_HINT_SUFFIX)
    if len(slice_text) > max_body:
        slice_text = slice_text[: max(0, max_body - 1)].rstrip("，、 ") + "…"
    return f"{_HINT_PREFIX}{slice_text}{_HINT_SUFFIX}"
