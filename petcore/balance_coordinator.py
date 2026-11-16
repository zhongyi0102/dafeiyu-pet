# -*- coding: utf-8 -*-
"""手动余额查询的配置、请求协调和结果汇总，不维护自动轮询。

保留PetApp的配置/运行状态和原回调入口，工作线程工厂由调用方注入。
请求协议仍在balance_worker；不依赖设置、聊天窗口或主入口。
"""
import logging
import time

from petcore.consts import log


class BalanceCoordinator:
    def __init__(self, app, worker_factory):
        self.app = app
        self.worker_factory = worker_factory

    def _balance_cfg(self):
        """余额配置：只保留查询范围与上次结果（auto / interval_min 已废弃）。"""
        b = self.app.cfg.get("balance")
        if not isinstance(b, dict):
            b = {}
        prov = str(b.get("provider") or "auto").lower()
        if prov not in ("auto", "deepseek", "zhipu"):
            prov = "auto"
        return {
            "last_value": b.get("last_value"),
            "last_time": b.get("last_time"),
            "provider": prov,
        }

    def _balance_provider(self):
        """决定这次查哪家：显式配置优先，auto 时看哪个 Key 有值。"""
        cfg = self.app._balance_cfg()
        p = cfg.get("provider") or "auto"
        if p in ("deepseek", "zhipu"):
            return p
        # auto：优先智谱（若配了视觉 Key），否则 DeepSeek
        ls = self.app.cfg.get("look_screen") or {}
        if (ls.get("vision_key") or "").strip():
            return "zhipu"
        return "deepseek"

    def _balance_key(self, provider):
        """取对应服务商的 Key。"""
        if provider == "zhipu":
            ls = self.app.cfg.get("look_screen") or {}
            return (ls.get("vision_key") or "").strip()
        return (self.app.cfg.get("ds_api_key") or "").strip()

    def _save_balance_cfg(self, patch):
        b = self.app.cfg.get("balance")
        if not isinstance(b, dict):
            b = {}
        b.update(patch)
        self.app.cfg["balance"] = b
        self.app.save_cfg()

    def query_balance(self, manual=True, on_done=None):
        """查询余额：按配置范围查 DeepSeek / 智谱，结果通过 on_done 回调。

        只在用户主动触发时调用（托盘菜单 / 设置页「立即查询」），
        启动时不查、不做后台轮询。

        on_done(parts, ok_count, total) 在主线程回调：
          parts     —— 形如 ["DeepSeek ¥18.40", "智谱 未配置"]
          ok_count  —— 成功拿到金额的家数
          total     —— 成功金额合计
        """
        running = [w for w in self.app.balance_workers if w is not None and w.isRunning()]
        if running:
            if manual:
                self.app.say_main("正在查余额，稍等一下…")
            if callable(on_done):
                on_done([], 0, 0.0)
            return
        # 收集要查的服务商（有 Key 的才查）
        targets = []
        scope = (self.app._balance_cfg().get("provider") or "auto")
        if scope == "deepseek":
            order = ("deepseek",)
        elif scope == "zhipu":
            order = ("zhipu",)
        else:
            order = ("deepseek", "zhipu")   # 两家同时查
        # DeepSeek 余额接口只对 api.deepseek.com 有效
        _cb = (self.app.cfg.get("chat_base") or "").strip().lower()
        _deepseek_ok = ("deepseek" in _cb) if _cb else True
        for prov in order:
            if prov == "deepseek" and not _deepseek_ok:
                continue
            key = self.app._balance_key(prov)
            if key:
                targets.append((prov, key))

        if not targets:
            if manual:
                if not _deepseek_ok and scope == "deepseek":
                    self.app.say_main("当前聊天服务商不支持查询余额哦~"
                                  "（只有 DeepSeek 和智谱能查）")
                else:
                    self.app.say_main("还没设置 API Key：右键桌宠 →「设置…」→"
                                  "「聊天」页的「聊天模型」分组"
                                  "（智谱 Key 在「看屏幕 / 视觉」分组）")
            if callable(on_done):
                on_done([], 0, 0.0)
            return

        self.app.balance_workers = []
        self.app._balance_results = {}
        self.app._balance_pending = len(targets)
        self.app._balance_on_done = on_done if callable(on_done) else None
        self.app._balance_scope = scope
        self.app._balance_deepseek_ok = _deepseek_ok
        for prov, key in targets:
            w = self.worker_factory(key, provider=prov)
            w.done.connect(lambda amt, meta, pv=prov: self.app._on_one_balance(pv, True, amt, meta))
            w.failed.connect(lambda msg, pv=prov: self.app._on_one_balance(pv, False, None, msg))
            self.app.balance_workers.append(w)
            w.start()

    def _on_one_balance(self, provider, ok, amount, payload):
        """单家结果回来：先存着，等全部回来再统一播报。"""
        self.app._balance_results[provider] = (ok, amount, payload)
        self.app._balance_pending = max(0, self.app._balance_pending - 1)
        if self.app._balance_pending > 0:
            return
        self.app._report_balances()

    def _report_balances(self):
        """把各家的余额合并成一条播报：只显示「模型 + 金额」。

        档位判断与档位专属动作已移除，这里只做文字播报 + 回调。
        """
        results = self.app._balance_results or {}
        if not results:
            return
        parts = []
        total = 0.0
        got_any = False
        scope = getattr(self.app, "_balance_scope", "auto")
        deepseek_ok = getattr(self.app, "_balance_deepseek_ok", True)
        for prov in ("deepseek", "zhipu"):
            label = "智谱" if prov == "zhipu" else "DeepSeek"
            if prov not in results:
                # 该查没查（没 Key 或范围外）→ 未配置
                if prov == "deepseek" and not deepseek_ok:
                    continue
                if scope in ("auto", prov):
                    parts.append("%s 未配置" % label)
                continue
            ok, amount, payload = results[prov]
            if not ok:
                parts.append("%s 查询失败" % label)
                continue
            got_any = True
            try:
                total += float(amount)
            except Exception as ex:
                log("[%s] %s 失败: %s: %s"
                    % (__name__, "_report_balances", type(ex).__name__, ex),
                    logging.WARNING)
            parts.append("%s ¥%.2f" % (label, amount))

        if got_any:
            self.app._save_balance_cfg({"last_value": float(total),
                                    "last_time": time.time()})

        cb = getattr(self.app, "_balance_on_done", None)
        self.app._balance_on_done = None
        if callable(cb):
            try:
                cb(parts, 1 if got_any else 0, total)
            except Exception as ex:
                log("[余额] 回调失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
            return
        # 无回调（托盘菜单触发）→ 走原来的气泡播报
        if not got_any:
            self.app.say_main("余额查询失败：" + ("；".join(parts) if parts else "未配置 Key"))
            return
        self.app.say_main(" / ".join(parts))
