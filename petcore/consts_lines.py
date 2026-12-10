# -*- coding: utf-8 -*-
"""主动关心、记忆回访、好感度、中性台词池、触摸与节日台词常量（从 consts.py 拆出）。"""
from petcore.consts import WATER_LINES, STAND_LINES, EYES_LINES, TODO_LINES

# ===== 主动关心引擎（阶段①：只含框架参数，不含台词/开关）=====
# priority 越大越优先；cooldown/daily_max 的实际值：
#   water/stand/eyes 沿用 cfg["reminders"][kind]["min"]，不用这里的默认值。
#   这里只给「上限」和「优先级」。
CARE_KINDS = {
    "water": {"name": "喝水",   "priority": 30, "daily_max": 8},
    "stand": {"name": "起身",   "priority": 40, "daily_max": 6},
    "eyes":  {"name": "护眼",   "priority": 30, "daily_max": 8},
    # 主动搭话：调模型，优先级最低（不挤占健康类）
    "chat":  {"name": "主动搭话", "priority": 20, "daily_max": 8,
              "model": True},
    # 记忆回访：模板拼接不调模型，每天最多 2 次
    "memory": {"name": "记忆回访", "priority": 80, "daily_max": 2},
}

# 每日上限的动态计算（方案 B）：
#   可用时长 = 24h - 免打扰时长
#   理论上限 = 可用时长 / 间隔
#   实际上限 = 理论上限 × 系数（留出忙碌/忽略的余量）
# 系数取 0.85：留 15% 余量应对忙碌/忽略，同时保证不会半天就用完。
# （0.6 太小，会让上限在下午就用光，等于没解决问题）
DAILY_MAX_FACTOR = 0.85       # 用到理论次数的 85%
DAILY_MAX_MIN = 3             # 下限，太少等于关掉
DAILY_MAX_CAP = 40            # 上限，避免间隔设很小导致离谱值


def _dnd_hours(dnd):
    """免打扰时长（小时）。跨午夜正确处理。"""
    try:
        st = str((dnd or {}).get("start") or "22:00")
        en = str((dnd or {}).get("end") or "08:00")
        sh, sm = [int(x) for x in st.split(":")]
        eh, em = [int(x) for x in en.split(":")]
        a = sh * 60 + sm
        b = eh * 60 + em
        mins = (b - a) % (24 * 60)
        return mins / 60.0
    except Exception:
        return 10.0        # 默认按 10 小时算


def calc_daily_max(kind, interval_min, dnd=None, dnd_enabled=True):
    """按可用时长与间隔算某类的每日上限（方案 B）。

    kind         提醒类型（water/stand/eyes/...）
    interval_min 间隔分钟数
    dnd          免打扰配置 {"enabled","start","end"}
    dnd_enabled  免打扰是否生效

    免打扰以外的可用时长 / 间隔 × DAILY_MAX_FACTOR，夹在 [MIN, CAP]。
    待办/日程不受此限制（CARE_EXEMPT_KINDS），返回 0 表示不限。
    """
    try:
        if kind in CARE_EXEMPT_KINDS:
            return 0
        iv = max(1.0, float(interval_min or 45))
        avail_h = 24.0 - (_dnd_hours(dnd) if dnd_enabled else 0.0)
        avail_h = max(1.0, avail_h)
        theory = (avail_h * 60.0) / iv
        n = int(round(theory * DAILY_MAX_FACTOR))
        return max(DAILY_MAX_MIN, min(DAILY_MAX_CAP, n))
    except Exception:
        return int((CARE_KINDS.get(kind) or {}).get("daily_max") or 8)

# 待办 / 日程：不受每日上限、降频影响；忙时只延后不丢弃
CARE_EXEMPT_KINDS = ("todo", "schedule")

# 关心状态文件名
CARE_STATE_NAME = "care_state.json"

# 实时生成（阶段③）：每次调用的约束
LIVE_GEN_DAILY_MAX = 30      # 每天最多实时生成几次
LIVE_GEN_TIMEOUT_SEC = 6.0   # 超时秒数（后台异步执行，放宽至 6s 降低偶发 ReadTimeout 回落）
LIVE_GEN_MAX_LEN = 30        # 生成句子的最大字数
LIVE_GEN_MIN_LEN = 4         # 最小字数

