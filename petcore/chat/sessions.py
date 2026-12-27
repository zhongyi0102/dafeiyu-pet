# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ChatSessionDomain:

    def _make_session(self, title):
        now = self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")
        return {"id": self._new_id(), "title": title, "messages": [],
                "summary": "", "summarized_upto": 0,
                "mem_extracted_upto": 0, "created": now,
                "updated": now}

    def _find_session(self, sid):
        for s in self.sessions:
            if s.get("id") == sid:
                return s
        return None

    def _current_session(self):
        return self._find_session(self.current_id)

    def _normalize_session(self, raw):
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get("id") or "").strip()
        if not sid:
            return None
        msgs = raw.get("messages")
        clean = []
        if isinstance(msgs, list):
            for m in msgs:
                if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
                    item = {"role": m["role"],
                            "content": str(m.get("content") or "")}
                    # 保留语音条 / 图片 / 时间戳等附加字段，否则重开聊天全部丢失
                    for k in self._MSG_KEEP_FIELDS:
                        if k in m and m[k] is not None:
                            item[k] = m[k]
                    clean.append(item)
        title = str(raw.get("title") or "未命名").strip()[:30] or "未命名"
        now = self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")
        created = str(raw.get("created") or now)
        updated = str(raw.get("updated") or created)
        try:
            su = int(raw.get("summarized_upto") or 0)
        except Exception:
            su = 0
        su = max(0, min(su, len(clean)))
        try:
            me = int(raw.get("mem_extracted_upto") or 0)
        except Exception:
            me = 0
        me = max(0, min(me, len(clean)))
        return {"id": sid, "title": title, "messages": clean,
                "summary": str(raw.get("summary") or ""),
                "summarized_upto": su, "mem_extracted_upto": me,
                "created": created, "updated": updated}

    def _sync_session(self, touch=True):
        s = self._current_session()
        if s is None:
            return
        s["messages"] = self.messages
        s["summary"] = self.summary
        s["summarized_upto"] = int(self.summarized_upto or 0)
        s["mem_extracted_upto"] = int(
            getattr(self, "_mem_extracted_upto", 0) or 0)
        if touch:
            s["updated"] = self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")

    def _write_sessions(self):
        try:
            data = {"sessions": self.sessions, "current": self.current_id,
                    "updated": self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")}
            tmp = self._chat_runtime['CHAT_PATH'] + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                self._chat_runtime['json'].dump(data, f, ensure_ascii=False, indent=2)
            self._chat_runtime['os'].replace(tmp, self._chat_runtime['CHAT_PATH'])
        except Exception as ex:
            self._chat_runtime['log']("保存 chats.json 失败: %s" % ex, self._chat_runtime['logging'].ERROR)

    def _activate_session(self, sid):
        s = self._find_session(sid)
        if s is None:
            return False
        self.current_id = sid
        self.messages = s["messages"]
        self.summary = s.get("summary") or ""
        try:
            self.summarized_upto = int(s.get("summarized_upto") or 0)
        except Exception:
            self.summarized_upto = 0
        self.summarized_upto = max(0, min(self.summarized_upto, len(self.messages)))
        try:
            self._mem_extracted_upto = int(
                s.get("mem_extracted_upto") or 0)
        except Exception:
            self._mem_extracted_upto = 0
        self._mem_extracted_upto = max(
            0, min(self._mem_extracted_upto, len(self.messages)))
        self._mem_pending = 0
        self._render_limit = 50
        # 切换/新建会话时清空待发送附件，避免串到别的对话里
        try:
            self._pending_atts = []
            self._refresh_attach_bar()
        except Exception:
            pass
        return True

    def load_history(self):
        self.sessions = []
        self.current_id = None
        self.messages = []
        self.summary = ""
        self.summarized_upto = 0
        data = None
        if self._chat_runtime['os'].path.exists(self._chat_runtime['CHAT_PATH']):
            try:
                with open(self._chat_runtime['CHAT_PATH'], "r", encoding="utf-8") as f:
                    data = self._chat_runtime['json'].load(f)
            except Exception as ex:
                self._chat_runtime['log']("读取 chats.json 失败（将备份并新建）: %s" % ex, self._chat_runtime['logging'].ERROR)
                self._backup_chats("解析失败")
                data = None
        try:
            if isinstance(data, dict) and isinstance(data.get("sessions"), list):
                for raw in data["sessions"]:
                    s = self._normalize_session(raw)
                    if s is not None:
                        self.sessions.append(s)
                if not self.sessions:
                    self.sessions = [self._make_session(self._next_default_title())]
                ids = {s["id"] for s in self.sessions}
                cur = data.get("current")
                self.current_id = cur if cur in ids else max(
                    self.sessions, key=lambda s: s.get("updated") or "")["id"]
            elif isinstance(data, dict) and isinstance(data.get("messages"), list):
                # 旧格式迁移
                self._backup_chats("旧格式迁移")
                s = self._make_session("旧对话")
                for m in data.get("messages") or []:
                    if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
                        s["messages"].append({"role": m["role"],
                                              "content": str(m.get("content") or "")})
                s["summary"] = str(data.get("summary") or "")
                try:
                    s["summarized_upto"] = int(data.get("summarized_upto") or 0)
                except Exception:
                    s["summarized_upto"] = 0
                s["summarized_upto"] = max(0, min(s["summarized_upto"], len(s["messages"])))
                s["updated"] = str(data.get("updated") or s["created"])
                self.sessions = [s]
                self.current_id = s["id"]
                self._chat_runtime['log']("chats.json 旧格式已迁移为会话「旧对话」")
            else:
                if data is not None:
                    # 形状不认识（如顶层是数组）也先备份，避免直接覆盖
                    self._backup_chats("格式无法识别")
                    self._chat_runtime['log']("chats.json 结构无法识别，已备份并新建会话", self._chat_runtime['logging'].WARNING)
                self.sessions = [self._make_session(self._next_default_title())]
                self.current_id = self.sessions[0]["id"]
        except Exception as ex:
            self._chat_runtime['log']("chats.json 迁移失败: %s" % ex, self._chat_runtime['logging'].ERROR)
            self.sessions = [self._make_session(self._next_default_title())]
            self.current_id = self.sessions[0]["id"]
        self._activate_session(self.current_id)
        # 新格式/迁移结果落盘
        try:
            self._sync_session(touch=False)
            self._write_sessions()
        except Exception as ex:
            self._chat_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "load_history", type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)

    def save_history(self):
        self._sync_session(touch=True)
        self._write_sessions()

    def _on_session_row_changed(self, row):
        if self._rebuilding or row < 0:
            return
        item = self.session_list.item(row)
        if item is None:
            return
        sid = item.data(self._chat_runtime['Qt'].ItemDataRole.UserRole)
        if not sid or sid == self.current_id:
            return
        if self.busy:
            self._refresh_combo()
            return
        self._switch_session(sid)

    def _session_context_menu(self, pos):
        """会话项右键：重命名 / 删除 / 多选批量删除。"""
        item = self.session_list.itemAt(pos)
        if item is None:
            return
        Qt = self._chat_runtime['Qt']
        sid = item.data(Qt.ItemDataRole.UserRole)
        is_header = item.data(Qt.ItemDataRole.UserRole + 2) == "header"
        m = self._chat_runtime['QMenu'](self)
        if not is_header:
            a1 = m.addAction("重命名", lambda: self._rename_session(sid))
            a2 = m.addAction("删除", lambda: self._delete_session(sid))
            exp_m = m.addMenu("导出对话")
            exp_m.addAction("导出为 Markdown (.md)…", lambda: self._export_session(sid, "md"))
            exp_m.addAction("导出为纯文本 (.txt)…", lambda: self._export_session(sid, "txt"))
        else:
            a1 = a2 = None
        m.addSeparator()
        # 多选模式（Memoh #1305 的做法）
        if self._multi_select:
            n = len(self._selected_sids())
            a_sel_all = m.addAction("全选（%d 个）" % len(self.sessions),
                                    self._select_all_sessions)
            a_del = m.addAction("删除选中的 %d 个" % n, self._delete_selected_sessions)
            a_del.setEnabled(n > 0)
            a_exit = m.addAction("退出多选", self._exit_multi_select)
        else:
            m.addAction("多选…", self._enter_multi_select)
        if self.busy:
            for a in (a1, a2):
                if a is not None:
                    a.setEnabled(False)
        m.exec(self.session_list.viewport().mapToGlobal(pos))

    def _export_session(self, sid, fmt="md"):
        """把指定会话导出为 Markdown 或 TXT 文件。"""
        try:
            sess = next((s for s in self.sessions if s.get("id") == sid), None)
            if sess is None:
                return
            from PySide6.QtWidgets import QFileDialog, QMessageBox
            from petcore.chat import search_export as CSE
            pet_name = self._chat_runtime['pet_name_from_cfg'](self.pet.cfg)
            default_name = CSE.safe_export_filename(sess.get("title") or "聊天记录", fmt)
            flt = "Markdown 文件 (*.md)" if fmt == "md" else "文本文件 (*.txt)"
            path, _ = QFileDialog.getSaveFileName(self, "导出对话", default_name, flt)
            if not path:
                return
            content = (
                CSE.export_session_markdown(sess, pet_name=pet_name)
                if fmt == "md"
                else CSE.export_session_txt(sess, pet_name=pet_name)
            )
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            QMessageBox.information(self, "导出完成", "已导出到：\n%s" % path)
        except Exception as ex:
            self._chat_runtime['log']("[聊天] 导出对话失败: %s" % ex,
                                      self._chat_runtime['logging'].WARNING)

    # ---------- 多选批量删除 ----------

    def _selected_sids(self):
        """当前选中的会话 id 列表（排除分组标题）。

        只在**多选模式**下返回选择结果 —— 非多选时列表里的「当前项高亮」
        不算选中，否则右键菜单会把当前会话误当成待删除项。
        """
        out = []
        try:
            if not getattr(self, "_multi_select", False):
                return out
            Qt = self._chat_runtime['Qt']
            for it in self.session_list.selectedItems():
                if it.data(Qt.ItemDataRole.UserRole + 2) == "header":
                    continue
                sid = it.data(Qt.ItemDataRole.UserRole)
                if sid:
                    out.append(sid)
        except Exception:
            pass
        return out

    def _enter_multi_select(self):
        """进入多选模式：列表改为可多选，并选中当前会话。"""
        try:
            self._multi_select = True
            self.session_list.setSelectionMode(
                self._chat_runtime['QAbstractItemView']
                .SelectionMode.ExtendedSelection)
            # 选中当前会话作为起点
            Qt = self._chat_runtime['Qt']
            for i in range(self.session_list.count()):
                it = self.session_list.item(i)
                if it.data(Qt.ItemDataRole.UserRole) == self.current_id:
                    it.setSelected(True)
                    break
            self._update_multi_select_hint()
            self._chat_runtime['log']("[聊天] 进入多选模式")
        except Exception as ex:
            self._chat_runtime['log']("[聊天] 进入多选失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

    def _exit_multi_select(self):
        """退出多选模式：恢复单选，清空选择。"""
        try:
            self._multi_select = False
            self.session_list.clearSelection()
            self.session_list.setSelectionMode(
                self._chat_runtime['QAbstractItemView']
                .SelectionMode.SingleSelection)
            self._update_multi_select_hint()
            # 恢复当前会话的高亮
            self._refresh_combo()
        except Exception:
            pass

    def _select_all_sessions(self):
        """全选所有会话（跳过分组标题）。"""
        try:
            Qt = self._chat_runtime['Qt']
            self.session_list.blockSignals(True)
            for i in range(self.session_list.count()):
                it = self.session_list.item(i)
                if it.data(Qt.ItemDataRole.UserRole + 2) == "header":
                    continue
                it.setSelected(True)
            self.session_list.blockSignals(False)
            self._update_multi_select_hint()
        except Exception:
            pass

    def _update_multi_select_hint(self):
        """多选模式提示（写在状态行）。"""
        try:
            if not getattr(self, "_multi_select", False):
                return
            n = len(self._selected_sids())
            self._set_usage_label("多选模式：已选 %d 个 · 右键可批量删除" % n)
        except Exception:
            pass

    def _delete_selected_sessions(self):
        """批量删除选中的会话。"""
        if self.busy:
            return
        sids = self._selected_sids()
        if not sids:
            return
        QMB = self._chat_runtime['QMessageBox']
        ret = QMB.question(
            self, "批量删除",
            "确定删除选中的 %d 个对话吗？\n（聊天记录与附件会被删除，不可恢复）" % len(sids),
            QMB.StandardButton.Yes | QMB.StandardButton.No,
            QMB.StandardButton.No)
        if ret != QMB.StandardButton.Yes:
            return

        sid_set = set(sids)
        # 先清附件
        for sid in sids:
            try:
                from petcore.chat import attach as CA
                CA.delete_session_images(self._chat_runtime['APP_DIR'], sid)
            except Exception:
                pass

        self.sessions = [x for x in self.sessions if x.get("id") not in sid_set]

        # 会话被删空 → 新建一个
        if not self.sessions:
            self.sessions = [self._make_session(self._next_default_title())]
            self._activate_session(self.sessions[0]["id"])
        elif self.current_id in sid_set:
            # 当前会话被删 → 切到最近的
            recent = max(self.sessions, key=lambda x: x.get("updated") or "")
            self._activate_session(recent["id"])

        self._render_current_session()
        self._write_sessions()
        # 关键：删除后必须复位多选状态（Memoh #1305 修过的那个 bug）
        self._multi_select = False
        self.session_list.clearSelection()
        self.session_list.setSelectionMode(
            self._chat_runtime['QAbstractItemView']
            .SelectionMode.SingleSelection)
        self._refresh_combo()
        self._set_usage_label("")
        self._update_busy_ui()
        self._chat_runtime['log']("[聊天] 批量删除 %d 个会话" % len(sids))

    def _switch_session(self, sid):
        if self.busy or not sid or sid == self.current_id:
            return
        self._sync_session(touch=False)
        if not self._activate_session(sid):
            return
        self._render_current_session()
        self._set_usage_label("")
        # 切换时顺手清理多余空会话
        self._trim_empty_sessions()
        self._write_sessions()
        self._refresh_combo()
        self._update_busy_ui()

    def open_growth_journal(self):
        """确保「大肥鱼成长日志」会话存在并切换到该会话（不破坏其他会话）。"""
        if getattr(self, "busy", False):
            return None
        from petcore.memory.growth_journal import GROWTH_SESSION_ID, GrowthJournal

        rt = getattr(self, "_chat_runtime", None) or {}
        app_dir = rt.get("APP_DIR") or getattr(getattr(self, "pet", None), "_app_runtime", {}).get("APP_DIR")
        if not app_dir:
            from petcore.consts import APP_DIR as _APP_DIR
            app_dir = _APP_DIR
        self._sync_session(touch=False)
        disk_sess = GrowthJournal(app_dir).ensure_session()
        norm = self._normalize_session(disk_sess)
        if norm is None:
            return None
        existing = self._find_session(GROWTH_SESSION_ID)
        if existing is None:
            self.sessions.append(norm)
        else:
            existing["title"] = norm["title"]
            if len(norm.get("messages") or []) >= len(existing.get("messages") or []):
                existing["messages"] = norm["messages"]
                existing["updated"] = norm.get("updated") or existing.get("updated")
        if not self._activate_session(GROWTH_SESSION_ID):
            return None
        self._render_current_session()
        self._set_usage_label("")
        self._write_sessions()
        self._refresh_combo()
        self._update_busy_ui()
        app = getattr(self, "pet", None)
        if app is not None:
            app._growth_journal_unread = False
            try:
                from petcore.island.companion_sync import refresh_island_companion_header
                refresh_island_companion_header(app)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("[chat.sessions] 打开成长日志刷新灵动岛失败: %s", exc)
        return self._current_session()

    def _trim_empty_sessions(self):
        """清理多余的空会话，只保留「最近一个」空会话。

        规则：
          - 有消息的会话一律保留；
          - 空会话只留 updated 最新的那一个；
          - 如果当前会话是空会话且被保留，保持不变；
          - 如果当前会话被删掉（理论上不会，因为留的是最新的），切到最近的。
        返回被删掉的数量。
        """
        if not self.sessions:
            return 0
        empties = [x for x in self.sessions if self._session_is_empty(x)]
        if len(empties) <= 1:
            return 0
        # 保留 updated 最新的空会话
        keep = max(empties, key=lambda x: x.get("updated") or "")
        removed = 0
        out = []
        for x in self.sessions:
            if x is keep or not self._session_is_empty(x):
                out.append(x)
            else:
                removed += 1
        if removed:
            self.sessions = out
            # 当前会话被清理了 → 切到保留的那个
            if not any(x.get("id") == self.current_id for x in self.sessions):
                self._activate_session(keep["id"])
                self._render_current_session()
            self._chat_runtime['log']("[聊天] 清理多余空会话 %d 个" % removed)
        return removed

    def _new_session(self):
        """新建会话。当前会话还是空的就直接复用，只把焦点放回输入框。"""
        if self.busy:
            return
        self._sync_session(touch=False)
        cur = self._current_session()
        # 当前会话没有任何消息 → 不新建，直接聚焦输入框
        if self._session_is_empty(cur):
            # 待发送附件也不保留（用户点「新对话」就是要干净的开端）
            try:
                self._pending_atts = []
                self._refresh_attach_bar()
            except Exception:
                pass
            self._render_current_session()
            self._refresh_combo()
            self._update_busy_ui()
            self.input.setFocus()
            return
        s = self._make_session(self._next_default_title())
        self.sessions.append(s)
        self._activate_session(s["id"])
        self._inject_greeting(s)
        self._render_current_session()
        self._set_usage_label("")
        self._write_sessions()
        self._refresh_combo()
        self._update_busy_ui()
        self.input.setFocus()

    def _rename_session(self, sid):
        if self.busy:
            return
        s = self._find_session(sid)
        if s is None:
            return
        text, ok = self._chat_runtime['QInputDialog'].getText(self, "重命名对话", "会话名称（最多 30 字）：",
                                        self._chat_runtime['QLineEdit'].EchoMode.Normal, s.get("title") or "")
        if not ok:
            return
        t = (text or "").strip()
        if not t:
            self._chat_runtime['QMessageBox'].warning(self, "重命名对话", "名称不能为空")
            return
        s["title"] = t[:30]
        s["updated"] = self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")
        self._write_sessions()
        self._refresh_combo()

    def _delete_session(self, sid):
        """删除指定会话（右键菜单用）。"""
        if self.busy:
            return
        s = self._find_session(sid)
        if s is None:
            return
        ret = self._chat_runtime['QMessageBox'].question(
            self, "删除对话",
            "确定删除对话「%s」吗？\n\n"
            "· 该对话的聊天记录与附件会被删除，不可恢复\n"
            "· 已提取的「长期记忆」会保留（记忆独立于对话，跨会话生效）\n\n"
            "想一并清掉记忆：聊天窗口右上「设置」→「长期记忆…」里删除对应条目。"
            % s.get("title", ""),
            self._chat_runtime['QMessageBox'].StandardButton.Yes
            | self._chat_runtime['QMessageBox'].StandardButton.No,
            self._chat_runtime['QMessageBox'].StandardButton.No)
        if ret != self._chat_runtime['QMessageBox'].StandardButton.Yes:
            return
        self.sessions = [x for x in self.sessions if x.get("id") != sid]
        # 同时清理该会话的附件缩略图
        try:
            from petcore.chat import attach as CA
            n = CA.delete_session_images(self._chat_runtime['APP_DIR'], sid)
            if n:
                self._chat_runtime['log']("[聊天] 已清理会话 %s 的 %d 个附件图片" % (sid, n))
        except Exception as ex:
            self._chat_runtime['log']("[聊天] 清理附件图片失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
        if not self.sessions:
            self.sessions = [self._make_session(self._next_default_title())]
            self._activate_session(self.sessions[0]["id"])
        elif sid == self.current_id:
            recent = max(self.sessions, key=lambda x: x.get("updated") or "")
            self._activate_session(recent["id"])
        self._render_current_session()
        self._set_usage_label("")
        self._write_sessions()
        self._refresh_combo()
        self._update_busy_ui()

    def append_external_to_session(self, sid, role, text, notice=None,
                                   image_path=None, voice_path=None,
                                   voice_sec=0.0, voice_text="", ts=None):
        """把消息写进指定会话（不依赖当前显示），用于记忆回访。

        若该会话正在显示，同时渲染气泡；否则只落盘。
        """
        try:
            s = self._find_session(sid)
            if s is None:
                self._chat_runtime['log']("[记忆] 目标会话不存在: %s" % sid)
                return None
            msg = {"role": role, "content": text,
                   "ts": float(ts or self._chat_runtime['time'].time())}
            if image_path:
                msg["image"] = image_path
            if voice_path:
                msg["voice"] = voice_path
                msg["voice_sec"] = float(voice_sec or 0.0)
                msg["voice_text"] = voice_text or ""
            s.setdefault("messages", []).append(msg)
            s["updated"] = self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")
            # 正在显示该会话 → 同步渲染
            if sid == self.current_id:
                self.messages = s["messages"]
                try:
                    if role == "user" and self._chat_runtime['_is_proactive_placeholder'](text):
                        from petcore.chat.format import _proactive_notice_text as _nt
                        from petcore.chat.message_view import _add_proactive_divider as _ad
                        _ad(self, _nt(text))
                    else:
                        self.render_message(role, text,
                                            image_path=image_path,
                                            voice_path=voice_path,
                                            voice_sec=voice_sec,
                                            voice_text=voice_text,
                                            ts=msg["ts"])
                    self._scroll_bottom()
                except Exception as ex:
                    self._chat_runtime['log']("[记忆] 渲染回访消息失败: %s: %s"
                        % (type(ex).__name__, ex), self._chat_runtime['logging'].DEBUG)
            self.save_history()
            return msg
        except Exception as ex:
            self._chat_runtime['log']("[记忆] 写入指定会话失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return None

    def _render_current_session(self):
        """只渲染当前会话；消息多时先渲染最近 50 条，上方给「加载更早消息」"""
        self._hide_typing()
        self.current_bubble = None
        self.current_text = ""
        self._clear_bubbles()
        self._last_msg_ts = None
        total = len(self.messages)
        self._render_from = max(0, total - max(1, self._render_limit))
        if self._render_from > 0:
            self.msg_layout.insertWidget(0, self.load_more_btn)
        self._repair_voice_msgs()
        # 找回 cover_cache 里未被引用的翻唱成品（旧版本/异常导致的丢失）
        try:
            self._relink_cover_songs()
        except Exception:
            pass
        # 跳过占位 user 消息（历史保留供 API 角色交替），改插居中灰色提示条
        for m in self.messages[self._render_from:]:
            _role = m.get("role", "assistant")
            _content = m.get("content", "")
            if _role == "user" and self._chat_runtime['_is_proactive_placeholder'](_content):
                from petcore.chat.format import _proactive_notice_text as _nt
                from petcore.chat.message_view import _add_proactive_divider as _ad
                _ad(self, _nt(_content))
                continue        # 不渲染占位气泡
            self.render_message(_role, _content,
                                image_path=m.get("image"),
                                voice_path=m.get("voice"),
                                voice_sec=m.get("voice_sec") or 0.0,
                                voice_text=m.get("voice_text") or "",
                                ts=m.get("ts"),
                                attachments=m.get("attachments"),
                                msg_ref=m,
                                traces=m.get("traces"),
                                quote=m.get("quote"),
                                sticker=m.get("sticker"))
        # 若翻唱任务仍在跑、且当前渲染的正是发起会话，补回状态气泡
        self._restore_cover_status()
        self._update_empty_state()
        self._scroll_bottom()
        # 渲染新会话时同步刷新删除按钮可用性（空对话不可删）
        try:
            self._update_busy_ui()
        except Exception:
            pass

    def _relink_cover_songs(self):
        """把 cover_cache 里未被引用的翻唱成品挂回聊天历史。

        场景：翻唱在旧版本生成时 voice 引用没写进历史，或者中途异常。
        按「🎵 歌名」标题就近匹配；完全找不到宿主的跳过（避免乱挂）。
        每次打开聊天窗口时执行一次。
        """
        try:
            import os as _os
            base = _os.path.join(_os.path.dirname(
                _os.path.abspath(self._chat_runtime['__file__'])), _os.pardir, "cover_cache")
            base = _os.path.normpath(base)
            if not _os.path.isdir(base):
                return 0
            # 收集所有已引用的 voice 路径
            used = set()
            for s in (self.pet.cfg.get("_chat_sessions_all") or []):
                pass
            used = set()
            for sess in self._all_sessions():
                for msg in (sess.get("messages") or []):
                    v = msg.get("voice")
                    if v:
                        used.add(_os.path.normcase(_os.path.normpath(v)))
            # 扫描成品
            products = []
            for root, _dirs, files in _os.walk(base):
                for f in files:
                    if f.endswith("_翻唱.wav"):
                        fp = _os.path.join(root, f)
                        if _os.path.normcase(fp) not in used:
                            products.append(fp)
            if not products:
                return 0
            # 按修改时间排序（旧→新）
            products.sort(key=lambda x: _os.path.getmtime(x))
            relinked = 0
            for fp in products:
                fname = _os.path.basename(fp)
                # 从文件名提取歌名：XXX_YYYYMMDD_HHMMSS_翻唱.wav 或 XXX_翻唱.wav
                stem = fname[:-len("_翻唱.wav")]
                song = stem.split("_")[0] if "_" in stem else stem
                # 剥掉查询残留符号（如「·指纹」的中点）
                song = song.lstrip("·•・. ")
                if not song:
                    continue
                # 找含「🎵 歌名」的 assistant 消息
                host = None
                for sess in self._all_sessions():
                    for msg in (sess.get("messages") or []):
                        if (msg.get("role") == "assistant"
                                and not msg.get("voice")
                                and "🎵" in (msg.get("content") or "")
                                and song in (msg.get("content") or "")):
                            host = (sess, msg)
                            break
                    if host:
                        break
                if host is None:
                    continue
                sess, msg = host
                try:
                    import wave as _w
                    with _w.open(fp, "rb") as w:
                        sec = w.getnframes() / float(w.getframerate() or 1)
                except Exception:
                    sec = 1.0
                msg["voice"] = fp
                msg["voice_sec"] = max(1.0, sec)
                relinked += 1
                self._chat_runtime['log']("[翻唱] 找回未引用的成品: %s -> %r" % (fname, song))
            if relinked:
                self.save_history()
                # 重新渲染当前会话，让语音条出现
                self._render_current_session()
                self._chat_runtime['log']("[翻唱] 共找回 %d 条语音" % relinked)
            return relinked
        except Exception as ex:
            self._chat_runtime['log']("[翻唱] 找回失败: %s: %s" % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)
            return 0

    def _all_sessions(self):
        """所有会话（当前 + 存档）。"""
        try:
            return self.sessions or []
        except Exception:
            return []

    def _repair_voice_msgs(self):
        """修复历史里缺 voice 字段的唱歌消息（老版本写入的）。

        早期版本只写了「🎵 唱给你听」文字，没存语音文件路径，
        导致重开聊天看不到语音条。这里按时间就近匹配 voice_cache
        里的文件补上，让老消息也能点播放。
        """
        try:
            import glob
            _os = self._chat_runtime['os']
            # 语音文件已迁到 data\voice\cache；旧位置（项目根 voice_cache）
            # 也要一起扫，否则迁移前的老消息补不上语音路径。
            _C = self._chat_runtime.get('consts')
            if _C is not None:
                cache_dir = _C.VOICE_CACHE_DIR
                legacy_dir = _os.path.join(_C.APP_DIR, "voice_cache")
            else:
                _root = _os.path.dirname(_os.path.dirname(
                    _os.path.abspath(self._chat_runtime['__file__'])))
                cache_dir = _os.path.join(_root, "data", "voice", "cache")
                legacy_dir = _os.path.join(_root, "voice_cache")
            files = []
            for _d in (cache_dir, legacy_dir):
                if _os.path.isdir(_d):
                    files.extend(glob.glob(_os.path.join(_d, "*.wav")))
            files = sorted(files)
            if not files:
                return
            changed = False
            used = set()
            for m in self.messages:
                if m.get("voice"):
                    continue
                if "唱给你听" not in (m.get("content") or ""):
                    continue
                ts = m.get("ts")
                best, best_d = None, None
                for f in files:
                    if f in used:
                        continue
                    if ts:
                        # 有 ts：按时间就近匹配（10 分钟内）
                        base = self._chat_runtime['os'].path.basename(f).replace(".wav", "")
                        try:
                            import datetime
                            ft = datetime.datetime.strptime(
                                base, "%Y%m%d_%H%M%S").timestamp()
                        except Exception:
                            continue
                        d = abs(ft - float(ts))
                        if d > 600:
                            continue
                        if best_d is None or d < best_d:
                            best, best_d = f, d
                    else:
                        # 没有 ts（老数据）：按顺序领一个没用过的
                        best = f
                        break
                if best:
                    m["voice"] = best
                    m["voice_sec"] = max(1.0, self._chat_runtime['_wav_duration'](best))
                    used.add(best)
                    changed = True
                    self._chat_runtime['log']("[聊天] 已为历史语音消息补上文件：%s" % best)
            if changed:
                self.save_history()
        except Exception as ex:
            self._chat_runtime['log']("[聊天] 修复历史语音消息失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

    def _load_earlier(self):
        try:
            sb = self.scroll.verticalScrollBar()
            keep = sb.value()
        except Exception:
            keep = 0
        self._render_limit += 50
        self._render_current_session()
        try:
            self._chat_runtime['QTimer'].singleShot(0, lambda v=keep: self.scroll.verticalScrollBar().setValue(v))
        except Exception as ex:
            self._chat_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_load_earlier", type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)

    def _session_cost(self):
        """本会话估算花费（元）。按 DeepSeek 定价粗略折算。"""
        try:
            u = self.pet.cfg.get("usage") or {}
            hit = int(u.get("prompt_cache_hit_tokens", 0) or 0)
            miss = int(u.get("prompt_cache_miss_tokens", 0) or 0)
            comp = int(u.get("completion_tokens", 0) or 0)
            # deepseek-chat: 命中 0.5 元/M，未命中 2 元/M，输出 8 元/M
            return (hit / 1e6 * 0.5 + miss / 1e6 * 2.0 + comp / 1e6 * 8.0)
        except Exception:
            return 0.0
