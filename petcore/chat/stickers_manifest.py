# -*- coding: utf-8 -*-
"""stickers_manifest.py — 内置大肥鱼动态表情清单与帧目录扫描（纯逻辑，零 Qt）。

从 `sprites/anim/` 精选 28 组高表现力序列帧动作作为内置动态贴纸，
并提供旧短 key 别名兼容与帧列表均匀抽样扫描工具。
"""
from __future__ import annotations

import os
from typing import Any

# 28 组精选高表现力大肥鱼动态表情
BUILTIN_STICKERS: tuple[dict[str, Any], ...] = (
    {
        "id": "happy_jump", "anim_dir": "happy_jump", "caption": "开心蹦跶",
        "emoji": "🐟✨", "emo_group": "happy", "fps": 18, "weight": 1.3,
        "cooldown_turns": 2, "tags": ("开心", "高兴", "兴奋", "棒", "耶"),
        "keywords": ("开心", "太棒", "好耶", "哈哈", "嘻嘻", "真棒", "成功", "搞定"),
    },
    {
        "id": "blush_shy", "anim_dir": "blush_shy", "caption": "脸红害羞",
        "emoji": "😳🫧", "emo_group": "shy", "fps": 12, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("害羞", "脸红", "夸奖", "贴贴"),
        "keywords": ("可爱", "喜欢你", "爱你", "夸", "害羞", "脸红", "贴贴", "乖"),
    },
    {
        "id": "tsundere", "anim_dir": "tsundere", "caption": "傲娇哼哼",
        "emoji": "😤🐟", "emo_group": "playful", "fps": 18, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("傲娇", "哼", "调皮", "嘴硬"),
        "keywords": ("哼", "才不是", "傲娇", "笨蛋", "讨厌", "略略略"),
    },
    {
        "id": "idle_mad", "anim_dir": "idle_mad", "caption": "气鼓鼓",
        "emoji": "😠💢", "emo_group": "angry", "fps": 18, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("生气", "气鼓鼓", "委屈", "烦"),
        "keywords": ("气死", "生气", "可恶", "烦死", "过分", "气鼓鼓"),
    },
    {
        "id": "idle_sleep", "anim_dir": "idle_sleep", "caption": "困困睡觉",
        "emoji": "😴💤", "emo_group": "sleepy", "fps": 16, "weight": 1.3,
        "cooldown_turns": 1, "tags": ("晚安", "睡觉", "困", "休息"),
        "keywords": ("晚安", "睡觉", "好困", "睡啦", "去睡", "做个好梦", "早点睡"),
    },
    {
        "id": "drink_milktea", "anim_dir": "drink_milktea", "caption": "吨吨奶茶",
        "emoji": "🧋🐟", "emo_group": "cozy", "fps": 12, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("奶茶", "喝茶", "下午茶", "摸鱼"),
        "keywords": ("奶茶", "咖啡", "喝茶", "下午茶", "喝点", "饮料", "摸鱼"),
    },
    {
        "id": "eat_hotpot", "anim_dir": "eat_hotpot", "caption": "炫顿火锅",
        "emoji": "🍲🔥", "emo_group": "happy", "fps": 16, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("火锅", "吃饭", "干饭", "美食"),
        "keywords": ("火锅", "海底捞", "涮肉", "麻辣烫", "吃顿好的", "聚餐"),
    },
    {
        "id": "eat_cake", "anim_dir": "eat_cake", "caption": "吃小蛋糕",
        "emoji": "🍰✨", "emo_group": "happy", "fps": 16, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("蛋糕", "甜品", "生日", "庆祝"),
        "keywords": ("蛋糕", "甜品", "生日", "甜食", "点心", "布丁"),
    },
    {
        "id": "listen_headphones", "anim_dir": "listen_headphones", "caption": "戴耳机听歌",
        "emoji": "🎧🎵", "emo_group": "cozy", "fps": 12, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("听歌", "音乐", "耳机", "旋律"),
        "keywords": ("听歌", "耳机", "单曲循环", "歌单", "音乐", "好听"),
    },
    {
        "id": "idle_yawn", "anim_dir": "idle_yawn", "caption": "打个哈欠",
        "emoji": "🥱💤", "emo_group": "sleepy", "fps": 16, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("哈欠", "累了", "疲惫", "早起"),
        "keywords": ("哈欠", "好累", "困死", "没睡醒", "熬夜", "犯困"),
    },
    {
        "id": "wave", "anim_dir": "wave", "caption": "挥手打招呼",
        "emoji": "👋🐟", "emo_group": "greeting", "fps": 18, "weight": 1.3,
        "cooldown_turns": 1, "tags": ("早安", "你好", "拜拜", "再见", "打招呼"),
        "keywords": ("早安", "早上好", "你好", "哈喽", "拜拜", "再见", "回头见", "我回来啦"),
    },
    {
        "id": "work_think", "anim_dir": "work_think", "caption": "鱼脑思考",
        "emoji": "🤔💭", "emo_group": "thinking", "fps": 16, "weight": 1.0,
        "cooldown_turns": 3, "tags": ("思考", "研究", "想想", "分析"),
        "keywords": ("想想", "思考", "琢磨", "纠结", "怎么选", "研究一下"),
    },
    {
        "id": "idle_cat", "anim_dir": "idle_cat", "caption": "贴贴撸猫",
        "emoji": "🐱💙", "emo_group": "affection", "fps": 16, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("猫", "撒娇", "贴贴", "治愈"),
        "keywords": ("猫", "喵", "小猫", "撒娇", "蹭蹭", "摸摸头", "抱抱"),
    },
    {
        "id": "idle_dance", "anim_dir": "idle_dance", "caption": "开心摇摆",
        "emoji": "💃🎶", "emo_group": "excited", "fps": 18, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("跳舞", "摇摆", "嗨起来", "庆祝"),
        "keywords": ("跳舞", "摇摆", "周末", "放假", "嗨", "太爽"),
    },
    {
        "id": "idle_scare", "anim_dir": "idle_scare", "caption": "吓一跳",
        "emoji": "😱💦", "emo_group": "surprised", "fps": 18, "weight": 1.0,
        "cooldown_turns": 2, "tags": ("震惊", "吓一跳", "离谱", "哇塞"),
        "keywords": ("吓一跳", "吓死", "震惊", "离谱", "居然", "卧槽", "天哪"),
    },
    {
        "id": "fx_firework", "anim_dir": "fx_firework", "caption": "放个烟花",
        "emoji": "🎆🎉", "emo_group": "excited", "fps": 18, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("烟花", "恭喜", "庆祝", "加油"),
        "keywords": ("恭喜", "庆祝", "烟花", "发财", "中奖", "通过了", "拿到了", "加油"),
    },
    {
        "id": "idle_bubble", "anim_dir": "idle_bubble", "caption": "开心吐泡",
        "emoji": "🫧🐟", "emo_group": "happy", "fps": 16, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("吐泡", "悠闲", "轻松", "冒泡"),
        "keywords": ("冒泡", "吐泡", "悠闲", "舒服", "惬意"),
    },
    {
        "id": "idle_flower", "anim_dir": "idle_flower", "caption": "送你小红花",
        "emoji": "🌸💙", "emo_group": "affection", "fps": 16, "weight": 1.2,
        "cooldown_turns": 2, "tags": ("送花", "谢谢", "表扬", "温暖"),
        "keywords": ("谢谢", "感谢", "辛苦啦", "小红花", "送花", "贴心"),
    },
    {
        "id": "idle_gift", "anim_dir": "idle_gift", "caption": "拆个礼物",
        "emoji": "🎁✨", "emo_group": "excited", "fps": 16, "weight": 1.0,
        "cooldown_turns": 2, "tags": ("礼物", "惊喜", "奖励", "拆箱"),
        "keywords": ("礼物", "惊喜", "快递", "拆箱", "奖励"),
    },
    {
        "id": "idle_music", "anim_dir": "idle_music", "caption": "哼歌打拍",
        "emoji": "🎵🐠", "emo_group": "happy", "fps": 18, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("唱歌", "翻唱", "哼歌", "旋律"),
        "keywords": ("唱歌", "翻唱", "歌词", "唱完", "哼歌"),
    },
    {
        "id": "idle_snack", "anim_dir": "idle_snack", "caption": "偷吃零食",
        "emoji": "🍪🐟", "emo_group": "cozy", "fps": 16, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("零食", "宵夜", "馋了", "好吃"),
        "keywords": ("零食", "薯片", "饼干", "宵夜", "饿了", "好吃", "干饭"),
    },
    {
        "id": "idle_stretch", "anim_dir": "idle_stretch", "caption": "伸个懒腰",
        "emoji": "🙆‍♀️✨", "emo_group": "cozy", "fps": 16, "weight": 1.0,
        "cooldown_turns": 2, "tags": ("伸懒腰", "休息", "下班", "放松"),
        "keywords": ("下班", "伸懒腰", "休息一下", "放松", "躺平"),
    },
    {
        "id": "play_handheld", "anim_dir": "play_handheld", "caption": "打会儿游戏",
        "emoji": "🎮🐟", "emo_group": "playful", "fps": 12, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("游戏", "开黑", "摸鱼", "娱乐"),
        "keywords": ("游戏", "开黑", "通关", "上分", "掌机", "玩一局"),
    },
    {
        "id": "shy", "anim_dir": "shy", "caption": "捂脸羞羞",
        "emoji": "🙈🫧", "emo_group": "shy", "fps": 18, "weight": 1.0,
        "cooldown_turns": 2, "tags": ("捂脸", "不好意思", "尴尬", "害羞"),
        "keywords": ("不好意思", "捂脸", "尴尬", "社死", "嘿嘿"),
    },
    {
        "id": "tickle", "anim_dir": "tickle", "caption": "哈哈好痒",
        "emoji": "😆🐟", "emo_group": "playful", "fps": 18, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("挠痒", "大笑", "搞笑", "好玩"),
        "keywords": ("笑死", "搞笑", "哈哈哈哈", "好笑", "逗死", "戳戳"),
    },
    {
        "id": "work_ok", "anim_dir": "work_ok", "caption": "收到没问题",
        "emoji": "👌🐟", "emo_group": "neutral", "fps": 18, "weight": 1.0,
        "cooldown_turns": 2, "tags": ("收到", "OK", "没问题", "赞"),
        "keywords": ("没问题", "收到", "交给我", "妥妥的", "好的呢"),
    },
    {
        "id": "work_busy", "anim_dir": "work_busy", "caption": "努力搬砖",
        "emoji": "💻🔥", "emo_group": "thinking", "fps": 16, "weight": 1.0,
        "cooldown_turns": 3, "tags": ("搬砖", "加班", "写代码", "忙碌"),
        "keywords": ("搬砖", "加班", "赶工", "好忙", "开工"),
    },
    {
        "id": "hop", "anim_dir": "hop", "caption": "蹦蹦跳跳",
        "emoji": "🐠💫", "emo_group": "happy", "fps": 18, "weight": 1.1,
        "cooldown_turns": 2, "tags": ("雀跃", "轻快", "出发", "冲呀"),
        "keywords": ("冲呀", "出发", "期待", "雀跃", "冲冲冲"),
    },
)

