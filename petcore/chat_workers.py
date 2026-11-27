# -*- coding: utf-8 -*-
"""聊天流式请求与前情摘要线程；不依赖聊天窗口或主入口。"""
import json
import logging

import requests
from PySide6.QtCore import QThread, Signal

from petcore.api_errors import http_error_message as _http_error_message
from petcore.consts import (DS_BASE_URL, DS_MODEL, build_system_prompt, log,
                            model_supports_reasoning)


class ChatWorker(QThread):
    """流式请求 /chat/completions，边生成边把增量发回界面线程"""
    chunk = Signal(str)
    done = Signal(str, dict)
    failed = Signal(str)

    def __init__(self, messages, api_key, max_tokens=None, base_url=None,
                 model=None, temperature=None, top_p=None, stream=True,
                 reasoning_effort=None):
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
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        full = ""
        usage = {}
        try:
            url = self.base_url + "/chat/completions"
            headers = {
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
            }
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
            # 只有支持该参数的模型才传，避免多一次失败重试
            _use_reasoning = (bool(self.reasoning_effort)
                              and model_supports_reasoning(self.model))
            if _use_reasoning:
                payload["reasoning_effort"] = self.reasoning_effort
            elif self.reasoning_effort:
                log("[聊天] %s 不支持推理等级，本次不传"
                    % self.model, logging.DEBUG)
            r = requests.post(url, headers=headers, json=payload,
                              stream=self.stream, timeout=180)
            if r.status_code != 200 and _use_reasoning:
                # 服务端可能不认 reasoning_effort：去掉后重试一次
                log("[聊天] reasoning_effort 被拒（HTTP %s），去掉后重试"
                    % r.status_code, logging.WARNING)
                payload.pop("reasoning_effort", None)
                self.reasoning_effort = ""
                r = requests.post(url, headers=headers, json=payload,
                                  stream=self.stream, timeout=180)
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
            headers = {
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
            }
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": build_system_prompt(self.persona)},
                    {"role": "user", "content": prompt},
                ],
            }
            r = requests.post(self.base_url + "/chat/completions", headers=headers,
                              json=payload, timeout=180)
            if r.status_code != 200:
                self.failed.emit(_http_error_message(r.status_code, r.text))
                return
            data = r.json()
            text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            self.done.emit((text or "").strip())
        except Exception as ex:
            self.failed.emit("整理前情摘要失败：" + str(ex))
