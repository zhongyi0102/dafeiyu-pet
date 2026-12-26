# -*- coding: utf-8 -*-
"""growth_reply.py — 成长日志会话内回复序号触发开发任务卡导出（本地零 LLM 闭环）。"""

from __future__ import annotations

import logging
import os
from typing import Any

LOG = logging.getLogger(__name__)


def _resolve_app_dir(win: Any) -> str:
    rt = getattr(win, "_chat_runtime", None)
    if isinstance(rt, dict) and rt.get("APP_DIR"):
        return str(rt["APP_DIR"])
    pet_rt = getattr(getattr(win, "pet", None), "_app_runtime", None)
    if isinstance(pet_rt, dict) and pet_rt.get("APP_DIR"):
        return str(pet_rt["APP_DIR"])
    chat_path = rt.get("CHAT_PATH") if isinstance(rt, dict) else None
    if chat_path:
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(chat_path))))
    from petcore.consts import APP_DIR
    return str(APP_DIR)


def maybe_handle_growth_selection_reply(win: Any, text: str) -> bool:
    """仅当当前会话为「大肥鱼成长日志」且文本命中勾选序号时，本地导出开发任务卡。

    命中返回 True（不发 LLM 请求）；否则返回 False，不影响普通对话。
    """
    try:
        cur = win._current_session() if hasattr(win, "_current_session") else None
        if not isinstance(cur, dict):
            return False
        from petcore.memory.growth_journal import GROWTH_SESSION_ID, GROWTH_SESSION_TITLE
        if cur.get("title") != GROWTH_SESSION_TITLE and cur.get("id") != GROWTH_SESSION_ID:
            return False

        from petcore.memory.self_checkup import (
            apply_checkup_selections_and_export,
            parse_selection_reply,
        )
        if not parse_selection_reply(text):
            return False

        app_dir = _resolve_app_dir(win)
        res = apply_checkup_selections_and_export(app_dir, reply_text=text)
        lines = [str(res.get("summary") or "已处理勾选请求")]
        cards = res.get("exported_cards") or []
        if cards:
            lines.append("导出路径：")
            for card_path in cards:
                lines.append(f"- {card_path}")
        reply = "\n".join(lines)

        sid = cur.get("id")
        if sid and hasattr(win, "append_external_to_session"):
            win.append_external_to_session(sid, "assistant", reply)
        elif hasattr(win, "append_external"):
            win.append_external("assistant", reply)
        if hasattr(win, "_finish_busy"):
            win._finish_busy()
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] 成长日志勾选导出异常: %s", exc)
        return False


def _extract_recent_context(win: Any, cur: dict[str, Any] | None, current_text: str) -> list[dict[str, str]]:
    """提取当前会话最近 2 轮（最多 4 条）脱敏消息，自动剔除刚落盘的吐槽消息自身。"""
    raw_msgs: list[Any] = []
    if isinstance(cur, dict) and isinstance(cur.get("messages"), list):
        raw_msgs = list(cur["messages"])
    elif isinstance(getattr(win, "messages", None), list):
        raw_msgs = list(win.messages)
    if not raw_msgs:
        return []

    stripped_cur = (current_text or "").strip()
    if raw_msgs and isinstance(raw_msgs[-1], dict):
        last_role = str(raw_msgs[-1].get("role") or "").strip().lower()
        last_text = str(raw_msgs[-1].get("content") or raw_msgs[-1].get("text") or "").strip()
        if last_role == "user" and last_text == stripped_cur:
            raw_msgs = raw_msgs[:-1]

    from petcore.memory.field_feedback import redact_text

    result: list[dict[str, str]] = []
    for item in raw_msgs[-4:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user").strip().lower()
        content = redact_text(item.get("content") or item.get("text") or "", max_len=140)
        if content:
            result.append({"role": role, "content": content})
    return result


def maybe_handle_explicit_complaint(win: Any, text: str) -> bool:
    """任意会话命中一键轻吐槽（/吐槽、记个槽点：、槽点：）时本地记录并拦截 LLM 请求。"""
    try:
        from petcore.memory.field_feedback import FieldFeedbackStore, detect_explicit_complaint

        note = detect_explicit_complaint(text)
        if not note:
            return False

        cur = win._current_session() if hasattr(win, "_current_session") else None
        cur_dict = cur if isinstance(cur, dict) else None
        recent_context = _extract_recent_context(win, cur_dict, text)

        app_dir = _resolve_app_dir(win)
        FieldFeedbackStore(app_dir).record_user_complaint(
            note,
            recent_context=recent_context,
            source="explicit",
        )

        try:
            from petcore.memory.feature_wishlist import FeatureWishlist

            ctx_preview = " | ".join(f"{m['role']}: {m['content']}" for m in recent_context[-2:])
            evidence = f"现场吐槽：{note}" + (f"｜上下文：{ctx_preview}" if ctx_preview else "")
            FeatureWishlist(os.path.join(app_dir, "data", "memory")).add_or_bump(
                note[:60],
                "用户实战一键轻吐槽",
                category="field_feedback",
                evidence=evidence,
            )
        except Exception as exc:
            LOG.debug("[growth_reply] 槽点同步愿望清单失败: %s", exc)

        reply = "已记下这条槽点，今晚复盘会带上现场上下文一起给你出选择题。"
        sid = cur_dict.get("id") if cur_dict else None
        if sid and hasattr(win, "append_external_to_session"):
            win.append_external_to_session(sid, "assistant", reply)
        elif hasattr(win, "append_external"):
            win.append_external("assistant", reply)
        if hasattr(win, "_finish_busy"):
            win._finish_busy()
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] 轻吐槽处理异常: %s", exc)
        return False


