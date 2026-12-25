# -*- coding: utf-8 -*-
"""runtime_hooks.py — 纯 Python 零 Qt 统一对话运行时钩子门面。

供 `petcore/chat/` 在 prompt_builder / stream_handler 中各用 1-2 行代码直接接入：
  1. `build_turn_runtime_context(app_dir, session_id, user_query, extra_context="")`：
     <15ms 快速汇总 ① 双时间线有效事实 ② ESM 情绪标签 ③ 话题脉络锚点 ④ Style Bank 2 条动态样本，
     拼装成紧凑 `<runtime_context>` 尾段（绝不污染静态 `system` 前缀，零异常传播）。
  2. `on_turn_completed_async(app_dir, session_id, user_text, assistant_text, ...)`：
     0ms 阻塞主线程，异步喂给 `AsyncFactExtractor`、更新 `ESMStateMachine` 与 `TopicSpineTracker`，
     并静默沉淀高质量 `style_bank` 偏好对。
"""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Sequence

from petcore.dialogue.context_builder import build_runtime_context
from petcore.dialogue.esm_state import ESMStateMachine
from petcore.dialogue.style_bank import record_preference_pair, retrieve_style_examples
from petcore.dialogue.style_router import detect_ai_slop, route_style_hint
from petcore.dialogue.topic_spine import TopicSpineTracker
from petcore.memory.fact_extractor import AsyncFactExtractor
from petcore.memory.fact_ledger import FactLedger
from petcore.memory.recall_router import RecallRouter
from petcore.memory.relationship_stage import RelationshipStageEngine
from petcore.vision.event_timeline import VisualEventTimeline

_MOOD_RE = re.compile(r"mood=([a-z]+)")


def _env_flag(name: str, default: bool = True) -> bool:
    raw = str(os.environ.get(name, "1" if default else "0")).strip().lower()
    return raw not in ("0", "false", "off", "no")


@dataclass
class _AppRuntimeBundle:
    app_dir: str
    ledger: FactLedger
    recall_router: RecallRouter
    extractor: AsyncFactExtractor
    esm: ESMStateMachine
    topic_spine: TopicSpineTracker
    style_db_path: str
    relationship: RelationshipStageEngine
    visual_timeline: VisualEventTimeline


_BUNDLE_LOCK = threading.Lock()
_BUNDLES: Dict[str, _AppRuntimeBundle] = {}


def _get_bundle(app_dir: str) -> _AppRuntimeBundle:
    key = os.path.abspath(app_dir) if app_dir else os.path.abspath(".")
    with _BUNDLE_LOCK:
        bundle = _BUNDLES.get(key)
        if bundle is not None:
            return bundle
        mem_dir = os.path.join(key, "memory")
        os.makedirs(mem_dir, exist_ok=True)
        ledger = FactLedger(os.path.join(mem_dir, "facts_ledger.sqlite3"))
        recall_router = RecallRouter(ledger)
        extractor = AsyncFactExtractor(ledger, debounce_sec=0.35, batch_turns=3)
        esm = ESMStateMachine(os.path.join(mem_dir, "esm_state.json"))
        spine = TopicSpineTracker()
        style_db = os.path.join(mem_dir, "style_bank.sqlite3")
        relationship = RelationshipStageEngine(key)
        visual_timeline = VisualEventTimeline(key)
        bundle = _AppRuntimeBundle(
            app_dir=key,
            ledger=ledger,
            recall_router=recall_router,
            extractor=extractor,
            esm=esm,
            topic_spine=spine,
            style_db_path=style_db,
            relationship=relationship,
            visual_timeline=visual_timeline,
        )
        _BUNDLES[key] = bundle
        return bundle


def get_runtime_relationship_engine(app_dir: str) -> RelationshipStageEngine:
    """获取当前 app_dir 绑定的关系阶梯引擎（纯 Python，零 Qt）。"""
    return _get_bundle(app_dir).relationship


def get_runtime_visual_timeline(app_dir: str) -> VisualEventTimeline:
    """获取当前 app_dir 绑定的轻视觉时间线（纯 Python，零 Qt）。"""
    return _get_bundle(app_dir).visual_timeline


