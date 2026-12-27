# -*- coding: utf-8 -*-
"""companion_polish.py — 主动搭话后台实时轻润色器（纯 Python，零 Qt）。

职责：
1. `extract_preserve_facts`: 提取待办数量、时间、温度等硬保真事实；
2. `build_runtime_polish_callable`: 校验配置并封装轻量 `PRO.call_chat` 润色回调（敏感信息脱敏）；
3. `dispatch_companion_message`: 同步/后台守护线程轻润色 + 超时秒退本地活人池 + 主线程安全投递。
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections.abc import Callable, Sequence
from typing import Any

from petcore.dialogue.text_polish import (
    clean_pet_text,
    polish_proactive_line,
    redact_sensitive,
)

LOG = logging.getLogger(__name__)

_POLISH_SYSTEM_PROMPT = (
    "你是大肥鱼桌宠的轻量台词润色助手。"
    "把草稿润色成一句自然简短的活人微信口吻，保留所有数字、时间、温度和待办数量，"
    "不要客服套话、不要营销词、不要分点，只输出润色后的一句话。"
)

_FACT_PATTERN = re.compile(
    r"(?:"
    r"\d+\s*(?:项|条|个|件)\s*(?:待办|提醒|日程|任务|事项)"
    r"|(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d(?!\d)"
    r"|-?\d+(?:\.\d+)?\s*(?:°C|℃|°F|度)"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号]"
    r"|\d+(?:\.\d+)?\s*(?:分钟|小时|天|周|个月|年)"
    r"|\d+(?:\.\d+)?%"
    r")"
)


def extract_preserve_facts(text: str, kind: str = "") -> tuple[str, ...]:
    """提取文本中的关键数字/时间/温度/待办数量，供润色硬保真校验。"""
    _ = kind
    if not text:
        return ()
    raw = str(text)
    facts: list[str] = []
    seen: set[str] = set()
    for match in _FACT_PATTERN.finditer(raw):
        token = match.group(0).strip()
        if token and token not in seen:
            seen.add(token)
            facts.append(token)
    return tuple(facts)


def _merge_facts(
    base_text: str,
    kind: str,
    extra_facts: Sequence[str] | None,
) -> tuple[str, ...]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*extract_preserve_facts(base_text, kind=kind), *(extra_facts or ())):
        token = str(item or "").strip()
        if token and token not in seen:
            seen.add(token)
            merged.append(token)
    return tuple(merged)


def _is_test_mode(app: Any) -> bool:
    if os.environ.get("DFY_TEST_MODE") == "1":
        return True
    rt = getattr(app, "_app_runtime", None)
    if isinstance(rt, dict) and rt.get("TEST_MODE"):
        return True
    return False


def _resolve_chat_creds(app: Any) -> tuple[str, str, str]:
    """安全提取 (base_url, api_key, model)，任一缺失则返回空三元组。"""
    try:
        ready_fn = getattr(app, "_proactive_chat_ready", None)
        if callable(ready_fn):
            ok, base, key, model = ready_fn()
            if ok:
                return str(base).strip(), str(key).strip(), str(model).strip()
            return "", "", ""
    except Exception as exc:
        LOG.debug("[companion_polish] 读取 _proactive_chat_ready 失败: %s", redact_sensitive(str(exc)))

    try:
        cfg_fn = getattr(app, "_chat_cfg", None)
        if callable(cfg_fn):
            base, key, model = cfg_fn()
            b, k, m = str(base or "").strip(), str(key or "").strip(), str(model or "").strip()
            if b and k and m:
                return b, k, m
            return "", "", ""
    except Exception as exc:
        LOG.debug("[companion_polish] 读取 _chat_cfg 失败: %s", redact_sensitive(str(exc)))

    cfg = getattr(app, "cfg", None)
    if isinstance(cfg, dict):
        chat_cfg = cfg.get("chat") if isinstance(cfg.get("chat"), dict) else {}
        base = str(cfg.get("base_url") or chat_cfg.get("base_url") or "").strip()
        key = str(cfg.get("api_key") or chat_cfg.get("api_key") or "").strip()
        model = str(cfg.get("model") or chat_cfg.get("model") or "").strip()
        if base and key and model:
            return base, key, model
    return "", "", ""


def _resolve_call_chat(app: Any) -> Callable[..., tuple[str, str]] | None:
    rt = getattr(app, "_app_runtime", None)
    pro = rt.get("PRO") if isinstance(rt, dict) else None
    fn = getattr(pro, "call_chat", None) if pro is not None else None
    if callable(fn):
        return fn
    try:
        from petcore.proactive.engine import call_chat
        return call_chat
    except Exception as exc:
        LOG.debug("[companion_polish] 导入 call_chat 失败: %s", redact_sensitive(str(exc)))
        return None


def _read_evolution_ctx(app: Any) -> str:
    try:
        rt = getattr(app, "_app_runtime", None)
        app_dir = ""
        if isinstance(rt, dict) and rt.get("APP_DIR"):
            app_dir = str(rt["APP_DIR"])
        elif getattr(app, "app_dir", ""):
            app_dir = str(app.app_dir)
        else:
            from petcore.consts import APP_DIR
            app_dir = str(APP_DIR)
        if not app_dir:
            return ""
        from petcore.memory.persona_evolution import PersonaEvolutionStore
        return PersonaEvolutionStore(app_dir).format_runtime_context(limit=6) or ""
    except Exception as exc:
        LOG.debug("[companion_polish] 读取自生长人设上下文失败: %s", redact_sensitive(str(exc)))
        return ""


def _read_partner_style(app: Any) -> str:
    """从 cfg['partner'] 安全提取精简人设口吻（<=220 字），异常返回空串。"""
    try:
        cfg = getattr(app, "cfg", None)
        if not isinstance(cfg, dict):
            return ""
        partner = cfg.get("partner")
        if not isinstance(partner, dict):
            return ""
        bits: list[str] = []
        for key in ("personality", "speech", "rules"):
            raw = partner.get(key)
            if isinstance(raw, str) and raw.strip():
                bits.append(raw.strip())
            elif isinstance(raw, (list, tuple)):
                items = [str(x).strip() for x in raw if str(x).strip()]
                if items:
                    bits.append("；".join(items))
        return redact_sensitive("\n".join(bits))[:220]
    except Exception as exc:
        LOG.debug("[companion_polish] 读取 partner 人设失败: %s", redact_sensitive(str(exc)))
        return ""


def build_runtime_polish_callable(app: Any) -> Callable[[str, float], str] | None:
    """构造主动搭话轻量 LLM 润色回调；测试模式/离线/缺配置返回 None。"""
    explicit = getattr(app, "_companion_polish_fn", None)
    if callable(explicit):
        return explicit

    if _is_test_mode(app):
        return None

    cfg = getattr(app, "cfg", None)
    if getattr(app, "offline", False) or (isinstance(cfg, dict) and cfg.get("offline")):
        return None
    if isinstance(cfg, dict) and cfg.get("companion_polish_enabled") is False:
        return None

    base, key, model = _resolve_chat_creds(app)
    if not (base and key and model):
        return None

    call_chat_fn = _resolve_call_chat(app)
    if call_chat_fn is None:
        return None

    def _call_polish(prompt: str, timeout_sec: float = 3.0) -> str:
        eff_timeout = max(0.2, min(float(timeout_sec or 3.0), 3.0))
        try:
            text, err = call_chat_fn(
                base,
                key,
                model,
                _POLISH_SYSTEM_PROMPT,
                prompt,
                timeout=eff_timeout,
                max_tokens=100,
                temperature=0.7,
            )
            if err:
                LOG.debug("[companion_polish] 轻润色请求失败: %s", redact_sensitive(str(err)))
                return ""
            return str(text or "").strip()
        except Exception as exc:
            LOG.debug(
                "[companion_polish] 轻润色调用异常: %s: %s",
                type(exc).__name__,
                redact_sensitive(str(exc)),
            )
            return ""

    return _call_polish


def _safe_deliver(
    app: Any,
    deliver_fn: Callable[[str], None],
    final_msg: str,
    *,
    via_main: bool,
) -> None:
    def _run() -> None:
        try:
            deliver_fn(final_msg)
        except Exception as exc:
            LOG.debug(
                "[companion_polish] 投递润色消息异常: %s: %s",
                type(exc).__name__,
                redact_sensitive(str(exc)),
            )

    if via_main:
        dispatch_fn = getattr(app, "_dispatch_to_main", None)
        if callable(dispatch_fn):
            try:
                dispatch_fn(_run)
                return
            except Exception as exc:
                LOG.debug(
                    "[companion_polish] 切回主线程失败，尝试直接投递: %s",
                    redact_sensitive(str(exc)),
                )
    _run()


_ORAL_HINT = "用自然口语表达，不要用书名号或「」套话"


def _strip_quotes(text: str) -> str:
    return str(text or "").replace("「", "").replace("」", "")


def _run_sync_polish(
    app: Any,
    base_msg: str,
    cap_name: str,
    hints: str,
    merged_facts: Sequence[str],
    llm_fn: Any,
    eff_timeout: float,
    deliver_fn: Callable[[str], None],
    fallback_on_fail: bool,
) -> str:
    if llm_fn is None:
        if not fallback_on_fail:
            LOG.info("[主动] 模型不可用/超时，静默放弃本次搭话（cap=%s）", cap_name)
            return ""
        fb = _strip_quotes(base_msg)
        _safe_deliver(app, deliver_fn, fb, via_main=False)
        return fb
    llm_state = [False]

    def _tracked_llm(prompt: str, timeout: float) -> str:
        out = llm_fn(prompt, timeout)
        if str(out or "").strip():
            llm_state[0] = True
        return out

    try:
        polished = polish_proactive_line(
            base_msg,
            kind=cap_name,
            context_hints=hints,
            evolution_ctx=_read_evolution_ctx(app),
            llm_callable=_tracked_llm,
            timeout_sec=eff_timeout,
            preserve_facts=merged_facts,
            partner_style=_read_partner_style(app),
        )
    except Exception as exc:
        LOG.debug("[companion_polish] 同步轻润色异常: %s", redact_sensitive(str(exc)))
        polished = ""
    if llm_state[0] and polished and polished != base_msg:
        _safe_deliver(app, deliver_fn, polished, via_main=False)
        return polished
    if not fallback_on_fail:
        LOG.info("[主动] 模型不可用/超时，静默放弃本次搭话（cap=%s）", cap_name)
        return ""
    fb = _strip_quotes(base_msg)
    _safe_deliver(app, deliver_fn, fb, via_main=False)
    return fb


def _start_async_polish(
    app: Any,
    base_msg: str,
    cap_name: str,
    hints: str,
    merged_facts: Sequence[str],
    llm_fn: Any,
    eff_timeout: float,
    deliver_fn: Callable[[str], None],
    fallback_on_fail: bool,
) -> None:
    def _coordinator() -> None:
        done_ev = threading.Event()
        result_box: list[str | None] = [None]
        llm_state = [False]
        evolution_ctx = _read_evolution_ctx(app)
        partner_style = _read_partner_style(app)

        def _tracked_llm(prompt: str, timeout: float) -> str:
            out = llm_fn(prompt, timeout)
            if str(out or "").strip():
                llm_state[0] = True
            return out

        def _worker() -> None:
            try:
                polished = polish_proactive_line(
                    base_msg,
                    kind=cap_name,
                    context_hints=hints,
                    evolution_ctx=evolution_ctx,
                    llm_callable=_tracked_llm,
                    timeout_sec=eff_timeout,
                    preserve_facts=merged_facts,
                    partner_style=partner_style,
                )
                if llm_state[0] and polished and polished != base_msg:
                    result_box[0] = polished
            except Exception as exc:
                LOG.debug("[companion_polish] 后台润色线程异常: %s", redact_sensitive(str(exc)))
            finally:
                done_ev.set()

        worker = threading.Thread(target=_worker, name="dfy-companion-polish-worker", daemon=True)
        worker.start()
        finished = done_ev.wait(timeout=eff_timeout)
        if finished and result_box[0]:
            final_msg = result_box[0]
        else:
            if not fallback_on_fail:
                LOG.info("[主动] 模型不可用/超时，静默放弃本次搭话（cap=%s）", cap_name)
                return
            final_msg = _strip_quotes(base_msg)
        _safe_deliver(app, deliver_fn, final_msg, via_main=True)

    threading.Thread(target=_coordinator, name="dfy-companion-polish", daemon=True).start()


def dispatch_companion_message(
    app: Any,
    raw_msg: str,
    *,
    cap_name: str,
    quick_options: list[str] | None = None,
    deliver_fn: Callable[[str], None],
    async_mode: bool = True,
    timeout_sec: float = 10.0,
    preserve_facts: Sequence[str] = (),
    context_hints: str = "",
    fallback_on_fail: bool = True,
) -> str:
    """对主动搭话消息执行同步或后台异步轻润色。"""
    _ = quick_options
    base_msg = clean_pet_text(raw_msg)
    if not base_msg:
        return ""
    merged_facts = _merge_facts(base_msg, cap_name, preserve_facts)
    llm_fn = build_runtime_polish_callable(app)
    eff_timeout = max(0.05, float(timeout_sec or 10.0))
    hints = (context_hints + "；" if context_hints else "") + _ORAL_HINT
    if not async_mode or llm_fn is None:
        return _run_sync_polish(
            app, base_msg, cap_name, hints, merged_facts, llm_fn, eff_timeout, deliver_fn, fallback_on_fail
        )
    _start_async_polish(
        app, base_msg, cap_name, hints, merged_facts, llm_fn, eff_timeout, deliver_fn, fallback_on_fail
    )
    return base_msg


__all__ = [
    "build_runtime_polish_callable",
    "dispatch_companion_message",
    "extract_preserve_facts",
]
