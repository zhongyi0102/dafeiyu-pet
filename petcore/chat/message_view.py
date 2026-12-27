# -*- coding: utf-8 -*-
"""message_view.py — 聊天气泡增删、流式节流刷新、外部消息写入与输入态（从 chat/window.py 拆出）。"""
import logging
import time
from PySide6.QtCore import Qt, QTimer
from petcore.consts import *  # noqa: F401,F403
from petcore.chat.format import (
    _is_proactive_placeholder, _needs_time_divider, _proactive_notice_text,
)
from petcore.chat.requests import ChatRequestDomain
from petcore.chat.widgets import ChatBubble, TimeDivider

def _ensure_flush_timer(self):
    t = self._flush_timer
    if t is None:
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(self._STREAM_FLUSH_MS)
        t.timeout.connect(self._flush_stream)
        self._flush_timer = t
    return t

def _on_chunk(self, text):
    """节流入口：先攒着，定时器到点再交给原来的渲染逻辑。"""
    try:
        if not self.busy:
            return
        self._stream_buf += (text or "")
        t = self._ensure_flush_timer()
        if not t.isActive():
            t.start()
    except Exception as ex:
        # 节流出问题就退回逐 chunk 直渲染，绝不能把字丢掉
        log("[聊天] 流式节流失败，退回直渲染: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)
        self._stream_buf = ""
        try:
            ChatRequestDomain._on_chunk(self, text)
        except Exception as ex2:
            # 双层回退都失败：这段文字会**彻底丢失**（用户看到回复
            # 缺一段）。注释写着「绝不能把字丢掉」，所以这里必须
            # 留痕，否则只能看到回复莫名少字却查不到原因。
            log("[聊天] 直渲染也失败，本段文字丢失（%d 字）: %s: %s"
                % (len(text or ""), type(ex2).__name__, ex2),
                logging.ERROR)

def _flush_stream(self):
    """把缓冲的 chunk 一次性交给原渲染逻辑（含打字节奏与滚动跟随）。"""
    try:
        t = self._flush_timer
        if t is not None:
            t.stop()
    except Exception:
        pass
    buf, self._stream_buf = self._stream_buf, ""
    if not buf:
        return
    try:
        ChatRequestDomain._on_chunk(self, buf)
    except Exception as ex:
        log("[聊天] 流式批量渲染失败: %s: %s"
            % (type(ex).__name__, ex), logging.WARNING)

def _stream_throttle_reset(self):
    """停表并清空缓冲（新一轮开始 / 收尾后调用）。"""
    try:
        if self._flush_timer is not None:
            self._flush_timer.stop()
    except Exception:
        pass
    self._stream_buf = ""

def _on_done(self, full, usage):
    # 收尾必须立即 flush：不能等 60ms，也不能把残留缓冲留给下一轮
    self._flush_stream()
    self._stream_throttle_reset()
    from petcore.chat.bubble_actions import apply_regenerated_reply
    if apply_regenerated_reply(self, full):
        return None
    res = ChatRequestDomain._on_done(self, full, usage)
    try:
        from petcore.chat.tool_trace_pill import attach_traces_to_bubble, extract_turn_tool_traces
        traces = extract_turn_tool_traces(self, usage)
        bubble = getattr(self, "current_bubble", None)
        if self.messages and self.messages[-1].get("role") == "assistant":
            msg_ref = self.messages[-1]
            if bubble is not None:
                bubble._msg_ref = msg_ref
            if traces:
                msg_ref["traces"] = traces
                attach_traces_to_bubble(bubble, traces)
                self.save_history()
        from petcore.chat.quick_chips_bar import update_window_quick_chips
        update_window_quick_chips(self, full, traces=traces)
        from petcore.chat.sticker_delivery import dispatch_tri_sync_and_sticker
        _msg_ref = self.messages[-1] if (self.messages and self.messages[-1].get("role") == "assistant") else None
        dispatch_tri_sync_and_sticker(
            self, getattr(self, "_last_turn_user_text", ""), full or "",
            emotion=getattr(self, "_last_turn_emotion", ""), msg_ref=_msg_ref, bubble=bubble,
        )
    except Exception:
        pass
    return res

def _on_failed(self, msg):
    self._flush_stream()
    self._stream_throttle_reset()
    return ChatRequestDomain._on_failed(self, msg)

def _finalize_stop(self):
    # 中断时也要先把攒下的字放出来，否则用户看到的内容比实际少
    self._flush_stream()
    self._stream_throttle_reset()
    return ChatRequestDomain._finalize_stop(self)

def _add_bubble(self, role, text, image_path=None, voice_path=None,
                voice_sec=0.0, ts=None, voice_text="", attachments=None,
                msg_ref=None, traces=None, quote=None, sticker=None):
    from petcore.chat.chat_ops_ui import attach_special_message
    if attach_special_message(self, msg_ref):
        return None
    from petcore.chat.quick_chips_bar import extract_sticker_tag, hide_window_quick_chips
    if role == "user":
        hide_window_quick_chips(self)
    if not sticker and role == "assistant":
        text, _tag = extract_sticker_tag(text or "")
        if _tag:
            sticker = _tag
    b = ChatBubble(role, text, image_path=image_path,
                   voice_path=voice_path, voice_sec=voice_sec, ts=ts,
                   voice_text=voice_text, attachments=attachments)
    if msg_ref is None and getattr(self, "messages", None):
        last_m = self.messages[-1]
        if last_m.get("role") == role and str(last_m.get("content") or "") == str(text or ""):
            msg_ref = last_m
    from petcore.chat.bubble_actions import bind_bubble_actions
    bind_bubble_actions(self, b, msg_ref=msg_ref)
    if traces:
        b.set_tool_traces(traces)
    q_data = quote or (msg_ref.get("quote") if isinstance(msg_ref, dict) else None)
    if q_data:
        from petcore.chat.quote_reply_bar import scroll_to_quoted_message
        b.set_quote_block(q_data)
        b.quote_block.clicked.connect(lambda q, w=self: scroll_to_quoted_message(w, q))
    st_key = sticker or (msg_ref.get("sticker") if isinstance(msg_ref, dict) else None)
    if st_key:
        b.set_sticker(st_key)
    if getattr(b, "music_card", None) is not None:
        from petcore.chat.music_card import bind_music_card_to_window
        bind_music_card_to_window(self, b.music_card)
    wrap = QWidget()
    h = QHBoxLayout(wrap)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    from petcore.chat.bubble_actions import mount_bubble_with_action_bar
    if role == "user":
        h.addStretch(1)
        h.addWidget(mount_bubble_with_action_bar(b, wrap))
    elif role == "assistant":
        # 消息合并：连续同发送者且 5 分钟内，不重复显示头像（占位留白）
        # 参考 workadventure #5682 的 5-minute threshold
        _grouped = self._is_grouped_with_prev(role, ts)
        av = QLabel()
        if not _grouped and self._avatar_small and not self._avatar_small.isNull():
            av.setPixmap(self._avatar_small)
        av.setFixedSize(CHAT_AVATAR_SIZE, CHAT_AVATAR_SIZE)
        av.setAlignment(Qt.AlignmentFlag.AlignTop)
        h.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)
        h.addWidget(mount_bubble_with_action_bar(b, wrap))
        h.addStretch(1)
    else:
        h.addSpacing(CHAT_AVATAR_SIZE + 8)
        h.addWidget(b)
        h.addStretch(1)
    b._wrap = wrap
    # 实时消息：与上一条间隔超过 5 分钟就插时间分隔线
    prev = getattr(self, "_last_msg_ts", None)
    if ts and (prev is None or _needs_time_divider(prev, ts)):
        self.msg_layout.insertWidget(
            self.msg_layout.count() - 1, TimeDivider(ts))
    if ts:
        self._last_msg_ts = ts
    # 记录「上一条是谁发的」，供下一条判断是否合并
    self._last_role = role
    self.msg_layout.insertWidget(self.msg_layout.count() - 1, wrap)
    self._update_empty_state()
    if role == "user":
        # 自己发消息 = 主动行为，强制回到底部并恢复跟随
        self._scroll_bottom_force()
    else:
        self._scroll_bottom_if_follow()
    return b

