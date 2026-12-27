# -*- coding: utf-8 -*-
"""聊天随时插话（Steering）：生成中途发送新消息时平滑打断旧轮次并立刻续发。"""


def _safe_voice_busy(win) -> bool:
    fn = getattr(win, "_voice_busy", None)
    if not callable(fn):
        return False
    try:
        return bool(fn())
    except Exception:
        return False


def can_steer_send(win, text: str, atts: list) -> bool:
    """当前是否允许以新纯文本插话打断进行中的轮次。"""
    if not (bool(getattr(win, "busy", False)) or _safe_voice_busy(win)):
        return False
    if not (text or "").strip():
        return False
    if atts:
        return False
    try:
        return win._current_session() is not None
    except Exception:
        return False


def _barge_in_voice(win) -> None:
    try:
        coordinator = getattr(getattr(win, "pet", None), "_voice_coordinator", None)
        fn = getattr(coordinator, "barge_in_voice", None)
        if callable(fn):
            fn()
    except Exception:
        pass


def _mark_last_assistant_interrupted(win, prev_len: int) -> None:
    try:
        messages = win.messages
        if len(messages) <= prev_len:
            return
        last = messages[-1]
        if isinstance(last, dict) and last.get("role") == "assistant":
            last["interrupted"] = True
    except Exception:
        pass


def _write_input(win, text: str) -> None:
    try:
        win.input.setPlainText(text)
    except Exception:
        try:
            win.input.setText(text)
        except Exception:
            pass


def steer_active_turn(win, new_text: str) -> bool:
    """打断当前生成轮次并立即以 new_text 开启新一轮；成功返回 True。"""
    if getattr(win, "_steering_in_progress", False):
        return False
    if not (new_text or "").strip():
        return False
    if not can_steer_send(win, new_text, []):
        return False
    win._steering_in_progress = True
    try:
        win._steer_seq = getattr(win, "_steer_seq", 0) + 1
        _barge_in_voice(win)
        try:
            prev_len = len(getattr(win, "messages", []) or [])
        except Exception:
            prev_len = 0
        stop_fn = getattr(win, "stop_stream", None)
        if callable(stop_fn):
            try:
                stop_fn()
            except Exception:
                pass
        _mark_last_assistant_interrupted(win, prev_len)
        _write_input(win, new_text)
        send_fn = getattr(win, "send_message", None)
        if callable(send_fn):
            send_fn()
        return True
    finally:
        win._steering_in_progress = False


def dispatch_local_chat_intercepts(win, text: str, call_fast_tools) -> bool:
    """处理提醒、显式记住与非通话看屏意图拦截；已消费返回 True。"""
    try:
        if win.pet.handle_remind_chat(text):
            win._add_notice("⏰ 已设置提醒")
            call_fast_tools.handle_call_reminder_voice(
                win, call_fast_tools.resolve_reminder_reply(win, text))
            win._finish_busy()
            return True
    except Exception as _ex:
        win._chat_runtime['log'](
            "解析提醒指令失败: %s" % _ex, win._chat_runtime['logging'].WARNING)

    mem_text = win._extract_memory(text)
    if mem_text:
        win.pet.memory.add(mem_text, cfg=win.pet.cfg)
        win._add_notice("✅ 已记住：" + mem_text)

    if not (getattr(getattr(win, "call_engine", None), "active", False)
            or getattr(win, "_pending_call_screen_images", None)):
        try:
            from petcore.vision import intent as _VI
            _vi, _vt = _VI.detect_intent(text)
        except Exception:
            _vi, _vt = "", ""
        if _vi:
            win._run_vision_tool_async(_vi, _vt)
            return True
    return False