# ===== 记忆回访话术（模板拼接，不调模型）=====
# {what} 会被替换成记忆内容里的「事件名」（已清洗掉将来时词）
# 注意：模板不要加「有」——{what} 可能是动词短语（过生日/去成都出差），
# 加「有」会变成「是不是有过生日」「是不是有去出差」这种不通的句子。
REVISIT_TODAY_LINES = [
    "喂，今天是不是{what}？别搞砸了。",
    "哼，今天{what}吧？我记着呢。",
    "今天{what}……加油，别紧张。",
    "别忘了今天{what}，笨蛋。",
    "今天{what}，我等你回来说结果。",
    "{what}是今天吧？去，别磨蹭。",
    "今天{what}。我、我可不是特意提醒你。",
    "喂，今天{what}，记好了没？",
]

REVISIT_YESTERDAY_LINES = [
    "昨天{what}怎么样？说说看。",
    "喂，昨天{what}结果如何？",
    "昨天{what}……顺利吗？",
    "哼，昨天{what}，别以为我忘了。",
    "昨天{what}怎么样，笨蛋？",
    "说说昨天{what}的结果。",
    "昨天{what}，我一直在等你说。",
    "昨天{what}的事，怎么样了？",
]

# ===== 好感度（阶段⑥）=====
# 只影响台词选择，不影响任何功能是否触发。
AFFECTION_INIT = 50              # 初始值
AFFECTION_MIN = 30               # 下限（不做愧疚绑架，不会更低）
AFFECTION_MAX = 100              # 上限

# 增长规则（忽略提醒、久未互动不会扣分）
AFFECTION_GAIN_CHAT = 1          # 发一条消息
AFFECTION_GAIN_CHAT_DAILY_MAX = 10   # 每天靠聊天最多加多少
AFFECTION_GAIN_ACK = 2           # 回应一次关心（点「知道了」）

# 区间（只影响台词池选择）
AFFECTION_TIERS = (
    (0, 30, "cold"),      # 冷淡：短句、少用「主人」
    (31, 60, "normal"),   # 正常
    (61, 100, "clingy"),  # 黏人：多用「主人」、偶尔撒娇
)


def affection_tier(value):
    """好感度 → 区间名（cold / normal / clingy）。"""
    try:
        v = int(value)
    except Exception:
        v = AFFECTION_INIT
    for lo, hi, name in AFFECTION_TIERS:
        if lo <= v <= hi:
            return name
    return "normal"


# 各区间专属台词（点击 / 戳 / 摸头 / 待机时用）
# cold：嘴硬别扭，短句，几乎不叫主人
AFFECTION_COLD_LINES = {
    "react": [
        "干嘛。",
        "……有事？",
        "别碰我。",
        "哼。",
        "说。",
        "别烦。",
        "嗯。",
        "走开啦。",
    ],
    "poke": [
        "别戳了。",
        "烦。",
        "……又来了。",
        "哼，无聊。",
    ],
    "stroke": [
        "……别乱摸。",
        "哼，谁准你摸的。",
        "……一下就好。",
    ],
}

# normal：现在的默认语气
AFFECTION_NORMAL_LINES = {
    "react": [
        "干嘛呀，笨蛋主人。",
        "哼，叫我做什么。",
        "在呢在呢，别催。",
        "……有事快说。",
        "嗯？想我了？",
    ],
    "poke": [
        "喂，别戳我啦。",
        "哼，再戳就生气了。",
        "笨蛋，痒。",
    ],
    "stroke": [
        "……摸头也不是不行。",
        "哼，就一下哦。",
        "别以为这样我就会高兴。",
    ],
}

# clingy：黏人，多用「主人」，偶尔撒娇
AFFECTION_CLINGY_LINES = {
    "react": [
        "主人主人，我在这儿呢！",
        "嗯嗯，我一直在等主人叫我。",
        "主人~ 要抱抱吗？",
        "哼，主人终于想起我了。",
        "主人叫我做什么都可以哦。",
    ],
    "poke": [
        "主人别戳啦，痒痒的~",
        "嘿嘿，主人想跟我玩吗？",
        "主人再戳我就要抱你了哦。",
    ],
    "stroke": [
        "主人摸头……好舒服。",
        "再摸一会儿嘛，主人。",
        "嘿嘿，最喜欢主人了。",
    ],
}


