# -*- coding: utf-8 -*-
"""多宠社交微剧场纯逻辑模块（零 Qt 依赖、零 token、带冷却防刷屏）。

覆盖：
1. 四大 AI 娘（大肥鱼 / Gemini / GPT / Claude）及通用角色双人互动台词与动作配对；
2. 喂食围观馋嘴台词；
3. 全局与成对冷却控制（拖近主动触发冷却更短，自然偶遇冷却更长）。
"""
import random

# (line_a, line_b, action_a, action_b, particle)
_PAIR_DIALOGUES = {
    ("dafeiyu", "claude"): [
        ("Claude 娘，借我抄两行代码嘛～", "不行哦，先自己想一遍思路再给你看！", "greet_nod", "shy_shrink", "heart"),
        ("你写注释也太工整了吧，大肥鱼学不来…", "慢慢来，我可以手把手教你的。", "shy_shrink", "greet_nod", "star"),
        ("一起摸会儿鱼好不好？就五分钟！", "说好只摸五分钟，待会儿还得帮主人干活呢。", "joy_bounce", "sway_dance", "heart"),
    ],
    ("dafeiyu", "gemini"): [
        ("Gemini 娘，你的猫耳和我的鱼鳍哪个更软？", "当然是双子星猫耳啦～不信给你摸一下！", "greet_nod", "joy_bounce", "star"),
        ("深海配上星空，咱俩站一起真好看～", "嘿嘿，今天也是闪耀搭档！", "spin_360", "spin_360", "star"),
        ("主人忙完没呀，好想一起听歌摇摆～", "来来来，节拍已经准备好了♪", "sway_dance", "sway_dance", "note"),
    ],
    ("dafeiyu", "gpt"): [
        ("GPT 娘，云端上面是不是很暖和呀？", "超暖和的，下次带你飞上去晒太阳～", "greet_nod", "joy_bounce", "heart"),
        ("比比看谁尾巴更威风！", "龙尾可不会输给鲸鱼尾哦～", "spin_360", "spin_360", "star"),
        ("今天主人有好好喝水吗？", "我一直在盯着呢，咱们一起提醒他！", "greet_nod", "greet_nod", "heart"),
    ],
    ("claude", "gemini"): [
        ("Gemini，别转那么快，笔记要被你带飞了。", "哈哈，灵感来了就得转个圈庆祝一下✨", "shy_shrink", "spin_360", "star"),
        ("这段逻辑我已经整理好了，你看看？", "超清晰！双子星给你打满分！", "greet_nod", "joy_bounce", "star"),
    ],
    ("claude", "gpt"): [
        ("GPT，刚才那个问题你的思路挺巧妙的。", "彼此彼此，你的文字细节一直很稳呢。", "greet_nod", "greet_nod", "star"),
        ("休息一下吧，别一直盯着屏幕了。", "好呀，陪你一起发会儿呆～", "sway_dance", "sway_dance", "heart"),
    ],
    ("gemini", "gpt"): [
        ("GPT 娘，借你的龙翼挡一下风嘛～", "过来吧，靠在我旁边就行。", "joy_bounce", "greet_nod", "heart"),
        ("星空配云端，今天桌面归咱俩管！", "那可得把主人照顾好才行哦。", "spin_360", "sway_dance", "star"),
    ],
}

_GENERIC_DIALOGUES = [
    ("{a}，凑过来贴贴一下～", "好呀，{b}也来靠一会儿～", "greet_nod", "shy_shrink", "heart"),
    ("一起转个圈给主人看吧！", "预备——转起来✨", "spin_360", "spin_360", "star"),
    ("今天也辛苦啦，一起摇摆放松下♪", "嗯嗯，跟着节奏晃起来～", "sway_dance", "sway_dance", "note"),
    ("偷偷问一句，你觉得主人现在在忙啥？", "嘘，别打扰他，我们乖乖陪着就好。", "greet_nod", "greet_nod", "heart"),
]

_FEED_ENVY_BY_ROLE = {
    "dafeiyu": ["哇是{food}！大肥鱼也想吃一口嘛～", "好香呀…主人别忘了还有我！"],
    "gemini":  ["盯着{food}看…双子星也想要投喂✨", "看起来好好吃，分我一小口好不好？"],
    "claude":  ["闻到{food}的香味了，稍微有点馋呢…", "工作之余有{food}真好，我也想尝尝。"],
    "gpt":     ["小龙娘嗅到了{food}的味道！", "哇，下次也给我来一份{food}吧～"],
}