def flush_runtime_hooks(app_dir: str = "") -> int:
    """同步刷出异步事实抽取队列并落盘 ESM 状态（供测试或退出收尾调用）。"""
    flushed = 0
    with _BUNDLE_LOCK:
        targets = (
            [_BUNDLES[os.path.abspath(app_dir)]]
            if app_dir and os.path.abspath(app_dir) in _BUNDLES
            else list(_BUNDLES.values())
        )
    for b in targets:
        try:
            flushed += int(b.extractor.flush())
        except Exception:
            pass
        try:
            b.esm.flush_now()
        except Exception:
            pass
    return flushed


def reset_runtime_hooks(app_dir: str = "") -> None:
    """关闭并清理缓存的运行时组件（供隔离单测或切换目录使用）。"""
    with _BUNDLE_LOCK:
        if app_dir:
            key = os.path.abspath(app_dir)
            b = _BUNDLES.pop(key, None)
            targets = [b] if b is not None else []
        else:
            targets = list(_BUNDLES.values())
            _BUNDLES.clear()
    for b in targets:
        try:
            b.extractor.close()
        except Exception:
            pass
        try:
            b.ledger.close()
        except Exception:
            pass


def _extract_mood_from_tag(esm_tag: str) -> str:
    m = _MOOD_RE.search(esm_tag or "")
    return m.group(1) if m else "steady"


def _collect_companion_tags(
    b: _AppRuntimeBundle,
    *,
    privacy_blocked: bool | None = None,
) -> tuple[str, str]:
    partner_stage_tag = ""
    visual_context = ""
    if _env_flag("DFY_PARTNER_STAGE_HOOK", True):
        try:
            partner_stage_tag = b.relationship.format_runtime_tag()
        except Exception:
            partner_stage_tag = ""
    if _env_flag("DFY_VISUAL_TIMELINE_HOOK", True):
        try:
            from petcore.vision.privacy_guard import is_privacy_blocked_now
            blocked = is_privacy_blocked_now() if privacy_blocked is None else bool(privacy_blocked)
            if not blocked:
                visual_context = b.visual_timeline.format_recent_context(minutes=30, limit=4)
        except Exception:
            visual_context = ""
    return partner_stage_tag, visual_context


def _safe_intent_hint(user_query: str) -> str:
    try:
        from petcore.dialogue.turn_intent import build_intent_hint
        return build_intent_hint(user_query)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("build_intent_hint failed: %s", exc)
        return ""


def build_turn_runtime_context(
    app_dir: str,
    session_id: str,
    user_query: str,
    extra_context: str = "",
    *,
    mode: str = "text",
    privacy_blocked: bool | None = None,
) -> Dict[str, Any]:
    """<15ms 汇总有效事实、ESM 标签、话题脉络与动态口吻样本，生成 `<runtime_context>`。"""
    t0 = time.monotonic()
    empty = {
        "runtime_context": "",
        "facts_text": "",
        "esm_tag": "",
        "topic_spine": "",
        "style_hint": "",
        "partner_stage_tag": "",
        "visual_context": "",
        "intent_hint": "",
        "elapsed_ms": 0.0,
    }
    if not _env_flag("DFY_RUNTIME_HOOKS", True):
        return empty

    facts_text = ""
    esm_tag = ""
    topic_spine = ""
    style_hint = ""
    partner_stage_tag = ""
    visual_context = ""
    intent_hint = _safe_intent_hint(user_query)
    try:
        b = _get_bundle(app_dir)
        # 1) 双时间线有效事实（<5ms 只读 valid_until IS NULL）
        try:
            facts_text = b.recall_router.build_runtime_facts_block(user_query, limit=16)
        except Exception:
            facts_text = ""

        # 2) ESM 1 行情绪标签
        if _env_flag("DFY_ESM_ENABLED", True):
            try:
                esm_tag = b.esm.format_runtime_tag()
            except Exception:
                esm_tag = ""

        # 3) 话题脉络锚点
        if _env_flag("DFY_TOPIC_SPINE", True):
            try:
                topic_spine = b.topic_spine.format_spine_hint(session_id)
            except Exception:
                topic_spine = ""

        # 4) Style Bank 动态口吻样本（2 条）
        style_parts = [route_style_hint(mode=mode, esm_tag=esm_tag)]
        if _env_flag("DFY_STYLE_BANK", True):
            try:
                mood = _extract_mood_from_tag(esm_tag)
                sb = retrieve_style_examples(
                    user_query, esm_mood=mood, top_k=2, db_path=b.style_db_path,
                )
                if sb.get("formatted"):
                    style_parts.append(str(sb["formatted"]))
            except Exception:
                pass
        style_hint = "\n".join(p for p in style_parts if p).strip()

        # 5) 关系阶段、懂你上下文、真实生活快照与轻视觉时间线（仅尾段注入，不污染静态 system 前缀）
        partner_stage_tag, visual_context = _collect_companion_tags(
            b, privacy_blocked=privacy_blocked,
        )
        know_me_ctx = _collect_know_me_ctx(b.app_dir, user_query, _extract_mood_from_tag(esm_tag))
        life_ctx = _collect_life_ctx(b.app_dir)
        living_ctx = _collect_daily_living_ctx(b.app_dir, user_query)
        habits_ctx = _collect_habits_ctx(b.app_dir)
        persona_style_ctx = _collect_persona_style_ctx(b.app_dir)
        env_parts = [p.strip() for p in (partner_stage_tag, know_me_ctx, life_ctx, living_ctx, habits_ctx, persona_style_ctx, visual_context, topic_spine, extra_context) if p and p.strip()]
        runtime_ctx = build_runtime_context(
            env_text="\n\n".join(env_parts),
            facts_text=facts_text,
            esm_tag=esm_tag,
            style_hint=style_hint,
            intent_hint=intent_hint,
        )
    except Exception:
        runtime_ctx = ""

    return {
        "runtime_context": runtime_ctx,
        "facts_text": facts_text,
        "esm_tag": esm_tag,
        "topic_spine": topic_spine,
        "style_hint": style_hint,
        "partner_stage_tag": partner_stage_tag,
        "visual_context": visual_context,
        "intent_hint": intent_hint,
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
    }


