# -*- coding: utf-8 -*-
"""natural_memory_ops.py — 自然语言记忆闭环与成长日志速查（Wave 9 阶段 3，纯 Python 零 Qt）。

让用户在普通聊天中无需记斜杠命令，即可随口触发 3 类高置信度记忆动作：
1. 封时光胶囊（写入 `<app_dir>/data/memory/time_capsules.json`，兼容 `ritual_prompts` / `chip_actions`）；
2. 记下个人偏好/变化（直写 `HabitsLedger` + `user_portrait`）；
3. 屏蔽不想聊的话题（写入 `HabitsLedger` 避雷规则）。

同时为「大肥鱼成长日志」会话提供 3 条零负担速查指令：
- `查看人设` / `人设总览`
- `查看画像` / `我记住的你`
- `立即体检` / `马上体检`
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
import tempfile
import time
import uuid
from typing import Any

from petcore.memory.habits_ledger import HabitsLedger

LOG = logging.getLogger(__name__)

MAX_INPUT_LEN = 180
DEFAULT_CAPSULE_DAYS = 7

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "***"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.]{6,}", re.IGNORECASE), "***"),
    (re.compile(r"(?<![0-9])1[3-9]\d{9}(?![0-9])"), "***"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***"),
)

_CAPSULE_RE = re.compile(
    r"^(?:请|帮我|给我)?(?:封存?|封一个|封个|写一个|写个|埋一个|埋个|存一个|存个)"
    r"\s*(?:一个|个)?\s*(?:时光胶囊|胶囊)\s*[:：,，、\s]+(.+)$"
)

_MUTE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:以后|今后|往后|从现在起)?\s*(?:请|帮我)?\s*(?:别再|不要再)"
        r"\s*(?:提|提起|聊|谈|说)(?:起)?\s*([^，。！？?!\r\n]{2,36})[。！!~～]*$"
    ),
    re.compile(
        r"^(?:以后|今后|往后|从现在起)\s*(?:请|帮我)?\s*(?:别|不要)"
        r"\s*(?:提|提起|聊|谈|说)(?:起)?\s*([^，。！？?!\r\n]{2,36})[。！!~～]*$"
    ),
    re.compile(
        r"^(?:请|帮我)?屏蔽(?:掉|一下)?(?:话题)?\s*[:：\s]*([^，。！？?!\r\n]{2,36})[。！!~～]*$"
    ),
)

_PREF_RE = re.compile(
    r"^(?:请|帮我|给我)?(?:记一下|记住|记下来|记一笔|记个偏好)\s*[:：,，\s]*(.+)$"
)

_CN_NUMS: dict[str, int] = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_GENERIC_MUTE_WORDS = frozenset({"这个", "那个", "它", "什么", "这事", "那事", "事情", "话题", "了"})
_TAIL_MUTE_STRIP_RE = re.compile(r"(?:这个话题|那个话题|的话题|话题|这件事|的事|了|吧|啦|啊|呀|哦)+$")
_QUESTION_END_RE = re.compile(r"[?？]\s*$|(?:吗|嘛|么)\s*[。！!~～]*$")

_STAGE_LABELS: dict[str, str] = {
    "guarded": "初识嘴硬期 (guarded)",
    "warming": "渐熟升温期 (warming)",
    "close": "亲近默契期 (close)",
}

_CMD_VIEW_PERSONA = frozenset({"查看人设", "人设总览", "看看人设", "当前人设"})
_CMD_VIEW_PORTRAIT = frozenset({"查看画像", "我记住的你", "看看画像", "用户画像"})
_CMD_RUN_CHECKUP = frozenset({"立即体检", "马上体检", "开始体检", "自我体检"})


def _sanitize_text(text: Any, max_len: int = 160) -> str:
    """脱敏密钥/Token/手机号/邮箱并规整空白。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = raw
    for pat, repl in _REDACT_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def _atomic_write_json(path: str, data: Any) -> bool:
    """原子写回 JSON 文件，防止半写损坏。"""
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".natmem_", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception as exc:
        LOG.debug("[natural_memory_ops] 原子写入 %s 失败: %s", path, exc)
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as rm_exc:
                LOG.debug("[natural_memory_ops] 清理临时文件失败: %s", rm_exc)
        return False


