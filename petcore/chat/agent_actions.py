# -*- coding: utf-8 -*-
"""agent_actions.py — pydantic-ai 意图大脑工具行动分发（从 stream_handler 拆出）。"""
from __future__ import annotations


def _emit_agent_prefix(self, prefix: str, usage=None):
    clean = (prefix or "").strip()
    if not clean:
        return None
    try:
        from petcore.consts import split_emotion_tag as _split_emo
        clean, _ = _split_emo(clean)
    except Exception:
        pass
    clean = (clean or "").strip()
    if not clean:
        return None
    traces = []
    try:
        from petcore.chat.tool_trace_pill import extract_turn_tool_traces
        traces = extract_turn_tool_traces(self, usage)
    except Exception:
        traces = []
    msg_ref = {
        "role": "assistant", "content": clean,
        "ts": self._chat_runtime["time"].time(),
    }
    if traces:
        msg_ref["traces"] = traces
    self.messages.append(msg_ref)
    bubble = self._add_bubble("assistant", clean, msg_ref=msg_ref, traces=traces or None)
    self.current_bubble = bubble
    self.save_history()
    return bubble


def _agent_handle_read_aloud(self, action: dict, usage: dict):
    read_text = (action.get("text") or "").strip()
    emotion = (action.get("emotion") or "").strip()
    instruct = (action.get("instruct") or "").strip()
    raw_sp = action.get("speed")
    speed = float(raw_sp) if (raw_sp is not None and float(raw_sp or 0) > 0) else None
    segments = action.get("segments") or None
    prefix = (action.get("reply_prefix") or "").strip()
    if not read_text:
        self._finish_busy()
        return
    self._chat_runtime["log"](
        "[Agent] 命中原样朗读 read_aloud: len=%d emotion=%r speed=%s instruct=%r prefix=%d字"
        % (len(read_text), emotion, speed, instruct[:24], len(prefix)))
    _emit_agent_prefix(self, prefix, usage=usage)
    self._pending_voice_text = read_text
    self._pending_voice_user = self._turn_user_text or ""
    self._pending_voice_usage = usage
    self._pending_voice_is_sing = False
    self._turn_is_sing = False
    self._turn_voice_mode = True
    self._turn_user_bubble = None
    self._turn_user_text = ""
    self._stream_bubble_for_sing = self.current_bubble
    self.current_bubble = None
    self.current_text = ""
    self._n_chunk = 0
    try:
        self._voice_round_mark = self.msg_layout.count()
    except Exception:
        self._voice_round_mark = 0
    self._finish_busy()
    try:
        self._gen_voice_bubble(
            read_text, emotion=emotion, instruct=instruct,
            speed=speed, segments=segments)
    except TypeError:
        self._gen_voice_bubble(read_text, emotion=emotion)


def _agent_handle_reminder(self, action: dict, reply_text: str, usage=None):
    expr = (action.get("text") or "").strip()
    prefix = (action.get("reply_prefix") or "").strip()
    ok = False
    try:
        ok = bool(self.pet.handle_remind_chat(expr))
        if not ok and expr and not expr.startswith("提醒我"):
            ok = bool(self.pet.handle_remind_chat("提醒我" + expr))
    except Exception as ex:
        self._chat_runtime["log"]("[Agent] set_reminder 失败: %s" % ex,
                                  self._chat_runtime["logging"].WARNING)
    if ok:
        self._add_notice("⏰ 已设置提醒")
        _emit_agent_prefix(self, reply_text or prefix or "好哒，记下啦，到点提醒你～", usage=usage)
    else:
        _emit_agent_prefix(self, reply_text or prefix or "没听清具体时间呢，可以说比如「30分钟后提醒我喝水」～", usage=usage)
    self._finish_busy()


def _agent_handle_memory(self, action: dict, reply_text: str = "", usage=None):
    fact = (action.get("text") or "").strip()
    prefix = (action.get("reply_prefix") or "").strip()
    if fact:
        try:
            self.pet.memory.add(fact, cfg=self.pet.cfg)
            self._add_notice("✅ 已记住：" + fact)
        except Exception as ex:
            self._chat_runtime["log"]("[Agent] save_memory 失败: %s" % ex,
                                      self._chat_runtime["logging"].WARNING)
    _emit_agent_prefix(self, reply_text or prefix or "记住啦～", usage=usage)
    self._finish_busy()


def _agent_handle_sing(self, action: dict, usage: dict):
    song = (action.get("text") or "").strip()
    prefix = (action.get("reply_prefix") or "").strip()
    if not song:
        self._finish_busy()
        return
    _emit_agent_prefix(self, prefix, usage=usage)
    track = None
    try:
        track = self._try_match_cached_cover(song, song)
    except Exception:
        track = None
    if track:
        self._deliver_cached_cover(track)
        return
    self._pending_voice_text = song
    self._pending_voice_user = self._turn_user_text or ""
    self._pending_voice_usage = usage
    self._pending_voice_is_sing = True
    self._turn_is_sing = True
    self._turn_voice_mode = False
    self._turn_user_bubble = None
    self._turn_user_text = ""
    self._stream_bubble_for_sing = self.current_bubble
    self.current_bubble = None
    self.current_text = ""
    self._n_chunk = 0
    self._finish_busy()
    self._gen_voice_bubble(song, sing_query=song)


def _agent_handle_vision(self, action: dict):
    v_act = (action.get("text") or "").strip()
    target = (action.get("target") or "").strip()
    self._finish_busy()
    if v_act and hasattr(self, "_run_vision_tool_async"):
        self._run_vision_tool_async(v_act, target)


def _on_agent_action(self, reply_text, action, usage):
    """统一分发 pydantic-ai 意图大脑返回的工具行动。"""
    kind = (action or {}).get("kind") or ""
    if kind not in ("read_aloud", "set_reminder", "save_memory", "sing_song", "vision_tool"):
        self._on_done(reply_text or "", usage)
        return
    self.pet.set_work_state("success")
    if not self.busy:
        return
    self._pace_open = True
    self._pace_deferred = None
    self._hide_typing()
    if kind == "read_aloud":
        _agent_handle_read_aloud(self, action, usage)
    elif kind == "set_reminder":
        _agent_handle_reminder(self, action, reply_text or "", usage=usage)
    elif kind == "save_memory":
        _agent_handle_memory(self, action, reply_text or "", usage=usage)
    elif kind == "sing_song":
        _agent_handle_sing(self, action, usage)
    elif kind == "vision_tool":
        _agent_handle_vision(self, action)