# 兼容旧 STICKER_CATALOG 短 key 与常见情绪名别名
STICKER_ALIASES: dict[str, str] = {
    "happy": "idle_bubble",
    "hug": "idle_cat",
    "sleepy": "idle_sleep",
    "cheer": "fx_firework",
    "shy": "blush_shy",
    "music": "idle_music",
    "coffee": "drink_milktea",
    "thinking": "work_think",
    "wow": "idle_scare",
    "angry": "idle_mad",
    "tired": "idle_yawn",
    "wave": "wave",
    "flower": "idle_flower",
}

_BY_ID: dict[str, dict[str, Any]] = {item["id"]: item for item in BUILTIN_STICKERS}


def list_builtin_stickers() -> list[dict[str, Any]]:
    """返回全部内置动态表情清单副本。"""
    return [dict(item) for item in BUILTIN_STICKERS]


def get_builtin_sticker(sticker_id: str) -> dict[str, Any] | None:
    """按 id 或旧短 key 别名查找内置动态表情。"""
    key = (sticker_id or "").strip().lower()
    if not key:
        return None
    if key in _BY_ID:
        return dict(_BY_ID[key])
    mapped = STICKER_ALIASES.get(key)
    if mapped and mapped in _BY_ID:
        return dict(_BY_ID[mapped])
    return None