def _parse_capsule_days(body: str) -> int:
    """从胶囊正文解析到期天数（默认 7 天，范围 1..365）。"""
    m = re.search(r"(\d{1,3})\s*天(?:后|之后|以后)", body)
    if m:
        return max(1, min(365, int(m.group(1))))
    m = re.search(r"([一二两三四五六七八九十])\s*天(?:后|之后|以后)", body)
    if m:
        return max(1, min(365, _CN_NUMS.get(m.group(1), DEFAULT_CAPSULE_DAYS)))
    m = re.search(r"(\d{1,2})\s*个?月(?:后|之后|以后)", body)
    if m:
        return max(1, min(365, int(m.group(1)) * 30))
    if re.search(r"明天", body):
        return 1
    if re.search(r"后天", body):
        return 2
    if re.search(r"(?:两周后|2周后|半个月后|半月后)", body):
        return 14
    if re.search(r"(?:下周|下星期|一周后|1周后|一星期后)", body):
        return 7
    if re.search(r"(?:下个月|下月|一个月后|1个月后|一月后)", body):
        return 30
    if re.search(r"半年后", body):
        return 180
    if re.search(r"(?:明年|一年后|1年后)", body):
        return 365
    return DEFAULT_CAPSULE_DAYS


def detect_natural_memory_op(text: str) -> dict[str, Any] | None:
    """高置信度识别自然语言记忆动作（封时光胶囊 / 屏蔽话题 / 记下个人偏好）。

    严格防误触发：跳过过长文本、疑问句及模糊闲聊。
    """
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > MAX_INPUT_LEN or _QUESTION_END_RE.search(raw):
        return None

    m_cap = _CAPSULE_RE.match(raw)
    if m_cap:
        body = _sanitize_text(m_cap.group(1).strip("：:,，。 "), max_len=160)
        if len(body) >= 2:
            return {
                "op": "seal_capsule",
                "content": body,
                "days": _parse_capsule_days(body),
            }
        return None

    for pat in _MUTE_PATTERNS:
        m_mute = pat.match(raw)
        if not m_mute:
            continue
        topic = _TAIL_MUTE_STRIP_RE.sub("", m_mute.group(1).strip()).strip("「」『』\"' ")
        topic = _sanitize_text(topic, max_len=36)
        if len(topic) >= 2 and topic not in _GENERIC_MUTE_WORDS:
            return {"op": "mute_topic", "muted_topic": topic}
        return None

    m_pref = _PREF_RE.match(raw)
    if m_pref:
        pref = _sanitize_text(m_pref.group(1).strip("：:,，。 "), max_len=120)
        if len(pref) >= 3 and not _QUESTION_END_RE.search(pref):
            return {"op": "save_preference", "preference": pref}
    return None


def _capsule_json_path(app_dir: str) -> str:
    return os.path.join(os.path.abspath(app_dir), "data", "memory", "time_capsules.json")


def _load_capsules_container(path: str) -> tuple[Any, list[dict[str, Any]]]:
    """加载 time_capsules.json，兼容 list 或 dict(items/capsules) 两种容器格式。"""
    if not os.path.isfile(path):
        items: list[dict[str, Any]] = []
        return items, items
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if isinstance(data, list):
            clean_list = [x for x in data if isinstance(x, dict)]
            return clean_list, clean_list
        if isinstance(data, dict):
            key = "items" if isinstance(data.get("items"), list) else "capsules"
            existing = data.get(key)
            clean_list = [x for x in existing if isinstance(x, dict)] if isinstance(existing, list) else []
            data[key] = clean_list
            return data, clean_list
    except Exception as exc:
        LOG.debug("[natural_memory_ops] 读取时光胶囊文件失败(%s): %s", path, exc)
    fallback: list[dict[str, Any]] = []
    return fallback, fallback