def _add_proactive_divider(self, text):
    """主动搭话：插入一条居中灰色系统提示条（无气泡、无头像）。"""
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel
    wrap = QWidget()
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(0, 10, 0, 10)
    lay.setSpacing(8)
    left = QFrame()
    left.setObjectName("TimeDividerLine")
    left.setFrameShape(QFrame.Shape.HLine)
    right = QFrame()
    right.setObjectName("TimeDividerLine")
    right.setFrameShape(QFrame.Shape.HLine)
    label = QLabel(text or "")
    label.setObjectName("TimeDividerLabel")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setWordWrap(True)
    lay.addWidget(left, 1)
    lay.addWidget(label, 0)
    lay.addWidget(right, 1)
    self._last_role = "system_notice"
    self.msg_layout.insertWidget(self.msg_layout.count() - 1, wrap)
    self._update_empty_state()
    self._scroll_bottom_if_follow()
    return wrap


def _notify_user_replied(self):
    """用户真的发出了消息：解除主动搭话的未回应刹车。"""
    try:
        app = getattr(self, "app", None) or getattr(self, "pet", None)
        fn = getattr(app, "_on_user_chat_replied", None)
        if callable(fn):
            fn()
            return
        st = getattr(app, "_pro_state", None)
        if st is not None and hasattr(st, "mark_clicked"):
            st.mark_clicked()
        from petcore.proactive.companion_tick import notify_companion_reaction
        notify_companion_reaction(app, True)
    except Exception:
        pass


