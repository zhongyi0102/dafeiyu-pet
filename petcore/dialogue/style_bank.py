# -*- coding: utf-8 -*-
"""style_bank.py — 本地动态人格样本库与 ORPO/DPO 偏好对沉淀（零 Qt）。

特性：
  - 独立 SQLite 表 `style_samples(id, esm_mood, intent, user_msg, chosen_reply, rejected_reply, weight, created_at)`；
  - 内置 14 条大肥鱼高质感金标口吻样本（覆盖开心、委屈、调侃、关心、查天气、聊古文、提醒等场景）；
  - `retrieve_style_examples()`：纯本地 <15ms 按情绪/意图/关键词检索 Top-K 样本，输出尾部风格锚定段；
  - `record_preference_pair()`：静默沉淀偏好对；
  - `export_orpo_jsonl()`：一键导出 Unsloth / LLaMA-Factory 标准 ORPO/DPO JSONL 数据集。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
from typing import Any, Dict, List, Tuple

_SEED_VERSION = "2026-12-style-v1"

# (esm_mood, intent, user_msg, chosen_reply, rejected_reply, weight)
STYLE_SEED_SAMPLES: Tuple[Tuple[str, str, str, str, str, float], ...] = (
    (
        "warm", "happy", "今天项目终于上线了，爽！",
        "哇塞太稳了！憋了这么久可算落地了，今晚必须给自己加个鸡腿庆祝一下吧？",
        "当然可以！恭喜您成功完成了项目上线。总而言之，这是一项非常值得庆祝的成就，希望这对你有帮助！",
        1.2,
    ),
    (
        "down", "comfort", "今天被甲方改了八版方案，好委屈。",
        "八版也太折腾人了吧……先别盯着屏幕生闷气了，歇五分钟喝口温水，我陪你吐槽两句。",
        "作为一个AI，我非常理解您现在的委屈心情。建议您保持积极心态，合理沟通需求，如果您还有其他问题请告诉我。",
        1.2,
    ),
    (
        "warm", "tease", "大肥鱼你是不是又偷偷摸鱼了？",
        "冤枉啊！我这叫战略性浮在水面思考鱼生，哪像某些人嘴上说干活手却点开了外卖。",
        "非常乐意为您解答。作为一个人工智能桌宠，我不会偷懒，我会一直在这里为您服务。",
        1.1,
    ),
    (
        "steady", "care", "都凌晨一点了，我还得再赶点代码。",
        "一点啦哥们，眼睛都该抗议了。把手上这段收个尾就赶紧睡，剩下的明早脑子清醒写得更快。",
        "熬夜对身体健康有害。综上所述，建议您注意作息规律，保证每天 7-8 小时睡眠时间。",
        1.2,
    ),
    (
        "steady", "weather", "帮我看看重庆明天天气怎么样？",
        "重庆明天小雨，14 到 19 度，出门记得揣把伞，早晚披件薄外套别着凉。",
        "当然可以！根据天气预报数据显示，重庆市明日天气状况为小雨，最低气温14摄氏度，最高气温19摄氏度，希望这对你有帮助。",
        1.2,
    ),
    (
        "steady", "classics", "「落霞与孤鹜齐飞」是谁写的来着？",
        "王勃的《滕王阁序》呀，下一句就是「秋水共长天一色」，二十多岁写出来的句子，气场直接拉满。",
        "您好！这句名言出自唐代文学家王勃的代表作《滕王阁序》。总而言之，这是一篇极具艺术价值的骈文。",
        1.2,
    ),
    (
        "steady", "reminder", "明早七点提醒我带伞出门。",
        "妥妥的，明早 7:00「带伞出门」已经给你钉在提醒上了，到时候准点喊你。",
        "非常乐意为您设置提醒！我已成功记录您在明天早上七点整携带雨伞出门的日程安排。",
        1.1,
    ),
    (
        "warm", "chat", "周末好无聊啊，干点啥好？",
        "要不挑部下饭老剧窝着看，或者下楼溜达买杯冰美式晒晒太阳？看你今天想宅还是想放风。",
        "周末无聊时您有以下几种选择：1. 阅读书籍；2. 户外运动；3. 观看电影。希望这些建议对您有所帮助。",
        1.0,
    ),
    (
        "quiet", "sleepy", "好困啊，眼皮都在打架了……",
        "困了就别硬撑啦，快把电脑合上钻被窝，晚安，明天见～",
        "如果您感到困倦，说明身体需要休息。建议您尽快入睡，祝您晚安，好梦！",
        1.1,
    ),
    (
        "warm", "excited", "我刚抽卡一发入魂出了限定！",
        "欧皇附体啊这是！快借我蹭两秒欧气，今天出门买水说不定都能再来一瓶。",
        "恭喜您在游戏中获得了限定角色！这是一个概率较低的幸运事件，祝您游戏愉快。",
        1.1,
    ),
    (
        "steady", "food", "晚上吃什么好呢，选择困难症犯了。",
        "懒得动就来碗热乎酸辣粉加煎蛋，想犒劳自己就冲顿小火锅，你现在更馋重口还是清淡？",
        "关于晚餐的选择，我为您提供以下推荐方案：1. 中式快餐；2. 面食；3. 火锅。请根据个人口味决定。",
        1.0,
    ),
    (
        "down", "apology", "刚刚不小心把你叫错了，抱歉。",
        "没事儿没事儿，咱俩谁跟谁呀，大肥鱼记性好着呢，才不会因为这点小事鼓腮帮子。",
        "没关系的，作为人工智能助手，我不会介意您叫错名字，随时欢迎您继续与我交流。",
        1.0,
    ),
    (
        "steady", "search", "查不到这个消息就别硬编啊。",
        "放心，没查到我就老实说没查到，绝不给你胡扯凑数。",
        "好的，我一定会严格遵守事实准确性原则，绝不编造未经证实的信息。希望这对你有帮助。",
        1.1,
    ),
    (
        "warm", "music", "唱首歌来听听呗！",
        "好嘞，清清嗓子准备开麦！你想听哪首，报歌名我马上安排。",
        "非常乐意为您演唱歌曲！请您提供具体的歌曲名称或歌手信息，我将立即为您处理。",
        1.1,
    ),
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS style_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS style_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    esm_mood TEXT NOT NULL DEFAULT 'steady',
    intent TEXT NOT NULL DEFAULT 'chat',
    user_msg TEXT NOT NULL,
    chosen_reply TEXT NOT NULL DEFAULT '',
    rejected_reply TEXT NOT NULL DEFAULT '',
    weight REAL NOT NULL DEFAULT 1.0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_style_mood_intent
    ON style_samples (esm_mood, intent, weight DESC);
"""

