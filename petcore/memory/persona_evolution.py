# -*- coding: utf-8 -*-
"""persona_evolution.py — 大肥鱼自主丰富人设引擎（纯 Python，零 Qt）。

职责：
1. `PersonaEvolutionStore`: 持久化 `<app_dir>/data/memory/persona_evolution.json`，
   支持原子写、脱敏、防 AI 套话、归一化去重、24 条活性上限与按序号/ID 撤回；
2. `evolve_persona_from_episodes`: 纯规则 + 频次信号提炼（不调 LLM），从近期互动中
   提炼 0–2 条自然成长特质并落盘；
3. `parse_revoke_persona_command`: 解析成长日志中的撤回指令（如 `撤回人设 1,3`）；
4. `format_evolution_journal_notice`: 生成简洁的「人设成长报备」Markdown。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from petcore.dialogue.text_polish import clean_pet_text, has_ai_cliche, redact_sensitive

LOG = logging.getLogger(__name__)

MAX_ACTIVE_TRAITS = 24
VALID_CATEGORIES = frozenset({"habit", "preference", "quirk", "memory_echo"})
CATEGORY_LABELS: dict[str, str] = {
    "habit": "小习惯",
    "preference": "偏爱",
    "quirk": "小别扭",
    "memory_echo": "共同记忆",
}

_NORM_RE = re.compile(r"[\s，。！？、；：,.!?;:'\"“”‘’（）()\[\]【】《》~～\-]+")
_REVOKE_CMD_RE = re.compile(
    r"(?:撤回|删除|删掉|删)\s*人设\s*[:：]?\s*([#A-Za-z0-9_,\s，、]+)"
)
_REVOKE_TOKEN_RE = re.compile(r"#?([A-Za-z0-9_]+)")

# 轻度人设微调指令：仅识别明确的「以后/今后…」「你可以更…一点」口吻类请求
_TWEAK_FORBIDDEN_RE = re.compile(
    r"(设定|指令|提示词|prompt|系统提示|忽略|忘掉|忘记|扮演|身份|底线|越狱|重置|清除|覆盖|人格)",
    re.I,
)
_TWEAK_CALL_RE = re.compile(
    r"^(?:以后|今后|往后|从今往后|之后)[，,\s]*(?:就|都|可以|直接)?\s*(?:喊|叫)我\s*"
    r"([^\s，。！？,.!?]{1,8})"
)
_TWEAK_STYLE_PREFIX_RE = re.compile(
    r"^(?:以后|今后|往后|从今往后|之后)[，,\s]*(?:说话|讲话|回复|聊天|语气|口吻)?\s*(?P<body>.+)$"
)
_TWEAK_CAN_RE = re.compile(
    r"^你(?:以后)?(?:可以|能|能不能|要)?\s*(?P<body>(?:再|更|多|别太|别)?[^\s，。！？,.!?]{1,12}?一点)[吧呀啊哦]?$"
)
_TWEAK_CALL_TAIL_RE = re.compile(r"(吧|呀|啊|哦|啦|呢|就行|就好|好吗|可以吗)+$")
_TWEAK_STYLE_CUE_RE = re.compile(
    r"(少用|别用|别太|别老|别总|别这么|别那么|说话|讲话|回复|语气|口吻|直接|简短|简洁|"
    r"啰嗦|傲娇|温柔|直球|活泼|冷淡|可爱|黏人|凶|皮|开朗|元气|话痨|安静|正经|幽默|客气)"
)
_TWEAK_LEAD_RE = re.compile(r"^(?:说话|讲话|回复|聊天|语气|口吻)\s*")


def _clean_tweak_body(body: str) -> str:
    cleaned = re.sub(r"[\s，。！？,.!?;；:：]+", "", str(body or ""))
    cleaned = _TWEAK_LEAD_RE.sub("", cleaned)
    return cleaned.strip("，。！？,.!?吧呀啊哦啦")


def parse_persona_tweak_command(text: str) -> str | None:
    """解析聊天中的轻度人设/口吻微调指令，返回规范化 trait 描述或 None。

    只匹配明确、短小的语气/口癖/称呼微调；普通闲聊与修改核心身份/底线一律忽略。
    """
    raw = str(text or "").strip()
    if not raw or len(raw) > 40:
        return None
    if _TWEAK_FORBIDDEN_RE.search(raw):
        return None

    call = _TWEAK_CALL_RE.match(raw)
    if call:
        name = _TWEAK_CALL_TAIL_RE.sub("", call.group(1).strip())
        if name and name not in ("什么", "干嘛", "谁"):
            return f"称呼偏好：喊我{name}"[:40]

    style_body = ""
    prefix = _TWEAK_STYLE_PREFIX_RE.match(raw)
    if prefix:
        cand = prefix.group("body").strip()
        if _TWEAK_STYLE_CUE_RE.search(cand):
            style_body = cand
    if not style_body:
        can = _TWEAK_CAN_RE.match(raw)
        if can:
            cand = can.group("body").strip()
            if _TWEAK_STYLE_CUE_RE.search(cand):
                style_body = cand
    if not style_body:
        return None
    body = _clean_tweak_body(style_body)
    if not body:
        return None
    return f"说话微调：{body}"[:40]

_EVOLUTION_RULES: tuple[dict[str, Any], ...] = (
    {
        "category": "memory_echo",
        "trait": "最近老跟主人一起深夜听歌，嘴上嫌太晚其实有点享受",
        "primary": ("深夜", "半夜", "凌晨", "熬夜", "太晚"),
        "secondary": ("听歌", "抒情", "歌单", "单曲循环", "音乐", "戴耳机"),
        "min_primary": 1,
        "min_secondary": 1,
        "evidence_label": "多次在深夜一起听歌",
    },
    {
        "category": "preference",
        "trait": "听到顺耳的歌会偷偷记在心里，隔天还想再放一遍",
        "primary": ("听歌", "歌单", "翻唱", "练歌", "旋律", "循环"),
        "secondary": (),
        "min_primary": 2,
        "min_secondary": 0,
        "evidence_label": "近期高频聊到听歌与歌单",
    },
    {
        "category": "quirk",
        "trait": "看主人熬夜赶工时嘴上催着去睡，其实会安安静静多陪一会儿",
        "primary": ("熬夜", "加班", "赶工", "通宵", "改bug", "写代码", "赶方案"),
        "secondary": (),
        "min_primary": 2,
        "min_secondary": 0,
        "evidence_label": "多次陪主人加班或熬夜赶工",
    },
    {
        "category": "preference",
        "trait": "下雨降温的时候特别爱窝在窗边发呆，顺便听听外面的动静",
        "primary": ("下雨", "小雨", "大雨", "暴雨", "降温", "冷风", "下雪", "细雨"),
        "secondary": (),
        "min_primary": 2,
        "min_secondary": 0,
        "evidence_label": "近期多次在雨雪或降温天互动",
    },
    {
        "category": "habit",
        "trait": "一到饭点或聊起吃的就藏不住嘴馋，总想顺便打听主人吃了啥",
        "primary": ("奶茶", "咖啡", "小面", "火锅", "夜宵", "红糖", "甜品", "晚饭", "午饭"),
        "secondary": (),
        "min_primary": 2,
        "min_secondary": 0,
        "evidence_label": "近期多次一起聊吃喝与宵夜",
    },
    {
        "category": "quirk",
        "trait": "嘴上念叨着别偷懒，其实最支持主人累了就光明正大歇两分钟",
        "primary": ("摸鱼", "发呆", "歇会儿", "累了", "好困", "犯困", "躺平"),
        "secondary": (),
        "min_primary": 2,
        "min_secondary": 0,
        "evidence_label": "近期多次一起偷闲发呆",
    },
)


def _now_str(now: float | None = None) -> str:
    dt = datetime.fromtimestamp(now) if now is not None else datetime.now()
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _norm_key(text: str) -> str:
    return _NORM_RE.sub("", str(text or "")).lower()


def _make_trait_id(norm_text: str, created_at: str) -> str:
    digest = hashlib.sha256(f"{norm_text}:{created_at}".encode("utf-8")).hexdigest()[:8]
    return f"pe_{digest}"


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".pe_", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        tmp_path = ""
    except Exception as exc:
        LOG.debug("[persona_evolution] 写入失败 (%s): %s", path, exc)
        raise
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception as exc:
                LOG.debug("[persona_evolution] 清理临时文件失败 (%s): %s", tmp_path, exc)


class PersonaEvolutionStore:
    """管理 `<app_dir>/data/memory/persona_evolution.json` 中的自主人设特质。"""

    MAX_ACTIVE = MAX_ACTIVE_TRAITS

    def __init__(self, app_dir: str) -> None:
        self.app_dir = os.path.abspath(app_dir)
        self.path = os.path.join(self.app_dir, "data", "memory", "persona_evolution.json")

    def _default_state(self) -> dict[str, Any]:
        return {"version": 1, "updated_at": "", "traits": []}

    def _load(self) -> dict[str, Any]:
        if not os.path.isfile(self.path):
            return self._default_state()
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return self._default_state()
            traits = data.get("traits")
            return {
                "version": int(data.get("version") or 1),
                "updated_at": str(data.get("updated_at") or ""),
                "traits": [dict(t) for t in traits if isinstance(t, dict)] if isinstance(traits, list) else [],
            }
        except Exception as exc:
            LOG.debug("[persona_evolution] 读取失败，已降级为空状态 (%s): %s", self.path, exc)
            return self._default_state()

    def _save(self, state: dict[str, Any], *, now: float | None = None) -> None:
        state["updated_at"] = _now_str(now)
        _atomic_write_json(self.path, state)

    def _evict_overflow(self, traits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        active_indices = [i for i, t in enumerate(traits) if t.get("status") == "active"]
        if len(active_indices) <= self.MAX_ACTIVE:
            return traits
        overflow = len(active_indices) - self.MAX_ACTIVE
        ranked = sorted(
            active_indices,
            key=lambda idx: (
                int(traits[idx].get("mentions") or 1),
                str(traits[idx].get("created_at") or ""),
                idx,
            ),
        )
        drop_set = set(ranked[:overflow])
        return [t for i, t in enumerate(traits) if i not in drop_set]

    def add_trait(
        self,
        trait: str,
        *,
        category: str = "preference",
        evidence: str = "",
        source: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        """新增或合并一条自主成长特质（自动脱敏、防 AI 套话、归一化去重、上限淘汰）。"""
        cleaned_trait = clean_pet_text(redact_sensitive(str(trait or "")), max_chars=80)
        if not cleaned_trait:
            raise ValueError("trait must be non-empty")
        cliches = has_ai_cliche(cleaned_trait)
        if cliches:
            raise ValueError(f"trait contains AI cliche: {', '.join(cliches)}")

        cat = str(category or "preference").strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "preference"
        cleaned_ev = clean_pet_text(redact_sensitive(str(evidence or "")), max_chars=100)
        src = str(source or "evolution").strip()[:40] or "evolution"
        key = _norm_key(cleaned_trait)
        ts_str = _now_str(now)

        state = self._load()
        traits: list[dict[str, Any]] = list(state["traits"])
        for item in traits:
            if item.get("status") == "active" and _norm_key(str(item.get("trait") or "")) == key:
                item["mentions"] = int(item.get("mentions") or 1) + 1
                if cleaned_ev:
                    item["evidence"] = cleaned_ev
                if source:
                    item["source"] = src
                item["updated_at"] = ts_str
                state["traits"] = traits
                self._save(state, now=now)
                return dict(item)

        entry: dict[str, Any] = {
            "id": _make_trait_id(key, ts_str),
            "category": cat,
            "trait": cleaned_trait,
            "evidence": cleaned_ev,
            "source": src,
            "mentions": 1,
            "created_at": ts_str,
            "status": "active",
        }
        traits.append(entry)
        state["traits"] = self._evict_overflow(traits)
        self._save(state, now=now)
        return dict(entry)

    def list_active(self, limit: int = 12) -> list[dict[str, Any]]:
        """返回活性特质列表（最新在前）。"""
        if limit <= 0:
            return []
        state = self._load()
        active = [dict(t) for t in state["traits"] if t.get("status") == "active"]
        active.reverse()
        return active[:limit]

    def has_known_trait(self, trait: str) -> bool:
        """检查归一化文本是否已存在（含已撤回，避免自动演化重复复发）。"""
        key = _norm_key(trait)
        if not key:
            return False
        state = self._load()
        return any(_norm_key(str(t.get("trait") or "")) == key for t in state["traits"])

    def revoke_by_ref(self, ref: str, *, now: float | None = None) -> dict[str, Any] | None:
        """按 1-based 序号（对应 list_active 顺序）或 id 撤回特质，设为 revoked。"""
        token = str(ref or "").strip().lstrip("#")
        if not token:
            return None
        state = self._load()
        traits: list[dict[str, Any]] = list(state["traits"])
        active_indices = [i for i, t in enumerate(traits) if t.get("status") == "active"]
        active_indices.reverse()

        target_idx: int | None = None
        if token.isdigit():
            pos = int(token) - 1
            if 0 <= pos < len(active_indices):
                target_idx = active_indices[pos]
        else:
            for idx in active_indices:
                if str(traits[idx].get("id") or "") == token:
                    target_idx = idx
                    break

        if target_idx is None:
            return None
        traits[target_idx]["status"] = "revoked"
        traits[target_idx]["revoked_at"] = _now_str(now)
        state["traits"] = traits
        self._save(state, now=now)
        return dict(traits[target_idx])

    def format_runtime_context(self, limit: int = 6) -> str:
        """生成可拼入动态上下文的「大肥鱼近期长出的小习惯与偏爱」短块。"""
        items = self.list_active(limit=limit)
        if not items:
            return ""
        lines = ["大肥鱼近期长出的小习惯与偏爱："]
        for item in items:
            label = CATEGORY_LABELS.get(str(item.get("category") or ""), "小习惯")
            lines.append(f"- [{label}] {item.get('trait', '')}")
        return "\n".join(lines)


def _extract_episode_texts(
    episodes: Sequence[Mapping[str, Any] | str] | None,
    daily_living_summary: str,
) -> list[str]:
    texts: list[str] = []
    for ep in episodes or ():
        if isinstance(ep, Mapping):
            raw = str(ep.get("text") or ep.get("content") or ep.get("summary") or "").strip()
        else:
            raw = str(ep or "").strip()
        if raw:
            texts.append(raw)
    summary = str(daily_living_summary or "").strip()
    if summary:
        texts.append(summary)
    return texts


def _count_keyword_hits(texts: Sequence[str], keywords: Sequence[str]) -> int:
    if not keywords:
        return 0
    hits = 0
    for text in texts:
        low = text.lower()
        if any(kw.lower() in low for kw in keywords):
            hits += 1
    return hits


def evolve_persona_from_episodes(
    app_dir: str,
    episodes: Sequence[Mapping[str, Any] | str] | None,
    *,
    daily_living_summary: str = "",
    now: float | None = None,
) -> list[dict[str, Any]]:
    """基于纯规则 + 频次信号从近期互动提炼 0–2 条自然成长特质并写入存储。"""
    texts = _extract_episode_texts(episodes, daily_living_summary)
    if not texts:
        return []

    store = PersonaEvolutionStore(app_dir)
    added: list[dict[str, Any]] = []
    for rule in _EVOLUTION_RULES:
        if len(added) >= 2:
            break
        p_hits = _count_keyword_hits(texts, rule["primary"])
        s_hits = _count_keyword_hits(texts, rule["secondary"])
        if p_hits < int(rule["min_primary"]) or s_hits < int(rule["min_secondary"]):
            continue
        trait_text = str(rule["trait"])
        if store.has_known_trait(trait_text):
            continue
        try:
            item = store.add_trait(
                trait_text,
                category=str(rule["category"]),
                evidence=str(rule["evidence_label"]),
                now=now,
            )
            added.append(item)
        except Exception as exc:
            LOG.debug("[persona_evolution] 写入演化特质跳过: %s", exc)
    return added


def parse_revoke_persona_command(text: str) -> list[str]:
    """解析成长日志中的人设撤回指令，返回去重后的序号/ID 列表。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    match = _REVOKE_CMD_RE.search(raw)
    if not match:
        return []
    refs: list[str] = []
    seen: set[str] = set()
    for tok in _REVOKE_TOKEN_RE.findall(match.group(1)):
        if tok and tok not in seen:
            seen.add(tok)
            refs.append(tok)
    return refs