def _is_grouped_with_prev(self, role, ts):
    """这条消息是否该与上一条合并（不重复头像）。

    规则（workadventure #5682 的 5 分钟阈值）：
      - 上一条是同角色
      - 且时间差 < 5 分钟
    首条、换角色、超时都算新组。
    """
    try:
        prev_role = getattr(self, "_last_role", None)
        if prev_role != role:
            return False
        prev_ts = getattr(self, "_last_msg_ts", None)
        if ts is None or prev_ts is None:
            return False
        return (float(ts) - float(prev_ts)) < 300.0
    except Exception:
        return False

def _remove_bubble(self, b):
    if b is None:
        return
    try:
        # 会话切换重渲染可能已把 C++ 对象删掉，此时无需再删
        import shiboken6 as _sb
        if not _sb.isValid(b):
            return
        wrap = getattr(b, "_wrap", None)
        if wrap is not None:
            if _sb.isValid(wrap):
                self.msg_layout.removeWidget(wrap)
                wrap.deleteLater()
    except Exception as ex:
        log("[%s] %s 失败: %s: %s"
            % (__name__, "_remove_bubble", type(ex).__name__, ex),
            logging.WARNING)

def render_message(self, role, text, image_path=None, voice_path=None,
                   voice_sec=0.0, ts=None, voice_text="", attachments=None,
                   msg_ref=None, traces=None, quote=None, sticker=None):
    return self._add_bubble(role, text, image_path=image_path,
                            voice_path=voice_path, voice_sec=voice_sec,
                            ts=ts, voice_text=voice_text,
                            attachments=attachments,
                            msg_ref=msg_ref, traces=traces,
                            quote=quote, sticker=sticker)


def append_external(self, role, text, notice=None, image_path=None,
                    voice_path=None, voice_sec=0.0, ts=None,
                    voice_text=""):
    """外部功能（如「看看屏幕」）把消息追加到当前会话。

    作用：
      - 写入 self.messages 并落盘 → 下次打开还在，可继续追问
      - 立刻在界面上显示气泡
      - 可选在消息前插一条 notice（提示气泡，不入会话历史）
      - image_path: 本地图片路径，给了就在气泡里显示缩略图（点击放大）
      - voice_text: 语音对应的原文（TTS 念的内容 / 歌词），供转文字用

    返回写入的消息对象；无当前会话时返回 None。
    """
    sess = self._current_session()
    if sess is None:
        return None
    text = (text or "").strip()
    if not text and not image_path and not voice_path:
        return None
    if ts is None:
        ts = time.time()
    msg = {"role": role, "content": text, "ts": float(ts)}
    if image_path:
        msg["image"] = str(image_path)
    if voice_path:
        msg["voice"] = str(voice_path)
        msg["voice_sec"] = float(voice_sec or 0.0)
        if voice_text:
            msg["voice_text"] = str(voice_text)
    self.messages.append(msg)
    if notice:
        self._add_bubble("note", notice)
    if role == "user" and _is_proactive_placeholder(text):
        # 历史里保留占位 user 消息（维持 API 角色交替），界面只显示灰色提示条
        _add_proactive_divider(self, _proactive_notice_text(text))
        self.save_history()
        self._update_empty_state()
        return msg
    self._add_bubble(role, text, image_path=image_path,
                     voice_path=voice_path, voice_sec=voice_sec, ts=ts,
                     voice_text=voice_text)
    self.save_history()
    self._update_empty_state()
    return msg


def _clear_bubbles(self):
    # 重建气泡前，先放弃对「正在翻唱」状态气泡的引用：
    # 它马上会被 deleteLater 销毁，留着就是悬空引用，
    # 后续 _close_cover_status/_update_cover_status 操作它会静默失效，
    # 导致切回会话时残留一个永不消失的「正在翻唱」气泡。
    self._cover_status_bubble = None
    for i in range(self.msg_layout.count() - 1, -1, -1):
        item = self.msg_layout.itemAt(i)
        w = item.widget() if item is not None else None
        if w is None:
            continue
        self.msg_layout.takeAt(i)
        if w is self.load_more_btn:
            w.setParent(None)
        else:
            w.deleteLater()
    self._update_empty_state()

def _empty_greetings(self):
    """空聊天问候语：按人设缓存 → 中性池 → 内置。"""
    try:
        from petcore import persona_lines as PL
        from petcore.consts import persona_from_cfg
        lines = PL.get_pool(
            "CHAT_EMPTY_GREETINGS",
            persona_from_cfg(self.pet.cfg), APP_DIR)
        if lines:
            return lines
    except Exception:
        pass
    return list(CHAT_EMPTY_GREETINGS)