def maybe_handle_persona_revoke_reply(win: Any, text: str) -> bool:
    """成长日志撤回人设指令拦截；任意会话的轻度人设微调顺带落盘但不阻断对话。"""
    try:
        cur = win._current_session() if hasattr(win, "_current_session") else None
        if not isinstance(cur, dict):
            return False
        from petcore.memory.persona_evolution import (
            PersonaEvolutionStore,
            parse_persona_tweak_command,
            parse_revoke_persona_command,
        )
        refs = parse_revoke_persona_command(text)
        if not refs:
            tweak = parse_persona_tweak_command(text)
            if tweak:
                try:
                    PersonaEvolutionStore(_resolve_app_dir(win)).add_trait(
                        tweak,
                        evidence="聊天中用户主动微调",
                        source="user_chat_tweak",
                    )
                except Exception as exc:
                    LOG.debug("[growth_reply] 人设微调落盘失败: %s", exc)
            return False
        from petcore.memory.growth_journal import GROWTH_SESSION_ID, GROWTH_SESSION_TITLE
        if cur.get("title") != GROWTH_SESSION_TITLE and cur.get("id") != GROWTH_SESSION_ID:
            return False

        app_dir = _resolve_app_dir(win)
        store = PersonaEvolutionStore(app_dir)
        numeric_refs = sorted((r for r in refs if r.isdigit()), key=int, reverse=True)
        other_refs = [r for r in refs if not r.isdigit()]
        results: dict[str, dict[str, Any] | None] = {}
        for ref in [*numeric_refs, *other_refs]:
            results[ref] = store.revoke_by_ref(ref)

        revoked = [(r, str(results[r].get("trait") or "")) for r in refs if results.get(r)]
        missing = [r for r in refs if not results.get(r)]
        lines: list[str] = []
        if revoked:
            lines.append(f"已撤回 {len(revoked)} 条自生长人设，后续不会再带入聊天：")
            for ref, trait_text in revoked:
                lines.append(f"- #{ref} {trait_text}")
        if missing:
            lines.append("未找到对应生效人设编号：" + "、".join(missing))
        reply = "\n".join(lines) if lines else "未找到可撤回的人设特质。"

        sid = cur.get("id")
        if sid and hasattr(win, "append_external_to_session"):
            win.append_external_to_session(sid, "assistant", reply)
        elif hasattr(win, "append_external"):
            win.append_external("assistant", reply)
        if hasattr(win, "_finish_busy"):
            win._finish_busy()
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] 撤回人设处理异常: %s", exc)
        return False


def _post_local_message(win: Any, cur: dict[str, Any] | None, role: str, text: str) -> None:
    sid = cur.get("id") if isinstance(cur, dict) else None
    if sid and hasattr(win, "append_external_to_session"):
        win.append_external_to_session(sid, role, text)
    elif hasattr(win, "append_external"):
        win.append_external(role, text)


