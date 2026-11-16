# -*- coding: utf-8 -*-
"""聊天、视觉和余额请求共用的 HTTP 错误解释，不依赖窗口或主入口。"""
import json

from petcore.consts import mask_secrets


def http_error_message(status, body, kind="chat"):
    """沿用原错误文案，返回前统一脱敏。"""
    msg = ""
    try:
        data = json.loads(body)
        err = data.get("error") or {}
        msg = err.get("message") or data.get("message") or ""
    except Exception:
        msg = (body or "")[:200]
    low = (msg or "").lower()

    def _key_hint():
        if kind == "vision":
            return "请到 设置 →「聊天」→「看屏幕 / 视觉」重新填写视觉 Key。"
        return "请到 设置 →「聊天」→「聊天模型」重新填写聊天 Key。"

    if status == 401 or "authentication" in low or "invalid api key" in low or "api key" in low:
        return "API Key 无效或已失效。" + _key_hint()
    if status == 402 or "insufficient" in low or "balance" in low:
        return "账户余额不足（HTTP 402）。请先充值。"
    if status == 429:
        return "请求太频繁或额度用尽（HTTP 429），稍等一会儿再试。"
    if status and status >= 500:
        return mask_secrets("服务器出错了（HTTP %s）：%s" % (status, msg or "稍后再试"))
    return mask_secrets("请求失败（HTTP %s）：%s" % (status, msg or "未知错误"))
