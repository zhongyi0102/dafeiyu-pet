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
