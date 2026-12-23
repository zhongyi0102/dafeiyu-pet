# -*- coding: utf-8 -*-
"""现有ChatWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class ChatAttachmentDomain:

    def _run_vision_tool_async(self, intent, target=""):
        """后台执行视觉工具，结果写回当前会话。"""
        import threading
        self.busy = True
        self._update_busy_ui()
        self._add_notice("🔍 处理中…")

        def work():
            try:
                self._vision_colors = None
                if intent == "colors":
                    # 主色：走卡片渲染，这里只取结构化数据
                    try:
                        from petcore.vision import tools as VT
                        pil = self.pet._vision_tool_shot()
                        cols = VT.dominant_colors(pil, top=8) if pil else []
                        if cols:
                            self._vision_colors = cols
                            okk, msg, path = True, "", ""
                        else:
                            okk, msg, path = False, "没看出什么颜色。", ""
                    except Exception as ex:
                        okk, msg, path = False, "出错了：%s" % str(ex)[:60], ""
                else:
                    okk, msg, path = self.pet.run_vision_tool(intent, target)
            except Exception as ex:
                okk, msg, path = False, "出错了：%s" % str(ex)[:60], ""
            try:
                self._vision_tool_done.emit(bool(okk), str(msg or ""),
                                            str(path or ""))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _on_vision_tool_done(self, okk, msg, path):
        """主线程：把视觉工具结果写进聊天。"""
        try:
            self._finish_busy()
            if okk and msg:
                # 主色提取：开场白 + 色块卡片
                colors = getattr(self, "_vision_colors", None)
                if colors:
                    self._vision_colors = None
                    self._append_color_card(colors)
                    return
                self.append_external("assistant", msg,
                                     image_path=(path or None))
                # 桌宠也说一句
                try:
                    self.pet.say_main(self._first_sentence(msg))
                except Exception:
                    pass
            else:
                self.append_external("assistant", msg or "没做成……")
        except Exception as ex:
            self._chat_runtime['log']("[视觉工具] 结果写回失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            self._finish_busy()

    def _tool_opener_line(self):
        """工具结果卡片上方的开场白：人设缓存 → 中性池 → 内置。"""
        try:
            from petcore import persona_lines as PL
            from petcore.consts import persona_from_cfg
            lines = PL.get_pool("TOOL_RESULT_OPENERS",
                                persona_from_cfg(self.pet.cfg), self._chat_runtime['APP_DIR'])
            if lines:
                return self.pet._pick_line(lines, "tool_opener",
                                           pool_name="TOOL_RESULT_OPENERS")
        except Exception:
            pass
        return "我看了一下，主要是这几种颜色。"

    def _append_color_card(self, colors):
        """写入「开场白 + 主色卡片」到当前会话。"""
        sess = self._current_session()
        if sess is None:
            return
        opener = self._tool_opener_line()
        # 开场白作为 assistant 消息落盘（卡片本身不落盘，重开时用文字版）
        text_lines = [opener, "", "页面主色："]
        for c in (colors or [])[:8]:
            text_lines.append("  %s  占 %.0f%%"
                              % (c.get("hex", "").upper(),
                                 float(c.get("ratio") or 0) * 100))
        plain = chr(10).join(text_lines)

        self.messages.append({"role": "assistant", "content": plain,
                              "ts": self._chat_runtime['time'].time()})
        sess["updated"] = self._chat_runtime['time'].strftime("%Y-%m-%d %H:%M:%S")
        self.save_history()

        # 界面：开场白气泡 + 卡片
        self.render_message("assistant", opener, ts=self._chat_runtime['time'].time())
        wrap = self._chat_runtime['QWidget']()
        h = self._chat_runtime['QHBoxLayout'](wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addSpacing(self._chat_runtime['CHAT_AVATAR_SIZE'] + 8)
        card_box = self._chat_runtime['QFrame']()
        card_box.setObjectName("Bubble")
        cv = self._chat_runtime['QVBoxLayout'](card_box)
        cv.setContentsMargins(*self._chat_runtime['CHAT_BUBBLE_PAD'])
        cv.setSpacing(0)
        cv.addWidget(self._chat_runtime['ColorCard'](colors))
        h.addWidget(card_box)
        h.addStretch(1)
        self.msg_layout.insertWidget(self.msg_layout.count() - 1, wrap)
        self._scroll_bottom()
        try:
            self.pet.say_main(opener)
        except Exception:
            pass

    def _send_with_attachments(self, text, atts):
        """带附件的发送流程（B2）。

        1) 有图片且命中本地视觉工具 → 本地处理，不调模型
        2) 有图片未命中 → 视觉模型描述 → 再交聊天模型
        3) 文本文件 → 拼进用户消息，只调聊天模型
        """
        from petcore.chat import attach as CA
        imgs = [a for a in atts if a.get("kind") == "image"]
        texts = [a for a in atts if a.get("kind") == "text"]

        # ---- 1) 图片 + 本地工具命中 ----
        if imgs:
            try:
                from petcore.vision import intent as _VI
                _vi, _vt = _VI.detect_intent(text)
            except Exception:
                _vi, _vt = "", ""
            if _vi in ("colors", "diff", "long_ocr", "foreground"):
                self._run_vision_tool_on_image(_vi, _vt, imgs[0]["src"], text)
                return

        # ---- 组装用户消息文本 ----
        msg_text = text
        for t in texts:
            msg_text = (msg_text + "\n\n" if msg_text else "") + \
                CA.format_text_attachment(t)

        # ---- 3) 只有文本文件：直接走聊天模型 ----
        if not imgs:
            self.messages.append({"role": "user", "content": msg_text,
                                  "ts": self._chat_runtime['time'].time()})
            self._maybe_auto_title(msg_text)
            self._turn_user_bubble = self.render_message(
                "user", msg_text, attachments=texts)
            self._turn_user_text = msg_text
            self.save_history()
            self._start_plain_chat(msg_text)
            return

        # ---- 2) 有图片：先视觉描述 ----
        ok, base, vkey, vmodel = self._vision_ready()
        if not ok:
            self._add_notice("先在「聊天」页配置视觉模型")
            self._finish_busy()
            return

        self.busy = True
        self._update_busy_ui()
        self.pet.chat_paused = True
        self._set_usage_label("正在看图…")
        self._show_typing()

        import threading
        sess = self._current_session()
        sid = sess.get("id") if sess else "default"
        ts = self._chat_runtime['time'].time()

        def work():
            descs = []
            err = ""
            try:
                from petcore.chat import attach as CA2
                from petcore.consts import LOOK_SCREEN_QUALITY_DEFAULT
                _ls = self.pet.cfg.get("look_screen") or {}
                side = int(_ls.get("max_side") or 1024)
                qual = int(_ls.get("quality") or LOOK_SCREEN_QUALITY_DEFAULT)
                stored = []
                for i, a in enumerate(imgs[:CA2.MAX_IMAGES]):
                    att = CA2.store_image(self._chat_runtime['APP_DIR'], sid, a["src"], ts, i,
                                          max_side=side, quality=qual)
                    stored.append(att)
                    try:
                        from petcore.chat.sticker_vault import steal_and_tag_sticker_async
                        steal_and_tag_sticker_async(
                            self._chat_runtime['APP_DIR'], att["path"],
                            cfg=self.pet.cfg, hint_text=text, source="chat_image",
                        )
                    except Exception:
                        pass
                    d, e = self._vision_describe(att["path"])
                    if e:
                        err = e
                        break
                    descs.append(d)
                if not err:
                    self._vision_attach_result = {
                        "stored": stored, "descs": descs,
                        "text": text, "texts": texts, "ts": ts}
                else:
                    self._vision_attach_result = {"error": err}
            except Exception as ex:
                self._vision_attach_result = {
                    "error": "出错了：%s" % str(ex)[:60]}
            try:
                self._vision_attach_done.emit()
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _vision_ready(self):
        """视觉模型是否可用。返回 (ok, base, key, model)。"""
        try:
            ls = self.pet.cfg.get("look_screen") or {}
            base = (ls.get("vision_base") or "").strip()
            key = (ls.get("vision_key") or "").strip()
            model = (ls.get("vision_model") or "").strip()
            return bool(base and key and model), base, key, model
        except Exception:
            return False, "", "", ""

    def _vision_describe(self, img_path):
        """调视觉模型描述一张图。返回 (描述, 错误码)。"""
        ok, base, key, model = self._vision_ready()
        if not ok:
            return "", "nokey"
        try:
            from petcore import http_client
            from petcore import image_b64
            from petcore.consts import (VISION_STYLE_DEFAULT,
                                        vision_style_suffix,
                                        LOOK_SCREEN_TIMEOUT_DEFAULT)
            _ls = self.pet.cfg.get("look_screen") or {}
            style = _ls.get("style") or VISION_STYLE_DEFAULT
            suffix = vision_style_suffix(style)
            sys_txt = (_ls.get("vision_system") or "").strip()
            if not sys_txt:
                from petcore.consts import VISION_SYSTEM_DEFAULT
                sys_txt = VISION_SYSTEM_DEFAULT
            if suffix:
                sys_txt = sys_txt + "\n\n" + suffix
            # MIME 由 image_b64 按真实字节嗅探（上游只保证"尽量转 JPEG"，
            # 压缩失败时会回退原图，硬编码 jpeg 会与实际字节不符）
            url, _mime = image_b64.to_data_url(img_path)
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_txt},
                    {"role": "user", "content": [
                        {"type": "text", "text": "描述这张图片。"},
                        {"type": "image_url",
                         "image_url": {"url": url}},
                    ]},
                ],
                "max_tokens": int(_ls.get("max_tokens") or 800),
                "temperature": 0.2,
            }
            timeout = int(_ls.get("timeout") or LOOK_SCREEN_TIMEOUT_DEFAULT)
            r = http_client.post_json(
                (base or "").rstrip("/") + "/chat/completions",
                payload, key=key, timeout=timeout)
            if r.status_code in (401, 402, 403):
                return "", "auth_rejected"
            if r.status_code != 200:
                return "", "failed"
            txt = ((r.json().get("choices") or [{}])[0]
                   .get("message", {}).get("content") or "").strip()
            if not txt:
                return "", "failed"
            return txt, ""
        except Exception as ex:
            nm = type(ex).__name__.lower()
            if "timeout" in nm:
                return "", "timeout"
            self._chat_runtime['log']("[附件] 视觉描述失败: %s: %s" % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)
            return "", "failed"

    def _on_vision_attach_done(self):
        """视觉描述完成（主线程）：拼进用户消息后走聊天模型。"""
        from petcore.chat import attach as CA
        res = getattr(self, "_vision_attach_result", None) or {}
        self._vision_attach_result = None
        self._hide_typing()

        err = res.get("error")
        if err:
            self._finish_busy()
            self._set_usage_label("")
            if err == "nokey":
                self._add_notice("先在「聊天」页配置视觉模型")
            elif err == "timeout":
                self._add_notice("看图超时了，稍后再试")
            elif err == "auth_rejected":
                self._add_notice("视觉模型服务拒绝请求，请检查 Key 或余额")
            else:
                self._add_notice("看图失败了，稍后再试")
            return

        stored = res.get("stored") or []
        descs = res.get("descs") or []
        text = res.get("text") or ""
        texts = res.get("texts") or []
        ts = res.get("ts") or self._chat_runtime['time'].time()

        # 用户消息：原文 + 图片描述占位（历史里不重发图）
        hist_parts = [text] if text else []
        for d in descs:
            hist_parts.append(CA.image_history_text(d))
        for t in texts:
            hist_parts.append(CA.format_text_attachment(t))
        hist_text = "\n\n".join(hist_parts)

        self.messages.append({
            "role": "user", "content": hist_text, "ts": ts,
            "attachments": [
                {"kind": "image", "thumb": a.get("thumb"),
                 "path": a.get("path"), "name": a.get("name"),
                 "size": a.get("size"), "desc": d}
                for a, d in zip(stored, descs)
            ] + list(texts),
        })
        self._maybe_auto_title(text or hist_text)
        # 气泡：显示缩略图 + 用户原文（描述不进气泡）
        self._turn_user_bubble = self.render_message(
            "user", text, attachments=[
                {"kind": "image", "thumb": a.get("thumb"),
                 "path": a.get("path"), "name": a.get("name")}
                for a in stored] + list(texts))
        self._turn_user_text = text
        self.save_history()

        # 交给聊天模型（历史里是描述文字，不重发图片）
        self._start_plain_chat(hist_text, display_text=text)

    def _run_vision_tool_on_image(self, intent, target, img_path, text):
        """对附件图片跑本地视觉工具（不调模型）。"""
        import threading
        self.busy = True
        self._update_busy_ui()
        self._add_notice("🔍 处理中…")
        # 用户消息先落盘（带图）
        self.messages.append({"role": "user", "content": text,
                              "ts": self._chat_runtime['time'].time(),
                              "attachments": [{"kind": "image",
                                               "thumb": img_path,
                                               "path": img_path,
                                               "name": self._chat_runtime['os'].path.basename(img_path)}]})
        self._maybe_auto_title(text)
        self.render_message("user", text,
                            attachments=[{"kind": "image",
                                          "thumb": img_path,
                                          "path": img_path}])
        self.save_history()

        def work():
            try:
                from petcore.vision import tools as VT
                from PIL import Image
                pil = Image.open(img_path).convert("RGB")
                self._vision_colors = None
                if intent == "colors":
                    cols = VT.dominant_colors(pil, top=8)
                    if cols:
                        self._vision_colors = cols
                        okk, msg, path = True, "", ""
                    else:
                        okk, msg, path = False, "没看出什么颜色。", ""
                else:
                    okk, msg, path = False, "这个工具暂不支持附件图片。", ""
            except Exception as ex:
                okk, msg, path = False, "出错了：%s" % str(ex)[:60], ""
            try:
                self._vision_tool_done.emit(bool(okk), str(msg or ""),
                                            str(path or ""))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _show_attach_menu(self):
        """加号按钮：选择图片或文本文件。"""
        from PySide6.QtWidgets import QMenu
        try:
            m = QMenu(self)
            m.addAction("图片…",
                        lambda: self._pick_attachments(images_only=True))
            m.addAction("文本文件…",
                        lambda: self._pick_attachments(text_only=True))
            self._exec_menu_in_window(m, self.attach_btn)
        except Exception as ex:
            self._chat_runtime['log']("[附件] 打开菜单失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

    def _pick_attachments(self, images_only=False, text_only=False):
        """选图片或文本文件。images_only / text_only 限定类型。"""
        from PySide6.QtWidgets import QFileDialog
        if images_only:
            flt = "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"
        elif text_only:
            flt = "文本文件 (*.txt *.md *.py *.json *.csv *.log)"
        else:
            flt = ("图片或文本 (*.png *.jpg *.jpeg *.webp *.bmp *.gif "
                   "*.txt *.md *.py *.json *.csv *.log);;所有文件 (*)")
        try:
            files, _ = QFileDialog.getOpenFileNames(
                self, "添加附件", "", flt)
        except Exception as ex:
            self._chat_runtime['log']("[附件] 打开文件对话框失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return
        for p in (files or []):
            self._add_attachment_path(p)

    def _add_attachment_path(self, path):
        """加一个附件（图片或文本）。返回是否加入。"""
        from petcore.chat import attach as CA
        try:
            if not self._chat_runtime['os'].path.exists(path):
                return False
            if CA.is_image(path):
                imgs = [a for a in self._pending_atts if a.get("kind") == "image"]
                if len(imgs) >= CA.MAX_IMAGES:
                    self._add_notice("一次最多 4 张图片")
                    return False
                self._pending_atts.append({
                    "kind": "image", "src": path,
                    "name": self._chat_runtime['os'].path.basename(path),
                    "size": self._chat_runtime['os'].path.getsize(path),
                    "thumb": path,       # 预览先用原图，发送时再生成缩略图
                })
                self._refresh_attach_bar()
                return True
            if CA.is_text_file(path):
                att = CA.store_text(path)
                if att.get("error"):
                    self._add_notice("读不了这个文件：%s" % att["error"])
                    return False
                self._pending_atts.append(att)
                self._refresh_attach_bar()
                return True
            self._add_notice("暂不支持该文件类型")
            return False
        except Exception as ex:
            self._chat_runtime['log']("[附件] 添加失败: %s: %s" % (type(ex).__name__, ex),
                self._chat_runtime['logging'].WARNING)
            return False

    def _remove_attachment(self, idx):
        try:
            if 0 <= idx < len(self._pending_atts):
                self._pending_atts.pop(idx)
            self._refresh_attach_bar()
        except Exception:
            pass

    def _refresh_attach_bar(self):
        """重绘附件缩略条。"""
        try:
            from petcore.chat.attachment_chip import refresh_compact_attach_bar
            if refresh_compact_attach_bar(self):
                self.attach_bar.hide()
                return
            from petcore.chat import attach as CA
            lay = self.attach_bar.layout()
            while lay.count():
                it = lay.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.deleteLater()
            if not self._pending_atts:
                self.attach_bar.hide()
                return
            for i, a in enumerate(self._pending_atts):
                lay.addWidget(self._attach_chip(a, i), 0,
                              self._chat_runtime['Qt'].AlignmentFlag.AlignVCenter)
            lay.addStretch(1)
            self.attach_bar.show()
        except Exception as ex:
            self._chat_runtime['log']("[附件] 刷新缩略条失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)

    def _attach_chip(self, att, idx):
        """单个附件缩略图：56x56 方形卡片，右上角悬浮 × 删除。

        图片：显示真实缩略图，铺满卡片（KeepAspectRatioByExpanding + 裁剪）
        文件：居中显示 📄 图标
        ×  ：绝对定位在右上角，hover 变红，点击移除该附件
        """
        SIZE = 56
        box = self._chat_runtime['QFrame']()
        box.setFixedSize(SIZE, SIZE)
        box.setObjectName("AttachChip")
        box.setStyleSheet(
            "QFrame#AttachChip{background:#f2f5fb;"
            "border:1px solid #e2e7f2;border-radius:8px;}")
        lay = self._chat_runtime['QVBoxLayout'](box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        if att.get("kind") == "image":
            lab = self._chat_runtime['QLabel']()
            lab.setAlignment(self._chat_runtime['Qt'].AlignmentFlag.AlignCenter)
            lab.setStyleSheet("background:transparent;border:none;")
            pm = self._chat_runtime['QPixmap'](att.get("thumb") or "")
            if not pm.isNull():
                # 铺满 + 居中裁剪
                pm2 = pm.scaled(
                    SIZE - 4, SIZE - 4,
                    self._chat_runtime['Qt'].AspectRatioMode.KeepAspectRatioByExpanding,
                    self._chat_runtime['Qt'].TransformationMode.SmoothTransformation)
                x0 = max(0, (pm2.width() - (SIZE - 4)) // 2)
                y0 = max(0, (pm2.height() - (SIZE - 4)) // 2)
                pm2 = pm2.copy(x0, y0, SIZE - 4, SIZE - 4)
                lab.setPixmap(pm2)
            else:
                lab.setText("🖼")
                lab.setStyleSheet(
                    "background:transparent;border:none;font-size:20px;")
            lay.addWidget(lab)
        else:
            lab = self._chat_runtime['QLabel']("📄")
            lab.setAlignment(self._chat_runtime['Qt'].AlignmentFlag.AlignCenter)
            lab.setStyleSheet(
                "background:transparent;border:none;font-size:20px;")
            lay.addWidget(lab)

        # 文件名 tooltip
        tip = att.get("name") or ("图片" if att.get("kind") == "image" else "文件")
        box.setToolTip(tip)

        # 右上角删除按钮：绝对定位，压在缩略图上
        x = self._chat_runtime['QPushButton']("×", box)
        x.setFixedSize(16, 16)
        x.move(SIZE - 17, 1)
        x.setCursor(self._chat_runtime['Qt'].CursorShape.PointingHandCursor)
        x.setToolTip("移除")
        x.setStyleSheet(
            "QPushButton{background:rgba(40,48,72,0.62);color:#ffffff;"
            "border:none;border-radius:8px;font-size:12px;"
            "font-weight:bold;padding:0;}"
            "QPushButton:hover{background:#e05353;}")
        x.clicked.connect(
            lambda _=False, i=idx: self._remove_attachment(i))
        x.raise_()
        return box

    def _paste_image_from_clipboard(self):
        """Ctrl+V 时优先取剪贴板图片。返回是否取到。"""
        try:
            cb = self._chat_runtime['QApplication'].clipboard()
            md = cb.mimeData()
            if md is not None and md.hasImage():
                img = cb.image()
                if not img.isNull():
                    import tempfile
                    fd, tmp = tempfile.mkstemp(suffix=".png")
                    self._chat_runtime['os'].close(fd)
                    img.save(tmp, "PNG")
                    self._add_attachment_path(tmp)
                    return True
        except Exception as ex:
            self._chat_runtime['log']("[附件] 粘贴图片失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
        return False

    def _ensure_image_privacy_ok(self):
        """首次发图确认（只弹一次，勾选后记住）。"""
        try:
            if self.pet.cfg.get("chat_image_privacy_ok") is True:
                return True
        except Exception:
            pass
        try:
            from PySide6.QtWidgets import QMessageBox, QCheckBox
            box = QMessageBox(self)
            box.setWindowTitle("发送图片")
            box.setText("图片会发送给视觉模型服务商")
            box.setIcon(QMessageBox.Icon.Information)
            cb = QCheckBox("不再提示")
            box.setCheckBox(cb)
            box.setStandardButtons(QMessageBox.StandardButton.Ok
                                   | QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(QMessageBox.StandardButton.Ok)
            if box.exec() != QMessageBox.StandardButton.Ok:
                return False
            if cb.isChecked():
                self.pet.cfg["chat_image_privacy_ok"] = True
                self.pet.save_cfg()
            return True
        except Exception as ex:
            self._chat_runtime['log']("[附件] 隐私确认失败: %s: %s"
                % (type(ex).__name__, ex), self._chat_runtime['logging'].WARNING)
            return True
