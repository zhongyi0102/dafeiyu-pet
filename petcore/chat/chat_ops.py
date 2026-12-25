# -*- coding: utf-8 -*-
"""聊天撤回与上下文清理的纯逻辑函数（零 Qt）。"""

import time


def make_context_break_msg(ts: float | None = None) -> dict:
    return {
        "role": "system",
        "kind": "context_break",
        "content": "以上内容已清除上下文",
        "ts": time.time() if ts is None else ts,
    }


def filter_messages_for_llm(messages: list[dict]) -> tuple[list[dict], bool]:
    cut = -1
    for index, message in enumerate(messages):
        if message.get("kind") == "context_break":
            cut = index

    active = cut >= 0
    valid = messages[cut + 1:] if active else messages
    filtered = [
        message for message in valid
        if message.get("recalled") is not True
        and message.get("kind") != "context_break"
    ]
    return filtered, active


def recall_message_at(messages: list[dict], index: int) -> dict:
    if not 0 <= index < len(messages):
        return {"ok": False, "reason": "invalid_index"}
    message = messages[index]
    if message.get("role") != "user" or message.get("recalled"):
        return {"ok": False, "reason": "not_recalled_user"}

    original_content = message.get("content") or ""
    message["recalled"] = True
    message["recalled_text"] = original_content
    message["content"] = ""
    message["kind"] = "recalled"

    removed_assistant = False
    if index + 1 < len(messages):
        next_message = messages[index + 1]
        if (next_message.get("role") == "assistant"
                and next_message.get("kind") != "context_break"
                and next_message.get("kind") != "recalled"):
            messages.pop(index + 1)
            removed_assistant = True

    return {
        "ok": True,
        "recalled_text": original_content,
        "removed_assistant": removed_assistant,
        "index": index,
    }


def remove_context_break_at(messages: list[dict], index: int) -> bool:
    if 0 <= index < len(messages) and messages[index].get("kind") == "context_break":
        messages.pop(index)
        return True
    return False


def is_voice_busy(win) -> bool:
    """判断是否存在进行中的语音合成/挂起语音卡/翻唱任务。"""
    worker = getattr(win, "_live_synth_worker", None)
    turn_id = getattr(win, "_live_turn_id", None)
    worker_busy = bool(
        worker is not None and turn_id is not None
        and getattr(worker, "turn_id", None) == turn_id
        and not getattr(worker, "_finished", False)
    )
    return bool(
        getattr(win, "_voice_pending_bubble", None) is not None
        or getattr(win, "_pending_voice_text", "")
        or getattr(win, "_cover_session_id", None)
        or worker_busy
    )


def cancel_pending_voice(win) -> None:
    """打断语音播报、清理挂起语音卡并取消进行中的翻唱任务。"""
    vc = getattr(getattr(win, "pet", None), "_voice_coordinator", None)
    if hasattr(vc, "barge_in_voice"):
        vc.barge_in_voice()
    if hasattr(win, "_drop_voice_pending_bubble"):
        win._drop_voice_pending_bubble()
    win._pending_voice_text = ""
    win._pending_voice_usage = None
    win._live_synth_worker = None
    win._live_turn_id = None
    win._voice_session_id = None
    if hasattr(win, "cancel_cover_task"):
        win.cancel_cover_task(notify=False)
    if hasattr(win, "_set_usage_label"):
        win._set_usage_label("")