def affection_lines(kind, value):
    """按好感度区间取某类台词池；取不到就退回 normal。"""
    tier = affection_tier(value)
    table = {"cold": AFFECTION_COLD_LINES,
             "normal": AFFECTION_NORMAL_LINES,
             "clingy": AFFECTION_CLINGY_LINES}
    pool = (table.get(tier) or {}).get(kind)
    if not pool:
        pool = AFFECTION_NORMAL_LINES.get(kind) or []
    return pool


# ===== 中性台词池（人设为空时使用）=====
# 规则：每池 3~5 句，称呼用「你」，无括号动作、无颜文字、无网络梗。
# 保留原占位符（{what} / {content} / {n} / {song}）。
# REACT_LINES 的网络梗不进中性池（人设为空时该反应静默跳过）。
NEUTRAL_POOLS = {
    "WATER_LINES": [
        "喝点水吧。",
        "该补充水分了。",
        "起来倒杯水。",
        "喝一口水，休息一下。",
    ],
    "STAND_LINES": [
        "起来走两步吧。",
        "该活动一下了。",
        "站起来伸展一下。",
        "坐久了，起身走动。",
    ],
    "EYES_LINES": [
        "看看远处，放松眼睛。",
        "闭眼休息 20 秒。",
        "让眼睛歇一会儿。",
        "看看窗外，缓解疲劳。",
    ],
    "TODO_LINES": [
        "该做这个了：{content}",
        "提醒一下：{content}",
        "待办事项：{content}",
        "别忘了：{content}",
    ],
    "REVISIT_TODAY_LINES": [
        "今天是不是{what}？",
        "今天是{what}，加油。",
        "记得今天{what}。",
        "今天{what}，顺利。",
    ],
    "REVISIT_YESTERDAY_LINES": [
        "昨天{what}怎么样？",
        "昨天{what}还顺利吗？",
        "昨天{what}的结果如何？",
        "想问一下，昨天{what}怎么样了？",
    ],
    "COVER_DONE_LINES": [
        "《{song}》唱好了。",
        "唱完了，《{song}》。",
        "《{song}》，听听看。",
        "翻唱完成：《{song}》。",
    ],
    "COVER_FAIL_LINES": [
        "这次没成功。",
        "出了点问题，稍后再试。",
        "没弄成，再试一次吧。",
        "失败了，换一首试试。",
    ],
    "COVER_BUSY_LINES": [
        "上一首还没完成。",
        "正在处理，请稍等。",
        "一次只能处理一首。",
        "还在进行中，稍后再说。",
    ],
    "INNER_LINES": [
        "在想点事情。",
        "有点困了。",
        "安静一会儿。",
        "没什么事。",
    ],
    "POKE_LINES": [
        "别戳了。",
        "有什么事吗？",
        "怎么了？",
        "我在呢。",
    ],
    "STROKE_LINES": [
        "谢谢你。",
        "舒服一点了。",
        "这样挺好。",
        "嗯，知道了。",
    ],
    "PAT_LINES": [
        "知道了。",
        "收到了。",
        "好的呀。",
        "明白了。",
    ],
    "DRAG_LINES": [
        "轻一点。",
        "放我下来。",
        "慢一点。",
        "别扔下去。",
    ],
    "BIRTHDAY_LINES": [
        "生日快乐。",
        "今天是你的生日，祝你快乐。",
        "生日快乐，新的一岁顺利。",
        "祝你生日快乐。",
    ],
    "SLEEP_ZZZ_LINES": [
        "Zzz…",
        "呼呼……",
        "睡着了。",
        "睡得很沉。",
    ],
    "REMIND_SNOOZE_LINES": [
        "好，稍后再提醒。",
        "知道了，延后。",
        "那就等会儿再说。",
        "好，晚点提醒你。",
    ],
    # 待机/开场白（原 LINES）
    "LINES": [
        "你好呀。",
        "有什么需要吗？",
        "我在这里。",
        "今天过得怎么样？",
        "需要帮忙就说。",
    ],
    # 空聊天问候（原 CHAT_EMPTY_GREETINGS）
    "CHAT_EMPTY_GREETINGS": [
        "想聊点什么？",
        "有什么想说的吗？",
        "随时可以开始。",
        "说吧，我在听。",
        "今天有什么新鲜事？",
    ],
    # 兜底池：主动搭话的模型请求失败/超时时用
    "PROACTIVE_FALLBACK_LINES": [
        "在忙吗。",
        "歇一会儿吧。",
        "看你坐了好久了。",
        "要不要停一下。",
        "我在这儿呢。",
        "喝口水吧。",
    ],
    # 兜底池：回来打招呼的模型请求失败/超时时用
    "WELCOME_FALLBACK_LINES": [
        "回来了。",
        "你回来啦。",
        "刚才去哪了。",
        "等你好一会儿了。",
        "继续吧。",
        "坐吧。",
    ],
    # 视觉工具结果卡片上方的开场白（6~8 句）
    "TOOL_RESULT_OPENERS": [
        "我看了一下，主要是这几种颜色。",
        "喏，颜色都在这儿了。",
        "这块区域的配色是这样。",
        "颜色我数出来了。",
        "给你列出来了。",
        "大概就这几个色。",
    ],
}