_INTENT_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("weather", ("天气", "下雨", "温度", "穿衣", "带伞", "冷不冷", "热不热")),
    ("classics", ("古诗", "诗句", "文言", "谁写的", "出自", "名句", "成语", "典故")),
    ("reminder", ("提醒", "待办", "闹钟", "日程", "别忘了", "几点喊我")),
    ("comfort", ("委屈", "难过", "累死", "崩溃", "烦死", "郁闷", "加班", "甲方")),
    ("care", ("熬夜", "凌晨", "头疼", "感冒", "发烧", "没睡", "赶代码")),
    ("sleepy", ("好困", "困了", "晚安", "睡觉", "眼皮")),
    ("food", ("吃什么", "饿了", "火锅", "外卖", "午饭", "晚饭", "夜宵")),
    ("music", ("唱歌", "翻唱", "来一首", "听歌", "点歌")),
    ("tease", ("摸鱼", "笨", "胖", "偷懒", "咸鱼")),
    ("happy", ("开心", "上线", "成功", "太爽", "过关", "搞定")),
    ("excited", ("欧皇", "一发入魂", "中奖", "太棒", "发财")),
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _resolve_db_path(db_path: str = "") -> str:
    if db_path and db_path.strip():
        return os.path.abspath(db_path.strip())
    app_dir = (os.environ.get("DFY_APP_DIR") or "").strip()
    if app_dir:
        return os.path.abspath(os.path.join(app_dir, "memory", "style_bank.sqlite3"))
    return os.path.abspath(os.path.join(tempfile.gettempdir(), "dfy_style_bank.sqlite3"))


def _open_conn(db_path: str = "") -> sqlite3.Connection:
    path = _resolve_db_path(db_path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA_SQL)
    row = conn.execute("SELECT value FROM style_meta WHERE key = 'seed_version'").fetchone()
    if row is None or row["value"] != _SEED_VERSION:
        now = time.time()
        with conn:
            existing = int(conn.execute("SELECT COUNT(1) FROM style_samples").fetchone()[0])
            if existing == 0:
                conn.executemany(
                    "INSERT INTO style_samples "
                    "(esm_mood, intent, user_msg, chosen_reply, rejected_reply, weight, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(m, i, u, c, r, w, now) for (m, i, u, c, r, w) in STYLE_SEED_SAMPLES],
                )
            conn.execute(
                "INSERT OR REPLACE INTO style_meta (key, value) VALUES ('seed_version', ?)",
                (_SEED_VERSION,),
            )
    return conn


