# -*- coding: utf-8 -*-
"""petcore.life.folia_admin — `/folia` 聊天管理指令解析与执行（纯 Python 零 Qt）。"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

_FOLIA_CMD_RE = re.compile(r"^[/／]folia(?:[\s\u3000]+(.*))?$", re.IGNORECASE | re.DOTALL)


def parse_folia_admin_command(text: str) -> dict[str, Any] | None:
    """解析聊天内 `/folia 绑定|测试|状态|解绑` 指令，返回结构化动作与脱敏用户展示文本。"""
    stripped = str(text or "").strip()
    m = _FOLIA_CMD_RE.match(stripped)
    if not m:
        return None

    rest = (m.group(1) or "").strip()
    if not rest:
        return None
    bind_prefix = re.match(
        r"^(?:绑定|bind)(?:[\s\u3000:：]+|(?=https?://|[^\s\u3000]))(.*)$",
        rest,
        re.IGNORECASE | re.DOTALL,
    )
    if bind_prefix:
        tail = (bind_prefix.group(1) or "").strip()
        args = [p for p in re.split(r"[\s\u3000]+", tail) if p] if tail else []
        base_url = ""
        token = ""
        if len(args) >= 2 and re.match(r"^https?://", args[0], re.IGNORECASE):
            base_url = args[0].rstrip("/")
            token = args[1]
            safe_text = f"/folia 绑定 {base_url} ***"
        elif len(args) >= 1:
            token = args[0]
            safe_text = "/folia 绑定 ***"
        else:
            safe_text = "/folia 绑定"
        return {
            "action": "bind",
            "base_url": base_url,
            "token": token,
            "safe_user_text": safe_text,
        }

    parts = [p for p in re.split(r"[\s\u3000]+", rest) if p]
    if not parts:
        return None

    sub = parts[0].lower()
    if sub in ("测试", "状态", "test", "status"):
        return {"action": "status", "safe_user_text": stripped}
    if sub in ("解绑", "清除", "unbind", "clear"):
        return {"action": "unbind", "safe_user_text": stripped}
    return None


def _build_client(cfg: dict[str, Any], client_factory: Callable[[dict[str, Any]], Any] | None) -> Any:
    if client_factory is not None:
        return client_factory(cfg)
    from petcore.life.folia_client import DEFAULT_FOLIA_BASE_URL, FoliaStageClient

    return FoliaStageClient(
        cfg.get("base_url") or DEFAULT_FOLIA_BASE_URL,
        cfg.get("token") or "",
        exe_path=cfg.get("exe_path") or "",
    )


def handle_folia_admin_command(
    app_dir: str,
    text: str,
    *,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """执行 `/folia` 管理指令，返回 `{handled, ok, action, safe_user_text, reply}`。"""
    from petcore.life.folia_client import (
        is_allowed_base_url,
        load_folia_config,
        mask_token,
        redact_token_in_text,
        save_folia_config,
    )

    cmd = parse_folia_admin_command(text)
    if not cmd:
        return {"handled": False, "ok": False, "action": "", "safe_user_text": str(text or ""), "reply": ""}

    action = cmd["action"]
    safe_user_text = cmd["safe_user_text"]

    if action == "bind":
        token = str(cmd.get("token") or "").strip()
        base_url = str(cmd.get("base_url") or "").strip()
        if not token:
            return {
                "handled": True,
                "ok": False,
                "action": "bind",
                "safe_user_text": safe_user_text,
                "reply": "格式不对哦，发 `/folia 绑定 <Token>` 或 `/folia 绑定 http://127.0.0.1:32107 <Token>` 就行。",
            }
        if base_url and not is_allowed_base_url(base_url):
            return {
                "handled": True,
                "ok": False,
                "action": "bind",
                "safe_user_text": safe_user_text,
                "reply": "为了安全，Folia 地址只允许本机回环或局域网地址哦。",
            }
        patch: dict[str, Any] = {"token": token, "enabled": True}
        if base_url:
            patch["base_url"] = base_url
        saved = save_folia_config(app_dir, patch)
        health_res = _build_client(saved, client_factory).health()
        masked = mask_token(token)
        if health_res.get("ok"):
            reply = f"Folia Token 已保存（{masked}），接口已连通，以后直接让我放歌就行。"
        else:
            reply = f"Folia Token 已保存（{masked}），现在还没连上 Folia，记得在 Folia 设置里打开 Stage API 哦。"
        return {
            "handled": True,
            "ok": bool(health_res.get("ok")),
            "action": "bind",
            "safe_user_text": safe_user_text,
            "reply": reply,
            "health": health_res,
        }

    if action == "status":
        cfg = load_folia_config(app_dir)
        client = _build_client(cfg, client_factory)
        health_res = client.health()
        tok_desc = f"已绑定（{mask_token(cfg.get('token', ''))}）" if cfg.get("token") else "未绑定"
        if health_res.get("ok"):
            st = client.player_status()
            if st.get("ok") and st.get("title"):
                state_txt = "正在播放" if st.get("playing") else "已暂停"
                artist_part = f" - {st['artist']}" if st.get("artist") else ""
                track_line = f"{state_txt}：《{st['title']}》{artist_part}"
            else:
                track_line = "当前没有正在播放的曲目"
            reply = f"Folia Stage API 已连通（{cfg['base_url']}，Token {tok_desc}），{track_line}。"
        else:
            err = redact_token_in_text(str(health_res.get("error") or "无法连接"), cfg.get("token", ""))
            reply = f"还没连上 Folia（{cfg['base_url']}，Token {tok_desc}）：{err}。"
        return {
            "handled": True,
            "ok": bool(health_res.get("ok")),
            "action": "status",
            "safe_user_text": safe_user_text,
            "reply": reply,
            "health": health_res,
        }

    if action == "unbind":
        save_folia_config(app_dir, {"token": ""})
        return {
            "handled": True,
            "ok": True,
            "action": "unbind",
            "safe_user_text": safe_user_text,
            "reply": "已清除本地保存的 Folia Token，之后要用时再发 `/folia 绑定 <Token>` 就行。",
        }

    return {"handled": False, "ok": False, "action": "", "safe_user_text": safe_user_text, "reply": ""}