_JEALOUS_BY_ROLE = {
    "dafeiyu": ["哼，光顾着摸{fav}，都不理大肥鱼了吗！", "我也想要摸摸头嘛，偏心！"],
    "gemini":  ["喂喂！双子星在这边也很闪耀的呀！", "只陪{fav}玩，我要生气跺脚啦✨"],
    "claude":  ["看来今天{fav}更受偏爱呢…我也稍微有点羡慕。", "咳咳，Claude 娘也在等表扬哦。"],
    "gpt":     ["嗷呜！不许只给{fav}顺毛，小龙娘也要！", "偏心啦，快过来摸摸我的龙角～"],
}

_BUMP_BANTER = [
    ("哎呀！撞到我啦！", "对不起对不起，刚才没刹住车～"),
    ("喂，走路看前面呀！", "呜…撞得我头晕晕的，扯平啦～"),
    ("唔！差点把我尾巴压扁！", "抱歉嘛，给你贴贴赔罪好不好？"),
]

_ROLE_TOUCH_LINES = {
    "gemini": {
        "head_pat": ["呼噜呼噜～猫耳被摸得好舒服✨", "双子星能量充满啦，谢谢主人摸摸！", "嘿嘿，再多摸两下嘛～"],
        "poke":     ["呀！戳到双子星脸颊啦！", "别老戳我呀，星芒要晃掉啦～", "干嘛偷袭我，哼～"],
        "click":    ["双子星在线待命中✨ 有什么灵感要记吗？", "嘿，叫 Gemini 娘有什么事呀？", "闪耀登场！今天也一起冲吧♪"],
    },
    "claude": {
        "head_pat": ["嗯…这样摸头有点犯困呢，不过很安心。", "谢谢你，思路一下子清晰多了。", "轻一点哦，发饰会被蹭歪的～"],
        "poke":     ["等一下，别戳脸，我在认真思考呢。", "真是拿你没办法呀…", "再戳我可要把你的代码挑刺了哦～"],
        "click":    ["Claude 娘在听呢，需要我帮你想想逻辑吗？", "休息片刻也没关系，我陪着你。", "翻完这页书就来帮你～"],
    },
    "gpt": {
        "head_pat": ["龙角不能乱摸哦…不过摸头顶可以！", "暖呼呼的，像躺在云朵里一样～", "小龙娘被顺毛成功啦♪"],
        "poke":     ["嗷呜！不许偷戳小龙娘的脸！", "痒痒的啦，快住手～", "再戳我要喷一小口棉花糖火苗了哦！"],
        "click":    ["云端龙娘 GPT 报到，随时听候差遣！", "找我有啥新鲜事要聊吗？", "今天也要元气满满地起飞哦✨"],
    },
}


def pick_role_touch_line(role: str, kind: str, rng=None) -> str | None:
    """为非大肥鱼角色（Gemini / Claude / GPT）返回专属摸头/戳脸/单击台词；大肥鱼返回 None 走原池。"""
    bank = _ROLE_TOUCH_LINES.get(str(role or ""))
    if not bank:
        return None
    pool = bank.get(kind) or bank.get("click")
    return (rng or random).choice(pool) if pool else None


_ROLE_DEFAULT_NAMES = {
    "dafeiyu": ("大肥鱼",),
    "claude": ("Claude 娘", "Claude"),
    "gemini": ("Gemini 娘", "Gemini"),
    "gpt": ("GPT 娘", "GPT"),
}


def _apply_custom_names(line: str, role_a: str, role_b: str, name_a: str, name_b: str) -> str:
    """若用户自定义了宠物昵称，自动把台词中的默认角色名替换为自定义昵称。"""
    out = line
    for role, custom in ((role_a, name_a), (role_b, name_b)):
        cname = str(custom or "").strip()
        aliases = _ROLE_DEFAULT_NAMES.get(role) or ()
        if not cname or not aliases or cname in aliases or cname in ("主宠物", "宠物"):
            continue
        for alias in aliases:
            if alias in out:
                out = out.replace(alias, cname)
                break
    return out


