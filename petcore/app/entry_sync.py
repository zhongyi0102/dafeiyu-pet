# -*- coding: utf-8 -*-
"""entry_sync.py — 六入口「一脑多面」协作层（纯 Python，零 Qt 依赖）。

统一共享 ChatWindow 当前 Session、主音色/降级提示与 AttentionGate 安静态，
让悬浮聊 / 伴侣小屋 / 灵动岛 / 快捷动作等入口看到同一份状态、走同一个静默裁决。
"""
from __future__ import annotations

from dataclasses import dataclass

_DEFAULT_TITLE = "共用主会话"
_BADGE_MAX_LEN = 48


@dataclass(frozen=True)
class EntryRuntimeSnapshot:
    """跨入口共享运行时快照（会话 + 主音色 + 安静态）。"""

    session_id: str = ""
    session_title: str = ""
    message_count: int = 0
    voice_enabled: bool = False
    voice_engine: str = ""
    voice_label: str = ""
    fallback_engine: str = ""
    fallback_notice: str = ""
    quiet_active: bool = False
    quiet_label: str = ""

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "session_title": self.session_title,
            "message_count": self.message_count,
            "voice_enabled": self.voice_enabled,
            "voice_engine": self.voice_engine,
            "voice_label": self.voice_label,
            "fallback_engine": self.fallback_engine,
            "fallback_notice": self.fallback_notice,
            "quiet_active": self.quiet_active,
            "quiet_label": self.quiet_label,
        }


def resolve_chat_window(app, *, create: bool = False):
    """统一查找（可选懒构造）宿主 ChatWindow 实例。"""
    if app is None:
        return None
    cw = getattr(app, "chat_window", None) or getattr(app, "chat_win", None)
    if cw is None and create:
        rt = getattr(app, "_app_runtime", None) or {}
        cls = rt.get("ChatWindow") if isinstance(rt, dict) else None
        if callable(cls):
            try:
                cw = cls(app)
                app.chat_window = cw
            except Exception:
                cw = None
    return cw


def _read_session(cw) -> tuple[str, str, int]:
    if cw is None:
        return "", "", 0
    sid = str(getattr(cw, "current_id", "") or getattr(cw, "cur_sid", "") or "")
    title = ""
    sessions = getattr(cw, "sessions", None)
    if isinstance(sessions, list):
        for item in sessions:
            if isinstance(item, dict) and str(item.get("id") or item.get("sid") or "") == sid and sid:
                title = str(item.get("title") or item.get("name") or "")
                break
    elif isinstance(sessions, dict):
        item = sessions.get(sid) if sid else None
        if isinstance(item, dict):
            title = str(item.get("title") or item.get("name") or "")
    msgs = getattr(cw, "messages", None)
    count = len(msgs) if isinstance(msgs, list) else 0
    return sid, title, count


def _read_voice(app) -> tuple[bool, str, str, str, str]:
    prof = None
    try:
        coord = getattr(app, "_voice_coordinator", None)
        fn = getattr(coord, "voice_profile", None)
        if callable(fn):
            got = fn()
            if isinstance(got, dict):
                prof = got
    except Exception:
        prof = None
    if prof is None:
        vcfg = {}
        try:
            if callable(getattr(app, "voice_cfg", None)):
                got = app.voice_cfg()
                if isinstance(got, dict):
                    vcfg = got
        except Exception:
            vcfg = {}
        try:
            from petcore.voice.voice_profile import resolve_voice_profile
            prof = resolve_voice_profile(
                vcfg,
                fallback_engine=str(vcfg.get("last_fallback_engine") or ""),
                fallback_ts=float(vcfg.get("last_fallback_ts") or 0.0),
            ).to_dict()
        except Exception:
            prof = {
                "enabled": bool(vcfg.get("enabled", False)),
                "engine": str(vcfg.get("engine") or "edge"),
                "voice_label": str(vcfg.get("engine") or "edge"),
                "fallback_engine": str(vcfg.get("last_fallback_engine") or ""),
                "fallback_notice": "",
            }
    return (
        bool(prof.get("enabled", False)),
        str(prof.get("engine") or ""),
        str(prof.get("voice_label") or prof.get("engine_label") or ""),
        str(prof.get("fallback_engine") or ""),
        str(prof.get("fallback_notice") or ""),
    )


def _read_quiet(app) -> tuple[bool, str]:
    try:
        is_q = getattr(app, "is_quiet_mode", None)
        if callable(is_q):
            active = bool(is_q())
            lbl_fn = getattr(app, "quiet_mode_label", None)
            label = str(lbl_fn() or "") if callable(lbl_fn) else ""
            return active, label
    except Exception:
        pass
    try:
        from petcore.app.attention_controls import get_attention_gate
        gate = get_attention_gate(app)
        active = bool(gate.is_quiet())
        label = str(gate.quiet_label() or "") if active else ""
        return active, label
    except Exception:
        return False, ""


