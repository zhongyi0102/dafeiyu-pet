# -*- coding: utf-8 -*-
"""聊天流式请求与前情摘要线程；不依赖聊天窗口或主入口。"""
import json
import logging
import time

import requests
from PySide6.QtCore import QThread, Signal

from petcore import http_client
from petcore import sampling
from petcore.api_errors import http_error_message as _http_error_message
from petcore.consts import (DS_BASE_URL, DS_MODEL, build_system_prompt, log,
                            model_supports_reasoning)
from petcore.timeouts import CHAT_STREAM


class ChatWorker(QThread):
    """流式请求 /chat/completions，边生成边把增量发回界面线程"""
    chunk = Signal(str)
    done = Signal(str, dict)
    action_ready = Signal(str, dict, dict)
    failed = Signal(str)

    def __init__(self, messages, api_key, max_tokens=None, base_url=None,
                 model=None, temperature=None, top_p=None, stream=True,
                 reasoning_effort=None, cfg=None, enable_agent=True,
                 dialogue_mode="text", on_micro_reaction=None):
        self.base_url = (base_url or DS_BASE_URL).rstrip("/")
        self.model = model or DS_MODEL
        super().__init__()
        self.messages = messages
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.stream = bool(stream)
        self.reasoning_effort = (reasoning_effort or "").strip()
        # 采样去退化读这个配置（None = 只看环境变量）
        self.cfg = cfg if isinstance(cfg, dict) else None
        self.enable_agent = bool(enable_agent)
        self.dialogue_mode = "voice" if dialogue_mode == "voice" else "text"
        self.on_micro_reaction = on_micro_reaction
        self.last_tool_traces = []
        self._stop = False

    def request_stop(self):
        self._stop = True

    def _sleep_cancelable(self, sec):
        """可中断等待，避免用户点停止时还要干等退避。"""
        end = time.monotonic() + float(sec)
        while time.monotonic() < end:
            if self._stop:
                return False
            time.sleep(min(0.1, max(0.0, end - time.monotonic())))
        return not self._stop

    def _post_with_retry(self, url, payload, max_retries=2):
        """对上游瞬时 429/502/503/504 与代理 SSL/连接断流做静默退避重试。"""
        backoffs = (1.2, 2.5)
        last_ex = None
        for attempt in range(max_retries + 1):
            if self._stop:
                return None
            try:
                r = http_client.post_json(url, payload, key=self.api_key,
                                          timeout=CHAT_STREAM, stream=self.stream)
            except requests.exceptions.RequestException as ex:
                last_ex = ex
                retryable = isinstance(ex, (
                    requests.exceptions.SSLError,
                    requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout,
                    requests.exceptions.ChunkedEncodingError,
                ))
                if retryable and attempt < max_retries:
                    wait = backoffs[min(attempt, len(backoffs) - 1)]
                    log("[聊天] 网络瞬时异常（%s），%.1fs 后静默重试（%d/%d）"
                        % (type(ex).__name__, wait, attempt + 1, max_retries),
                        logging.WARNING)
                    if not self._sleep_cancelable(wait):
                        return None
                    continue
                raise
            if r.status_code in (429, 502, 503, 504) and attempt < max_retries:
                wait = backoffs[min(attempt, len(backoffs) - 1)]
                log("[聊天] 上游临时繁忙（HTTP %s），%.1fs 后静默重试（%d/%d）"
                    % (r.status_code, wait, attempt + 1, max_retries),
                    logging.WARNING)
                try:
                    r.close()
                except Exception:
                    pass
                if not self._sleep_cancelable(wait):
                    return None
                continue
            return r
        if last_ex is not None:
            raise last_ex
        return None

    def _try_agent_turn(self) -> bool:
        """优先走 pydantic-ai 意图大脑（支持 read_aloud 等工具）；不可用时返回 False 无缝回退。"""
        if not self.enable_agent or self._stop:
            return False
        if any(isinstance(m, dict) and isinstance(m.get("content"), list) for m in (self.messages or ())):
            return False
        from petcore.chat import agent_brain
        res = agent_brain.run_agent_turn(
            self.messages,
            api_key=self.api_key,
            base_url=self.base_url,
            model_name=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            top_p=self.top_p,
            timeout=CHAT_STREAM,
            on_chunk=lambda d: self.chunk.emit(d) if not self._stop else None,
            should_stop=lambda: self._stop,
            mode=self.dialogue_mode,
            cfg=self.cfg,
            on_micro_reaction=self.on_micro_reaction,
        )
        if self._stop:
            return True
        if not res.used_agent:
            return False
        self.last_tool_traces = list(getattr(res, "tool_traces", None) or [])
        if res.actions:
            self.action_ready.emit(res.reply_text or "", res.actions[0].to_dict(), res.usage or {})
        else:
            self.done.emit(res.reply_text or "", res.usage or {})
        return True

    def run(self):
        full = ""
        usage = {}
        try:
            if self._try_agent_turn():
                return
            url = self.base_url + "/chat/completions"
            payload = {
                "model": self.model,
                "messages": self.messages,
                "stream": self.stream,
            }
            if self.stream:
                payload["stream_options"] = {"include_usage": True}
            if self.max_tokens:
                payload["max_tokens"] = int(self.max_tokens)
            if self.temperature is not None:
                payload["temperature"] = float(self.temperature)
            if self.top_p is not None:
                payload["top_p"] = float(self.top_p)
            # 采样去退化（默认关闭，由 sampling.is_enabled 决定）。
            # 被服务商拒绝（400/422）时自动去掉重试，不因参数炸掉对话。
            _degen = sampling.build(self.cfg)
            if _degen:
                payload.update(_degen)
            # 只有支持该参数的模型才传，避免多一次失败重试
            _use_reasoning = (bool(self.reasoning_effort)
                              and model_supports_reasoning(self.model))
            if _use_reasoning:
                payload["reasoning_effort"] = self.reasoning_effort
            elif self.reasoning_effort:
                log("[聊天] %s 不支持推理等级，本次不传"
                    % self.model, logging.DEBUG)
            r = self._post_with_retry(url, payload)
            if r is None or self._stop:
                return
            if r.status_code != 200 and _degen and sampling.should_retry_without(r.status_code):
                # 服务商不认采样参数：去掉后重试一次（不打断对话）
                log("[聊天] 采样参数被拒（HTTP %s），去掉后重试"
                    % r.status_code, logging.WARNING)
                for _k in _degen:
                    payload.pop(_k, None)
                r = http_client.post_json(url, payload, key=self.api_key,
                                          timeout=CHAT_STREAM, stream=self.stream)
            if r.status_code != 200 and _use_reasoning:
                # 服务端可能不认 reasoning_effort：去掉后重试一次
                log("[聊天] reasoning_effort 被拒（HTTP %s），去掉后重试"
                    % r.status_code, logging.WARNING)
                payload.pop("reasoning_effort", None)
                self.reasoning_effort = ""
                r = http_client.post_json(url, payload, key=self.api_key,
                                          timeout=CHAT_STREAM, stream=self.stream)
            if r.status_code != 200:
                self.failed.emit(_http_error_message(r.status_code, r.text))
                return
            r.encoding = "utf-8"

            if not self.stream:
                # 非流式：一次性拿完整结果
                try:
                    data = r.json()
                except Exception as ex:
                    self.failed.emit("响应解析失败：" + str(ex))
                    return
                usage = data.get("usage") or {}
                for ch in data.get("choices") or []:
                    full += ((ch.get("message") or {}).get("content")) or ""
                if full:
                    self.chunk.emit(full)
                self.done.emit(full, usage)
                return

            # 流式
            for line in r.iter_lines(decode_unicode=True):
                if self._stop:
                    return
                if not line:
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if obj.get("usage"):
                    usage = obj["usage"]
                for ch in obj.get("choices") or []:
                    delta = ((ch.get("delta") or {}).get("content")) or ""
                    if delta:
                        full += delta
                        self.chunk.emit(delta)
            self.done.emit(full, usage)
        except requests.exceptions.RequestException as ex:
            self.failed.emit("网络连接失败：" + str(ex) + "\n（检查网络 / 代理是否可用）")
        except Exception as ex:
            self.failed.emit("请求出错：" + str(ex))