def _count_unopened_capsules(app_dir: str) -> int:
    path = _capsule_json_path(app_dir)
    if not os.path.isfile(path):
        return 0
    _container, items = _load_capsules_container(path)
    return sum(
        1
        for item in items
        if not (item.get("opened") or item.get("unsealed") or item.get("read_flag"))
    )


def _sync_portrait_observation(app_dir: str, text: str) -> None:
    try:
        from petcore.memory.user_portrait import observe_portrait

        observe_portrait(app_dir, [{"dim": "likes_dislikes", "text": text[:60]}], force=True)
    except Exception as exc:
        LOG.debug("[natural_memory_ops] 同步 user_portrait 失败: %s", exc)


def execute_natural_memory_op(
    app_dir: str,
    text: str,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """检测并执行自然语言记忆动作，命中返回 handled=True 与活人确认短句。"""
    hit = detect_natural_memory_op(text)
    if not hit:
        return {"handled": False}

    ts = float(now) if now is not None else time.time()
    root = os.path.abspath(app_dir)
    mem_dir = os.path.join(root, "data", "memory")
    op = str(hit["op"])

    if op == "seal_capsule":
        content = str(hit["content"])
        days = int(hit.get("days") or DEFAULT_CAPSULE_DAYS)
        due_at = ts + days * 86400.0
        title = content[:18] + ("…" if len(content) > 18 else "")
        record: dict[str, Any] = {
            "id": f"cap_{uuid.uuid4().hex[:10]}",
            "title": title,
            "content": content,
            "created_at": ts,
            "due_at": due_at,
            "opened": False,
        }
        json_path = _capsule_json_path(root)
        container, items = _load_capsules_container(json_path)
        items.append(record)
        if not _atomic_write_json(json_path, container):
            return {"handled": False}
        due_date = _dt.datetime.fromtimestamp(due_at).strftime("%Y-%m-%d")
        reply = f"好嘞，时光胶囊已经帮你封好啦（{days} 天后，{due_date} 到期拆封）：「{content}」"
        return {"handled": True, "op": op, "reply": reply, "record": record}

    if op == "save_preference":
        pref = str(hit["preference"])
        res = HabitsLedger(mem_dir).propose_habit(
            pref,
            source="user_explicit",
            confident=True,
            category="preference",
            now=ts,
        )
        if not res.get("ok"):
            if res.get("reason") == "core_persona_protected":
                return {
                    "handled": True,
                    "op": op,
                    "reply": "这条碰到底层人设红线啦，我还是乖乖做原来的大肥鱼吧。",
                    "record": None,
                }
            return {"handled": False}
        _sync_portrait_observation(root, pref)
        reply = f"记进小本本啦：「{pref}」，后面聊天我会自然留意着。"
        return {"handled": True, "op": op, "reply": reply, "record": res.get("habit")}

    if op == "mute_topic":
        topic = str(hit["muted_topic"])
        rule = f"避免主动提起「{topic}」"
        res = HabitsLedger(mem_dir).propose_habit(
            rule,
            source="user_explicit",
            confident=True,
            category="muted_topic",
            now=ts,
        )
        if not res.get("ok"):
            return {"handled": False}
        _sync_portrait_observation(root, f"不想聊{topic}")
        reply = f"收到，以后不主动提「{topic}」了，主动搭话和聊天都会避开这个雷区。"
        return {"handled": True, "op": op, "reply": reply, "record": res.get("habit")}

    return {"handled": False}


def _handle_view_persona(root: str) -> dict[str, Any]:
    from petcore.memory.persona_evolution import CATEGORY_LABELS, PersonaEvolutionStore

    traits = PersonaEvolutionStore(root).list_active(limit=20)
    if not traits:
        reply = "当前还没有自生长出的活性人设特质，等咱多聊几天，夜间复盘会自动沉淀。"
    else:
        lines = [f"当前生效的自生长人设（共 {len(traits)} 条）："]
        for idx, item in enumerate(traits, start=1):
            label = CATEGORY_LABELS.get(str(item.get("category") or ""), "小习惯")
            lines.append(f"{idx}. [{label}] {item.get('trait', '')}")
        lines.append("回复「撤回人设 序号」可随时删掉对应条目。")
        reply = "\n".join(lines)
    return {"handled": True, "command": "view_persona", "reply": reply, "data": {"traits": traits}}


def _handle_view_portrait(root: str, ts: float) -> dict[str, Any]:
    mem_dir = os.path.join(root, "data", "memory")
    habits = HabitsLedger(mem_dir).get_active_habits(now=ts)
    unopened = _count_unopened_capsules(root)

    affinity_snap: dict[str, Any] = {"stage": "guarded", "affinity_score": 0.0, "pat_count": 0, "poke_count": 0}
    try:
        from petcore.pet.tactile_feedback import TactileAffinityStore

        affinity_snap = TactileAffinityStore(root).snapshot()
    except Exception as exc:
        LOG.debug("[natural_memory_ops] 读取亲密互动阶段失败: %s", exc)

    stage = str(affinity_snap.get("stage") or "guarded")
    stage_label = _STAGE_LABELS.get(stage, stage)
    score = float(affinity_snap.get("affinity_score") or 0.0)
    pat_cnt = int(affinity_snap.get("pat_count") or 0)
    poke_cnt = int(affinity_snap.get("poke_count") or 0)

    lines = [
        "【我记住的你 · 当前画像速览】",
        f"- 亲密互动阶段：{stage_label}（亲密值 {score:.1f}，摸头 {pat_cnt} 次 / 戳脸 {poke_cnt} 次）",
        f"- 近期未拆时光胶囊：{unopened} 个",
    ]
    if habits:
        lines.append(f"- 当前活跃习惯（共 {len(habits)} 条）：")
        for item in habits[:8]:
            lines.append(f"  · {item.get('rule', '')}")
    else:
        lines.append("- 当前活跃习惯：暂无")

    return {
        "handled": True,
        "command": "view_portrait",
        "reply": "\n".join(lines),
        "data": {
            "habits": habits,
            "affinity": affinity_snap,
            "unopened_capsules": unopened,
        },
    }


def _handle_run_checkup(root: str, ts: float) -> dict[str, Any]:
    from petcore.memory.self_checkup import run_self_checkup

    res = run_self_checkup(root, now=ts, post_to_journal=False)
    reply = str(res.get("markdown") or "").strip() or "本次体检已完成，暂无明显异常项。"
    return {"handled": True, "command": "run_checkup", "reply": reply, "data": res}


def handle_growth_journal_command(
    app_dir: str,
    text: str,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """仅用于「大肥鱼成长日志」会话的 3 条零负担速查指令。"""
    if not isinstance(text, str):
        return {"handled": False}
    cmd = re.sub(r"[\s，。！？?!~～、]+", "", text.strip())
    if not cmd:
        return {"handled": False}

    root = os.path.abspath(app_dir)
    ts = float(now) if now is not None else time.time()

    if cmd in _CMD_VIEW_PERSONA:
        return _handle_view_persona(root)
    if cmd in _CMD_VIEW_PORTRAIT:
        return _handle_view_portrait(root, ts)
    if cmd in _CMD_RUN_CHECKUP:
        return _handle_run_checkup(root, ts)
    return {"handled": False}


__all__ = [
    "detect_natural_memory_op",
    "execute_natural_memory_op",
    "handle_growth_journal_command",
]
