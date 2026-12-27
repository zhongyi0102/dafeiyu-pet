# -*- coding: utf-8 -*-
"""mind_state.py — 人格与情绪单一运行时快照（纯 Python，零 Qt）。

把分散的 ESM 即时情绪、生活故事线常态情绪、关系阶梯与触觉亲密度
收口为一份不可变只读快照 `CompanionMindState`，消除「情绪/关系打架」，
仅输出末尾 `<runtime_context>` 的 `[mind_state]` 紧凑标签，绝不污染静态 system 前缀。
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from typing import Any, Dict, Tuple

_STAGE_ORDER: Tuple[str, ...] = ("stranger", "familiar", "tacit", "close_partner", "soulmate")
_STAGE_TITLES: Dict[str, str] = {
    "stranger": "初识",
    "familiar": "熟络",
    "tacit": "默契",
    "close_partner": "贴心伙伴",
    "soulmate": "灵魂知己",
}
_BLENDED_CN: Dict[str, str] = {
    "warm": "温暖",
    "warm_playful": "温暖俏皮",
    "playful": "俏皮",
    "rainy": "雨天静谧",
    "calm": "平静",
    "steady": "平稳",
    "down": "低落",
}
_VALID_PERSISTENT = ("warm", "playful", "rainy", "calm", "steady")
_VALID_TACTILE = ("guarded", "warming", "close")
_TACTILE_CN: Dict[str, str] = {
    "guarded": "初识嘴硬期",
    "warming": "渐熟升温期",
    "close": "亲近默契期",
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _esm_dims(esm_state: Any) -> Dict[str, float]:
    """从 dict / 状态对象提取 ESM 四维，缺失用基线补齐。"""
    base = {"valence": 0.20, "arousal": 0.40, "affection": 0.50, "fatigue": 0.15}
    if esm_state is None:
        return base
    src = esm_state
    if not isinstance(src, dict):
        raw = getattr(src, "state", None)
        src = raw if isinstance(raw, dict) else {}
    for k in base:
        if k in src:
            base[k] = _safe_float(src[k], base[k])
    return base


def _instant_from_esm(esm_state: Any) -> Tuple[str, str, str, float]:
    """按 esm_state.py 相同阈值算出 (instant_mood, energy, fatigue, affection)。"""
    dims = _esm_dims(esm_state)
    v, a, aff, fat = dims["valence"], dims["arousal"], dims["affection"], dims["fatigue"]
    instant = "warm" if v >= 0.35 else ("down" if v <= -0.2 else "steady")
    energy = "lively" if a >= 0.65 else ("quiet" if a <= 0.25 else "calm")
    fatigue = "high" if fat >= 0.65 else ("low" if fat <= 0.3 else "mid")
    return instant, energy, fatigue, aff


def _blend_mood(instant: str, persistent: str) -> str:
    """情绪融合：低落优先共情，温暖优先，稳态才采纳常态生活线。"""
    pers = persistent if persistent in _VALID_PERSISTENT else ""
    if instant == "down":
        return "down"
    if instant == "warm":
        return "warm_playful" if pers == "playful" else "warm"
    if pers and pers != "steady":
        return pers
    return "steady"


def _tactile_dims(tactile_snapshot: Any) -> Tuple[str, float]:
    src = tactile_snapshot if isinstance(tactile_snapshot, dict) else {}
    score = max(0.0, min(100.0, _safe_float(src.get("affinity_score"), 0.0)))
    stage = str(src.get("stage") or "").strip().lower()
    if stage not in _VALID_TACTILE:
        stage = "close" if score >= 50.0 else ("warming" if score >= 15.0 else "guarded")
    return stage, score


def _reconcile_intimacy(
    rel: Dict[str, Any], tactile_stage: str, tactile_score: float
) -> Tuple[str, str, float, str, str, str]:
    """融合关系 5 阶与触觉 3 档，返回 (stage, title, affection, address, boundary, anniversary)。"""
    stage = str(rel.get("stage_id") or "stranger").strip().lower()
    if stage not in _STAGE_ORDER:
        stage = "stranger"
    title = str(rel.get("stage_title") or _STAGE_TITLES.get(stage, "初识"))
    address = str(rel.get("preferred_address") or "你/主人")
    boundary = str(rel.get("care_boundary") or "温和礼貌、不越界")
    anniversary = str(rel.get("anniversary_hint") or "")
    affection = _safe_float(rel.get("affection"), 0.0)
    if stage == "stranger" and tactile_stage == "close" and tactile_score >= 50.0:
        stage, title = "familiar", _STAGE_TITLES["familiar"]
        if not rel.get("care_boundary"):
            boundary = "轻松自然、偶尔撒娇打趣，记得你的小喜好"
    return stage, title, affection, address, boundary, anniversary


def _tone_guidance(blended: str, fatigue: str, intimacy_stage: str) -> str:
    """结合情绪、疲惫与亲密阶段产出单一清晰语气指引（短句）。"""
    if blended == "down":
        mood_tone = "先共情安抚，语气放软，别急着讲道理或抖机灵"
    elif blended in ("warm", "warm_playful"):
        mood_tone = "语气温暖亲近，可带一点轻快打趣"
    elif blended == "playful":
        mood_tone = "语气轻松俏皮，可以接梗逗趣"
    elif blended == "rainy":
        mood_tone = "语气安静柔和，像陪人听雨"
    elif blended == "calm":
        mood_tone = "语气平和舒缓，不抢话"
    else:
        mood_tone = "语气自然平稳，像熟人闲聊"
    if fatigue == "high":
        mood_tone += "，回复短一点、别太用力"
    if intimacy_stage == "stranger":
        mood_tone += "；保持分寸不越界"
    elif intimacy_stage in ("tacit", "close_partner", "soulmate"):
        mood_tone += "；可按熟稔默契自然亲近"
    return mood_tone


@dataclass(frozen=True)
class CompanionMindState:
    instant_mood: str = "steady"
    persistent_mood: str = "steady"
    blended_mood: str = "steady"
    energy: str = "calm"
    fatigue: str = "low"
    intimacy_stage: str = "stranger"
    intimacy_title: str = "初识"
    tactile_stage: str = "guarded"
    tactile_score: float = 0.0
    affection_score: float = 0.0
    preferred_address: str = "你/主人"
    care_boundary: str = "温和礼貌、不越界"
    anniversary_hint: str = ""
    life_arc_title: str = ""
    tone_guidance: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def format_runtime_tag(self, max_chars: int = 160) -> str:
        """单行紧凑标签 `[mind_state] ...`，严格截断到 <= max_chars 字。"""
        limit = max(16, int(max_chars))
        mood_cn = _BLENDED_CN.get(self.blended_mood, self.blended_mood or "平稳")
        tactile_cn = _TACTILE_CN.get(self.tactile_stage, "")
        tactile_part = f"{self.tactile_stage}({tactile_cn})" if tactile_cn else self.tactile_stage
        core = (
            f"[mind_state] 心情={mood_cn}(即时={self.instant_mood}/常态={self.persistent_mood})"
            f" | 活力={self.energy} | 亲密={self.intimacy_title}"
            f" | 触觉={tactile_part}"
            f" | 称呼={self.preferred_address} | 尺度={self.care_boundary}"
        )
        extras = []
        if self.anniversary_hint:
            extras.append(f"彩蛋={self.anniversary_hint}")
        if self.life_arc_title:
            extras.append(f"近况={self.life_arc_title}")
        tag = core
        for extra in extras:
            cand = f"{tag} | {extra}"
            if len(cand) <= limit:
                tag = cand
        return tag[:limit]


def reconcile_mind_state(
    *,
    esm_state: Any = None,
    relationship_view: Any = None,
    tactile_snapshot: Any = None,
    life_arc_mood: str = "",
    life_arc_title: str = "",
) -> CompanionMindState:
    """纯确定性仲裁：融合即时情绪/生活线/关系阶梯/触觉亲密，无磁盘 IO。"""
    instant, energy, fatigue, esm_aff = _instant_from_esm(esm_state)
    persistent = str(life_arc_mood or "").strip().lower()
    if persistent not in _VALID_PERSISTENT:
        persistent = "steady"
    blended = _blend_mood(instant, persistent)
    tactile_stage, tactile_score = _tactile_dims(tactile_snapshot)
    rel = relationship_view if isinstance(relationship_view, dict) else {}
    stage, title, affection, address, boundary, anniversary = _reconcile_intimacy(
        rel, tactile_stage, tactile_score
    )
    tone = _tone_guidance(blended, fatigue, stage)
    if "affection" in rel:
        try:
            rel_aff = float(rel.get("affection"))
        except (TypeError, ValueError):
            rel_aff = None
        if rel_aff is not None:
            affection_score = max(0.0, min(100.0, rel_aff))
        else:
            affection_score = round(max(0.0, min(1.0, esm_aff)) * 100.0, 2)
    else:
        affection_score = round(max(0.0, min(1.0, esm_aff)) * 100.0, 2)
    return CompanionMindState(
        instant_mood=instant,
        persistent_mood=persistent,
        blended_mood=blended,
        energy=energy,
        fatigue=fatigue,
        intimacy_stage=stage,
        intimacy_title=title,
        tactile_stage=tactile_stage,
        tactile_score=tactile_score,
        affection_score=affection_score,
        preferred_address=address,
        care_boundary=boundary,
        anniversary_hint=anniversary,
        life_arc_title=str(life_arc_title or "").strip(),
        tone_guidance=tone,
    )


def _load_json_dict(path: str) -> Dict[str, Any]:
    try:
        if not path or not os.path.isfile(path):
            return {}
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_life_arc_mood(app_dir: str) -> Tuple[str, str]:
    """只读 <app_dir>/memory/life_arc.json，取最近条目或 current_arc 的 (mood, title)。"""
    if not app_dir:
        return "", ""
    data = _load_json_dict(os.path.join(app_dir, "memory", "life_arc.json"))
    if not data:
        return "", ""
    entries = data.get("entries")
    if isinstance(entries, list):
        for raw in reversed(entries):
            if isinstance(raw, dict):
                mood = str(raw.get("mood") or "").strip()
                title = str(raw.get("title") or "").strip()
                if mood or title:
                    return mood, title
    arc = data.get("current_arc")
    if isinstance(arc, dict):
        return str(arc.get("mood") or "").strip(), str(arc.get("title") or "").strip()
    return "", ""


def _read_relationship_view(app_dir: str, relationship_view: Any) -> Dict[str, Any]:
    if isinstance(relationship_view, dict):
        return relationship_view
    try:
        from petcore.memory.relationship_stage import RelationshipStageEngine
        return RelationshipStageEngine(app_dir).get_state() or {}
    except Exception:
        return {}


def build_companion_mind_state(
    app_dir: str,
    *,
    esm_state: Any = None,
    relationship_view: Any = None,
    tactile_snapshot: Any = None,
) -> CompanionMindState:
    """只读汇总 ESM / 关系阶梯 / 触觉亲密 / 生活故事线，返回冻结快照。"""
    esm = esm_state
    if esm is None and app_dir:
        esm = _load_json_dict(os.path.join(app_dir, "memory", "esm_state.json"))
    rel = _read_relationship_view(app_dir, relationship_view)
    tactile = tactile_snapshot
    if not isinstance(tactile, dict) and app_dir:
        tactile = _load_json_dict(os.path.join(app_dir, "data", "memory", "tactile_affinity.json"))
    life_mood, life_title = read_life_arc_mood(app_dir)
    return reconcile_mind_state(
        esm_state=esm,
        relationship_view=rel,
        tactile_snapshot=tactile,
        life_arc_mood=life_mood,
        life_arc_title=life_title,
    )