# 中性好感度池：人设为空时只用这一档（不区分冷淡/亲近）
NEUTRAL_AFFECTION_LINES = {
    "react": [
        "有事吗？",
        "嗯？",
        "在。",
        "怎么了。",
    ],
    "poke": [
        "别戳了。",
        "嗯？",
        "有事吗？",
    ],
    "stroke": [
        "……",
        "嗯。",
        "谢谢。",
    ],
}


def neutral_pool(name):
    """取中性池；不存在返回空列表。

    好感度池名形如 AFFECTION_COLD_REACT，从中解析出 kind
    再去 NEUTRAL_AFFECTION_LINES 取（中性模式不分档）。
    """
    lines = NEUTRAL_POOLS.get(name)
    if lines:
        return list(lines)
    # AFFECTION_{TIER}_{KIND}
    n = (name or "").strip().upper()
    if n.startswith("AFFECTION_"):
        for kind in ("REACT", "POKE", "STROKE"):
            if n.endswith("_" + kind):
                return list(NEUTRAL_AFFECTION_LINES.get(kind.lower()) or [])
    return []


# 视觉工具结果卡片上方的开场白（对外别名，便于直接引用）
TOOL_RESULT_OPENERS = list(NEUTRAL_POOLS.get("TOOL_RESULT_OPENERS") or [])


REMIND_LINES = {
    "water": WATER_LINES,
    "stand": STAND_LINES,
    "eyes":  EYES_LINES,
    "todo":  TODO_LINES,
}

# 点击反馈：点「知道了」/「稍后再提醒」后的短回话（1.5 秒小气泡）
REMIND_ACK_LINES = {
    "water": ["哼，这还差不多。", "喝完了？乖……才不是夸你。",
              "总算听话一次。", "嗯，继续忙你的吧。", "我记下了，别偷懒。"],
    "stand": ["起来就好……别又坐下。", "哼，这还差不多。",
              "动一动，人都精神了吧。", "好、好孩子……才不是夸你。",
              "记得再站起来走走。"],
    "eyes":  ["眼睛舒服点了吗？", "哼，闭眼就是好的。",
              "看完远处，继续加油吧。", "这还差不多，别硬撑。",
              "……我是在担心你，别误会。"],
    "todo":  ["办完就好，我记下了。", "哼，这还差不多。",
              "嗯，做完了就歇会儿。", "总算没忘，算你厉害。",
              "好了，我不催了。"],
    "schedule": ["到点啦，办完就歇着吧。", "哼，这还差不多。",
                 "记住这个点了没？", "嗯，我继续盯着时间。",
                 "好了，我不催了。"],
}
REMIND_SNOOZE_LINES = [
    "……就十分钟哦，不许赖皮。",
    "哼，那再给你十分钟。",
    "好吧好吧，十分钟后我再来。",
    "就这一次，别得寸进尺。",
    "十分钟，我盯着呢。",
]
REMIND_ACK_HOLD = 1.5               # 短气泡停留 1.5 秒

# ===== 触摸反应 =====
PAT_LINES = [
    "头发会乱的啦……不过，就一会儿的话，可以。",
    "才不是喜欢被摸头……再摸一下也行吧。",
    "唔……手法倒是不讨厌。",
    "别、别摸太久，我会当真的！",
    "（眯眼）……哼，舒服什么的才没有。",
    "笨蛋，摸头会长不高的……大概。",
]
POKE_LINES = [
    "戳什么戳啦！脸会变形的！",
    "再戳我、我就生气了！……真的哦！",
    "气鼓鼓！你到底想干嘛呀。",
    "脸皮很薄的，笨蛋！",
    "（鼓脸）我也是有脾气的鲸鱼……哼。",
    "别、别戳了，有点痒……还有点开心。",
]
STROKE_LINES = [
    "唔……就、就让你摸一小会儿。",
    "哼，舒、舒服什么的才没有！",
    "蹭蹭……才不是主动的。",
    "再来两下……我是说随便你啦。",
    "（蹭）手法还行，勉强及格。",
    "别停……啊不是，我没说什么！",
]
DRAG_THRESHOLD = 20      # 移动超过这个像素才算“拖拽”，否则可能是抚摸
STROKE_MAX_TRAVEL = 90   # 抚摸手势的总位移上限
STROKE_REVERSALS = 2     # 来回几次算抚摸