def format_evolution_journal_notice(
    new_traits: Sequence[Mapping[str, Any]],
    *,
    date_str: str = "",
) -> str:
    """生成简洁的「人设成长报备」Markdown 文本。"""
    items = [t for t in (new_traits or ()) if isinstance(t, Mapping) and t.get("trait")]
    if not items:
        return ""
    header = f"### 人设成长报备（{date_str}）" if date_str else "### 人设成长报备"
    lines = [header, "", "最近相处里，我悄悄长出了这几条新细节："]
    for idx, item in enumerate(items, start=1):
        label = CATEGORY_LABELS.get(str(item.get("category") or ""), "小习惯")
        tid = str(item.get("id") or "")
        suffix = f"（`{tid}`）" if tid else ""
        lines.append(f"{idx}. [{label}] {item.get('trait', '')}{suffix}")
    lines.append("")
    lines.append("如果不喜欢哪条，回复「撤回人设 序号」可随时删掉。")
    return "\n".join(lines)


__all__ = [
    "CATEGORY_LABELS",
    "MAX_ACTIVE_TRAITS",
    "PersonaEvolutionStore",
    "VALID_CATEGORIES",
    "evolve_persona_from_episodes",
    "format_evolution_journal_notice",
    "parse_persona_tweak_command",
    "parse_revoke_persona_command",
]