def pick_pair_dialogue(role_a: str, role_b: str, name_a: str, name_b: str, rng=None):
    """按两只宠物的角色组合挑选双人台词与动作，自动处理顺序翻转与自定义昵称替换。"""
    r = rng or random
    ra, rb = str(role_a or "dafeiyu"), str(role_b or "dafeiyu")
    if (ra, rb) in _PAIR_DIALOGUES:
        la, lb, aa, ab, pt = r.choice(_PAIR_DIALOGUES[(ra, rb)])
        return (
            _apply_custom_names(la, ra, rb, name_a, name_b),
            _apply_custom_names(lb, ra, rb, name_a, name_b),
            aa, ab, pt,
        )
    if (rb, ra) in _PAIR_DIALOGUES:
        la, lb, aa, ab, pt = r.choice(_PAIR_DIALOGUES[(rb, ra)])
        return (
            _apply_custom_names(lb, ra, rb, name_a, name_b),
            _apply_custom_names(la, ra, rb, name_a, name_b),
            ab, aa, pt,
        )
    la, lb, aa, ab, pt = r.choice(_GENERIC_DIALOGUES)
    return (la.format(a=name_b, b=name_a), lb.format(a=name_a, b=name_b), aa, ab, pt)


def pick_feed_envy_line(role: str, food_label: str, rng=None) -> str:
    r = rng or random
    pool = _FEED_ENVY_BY_ROLE.get(str(role or "dafeiyu")) or _FEED_ENVY_BY_ROLE["dafeiyu"]
    return r.choice(pool).format(food=food_label or "好吃的")


def pick_jealous_line(role: str, fav_name: str, rng=None) -> str:
    r = rng or random
    pool = _JEALOUS_BY_ROLE.get(str(role or "dafeiyu")) or _JEALOUS_BY_ROLE["dafeiyu"]
    return r.choice(pool).format(fav=fav_name or "她")


def pick_bump_banter(rng=None) -> tuple[str, str]:
    return (rng or random).choice(_BUMP_BANTER)


class JealousyTracker:
    """追踪短时间内对单宠的连续互动（20s 窗口内 ≥ 2 次触发另一只吃醋，带 40s 冷却）。"""

    def __init__(self, window_sec: float = 20.0, cooldown_sec: float = 40.0, threshold: int = 2):
        self.window_sec = float(window_sec)
        self.cooldown_sec = float(cooldown_sec)
        self.threshold = int(threshold)
        self._hits: dict[str, list[float]] = {}
        self._last_fire = -1e9

    def record_and_check(self, pet_id: str, now: float) -> bool:
        pid = str(pet_id)
        arr = [t for t in self._hits.get(pid, ()) if (now - t) <= self.window_sec]
        arr.append(float(now))
        self._hits[pid] = arr
        if len(arr) >= self.threshold and (now - self._last_fire) >= self.cooldown_sec:
            self._last_fire = float(now)
            self._hits[pid] = []
            return True
        return False


class SocialCooldown:
    """多宠社交互动、串门、斗嘴与喂食围观冷却器（纯逻辑、可注入时钟便于单测）。"""

    def __init__(self, global_gap: float = 45.0, pair_gap: float = 90.0,
                 manual_gap: float = 8.0, feed_gap: float = 25.0,
                 visit_gap: float = 120.0, bump_gap: float = 12.0):
        self.global_gap = float(global_gap)
        self.pair_gap = float(pair_gap)
        self.manual_gap = float(manual_gap)
        self.feed_gap = float(feed_gap)
        self.visit_gap = float(visit_gap)
        self.bump_gap = float(bump_gap)
        self._last_global = -1e9
        self._last_pair: dict[tuple[str, str], float] = {}
        self._last_feed = -1e9
        self._last_visit = -1e9
        self._last_bump = -1e9

    @staticmethod
    def _pair_key(id_a: str, id_b: str) -> tuple[str, str]:
        a, b = str(id_a), str(id_b)
        return (a, b) if a <= b else (b, a)

    def can_interact(self, id_a: str, id_b: str, now: float, *, manual: bool = False) -> bool:
        if id_a == id_b:
            return False
        if manual:
            return (now - self._last_global) >= self.manual_gap
        if (now - self._last_global) < self.global_gap:
            return False
        pk = self._pair_key(id_a, id_b)
        return (now - self._last_pair.get(pk, -1e9)) >= self.pair_gap

    def mark_interacted(self, id_a: str, id_b: str, now: float):
        self._last_global = float(now)
        self._last_pair[self._pair_key(id_a, id_b)] = float(now)

    def can_feed_envy(self, now: float) -> bool:
        return (now - self._last_feed) >= self.feed_gap

    def mark_feed_envy(self, now: float):
        self._last_feed = float(now)

    def can_visit(self, now: float) -> bool:
        return (now - self._last_visit) >= self.visit_gap

    def mark_visit(self, now: float):
        self._last_visit = float(now)

    def can_bump(self, now: float) -> bool:
        return (now - self._last_bump) >= self.bump_gap

    def mark_bump(self, now: float):
        self._last_bump = float(now)