def _post_local_reply(win: Any, cur: dict[str, Any] | None, reply: str) -> None:
    _post_local_message(win, cur, "assistant", reply)
    if hasattr(win, "_finish_busy"):
        win._finish_busy()


def _redact_existing_user_turn(
    win: Any, cur: dict[str, Any] | None, raw_text: str, safe_text: str
) -> bool:
    """若上层已把原始用户消息写入会话，原地替换为脱敏文本并落盘，避免明文 Token 残留。"""
    stripped_raw = str(raw_text or "").strip()
    if not stripped_raw:
        return False
    msg_lists: list[list[Any]] = []
    if isinstance(cur, dict) and isinstance(cur.get("messages"), list):
        msg_lists.append(cur["messages"])
    win_msgs = getattr(win, "messages", None)
    if isinstance(win_msgs, list) and (not msg_lists or win_msgs is not msg_lists[0]):
        msg_lists.append(win_msgs)

    replaced = False
    for msgs in msg_lists:
        if not msgs or not isinstance(msgs[-1], dict):
            continue
        last = msgs[-1]
        if str(last.get("role") or "").strip().lower() != "user":
            continue
        last_body = str(last.get("content") or last.get("text") or "").strip()
        if last_body == stripped_raw:
            if "content" in last or "text" not in last:
                last["content"] = safe_text
            if "text" in last:
                last["text"] = safe_text
            replaced = True

    if replaced:
        if getattr(win, "_turn_user_text", None) == stripped_raw:
            win._turn_user_text = safe_text
        bubble = getattr(win, "_turn_user_bubble", None)
        if bubble is not None and hasattr(bubble, "set_text"):
            try:
                bubble.set_text(safe_text)
            except Exception as exc:
                LOG.debug("[growth_reply] 脱敏更新用户气泡文本失败: %s", exc)
        if isinstance(cur, dict) and isinstance(cur.get("title"), str) and stripped_raw in cur["title"]:
            cur["title"] = cur["title"].replace(stripped_raw, safe_text)
        if hasattr(win, "save_history"):
            try:
                win.save_history()
            except Exception as exc:
                LOG.debug("[growth_reply] 脱敏后保存聊天历史失败: %s", exc)
    return replaced


def maybe_handle_folia_admin_command(
    win: Any, text: str, *, client_factory: Any = None
) -> bool:
    """任意会话优先拦截 `/folia 绑定|测试|状态|解绑` 指令，明文 Token 全程脱敏不入聊天记录。"""
    try:
        from petcore.life.folia_client import (
            handle_folia_admin_command,
            parse_folia_admin_command,
        )

        if parse_folia_admin_command(text) is None:
            return False

        app_dir = _resolve_app_dir(win)
        res = handle_folia_admin_command(app_dir, text, client_factory=client_factory)
        if not res.get("handled"):
            return False

        cur = win._current_session() if hasattr(win, "_current_session") else None
        cur_dict = cur if isinstance(cur, dict) else None
        safe_user_text = str(res.get("safe_user_text") or "").strip()
        if safe_user_text and not _redact_existing_user_turn(win, cur_dict, text, safe_user_text):
            _post_local_message(win, cur_dict, "user", safe_user_text)

        reply = str(res.get("reply") or "").strip()
        if reply:
            _post_local_reply(win, cur_dict, reply)
        elif hasattr(win, "_finish_busy"):
            win._finish_busy()
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] Folia 管理指令处理异常: %s", exc)
        return False


def maybe_handle_growth_journal_command(win: Any, text: str) -> bool:
    """仅当当前会话为「大肥鱼成长日志」且命中速查指令（查看人设/查看画像/立即体检）时本地回复。"""
    try:
        cur = win._current_session() if hasattr(win, "_current_session") else None
        if not isinstance(cur, dict):
            return False
        from petcore.memory.growth_journal import GROWTH_SESSION_ID, GROWTH_SESSION_TITLE
        if cur.get("title") != GROWTH_SESSION_TITLE and cur.get("id") != GROWTH_SESSION_ID:
            return False

        from petcore.memory.natural_memory_ops import handle_growth_journal_command

        app_dir = _resolve_app_dir(win)
        res = handle_growth_journal_command(app_dir, text)
        if not res.get("handled"):
            return False

        reply = str(res.get("reply") or "").strip()
        if not reply:
            return False
        _post_local_reply(win, cur, reply)
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] 成长日志速查指令处理异常: %s", exc)
        return False