def _collect_know_me_ctx(app_dir: str, user_query: str, mood: str) -> str:
    if not _env_flag("DFY_KNOW_ME_HOOK", True):
        return ""
    try:
        from petcore.memory.know_me_bridge import build_know_me_context
        return build_know_me_context(app_dir, user_query, mood=mood) or ""
    except Exception:
        return ""


def _collect_life_ctx(app_dir: str) -> str:
    if not _env_flag("DFY_LIVING_LIFE_HOOK", True):
        return ""
    try:
        from petcore.life.life_scheduler import build_life_runtime_context
        return build_life_runtime_context(app_dir) or ""
    except Exception:
        return ""


def _collect_daily_living_ctx(app_dir: str, user_query: str) -> str:
    if not _env_flag("DFY_DAILY_LIVING_HOOK", True) or not app_dir:
        return ""
    try:
        from petcore.life.daily_living import build_living_context
        return build_living_context(app_dir, user_query=user_query, max_chars=360) or ""
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("daily_living_ctx skipped: %s", exc)
        return ""


def _collect_habits_ctx(app_dir: str) -> str:
    if not _env_flag("DFY_HABITS_HOOK", True) or not app_dir:
        return ""
    try:
        from petcore.memory.habits_ledger import HabitsLedger
        mem_dir = os.path.join(app_dir, "data", "memory")
        return HabitsLedger(mem_dir).format_runtime_block(max_chars=420) or ""
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("habits_ctx skipped: %s", exc)
        return ""


def _collect_persona_style_ctx(app_dir: str) -> str:
    if not _env_flag("DFY_PERSONA_STYLE_HOOK", True):
        return ""
    try:
        from petcore.dialogue.text_polish import build_style_guard_prompt
        evolution_ctx = ""
        if app_dir:
            try:
                from petcore.memory.persona_evolution import PersonaEvolutionStore
                evolution_ctx = PersonaEvolutionStore(app_dir).format_runtime_context(limit=6) or ""
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("persona_evolution_ctx skipped: %s", exc)
        return build_style_guard_prompt(evolution_ctx=evolution_ctx) or ""
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("persona_style_ctx skipped: %s", exc)
        return ""


def _record_habit_feedback_bg(app_dir: str, user_text: str) -> None:
    if not _env_flag("DFY_HABITS_HOOK", True) or not app_dir or not user_text:
        return
    try:
        from petcore.memory.habits_ledger import HabitsLedger, detect_habit_feedback
        hit = detect_habit_feedback(user_text)
        mem_dir = os.path.join(app_dir, "data", "memory")
        if hit:
            rule, confident = hit
            HabitsLedger(mem_dir).propose_habit(rule, source="chat", confident=confident)
        from petcore.memory.idea_catcher import IdeaCatcher, detect_idea_capture
        idea_hit = detect_idea_capture(user_text)
        if idea_hit:
            cat, content = idea_hit
            IdeaCatcher(mem_dir).add_idea(content, category=cat)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("habit feedback skipped: %s", exc)