def snapshot_entry_state(app, chat_win=None) -> EntryRuntimeSnapshot:
    """采集跨入口共享快照：同一 Session + 同一主音色/降级态 + 同一安静态。"""
    cw = chat_win or resolve_chat_window(app)
    sid, title, count = _read_session(cw)
    enabled, engine, voice_label, fb_engine, fb_notice = _read_voice(app)
    quiet_active, quiet_label = _read_quiet(app)
    return EntryRuntimeSnapshot(
        session_id=sid,
        session_title=title,
        message_count=count,
        voice_enabled=enabled,
        voice_engine=engine,
        voice_label=voice_label,
        fallback_engine=fb_engine,
        fallback_notice=fb_notice,
        quiet_active=quiet_active,
        quiet_label=quiet_label,
    )


def format_entry_status_badge(snap: EntryRuntimeSnapshot, base_label: str = _DEFAULT_TITLE) -> str:
    """生成简洁入口副标题（总长 <= 48 字）。"""
    parts = [str(base_label or _DEFAULT_TITLE)]
    if snap.voice_enabled and snap.voice_label:
        parts.append(snap.voice_label)
    if snap.quiet_active:
        parts.append("安静模式")
    title = str(snap.session_title or "").strip()
    if title and title != _DEFAULT_TITLE and title != parts[0]:
        head = " · ".join(parts)
        room = _BADGE_MAX_LEN - len(head) - 3
        if room >= 2:
            parts.append(title if len(title) <= room else title[: room - 1] + "…")
    badge = " · ".join(parts)
    return badge if len(badge) <= _BADGE_MAX_LEN else badge[: _BADGE_MAX_LEN - 1] + "…"


def sync_entry_voice_notice(app, chat_win=None) -> str:
    """返回当前统一语音降级提示（无降级返回空串）。"""
    return snapshot_entry_state(app, chat_win=chat_win).fallback_notice


def should_suppress_proactive_entry(app, source: str = "island_notify", *, urgent: bool = False) -> tuple[bool, str]:
    """统一入口静默裁决：TEST_MODE / 免打扰 / AttentionGate 一键安静或全屏专注。"""
    rt = getattr(app, "_app_runtime", None) or {}
    if isinstance(rt, dict) and rt.get("TEST_MODE"):
        return True, "test_mode"
    try:
        dnd = getattr(app, "_in_dnd", None)
        if callable(dnd) and dnd():
            return True, "dnd"
    except Exception:
        pass
    allow = getattr(app, "allow_proactive_attention", None)
    if callable(allow):
        try:
            dec = allow(source, urgent=urgent)
            if not getattr(dec, "allowed", True):
                return True, str(getattr(dec, "reason", "") or "attention_gate")
            return False, "ok"
        except Exception:
            pass
    if not callable(allow):
        gate = getattr(app, "_attention_gate", None)
        gate_allow = getattr(gate, "allow", None)
        if callable(gate_allow):
            try:
                dec = gate_allow(source, urgent=urgent)
                if not getattr(dec, "allowed", True):
                    return True, str(getattr(dec, "reason", "") or "attention_gate")
                return False, "ok"
            except Exception:
                pass
    try:
        is_q = getattr(app, "is_quiet_mode", None)
        if callable(is_q) and not urgent and is_q():
            return True, "manual_quiet"
    except Exception:
        pass
    return False, "ok"


def record_proactive_entry_fire(app, source: str) -> None:
    """记录一次已触发的非紧急主动触达（配额/冷却）。"""
    fn = getattr(app, "record_proactive_attention", None)
    if callable(fn):
        try:
            fn(source)
        except Exception:
            pass


def dispatch_shared_session_message(
    app,
    text: str,
    *,
    chat_win=None,
    seed_assistant: str = "",
    respect_busy: bool = True,
    skip_if_input_nonempty: bool = False,
) -> bool:
    """把任意入口的用户消息写入并发送到同一 ChatWindow 当前 Session。"""
    msg = str(text or "").strip()
    if not msg:
        return False
    cw = chat_win or resolve_chat_window(app, create=True)
    if cw is None:
        return False
    if respect_busy and getattr(cw, "busy", False):
        return False
    inp = getattr(cw, "input", None)
    if inp is None or not hasattr(cw, "send_message"):
        return False
    if skip_if_input_nonempty:
        try:
            if str(inp.toPlainText() or "").strip():
                return False
        except Exception:
            return False
    seed = str(seed_assistant or "").strip()
    if seed:
        msgs = getattr(cw, "messages", None)
        if isinstance(msgs, list):
            last = msgs[-1] if msgs else None
            hit = (
                isinstance(last, dict)
                and last.get("role") == "assistant"
                and seed in str(last.get("content") or "")
            )
            if not hit:
                msgs.append({"role": "assistant", "content": f"（刚才气泡说）{seed}", "from_screen": True})
    try:
        inp.setPlainText(msg)
        cw.send_message()
    except Exception:
        return False
    return True