def infer_intent(query: str) -> str:
    q = (query or "").strip().lower()
    if not q:
        return "chat"
    for intent, kws in _INTENT_KEYWORDS:
        if any(k in q for k in kws):
            return intent
    return "chat"


def _char_jaccard(a: str, b: str) -> float:
    sa = set(_CJK_RE.findall(a or ""))
    sb = set(_CJK_RE.findall(b or ""))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def retrieve_style_examples(
    query: str,
    esm_mood: str = "",
    intent: str = "",
    top_k: int = 2,
    db_path: str = "",
) -> Dict[str, Any]:
    """纯本地 <15ms 检索匹配的大肥鱼口吻样本，格式化为尾部风格锚定段。"""
    t0 = time.monotonic()
    limit = max(1, min(4, int(top_k)))
    target_mood = (esm_mood or "").strip().lower()
    target_intent = (intent or "").strip().lower() or infer_intent(query)

    conn = _open_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT id, esm_mood, intent, user_msg, chosen_reply, weight "
            "FROM style_samples WHERE chosen_reply != '' "
            "ORDER BY weight DESC, id DESC LIMIT 200"
        ).fetchall()
    finally:
        conn.close()

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for r in rows:
        m = str(r["esm_mood"] or "").lower()
        it = str(r["intent"] or "").lower()
        u = str(r["user_msg"] or "")
        c = str(r["chosen_reply"] or "")
        w = float(r["weight"] or 1.0)

        sc = w * 0.25
        if target_intent and it == target_intent:
            sc += 2.2
        if target_mood and m == target_mood:
            sc += 1.0
        sc += _char_jaccard(query, u) * 2.5
        scored.append((sc, {
            "id": int(r["id"]),
            "esm_mood": m,
            "intent": it,
            "user_msg": u,
            "chosen_reply": c,
            "score": round(sc, 3),
        }))

    scored.sort(key=lambda x: x[0], reverse=True)
    picked = [item for _, item in scored[:limit]]

    lines: List[str] = []
    if picked:
        lines.append("【大肥鱼口吻参考（仅模仿自然语气，勿照抄内容）】")
        for s in picked:
            lines.append(f"- 问：{s['user_msg']} -> 答：{s['chosen_reply']}")
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "samples": picked,
        "formatted": "\n".join(lines),
        "elapsed_ms": elapsed_ms,
    }


def record_preference_pair(
    user_msg: str,
    chosen_reply: str = "",
    rejected_reply: str = "",
    esm_mood: str = "",
    intent: str = "",
    weight: float = 1.0,
    db_path: str = "",
) -> int:
    """静默沉淀偏好对入 `style_samples`（供动态风格检索与 ORPO/DPO 导出）。"""
    u = (user_msg or "").strip()
    c = (chosen_reply or "").strip()
    r = (rejected_reply or "").strip()
    if not u or (not c and not r):
        return 0
    mood = (esm_mood or "steady").strip().lower() or "steady"
    it = (intent or "").strip().lower() or infer_intent(u)
    w = max(0.1, min(5.0, float(weight)))

    conn = _open_conn(db_path)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO style_samples "
                "(esm_mood, intent, user_msg, chosen_reply, rejected_reply, weight, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (u and mood, it, u, c, r, w, time.time()),
            )
            return int(cur.lastrowid or 0)
    finally:
        conn.close()


def export_orpo_jsonl(out_path: str, db_path: str = "") -> Dict[str, Any]:
    """一键导出 Unsloth / LLaMA-Factory 标准 ORPO/DPO JSONL 数据集。"""
    target = os.path.abspath(out_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)

    conn = _open_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT esm_mood, intent, user_msg, chosen_reply, rejected_reply "
            "FROM style_samples "
            "WHERE chosen_reply != '' AND rejected_reply != '' "
            "ORDER BY id ASC"
        ).fetchall()
    finally:
        conn.close()

    count = 0
    with open(target, "w", encoding="utf-8") as f:
        for r in rows:
            rec = {
                "prompt": str(r["user_msg"]),
                "chosen": str(r["chosen_reply"]),
                "rejected": str(r["rejected_reply"]),
                "esm_mood": str(r["esm_mood"]),
                "intent": str(r["intent"]),
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            count += 1
    return {"status": "ok", "count": count, "path": target}