def _record_style_bg(
    db_path: str,
    user_text: str,
    assistant_text: str,
    rejected_reply: str,
    esm_mood: str,
) -> None:
    try:
        record_preference_pair(
            user_msg=user_text,
            chosen_reply=assistant_text,
            rejected_reply=rejected_reply,
            esm_mood=esm_mood,
            db_path=db_path,
        )
    except Exception:
        pass


def _record_field_rhythm_bg(app_dir: str, user_text: str, assistant_text: str) -> None:
    try:
        from petcore.dialogue.topic_rescuer import _is_short_reply, detect_awkward_silence
        from petcore.memory.field_feedback import FieldFeedbackStore

        check = detect_awkward_silence(
            [
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": assistant_text},
            ]
        )
        is_awkward = bool(check.get("needed")) or (
            bool(user_text) and _is_short_reply(user_text) and len(assistant_text.strip()) <= 8
        )
        FieldFeedbackStore(app_dir).record_chat_rhythm(
            user_text,
            assistant_text,
            is_awkward=is_awkward,
            turn_depth=1,
        )
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("field rhythm record skipped: %s", exc)


def on_turn_completed_async(
    app_dir: str,
    session_id: str,
    user_text: str,
    assistant_text: str,
    *,
    tool_names: Sequence[str] = (),
    user_sentiment: float = 0.0,
    rejected_reply: str = "",
) -> None:
    """对话结束后 0ms 阻塞主线程：异步事实抽取、更新 ESM 与话题脉络、沉淀风格对。"""
    if not _env_flag("DFY_RUNTIME_HOOKS", True):
        return
    u = (user_text or "").strip()
    a = (assistant_text or "").strip()
    if not u and not a:
        return
    try:
        b = _get_bundle(app_dir)
        # 1) 内存态更新话题脉络（微秒级）
        if _env_flag("DFY_TOPIC_SPINE", True):
            try:
                b.topic_spine.update_from_turn(session_id, u, a, tool_names=tool_names)
            except Exception:
                pass

        # 2) 内存态更新 ESM（内部自动异步落盘）
        mood = "steady"
        if _env_flag("DFY_ESM_ENABLED", True):
            try:
                sent = max(-1.0, min(1.0, float(user_sentiment)))
                b.esm.update(
                    valence=0.2 + 0.6 * sent,
                    arousal=0.45 + 0.25 * abs(sent),
                    affection=0.55 + (0.15 if sent >= 0 else 0.0),
                )
                mood = _extract_mood_from_tag(b.esm.format_runtime_tag())
            except Exception:
                pass

        # 3) 零阻塞入队双时间线事实抽取 + 共同回忆/关怀线索 + 习惯反馈沉淀
        try:
            b.extractor.enqueue_turn(u, a)
        except Exception:
            pass
        if u and _env_flag("DFY_HABITS_HOOK", True):
            try:
                threading.Thread(
                    target=_record_habit_feedback_bg,
                    args=(b.app_dir, u),
                    daemon=True,
                ).start()
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("habit thread skipped: %s", exc)
        if _env_flag("DFY_KNOW_ME_HOOK", True):
            try:
                from petcore.memory.know_me_bridge import record_know_me_turn
                threading.Thread(
                    target=record_know_me_turn, args=(b.app_dir, u, a),
                    daemon=True, name="dfy-knowme-bg",
                ).start()
            except Exception:
                pass

        # 4) 后台静默沉淀风格样本（显式反馈或高质量无 AI 味回复）
        if _env_flag("DFY_STYLE_BANK", True) and u and (
            rejected_reply.strip() or (6 <= len(a) <= 120 and not detect_ai_slop(a))
        ):
            th = threading.Thread(
                target=_record_style_bg,
                args=(b.style_db_path, u, a, rejected_reply.strip(), mood),
                daemon=True,
            )
            th.start()

        # 5) 后台静默记录实战对话节奏遥测（冷场率统计）
        if _env_flag("DFY_FIELD_FEEDBACK", True):
            try:
                threading.Thread(
                    target=_record_field_rhythm_bg,
                    args=(b.app_dir, u, a),
                    daemon=True,
                    name="dfy-field-rhythm-bg",
                ).start()
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("field rhythm thread skipped: %s", exc)
    except Exception:
        pass
