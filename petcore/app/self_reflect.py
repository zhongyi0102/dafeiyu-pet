# -*- coding: utf-8 -*-
"""app_self.py — 自我认知的后台更新（SelfDomain）

设计依据（private-machine A18）
--------------------------------
- 单次观察不写死（要重复出现 ≥2 次）
- 保留历史版本，可回滚
- 只写自省层，宪法层永不触碰

触发：每 N 轮对话后（默认 12 轮）在后台跑一次反思，
      产出「关于我自己的新发现」，交给 self_model.observe() 决定采信。

纯 Qt Domain：不含业务算法（算法在 petcore.self_model）。
"""

import logging
import time

from PySide6.QtCore import QThread, Signal
from petcore.timeouts import SELF_REFLECT

_log = logging.getLogger("dafeiyu")

# 每多少轮用户消息触发一次反思
REFLECT_EVERY = 12
# 两次反思之间至少隔多久（秒）
REFLECT_MIN_GAP = 3600
# 单次最多看多少条历史
MAX_LINES = 20


class SelfReflectWorker(QThread):
    """后台跑一次自我反思。"""

    done = Signal(list)      # 候选列表
    failed = Signal(str)     # 失败原因

    def __init__(self, recent_lines, cfg, now_str=None):
        super().__init__()
        self.recent_lines = list(recent_lines or [])
        self.base_url, self.api_key, self.model = cfg
        self.now_str = now_str or time.strftime("%Y-%m-%d %H:%M:%S")
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        try:
            if self._stop:
                return
            if not self.recent_lines:
                self.failed.emit("无对话可反思")
                return
            from petcore import self_model as SM
            prompt = SM.build_prompt(self.recent_lines)

            from petcore import http_client
            url = (self.base_url or "").rstrip("/") + "/chat/completions"
            body = {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3,
                "max_tokens": 300,
                "stream": False,
            }
            r = http_client.post_json(url, body, key=(self.api_key or ""),
                                      timeout=SELF_REFLECT)
            if r.status_code != 200:
                self.failed.emit("HTTP %s" % r.status_code)
                return
            data = r.json()
            choices = data.get("choices") or []
            if not choices:
                self.failed.emit("无 choices")
                return
            content = ((choices[0].get("message") or {}).get("content") or "")
            cands = SM.parse_reply(content)
            self.done.emit(cands)
        except Exception as ex:
            self.failed.emit("%s: %s" % (type(ex).__name__, str(ex)[:80]))


class SelfDomain:
    """自我认知 Domain（mixin 到 PetApp）。"""

    def _self_init(self):
        self._self_worker = None
        self._self_last_ts = 0.0
        self._self_turn_count = 0

    def self_on_turn(self):
        """每轮对话结束后调用。到点就在后台跑一次反思。

        受「功能 → 自我反思」开关控制（features.self_reflect）。
        关闭时完全不调用模型，避免静默消耗 token。
        """
        try:
            # 开关：关闭就直接返回，连计数都不累加
            if not bool((self.cfg.get("features") or {}).get("self_reflect")):
                return
            self._self_turn_count += 1
            if self._self_turn_count < REFLECT_EVERY:
                return
            now = time.time()
            if now - getattr(self, "_self_last_ts", 0.0) < REFLECT_MIN_GAP:
                return
            if getattr(self, "_self_worker", None) is not None:
                return
            self._self_turn_count = 0
            self._self_last_ts = now
            self._self_start_reflect()
        except Exception as ex:
            _log.debug("[自省] 触发失败: %s: %s", type(ex).__name__, ex)

    def _self_start_reflect(self):
        """收集最近对话，起后台线程。"""
        try:
            cw = getattr(self, "chat_window", None)
            lines = []
            if cw is not None:
                for m in (getattr(cw, "messages", None) or [])[-MAX_LINES:]:
                    txt = str(m.get("content") or "").strip()
                    if txt:
                        who = "主人" if m.get("role") == "user" else "我"
                        lines.append("%s：%s" % (who, txt[:80]))
            if not lines:
                _log.info("[自省] 跳过：没有对话")
                return

            # 取聊天模型配置
            ready, base, key, model = self._proactive_chat_ready()
            if not ready:
                _log.info("[自省] 跳过：没有可用模型")
                return

            w = SelfReflectWorker(lines, (base, key, model))
            w.done.connect(self._self_on_done)
            w.failed.connect(self._self_on_fail)
            self._self_worker = w
            self._self_t0 = time.monotonic()
            w.start()
            _log.info("[自省] 开始反思（%d 条对话）", len(lines))
        except Exception as ex:
            _log.warning("[自省] 启动失败: %s: %s", type(ex).__name__, ex)

    def _self_on_done(self, candidates):
        """反思完成：交给 self_model 决定采信。"""
        try:
            self._self_worker = None
            if not candidates:
                _log.info("[自省] 完成：本轮无新发现，耗时 %.1fs", self._self_dt())
                return
            from petcore.memory import self_care_hub as HUB
            res = HUB.apply_self_reflection(self._app_runtime['APP_DIR'], candidates)
            adopted = list(res.get("adopted") or [])
            if adopted:
                _log.info("[自省] 完成：采信 %d 条（候选 %d 条），耗时 %.1fs",
                          len(adopted), len(candidates), self._self_dt())
                # 同步进 partner.self_model（让 prompt 立刻生效）
                try:
                    self.cfg.setdefault("partner", {})["self_model"] = \
                        str(res.get("rendered_text") or "")
                    self.save_cfg()
                except Exception:
                    pass
            else:
                _log.info("[自省] 完成：%d 条候选待确认（首次观察不采信），耗时 %.1fs",
                          len(candidates), self._self_dt())
        except Exception as ex:
            _log.warning("[自省] 处理结果失败: %s: %s", type(ex).__name__, ex)

    def _self_dt(self):
        return time.monotonic() - float(getattr(self, "_self_t0", 0.0) or time.monotonic())

    def _self_on_fail(self, msg):
        self._self_worker = None
        _log.info("[自省] 失败（忽略）: %s", msg)