def maybe_handle_natural_memory_op(win: Any, text: str) -> bool:
    """任意会话命中自然语言记忆动作（封胶囊/记偏好/屏蔽话题）时本地落库确认并拦截 LLM。"""
    try:
        from petcore.memory.natural_memory_ops import execute_natural_memory_op

        app_dir = _resolve_app_dir(win)
        res = execute_natural_memory_op(app_dir, text)
        if not res.get("handled"):
            return False

        reply = str(res.get("reply") or "").strip()
        if not reply:
            return False
        cur = win._current_session() if hasattr(win, "_current_session") else None
        _post_local_reply(win, cur if isinstance(cur, dict) else None, reply)
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] 自然语言记忆动作处理异常: %s", exc)
        return False


def _ensure_user_turn_posted(win: Any, cur: dict[str, Any] | None, raw_text: str) -> None:
    stripped = str(raw_text or "").strip()
    if not stripped:
        return
    msg_lists: list[list[Any]] = []
    if isinstance(cur, dict) and isinstance(cur.get("messages"), list):
        msg_lists.append(cur["messages"])
    win_msgs = getattr(win, "messages", None)
    if isinstance(win_msgs, list) and (not msg_lists or win_msgs is not msg_lists[0]):
        msg_lists.append(win_msgs)
    for msgs in msg_lists:
        if msgs and isinstance(msgs[-1], dict):
            last = msgs[-1]
            if str(last.get("role") or "").strip().lower() == "user":
                body = str(last.get("content") or last.get("text") or "").strip()
                if body == stripped:
                    return
    _post_local_message(win, cur, "user", stripped)


def maybe_handle_folia_music_reply(
    win: Any, text: str, *, client_factory: Any = None
) -> bool:
    """任意会话命中 Folia 自然控歌/选歌意图时本地执行并拦截 LLM（翻唱语句一律放行）。"""
    try:
        from petcore.chat.folia_music import handle_folia_music_request

        app_dir = _resolve_app_dir(win)
        host = getattr(win, "pet", None) or getattr(win, "host", None) or win
        factory = client_factory or getattr(win, "_folia_client_factory", None)
        res = handle_folia_music_request(app_dir, text, host=host, client_factory=factory)
        if not res.get("handled"):
            return False

        cur = win._current_session() if hasattr(win, "_current_session") else None
        cur_dict = cur if isinstance(cur, dict) else None
        _ensure_user_turn_posted(win, cur_dict, text)

        reply = str(res.get("reply") or "").strip()
        if reply:
            _post_local_reply(win, cur_dict, reply)
        elif hasattr(win, "_finish_busy"):
            win._finish_busy()

        quick_options = res.get("quick_options") or []
        chip_context = res.get("chip_context")
        if quick_options:
            bar = getattr(win, "quick_chips_bar", None)
            set_chips = getattr(bar, "set_chips", None)
            if callable(set_chips):
                try:
                    set_chips(list(quick_options))
                except Exception as exc:
                    LOG.debug("[growth_reply] 设置 Folia 选歌芯片失败: %s", exc)
            if isinstance(chip_context, dict):
                try:
                    win._last_chip_context = chip_context
                except Exception as exc:
                    LOG.debug("[growth_reply] 写入 _last_chip_context 失败: %s", exc)
        return True
    except Exception as exc:
        LOG.debug("[growth_reply] Folia 自然控歌处理异常: %s", exc)
        return False


def maybe_handle_local_reply(win: Any, text: str) -> bool:
    """统一处理本地零 LLM 闭环回复（Folia 管理/控歌 + 成长日志勾选/撤回/速查 + 任意会话轻吐槽/自然语言记忆）。"""
    return (
        maybe_handle_folia_admin_command(win, text)
        or maybe_handle_folia_music_reply(win, text)
        or maybe_handle_growth_selection_reply(win, text)
        or maybe_handle_persona_revoke_reply(win, text)
        or maybe_handle_growth_journal_command(win, text)
        or maybe_handle_explicit_complaint(win, text)
        or maybe_handle_natural_memory_op(win, text)
    )