def _default_anim_root() -> str:
    try:
        from petcore.consts import BUNDLE_DIR
        return os.path.join(BUNDLE_DIR, "sprites", "anim")
    except Exception:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return os.path.join(base, "sprites", "anim")


def resolve_anim_dir(anim_dir: str, assets_dir: str = "") -> str:
    """解析动作帧目录路径；支持 assets_dir 覆盖（可直接指向 sprites/anim 或项目根）。"""
    name = (anim_dir or "").strip()
    if not name:
        return ""
    if assets_dir:
        cands = (
            os.path.join(assets_dir, name),
            os.path.join(assets_dir, "sprites", "anim", name),
            os.path.join(assets_dir, "anim", name),
        )
        for c in cands:
            if os.path.isdir(c):
                return c
        return os.path.join(assets_dir, name)
    return os.path.join(_default_anim_root(), name)


def scan_anim_frames(
    anim_dir: str,
    assets_dir: str = "",
    *,
    max_frames: int = 32,
) -> list[str]:
    """扫描 `<anim_dir>/*.png` 并按文件名排序返回帧路径列表。

    若原始帧数超过 `max_frames`，按均匀步长抽样以降低内存与解码开销。
    """
    folder = resolve_anim_dir(anim_dir, assets_dir=assets_dir)
    if not folder or not os.path.isdir(folder):
        return []
    try:
        names = sorted(
            n for n in os.listdir(folder)
            if n.lower().endswith(".png") and os.path.isfile(os.path.join(folder, n))
        )
    except OSError:
        return []
    if not names:
        return []
    if max_frames > 0 and len(names) > max_frames:
        step = len(names) / float(max_frames)
        sampled = [names[min(len(names) - 1, int(i * step))] for i in range(max_frames)]
        names = sampled
    return [os.path.join(folder, n) for n in names]


def resolve_builtin_frames(
    sticker_id: str,
    assets_dir: str = "",
    *,
    max_frames: int = 32,
) -> list[str]:
    """按内置贴纸 id 返回其排序后的帧文件路径列表。"""
    spec = get_builtin_sticker(sticker_id)
    if not spec:
        return []
    return scan_anim_frames(spec["anim_dir"], assets_dir=assets_dir, max_frames=max_frames)