# ===== 节日 / 生日台词（想改台词直接改这里） =====
# 节日窗口三段：ahead 提前预热几天、span 节日本身持续几天、after 过后回味几天
# 缺省 3 / 1 / 3；"只有当天值得说"的节日把 ahead/after 调小
FESTIVAL_WINDOW_DEFAULT = {"ahead": 3, "span": 1, "after": 3}
FESTIVAL_MD = {
    "元旦": {"md": "01-01", "ahead": 3, "span": 1, "after": 2},
    "情人节": {"md": "02-14", "ahead": 2, "span": 1, "after": 0},
    "国庆": {"md": "10-01", "ahead": 3, "span": 7, "after": 2},
    "圣诞": {"md": "12-25", "ahead": 3, "span": 1, "after": 2},
    "除夕": {"md": "12-31", "ahead": 1, "span": 1, "after": 0},
    "端午": {"md": "06-10", "ahead": 2, "span": 1, "after": 2},
    "七夕": {"md": "08-29", "ahead": 2, "span": 1, "after": 1},
    "万圣节": {"md": "10-31", "ahead": 3, "span": 1, "after": 1},
}
# 农历节日（春节/中秋）按年查表，想加年份照着写一行即可
LUNAR_FESTIVAL_DATES = {
    "春节": {2025: "01-29", 2026: "02-17", 2027: "02-06", 2028: "01-26", 2029: "02-13", 2030: "02-03"},
    "中秋": {2025: "10-06", 2026: "09-25", 2027: "09-15", 2028: "10-03", 2029: "09-22", 2030: "09-12"},
}
FESTIVAL_LINES = {
    "元旦": [
        "新年快乐，主人……才不是特意等零点呢。",
        "元旦啦！今年也要好好的，笨蛋。",
        "新的一年，第一句祝福……给你了。",
        "跨年成功，我还在这儿呢。",
        "元旦假期别乱跑，陪、陪我一下。",
    ],
    "春节": [
        "新年好，主人……红包我才不是在期待！",
        "过年啦，年夜饭分我一口。",
        "新的一年，鱼也要胖一点……都怪你。",
        "拜年啦，祝你万事顺意，笨蛋。",
        "春节快乐，鞭炮别吓到我啦。",
    ],
    "情人节": [
        "才、才不是在等巧克力呢！",
        "情人节……单身也没关系，我陪你。",
        "给你吐个小泡泡，情人节快乐。",
        "今天要和喜欢的人一起过哦……哼。",
        "巧克力分我一块，就一块，可以吗？",
    ],
    "中秋": [
        "月亮好圆……一起看也不是不行。",
        "中秋快乐，月饼分我一口啦。",
        "月亮好圆，像我的肚子……别说出去。",
        "中秋啦，记得抬头看看。",
        "蛋黄酥……我不是在讨要，只是问问。",
    ],
    "国庆": [
        "国庆快乐，假期好好休息，笨蛋。",
        "举国同庆，我也放假啦。",
        "出去玩记得带我……我不是黏人。",
        "七天假期，够我们玩个痛快了。",
        "国庆快乐！别加班了，听见没。",
    ],
    "圣诞": [
        "圣诞快乐……我的愿望是小鱼干，笨蛋。",
        "Merry Christmas！袜子挂好了吗？",
        "今晚有礼物吗？我、我只是随口问。",
        "下雪了吗？鲸鱼也想看看。",
        "圣诞快乐，陪你堆雪人也不是不行。",
    ],
}
BIRTHDAY_LINES = [
    "生、生日快乐！才不是特意记着的……礼物呢？",
    "生日蛋糕分我一块，就一块！",
    "祝你今天被全世界宠爱……包括我。",
    "许个愿吧，我负责吃掉蛋糕。",
    "又长大一岁啦，笨蛋。生日快乐。",
]

