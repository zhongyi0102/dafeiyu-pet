# -*- coding: utf-8 -*-
"""DeepSeek / 智谱余额查询线程；只负责请求与返回结果。"""
import requests
from PySide6.QtCore import QThread, Signal

from petcore.api_errors import http_error_message as _http_error_message
from petcore.consts import BALANCE_URL, BALANCE_URL_ZHIPU


def _safe_float(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default


class BalanceWorker(QThread):
    """后台查询余额：DeepSeek（GET /user/balance）或 智谱（GET /api/biz/account/...）"""
    done = Signal(float, dict)
    failed = Signal(str)

    def __init__(self, api_key, provider="deepseek"):
        super().__init__()
        self.api_key = api_key
        self.provider = (provider or "deepseek").lower()

    # ---------- DeepSeek ----------
    def _query_deepseek(self):
        headers = {"Authorization": "Bearer " + self.api_key,
                   "Accept": "application/json"}
        r = requests.get(BALANCE_URL, headers=headers, timeout=15)
        if r.status_code != 200:
            self.failed.emit(_http_error_message(r.status_code, r.text))
            return
        try:
            data = r.json()
        except Exception:
            self.failed.emit("余额接口返回的不是 JSON，可能是被劫持或代理异常")
            return
        total = None
        infos = data.get("balance_infos")
        if isinstance(infos, list) and infos:
            cur = None
            for info in infos:
                if not isinstance(info, dict):
                    continue
                try:
                    amount = float(info.get("total_balance") or 0)
                except Exception:
                    continue
                sym = str(info.get("currency") or "").upper()
                sign = "¥" if sym in ("CNY", "RMB", "¥", "") else (sym + " ")
                if cur is None or amount > cur[0]:
                    cur = (amount, sign)
            if cur is not None:
                total = cur
        if total is None:
            try:
                total = (float(data.get("total_balance") or 0), "¥")
            except Exception:
                self.failed.emit("余额接口没有返回可用金额")
                return
        self.done.emit(total[0], {"sign": total[1], "provider": "deepseek",
                                  "raw": data})

    # ---------- 智谱 ----------
    def _query_zhipu(self):
        headers = {"Authorization": "Bearer " + self.api_key,
                   "Accept": "application/json"}
        r = requests.get(BALANCE_URL_ZHIPU, headers=headers, timeout=15)
        if r.status_code != 200:
            self.failed.emit(_http_error_message(r.status_code, r.text))
            return
        try:
            data = r.json()
        except Exception:
            self.failed.emit("智谱余额接口返回的不是 JSON")
            return
        # 业务错误：{"code":404,"msg":"...","success":false}
        if isinstance(data, dict) and data.get("success") is False:
            self.failed.emit("智谱余额查询失败：%s" % (data.get("msg") or "未知错误"))
            return
        d = data.get("data") if isinstance(data, dict) else None
        if not isinstance(d, dict):
            self.failed.emit("智谱余额接口没有返回数据")
            return
        # 优先 availableBalance，退回 balance
        amount = None
        for k in ("availableBalance", "balance"):
            try:
                v = d.get(k)
                if v is not None:
                    amount = float(v)
                    break
            except Exception:
                continue
        if amount is None:
            self.failed.emit("智谱余额接口没有返回可用金额")
            return
        meta = {
            "sign": "¥",
            "provider": "zhipu",
            "raw": data,
            "recharge": _safe_float(d.get("rechargeAmount")),
            "give": _safe_float(d.get("giveAmount")),
            "spent": _safe_float(d.get("totalSpendAmount")),
        }
        self.done.emit(amount, meta)

    def run(self):
        try:
            if self.provider == "zhipu":
                self._query_zhipu()
            else:
                self._query_deepseek()
        except requests.exceptions.Timeout:
            self.failed.emit("余额查询超时（网络或接口缓慢），稍后再试")
        except requests.exceptions.RequestException as ex:
            self.failed.emit("余额查询失败（网络不通 / 代理问题）：%s" % str(ex)[:80])
        except Exception as ex:
            self.failed.emit("余额查询出错：%s" % str(ex)[:80])