class SummaryWorker(QThread):
    """把较早的聊天记录压缩成一段前情摘要（普通非流式请求）"""
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, prev_summary, messages, api_key, base_url=None, model=None,
                 persona=""):
        super().__init__()
        self.base_url = (base_url or DS_BASE_URL).rstrip("/")
        self.model = model or DS_MODEL
        self.prev_summary = prev_summary
        self.messages = messages
        self.api_key = api_key
        # 用户当前人设：在 run() 里动态拼 system，避免用加载时的静态默认人设
        self.persona = persona or ""
        self._stop = False

    def request_stop(self):
        self._stop = True

    def _sleep_cancelable(self, sec):
        """可中断等待，避免用户点停止时还要干等退避。"""
        end = time.monotonic() + float(sec)
        while time.monotonic() < end:
            if self._stop:
                return False
            time.sleep(min(0.1, max(0.0, end - time.monotonic())))
        return not self._stop

    def _post_with_retry(self, url, payload, max_retries=1):
        """对摘要请求瞬时 429/502/503/504 与代理 SSL/连接断流做静默退避重试。"""
        backoffs = (1.2, 2.5)
        last_ex = None
        for attempt in range(max_retries + 1):
            if self._stop:
                return None
            try:
                r = http_client.post_json(url, payload, key=self.api_key,
                                          timeout=CHAT_STREAM, stream=False)
            except requests.exceptions.RequestException as ex:
                last_ex = ex
                retryable = isinstance(ex, (
                    requests.exceptions.SSLError,
                    requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout,
                    requests.exceptions.ChunkedEncodingError,
                ))
                if retryable and attempt < max_retries:
                    wait = backoffs[min(attempt, len(backoffs) - 1)]
                    log("[摘要] 网络瞬时异常（%s），%.1fs 后静默重试（%d/%d）"
                        % (type(ex).__name__, wait, attempt + 1, max_retries),
                        logging.WARNING)
                    if not self._sleep_cancelable(wait):
                        return None
                    continue
                raise
            if r.status_code in (429, 502, 503, 504) and attempt < max_retries:
                wait = backoffs[min(attempt, len(backoffs) - 1)]
                log("[摘要] 上游临时繁忙（HTTP %s），%.1fs 后静默重试（%d/%d）"
                    % (r.status_code, wait, attempt + 1, max_retries),
                    logging.WARNING)
                try:
                    r.close()
                except Exception:
                    pass
                if not self._sleep_cancelable(wait):
                    return None
                continue
            return r
        if last_ex is not None:
            raise last_ex
        return None

    def run(self):
        try:
            lines = []
            for m in self.messages:
                who = "用户" if m.get("role") == "user" else "大肥鱼"
                lines.append(who + "：" + (m.get("content") or ""))
            prompt = ("请把下面这段较早的聊天压缩成一段不超过 400 字的前情摘要。"
                      "保留用户的称呼、喜好、正在做的事、约定过的事情等关键信息，只输出摘要本身。\n\n")
            if self.prev_summary:
                prompt += "已有摘要（可合并进去）：" + self.prev_summary + "\n\n"
            prompt += "聊天记录：\n" + "\n".join(lines)
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": build_system_prompt(self.persona)},
                    {"role": "user", "content": prompt},
                ],
            }
            r = self._post_with_retry(self.base_url + "/chat/completions", payload)
            if r is None or self._stop:
                return
            if r.status_code != 200:
                self.failed.emit(_http_error_message(r.status_code, r.text))
                return
            data = r.json()
            text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            self.done.emit((text or "").strip())
        except Exception as ex:
            self.failed.emit("整理前情摘要失败：" + str(ex))
