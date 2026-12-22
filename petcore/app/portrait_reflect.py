# -*- coding: utf-8 -*-
"""portrait_reflect.py — 活的主人画像后台自动提取（Stage 18B）。

设计依据（private-machine A18）
--------------------------------
- 单次观察不写死：统一走 user_portrait.observe_portrait(..., force=False)（CONFIRM_COUNT = 2）
- 永不触碰宪法层：绝不读写 partner.identity / personality / bottom_lines
- 严格门禁：受 features.self_reflect 开关、冷却间隔、空载检查与 DFY_TEST_MODE 保护
"""
from __future__ import annotations

import logging
import os
import time

from PySide6.QtCore import QThread, Signal

from petcore.memory import user_portrait
from petcore.timeouts import SELF_REFLECT

_log = logging.getLogger("dafeiyu")

PORTRAIT_REFLECT_MIN_GAP = 3600
MAX_LINES = 20


class PortraitReflectWorker(QThread):
    """后台非流式调用模型，从近期对话中提取主人画像候选观察。"""

    done = Signal(list)
    failed = Signal(str)

    def __init__(self, recent_lines, cfg, app_dir):
        super().__init__()
        self.recent_lines = list(recent_lines or [])
        self.base_url, self.api_key, self.model = cfg
        self.app_dir = app_dir
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        try:
            if self._stop:
                return
            if not self.recent_lines:
                self.failed.emit("无对话可提取画像")
                return

            existing = user_portrait.load_portrait(self.app_dir)
            prompt = user_portrait.build_portrait_extract_prompt(
                self.recent_lines, existing,
            )

            from petcore import http_client

            url = (self.base_url or "").rstrip("/") + "/chat/completions"
            body = {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3,
                "max_tokens": 300,
                "stream": False,
            }
            r = http_client.post_json(
                url, body, key=(self.api_key or ""), timeout=SELF_REFLECT,
            )
            if r.status_code != 200:
                self.failed.emit("HTTP %s" % r.status_code)
                return

            data = r.json()
            choices = data.get("choices") or []
            if not choices:
                self.failed.emit("无 choices")
                return

            content = (choices[0].get("message") or {}).get("content") or ""
            observations = user_portrait.parse_portrait_reply(content)
            if self._stop:
                return
            self.done.emit(observations)
        except Exception as ex:
            self.failed.emit("%s: %s" % (type(ex).__name__, str(ex)[:80]))


def apply_portrait_observations(app_dir: str, observations: list[dict]) -> list[dict]:
    """将后台提取的观察按 A18（CONFIRM_COUNT=2, force=False）写入主人画像。

    永不触碰宪法层（identity / personality / bottom_lines）。
    """
    if not app_dir or not observations:
        return []
    adopted, _state = user_portrait.observe_portrait(
        app_dir, observations, force=False,
    )
    if adopted:
        _log.info(
            "[画像] 采信 %d 条主人观察: %s",
            len(adopted),
            "；".join(x.get("text", "")[:20] for x in adopted),
        )
    else:
        _log.info("[画像] %d 条观察待二次确认", len(observations))
    return adopted


def _resolve_chat_cfg(pet) -> tuple[bool, str, str, str]:
    """解析宿主上的聊天模型配置，返回 (ready, base_url, api_key, model)。"""
    ready_fn = getattr(pet, "_proactive_chat_ready", None)
    if callable(ready_fn):
        try:
            ready, base, key, model = ready_fn()
            ok = bool(
                ready
                and str(base or "").strip()
                and str(key or "").strip()
                and str(model or "").strip()
            )
            return ok, str(base or "").strip(), str(key or "").strip(), str(model or "").strip()
        except Exception:
            return False, "", "", ""

    cfg_fn = getattr(pet, "_chat_cfg", None)
    if callable(cfg_fn):
        try:
            base, key, model = cfg_fn()
            b = str(base or "").strip()
            k = str(key or "").strip()
            m = str(model or "").strip()
            return bool(b and k and m), b, k, m
        except Exception:
            return False, "", "", ""

    cfg = getattr(pet, "cfg", None)
    if isinstance(cfg, dict):
        chat = cfg.get("chat") if isinstance(cfg.get("chat"), dict) else cfg
        b = str(chat.get("base_url") or chat.get("api_base") or "").strip()
        k = str(chat.get("api_key") or "").strip()
        m = str(chat.get("model") or "").strip()
        return bool(b and k and m), b, k, m
    return False, "", "", ""


def _resolve_app_dir(pet) -> str:
    """安全解析 APP_DIR（优先宿主运行时，回退环境变量与 consts）。"""
    rt = getattr(pet, "_app_runtime", None)
    if isinstance(rt, dict) and rt.get("APP_DIR"):
        return str(rt["APP_DIR"])
    direct = getattr(pet, "app_dir", None)
    if direct:
        return str(direct)
    env_dir = os.environ.get("DFY_APP_DIR")
    if env_dir:
        return env_dir
    try:
        from petcore import consts

        return str(consts.APP_DIR)
    except Exception:
        return ""


def maybe_trigger_portrait_reflect(
    pet,
    recent_lines: list[str],
    *,
    allow_reflect: bool | None = None,
    now: float | None = None,
) -> bool:
    """按门禁条件启动后台主人画像提取线程；满足条件并成功启动返回 True。"""
    if pet is None:
        return False

    allow = (
        bool(allow_reflect)
        if allow_reflect is not None
        else (os.environ.get("DFY_TEST_MODE") != "1")
    )
    if not allow:
        return False

    try:
        cfg = getattr(pet, "cfg", None) or {}
        if not bool((cfg.get("features") or {}).get("self_reflect")):
            return False
        if getattr(pet, "_portrait_worker", None) is not None:
            return False

        cur = time.time() if now is None else float(now)
        last_ts = float(getattr(pet, "_portrait_last_ts", 0.0) or 0.0)
        if last_ts > 0.0 and (cur - last_ts) < PORTRAIT_REFLECT_MIN_GAP:
            return False

        lines = [str(x).strip() for x in (recent_lines or []) if str(x).strip()][-MAX_LINES:]
        if not lines:
            return False

        ready, base, key, model = _resolve_chat_cfg(pet)
        if not ready:
            return False

        app_dir = _resolve_app_dir(pet)
        if not app_dir:
            return False

        worker = PortraitReflectWorker(lines, (base, key, model), app_dir)

        def _on_done(observations):
            try:
                apply_portrait_observations(app_dir, observations)
            except Exception as ex:
                _log.warning("[画像] 写入观察失败: %s: %s", type(ex).__name__, ex)

        def _on_fail(msg):
            _log.info("[画像] 后台提取失败（忽略）: %s", msg)

        def _on_finished():
            try:
                if getattr(pet, "_portrait_worker", None) is worker:
                    pet._portrait_worker = None
            except Exception:
                pass

        worker.done.connect(_on_done)
        worker.failed.connect(_on_fail)
        worker.finished.connect(_on_finished)

        pet._portrait_worker = worker
        pet._portrait_last_ts = cur
        worker.start()
        _log.info("[画像] 开始后台提取主人画像（%d 条对话）", len(lines))
        return True
    except Exception as ex:
        _log.warning("[画像] 触发提取失败: %s: %s", type(ex).__name__, ex)
        return False
