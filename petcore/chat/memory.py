# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ChatMemoryDomain:

    def notify_auto_memory_enabled(self):
        """开关打开时提示一次（只显示，不入会话历史）。"""
        try:
            self._add_bubble(
                "note",
                "自动记忆已开启，我会记住你说过的偏好，"
                "可在记忆里查看和删除。")
            self._chat_runtime['log']("[记忆] 自动记忆已开启（仅处理之后的新消息）")
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 开启提示失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].DEBUG)

    def _mem_enabled(self):
        """自动记忆总开关（features.auto_memory，默认关）。"""
        try:
            feats = self.pet.cfg.get("features") or {}
            return bool(feats.get("auto_memory"))
        except Exception:
            return False

    def _mem_is_reasoning_model(self):
        """推理型模型（带思考）跳过提取：输出里有推理内容，JSON 不可靠。"""
        try:
            _b, _k, model = self.pet._chat_cfg()
            m = (model or "").lower()
            for kw in ("reasoner", "-r1", "o1", "o3", "thinking",
                       "reasoning", "deepseek-r"):
                if kw in m:
                    return True
        except Exception:
            pass
        return False

    def _mem_reset_idle_timer(self):
        """每来一条用户消息就重置空闲计时器（单次触发）。"""
        try:
            from PySide6.QtCore import QTimer as _QT
            t = getattr(self, "_mem_idle_timer", None)
            if t is None:
                t = _QT(self)
                t.setSingleShot(True)
                t.timeout.connect(self._mem_on_idle)
                self._mem_idle_timer = t
            t.stop()
            t.start(self.MEM_IDLE_MS)
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 启动空闲计时器失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].DEBUG)

    def _mem_stop_idle_timer(self):
        try:
            t = getattr(self, "_mem_idle_timer", None)
            if t is not None:
                t.stop()
        except Exception:
            pass

    def _mem_on_idle(self):
        """空闲到点：有未处理的用户消息就提取一次。"""
        if not self._mem_enabled():
            return
        self._mem_maybe_extract(force=True)

    def _mem_pending_user_messages(self):
        """返回 (待处理片段, 新 upto)。

        只取 role=user、排除点歌/翻唱，且索引夹在合法范围内。
        """
        try:
            total = len(self.messages)
            upto = int(getattr(self, "_mem_extracted_upto", 0) or 0)
            upto = max(0, min(upto, total))
            out = []
            for m in self.messages[upto:]:
                if m.get("role") != "user":
                    continue
                c = (m.get("content") or "").strip()
                if not c:
                    continue
                if self._mem_is_sing_text(c):
                    continue
                out.append("user: " + c[:200])
            return out, total
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 收集待处理消息失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return [], len(self.messages)

    def _mem_pending_self_lines(self):
        """桌宠自述片段（assistant 回复，同一区间；仅随现有提取调用一并发送）。"""
        try:
            upto = max(0, min(int(getattr(self, "_mem_extracted_upto", 0) or 0),
                              len(self.messages)))
            out = []
            for m in self.messages[upto:]:
                c = (m.get("content") or "").strip() if m.get("role") == "assistant" else ""
                if c and isinstance(m.get("content"), str) and not self._mem_is_sing_text(c):
                    out.append("assistant: " + c[:120])
            return out[-6:]
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 收集桌宠自述失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].DEBUG)
            return []

    def _mem_maybe_extract(self, force=False):
        """检查是否需要提取。force=True 时忽略条数阈值（空闲触发）。"""
        if not self._mem_enabled():
            return
        if getattr(self, "_mem_worker", None) is not None:
            return                      # 上一轮还在跑
        if self._mem_is_reasoning_model():
            self._chat_runtime['log']("[记忆] 当前模型疑似推理型，跳过自动记忆提取")
            return
        lines, new_upto = self._mem_pending_user_messages()
        if not lines:
            return
        # 条数阈值（空闲触发时 force=True 直接通过）
        if not force and len(lines) < self.MEM_TRIGGER_COUNT:
            return
        try:
            _b, _k, _m = self.pet._chat_cfg()
            if not (_b and _k and _m):
                return
            existing = [dict(x) for x in self.pet.memory.sorted_items()]
            from petcore.memory.extract import MemoryExtractWorker
            sid = self.current_id
            w = MemoryExtractWorker(sid, new_upto, lines, existing,
                                    (_b, _k, _m),
                                    self_lines=self._mem_pending_self_lines())
            w.done.connect(self._mem_on_done)
            w.failed.connect(self._mem_on_failed)
            self._mem_worker = w
            self._mem_worker_sid = sid
            self._mem_worker_upto = new_upto
            self._chat_runtime['log']("[记忆] 开始提取：会话 %s，消息区间 [%s, %s)，待处理 %d 条"
                % (sid, getattr(self, "_mem_extracted_upto", 0), new_upto,
                   len(lines)))
            w.start()
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 启动提取线程失败（会话 %s）: %s: %s"
                % (self.current_id, type(ex).__name__, ex), self._chat_runtime['logging'].ERROR)
            self._mem_worker = None

    def _mem_apply_ops(self, ops):
        """把提取结果写进全局记忆。返回 (新增数, 强化数)。"""
        added = 0
        updated = 0
        mem = self.pet.memory
        for op in ops or []:
            kind = op.get("op")
            text = (op.get("text") or "").strip()
            if kind == "ADD":
                if mem.add(text, source="auto",
                           origin_session=getattr(self, "_mem_worker_sid", None)):
                    added += 1
            elif kind == "UPDATE":
                try:
                    mid = int(op.get("id") or 0)
                except Exception:
                    continue
                if mem.reinforce(mid, text):
                    updated += 1
            elif kind == "SELF":
                self._mem_store_self_fact(op.get("attr"), text)
        return added, updated

    def _mem_store_self_fact(self, attr, text):
        """桌宠自述事实写入 facts 账本（entity=self；失败只记日志）。"""
        import re
        attr = str(attr or '').strip().lower()
        if not re.match(r"^[a-z0-9_]{1,24}$", attr):
            return False
        try:
            from petcore import privacy
            kept, _dropped = privacy.filter_ops(
                [{"op": "SELF", "attr": attr, "text": text}])
            if not kept:
                return False
            filtered_text = str(kept[0].get("text") or "").strip()
            if not filtered_text:
                return False
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 桌宠自述隐私过滤失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return False
        try:
            import os
            from petcore.memory.fact_ledger import FactLedger
            db = os.path.join(self._chat_runtime['APP_DIR'], "memory",
                              "facts_ledger.sqlite3")
            ledger = FactLedger(db)
            try:
                ledger.upsert_fact("self", attr, filtered_text, confidence=0.6,
                                   source="self_claim")
            finally:
                ledger.close()
            return True
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 桌宠自述写入失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return False

    def _mem_on_done(self, session_id, upto, ops):
        """提取完成（主线程）：写记忆 + 推进索引。"""
        try:
            sync_ops = []
            self_ops = []
            for op in ops or []:
                if isinstance(op, dict) and op.get("op") == "SELF":
                    self_ops.append(op)
                else:
                    sync_ops.append(op)
            added, updated = self._mem_apply_ops(sync_ops)
            if self_ops:
                import threading

                def _write_self_facts(items):
                    for item in items:
                        self._mem_store_self_fact(
                            item.get("attr"), (item.get("text") or "").strip())

                threading.Thread(
                    target=_write_self_facts,
                    args=(self_ops,),
                    daemon=True,
                ).start()
            # 只有真正处理成功才推进索引（写盘失败时保持原值，下轮重试）
            if session_id == self.current_id:
                self._mem_extracted_upto = max(
                    0, min(int(upto), len(self.messages)))
                self.save_history()
            else:
                s = self._find_session(session_id)
                if s is not None:
                    s["mem_extracted_upto"] = max(
                        0, min(int(upto), len(s.get("messages") or [])))
                    self._write_sessions()
            self._chat_runtime['log']("[记忆] 提取完成：会话 %s，区间至 %s，新增 %d 条、强化 %d 条"
                % (session_id, upto, added, updated))
            try:
                self.pet.refresh_memory_dialog()
            except Exception:
                pass
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 应用提取结果失败（会话 %s）: %s: %s"
                % (session_id, type(ex).__name__, ex), self._chat_runtime['logging'].ERROR)
        finally:
            self._mem_worker = None
            self._mem_worker_sid = None
            self._mem_worker_upto = 0

    def _mem_on_failed(self, session_id, upto, msg):
        """提取失败：只记日志，不推进索引，不影响聊天。"""
        self._chat_runtime['log']("[记忆] 提取失败：会话 %s，区间至 %s，原因 %s"
            % (session_id, upto, msg), self._chat_runtime['logging'].WARNING)
        self._mem_worker = None
        self._mem_worker_sid = None
        self._mem_worker_upto = 0

    def _mem_after_user_message(self, text):
        """每条用户消息后调用：重置空闲计时 + 累计条数检查。"""
        try:
            if not self._mem_enabled():
                return
            if self._mem_is_sing_text(text or ""):
                return                  # 点歌/翻唱不计数
            self._mem_reset_idle_timer()
            self._mem_pending = int(getattr(self, "_mem_pending", 0) or 0) + 1
            if self._mem_pending >= self.MEM_TRIGGER_COUNT:
                self._mem_pending = 0
                self._mem_maybe_extract(force=True)
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 触发检查失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
