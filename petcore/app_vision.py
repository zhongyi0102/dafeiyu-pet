# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class VisionDomain:


    def _purge_default_vision_system(self):
        """启动时：如果配置里的规则副本等于任一历史默认值，清除它。

        这样默认规则变化时，未自定义过的用户自动跟随新版。
        """
        ls = self.cfg.get("look_screen")
        if not isinstance(ls, dict):
            return
        cur = (ls.get("vision_system") or "").strip()
        if not cur:
            return
        if self._app_runtime['is_default_vision_system'](cur):
            ls["vision_system"] = ""
            self.cfg["look_screen"] = ls
            try:
                self.save_cfg()
                self._app_runtime['log']("[视觉] 已清除过期的默认规则副本，将跟随新版默认")
            except Exception as ex:
                self._app_runtime['log']("[视觉] 清除规则副本后保存失败: %s: %s"
                    % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _migrate_chat_cfg(self):
        """旧配置迁移：**只做一次**。

        用 chat_migrated 标记保证：迁移后即使手动清空 chat_base，
        重启也不会再根据 ds_api_key 重新写入。
        """
        if self.cfg.get("chat_migrated"):
            return   # 已迁移过，不再动
        key = (self.cfg.get("ds_api_key") or "").strip()
        if not key:
            return   # 没 Key，无需迁移（下次有 Key 时再做）
        self.cfg["chat_base"] = self._app_runtime['DS_BASE_URL']
        self.cfg["chat_model"] = self._app_runtime['DS_MODEL']
        self.cfg["chat_migrated"] = True
        try:
            self.save_cfg()
            self._app_runtime['log']("[聊天] 旧配置迁移完成（chat_migrated=True）")
        except Exception as ex:
            self._app_runtime['log']("[聊天] 迁移保存失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _chat_cfg(self):
        """聊天配置：返回 (base_url, api_key, model)。

        运行时**不回落**：base/model 为空就是空，由调用方判断未配置。
        """
        base = (self.cfg.get("chat_base") or "").strip()
        key = (self.cfg.get("ds_api_key") or "").strip()
        model = (self.cfg.get("chat_model") or "").strip()
        return base, key, model

    def _chat_cfg_raw(self):
        """界面上要显示的值（迁移后应始终有值）。"""
        return self._chat_cfg()

    def _vision_tool_shot(self, max_age=600):
        """取最近一次截图；没有或太旧就现场截一张。"""
        try:
            pil = getattr(self, "_last_shot_pil", None)
            ts = float(getattr(self, "_last_shot_ts", 0) or 0)
            if pil is not None and (self._app_runtime['time'].time() - ts) <= max_age:
                return pil
        except Exception:
            pass
        try:
            from PySide6.QtWidgets import QApplication
            scr = QApplication.primaryScreen()
            if scr is None:
                return None
            from PIL import Image as _PILImage
            img = scr.grabWindow(0).toImage()
            buf = self._app_runtime['QBuffer']()
            buf.open(self._app_runtime['QIODevice'].OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            raw_png = bytes(buf.data())
            buf.close()
            pil = _PILImage.open(self._app_runtime['io'].BytesIO(raw_png)).convert("RGB")
            self._last_shot_pil = pil.copy()
            self._last_shot_ts = self._app_runtime['time'].time()
            return pil
        except Exception as ex:
            self._app_runtime['log']("[视觉工具] 截图失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return None

    def _vision_tool_call(self):
        """构造一个 vision_call（复用现有视觉配置）。返回 None 表示不可用。"""
        try:
            base, key, model = self._vision_cfg()
            if not (base and key and model):
                return None
            _side, _quality, _timeout = self._vision_limits()
            _suffix, vis_tokens = self._vision_style_cfg()

            def call(messages):
                payload = {"model": model, "messages": messages,
                           "max_tokens": vis_tokens, "temperature": 0.1}
                r = self._app_runtime['requests'].post(
                    self._app_runtime['vision_join'](base, "chat/completions"),
                    headers={"Authorization": "Bearer " + key,
                             "Content-Type": "application/json"},
                    json=payload, timeout=_timeout)
                if r.status_code != 200:
                    raise RuntimeError(
                        self._app_runtime['_http_error_message'](r.status_code, r.text,
                                            kind="vision"))
                d = r.json()
                ch = (d.get("choices") or [{}])[0]
                return ((ch.get("message") or {}).get("content") or "").strip()
            return call
        except Exception as ex:
            self._app_runtime['log']("[视觉工具] 构造 vision_call 失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return None

    def run_vision_tool(self, intent, target=""):
        """执行一个视觉工具。返回 (成功, 文字, 附图路径或空)。

        只做计算，UI 交给调用方（可在后台线程调用）。
        """
        try:
            from petcore import vision_tools as VT
            from petcore import vision_locate as VL
        except Exception as ex:
            return False, "视觉工具不可用：%s" % ex, ""

        pil = self._vision_tool_shot()
        if pil is None:
            return False, "拿不到屏幕截图呢……", ""

        out_dir = self._app_runtime['os'].path.join(self._app_runtime['APP_DIR'], "vision_out")
        try:
            self._app_runtime['os'].makedirs(out_dir, exist_ok=True)
        except Exception:
            out_dir = self._app_runtime['APP_DIR']

        try:
            if intent == "colors":
                cols = VT.dominant_colors(pil, top=8)
                if not cols:
                    return False, "没看出什么颜色。", ""
                lines = ["这块区域的主色："]
                for c in cols[:6]:
                    lines.append("  %s  占 %.0f%%" % (c["hex"],
                                                     c["ratio"] * 100))
                return True, chr(10).join(lines), ""

            if intent == "diff":
                other = getattr(self, "_prev_shot_pil", None)
                if other is None:
                    self._prev_shot_pil = pil.copy()
                    return False, "这是第一张，再截一张我才能对比。", ""
                hp = self._app_runtime['os'].path.join(out_dir, "diff_%d.png" % int(self._app_runtime['time'].time()))
                r = VT.pixel_diff(other, pil, heatmap_path=hp)
                self._prev_shot_pil = pil.copy()
                txt = "两张图有 %.1f%% 的像素不一样。" % (r["ratio"] * 100)
                if r["regions"]:
                    b = r["regions"][0]["box"]
                    txt += (chr(10) + "最明显的区域在 (%d,%d)-(%d,%d)。"
                            % (b[0], b[1], b[2], b[3]))
                return True, txt, (r["heatmap"] or "")

            if intent == "long_ocr":
                r = VT.long_screenshot_ocr(pil, chunk_h=1200, overlap=100)
                if not r["markdown"]:
                    return False, "这张图里没读出文字。", ""
                return True, ("读到了（%d 段）：" % r["count"]) + chr(10) \
                    + r["markdown"][:1500], ""

            if intent == "foreground":
                p = self._app_runtime['os'].path.join(out_dir, "cut_%d.png" % int(self._app_runtime['time'].time()))
                r = VT.extract_foreground(pil, tolerance=40, out_path=p)
                if not r["path"]:
                    return False, "抠图失败了……", ""
                return True, "抠好了，去掉了 %.0f%% 的背景。" % (
                    r["removed_ratio"] * 100), r["path"]

            if intent in ("ground", "detect"):
                vc = self._vision_tool_call()
                if vc is None:
                    return False, "视觉模型没配置好呢……", ""
                if intent == "ground":
                    if not target:
                        return False, "要找什么呀？说清楚点。", ""
                    r = VL.ground_element(pil, target, vc)
                    if not r["found"]:
                        msg = "没找到「%s」。" % target
                        if r["err"]:
                            msg += "（%s）" % r["err"]
                        return False, msg, ""
                    b = r["box"]
                    p = self._app_runtime['os'].path.join(out_dir, "box_%d.png" % int(self._app_runtime['time'].time()))
                    try:
                        VL.draw_boxes(pil, [b]).save(p, "PNG")
                    except Exception:
                        p = ""
                    txt = "找到了「%s」：(%d,%d)-(%d,%d)" % (
                        target, b[0], b[1], b[2], b[3])
                    if r["label"]:
                        txt += chr(10) + "看起来是：%s" % r["label"]
                    return True, txt, p
                r = VL.detect_elements(pil, target or "按钮", vc)
                els = r["elements"]
                if not els:
                    msg = "没找到%s。" % (target or "可点击的元素")
                    if r["err"]:
                        msg += "（%s）" % r["err"]
                    return False, msg, ""
                lines = ["找到 %d 个%s：" % (len(els), target or "元素")]
                for e in els[:12]:
                    b = e["box"]
                    lines.append("  #%d %s (%d,%d)-(%d,%d)" % (
                        e["id"], e["name"] or "未命名",
                        b[0], b[1], b[2], b[3]))
                p = self._app_runtime['os'].path.join(out_dir, "det_%d.png" % int(self._app_runtime['time'].time()))
                try:
                    VL.draw_boxes(pil, els).save(p, "PNG")
                except Exception:
                    p = ""
                return True, chr(10).join(lines), p
        except Exception as ex:
            self._app_runtime['log']("[视觉工具] %s 执行失败: %s: %s"
                % (intent, type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return False, "出错了：%s" % str(ex)[:60], ""
        return False, "不认识的视觉任务。", ""

    def _vision_cfg(self):
        """视觉配置（独立于聊天 Key）：返回 (base_url, api_key, model_name)。

        模型名为空时**不做任何回落**，按「未配置」处理
        （由 _vision_ready_check 提示用户去点「测试」）。
        """
        ls = self.cfg.get("look_screen") or {}
        base = (ls.get("vision_base") or "").strip()
        key = (ls.get("vision_key") or "").strip()
        model = (ls.get("vision_model") or "").strip()
        return base, key, model

    def _vision_style_cfg(self):
        """描述风格与单次上限（独立于聊天页）。返回 (后缀句, max_tokens)。"""
        ls = self.cfg.get("look_screen") or {}
        style = ls.get("style") or self._app_runtime['VISION_STYLE_DEFAULT']
        suffix = self._app_runtime['vision_style_suffix'](style)
        try:
            mt = int(ls.get("max_tokens") or self._app_runtime['VISION_TOKENS_DEFAULT'])
        except Exception:
            mt = self._app_runtime['VISION_TOKENS_DEFAULT']
        mt = max(self._app_runtime['VISION_TOKENS_MIN'], min(self._app_runtime['VISION_TOKENS_MAX'], mt))
        return suffix, mt

    def _vision_system_cfg(self):
        """视觉请求的 system 文本。

        结构：识别规则（可编辑）+ 空行 + 描述风格长度句（自动追加）。
        配置里只在用户自定义时才存副本；副本等于历史默认值时视为默认。
        """
        ls = self.cfg.get("look_screen") or {}
        body = (ls.get("vision_system") or "").strip()
        if not body or self._app_runtime['is_default_vision_system'](body):
            body = self._app_runtime['VISION_SYSTEM_DEFAULT']
        suffix = self._app_runtime['vision_style_suffix'](ls.get("style") or self._app_runtime['VISION_STYLE_DEFAULT'])
        if suffix:
            return body + chr(10) + chr(10) + suffix
        return body

    def _vision_limits(self):
        """视觉请求限制：返回 (max_side, quality, timeout)。"""
        ls = self.cfg.get("look_screen") or {}

        def _int(key, lo, hi, dv):
            try:
                v = int(ls.get(key) or dv)
            except Exception:
                v = dv
            return max(lo, min(hi, v))

        side = _int("max_side", self._app_runtime['LOOK_SCREEN_SIDE_MIN'], self._app_runtime['LOOK_SCREEN_SIDE_MAX'],
                    self._app_runtime['LOOK_SCREEN_SIDE_DEFAULT'])
        qual = _int("quality", self._app_runtime['LOOK_SCREEN_QUALITY_MIN'], self._app_runtime['LOOK_SCREEN_QUALITY_MAX'],
                    self._app_runtime['LOOK_SCREEN_QUALITY_DEFAULT'])
        tout = _int("timeout", self._app_runtime['LOOK_SCREEN_TIMEOUT_MIN'], self._app_runtime['LOOK_SCREEN_TIMEOUT_MAX'],
                    self._app_runtime['LOOK_SCREEN_TIMEOUT_DEFAULT'])
        return side, qual, tout

    def _vision_ready_check(self):
        """进入框选前的检查：三项任一为空就不进入。

        返回 (ok, 提示文字)。
        """
        base, key, model = self._vision_cfg()
        if not key:
            return False, ("还没填视觉 Key 呢，笨蛋主人——去"
                           "「设置 → 聊天 → 看屏幕 / 视觉」填一个吧。")
        if not base or not model:
            return False, ("只有 Key 还不行哦，得在"
                           "「设置 → 聊天 → 看屏幕 / 视觉」里"
                           "点一下「测试」，让我认出服务商和模型。")
        return True, ""

    def _screen_under_cursor(self):
        """返回鼠标所在屏幕（没有则用主屏）。"""
        try:
            pos = self._app_runtime['QCursor'].pos()
            sc = self._app_runtime['QApplication'].screenAt(pos)
            if sc is not None:
                return sc
        except Exception as ex:
            self._app_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_screen_under_cursor", type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
        return self._app_runtime['QApplication'].primaryScreen()

    def _grab_screen_pixmap(self, screen):
        """截指定屏幕，返回 (QPixmap, 设备像素比)。只在内存里。"""
        try:
            if screen is None:
                return None, 1.0
            geo = screen.geometry()          # 逻辑像素
            dpr = float(screen.devicePixelRatio() or 1.0)
            # 按物理尺寸截，避免高 DPI 模糊
            pw = int(round(geo.width() * dpr))
            ph = int(round(geo.height() * dpr))
            shot = screen.grabWindow(0, 0, 0, pw, ph)
            if shot is None or shot.isNull():
                return None, dpr
            return shot, dpr
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 截图失败: %s" % ex, self._app_runtime['logging'].WARNING)
            return None, 1.0

    def _new_look_request(self):
        if self._look_request is not None:
            self.say_main("上次看屏仍在结束，暂不重复发送。" if self._look_request["cancel"].is_set()
                          else "正在看看屏幕；可从原菜单取消。")
            return None
        self._look_serial += 1
        request = {"id": self._look_serial, "cancel": self._app_runtime['threading'].Event(),
                   "running": False, "sent": False}
        self._look_request = request
        return request

    def cancel_look_screen(self, notify=True):
        request = self._look_request
        if request is None:
            return False
        request["cancel"].set()
        self._release_region_overlay()
        self._restore_after_select()
        if not request["running"]:
            self._look_request = None
        self._look_status = ("已取消看屏；已发出的请求可能仍计费，结果将丢弃。" if request["sent"] else
                             "已取消看屏；不再发送后续请求。")
        if notify:
            self.say_main(self._look_status)
        return True

    def _on_look_event(self, envelope):
        request, event, data = envelope
        if request is not self._look_request:
            return
        if event == "ended":
            self._look_request = None
            return
        if not self._look_current(request):
            return
        if event == "phase":
            self._look_phase(request, data)
        elif event == "error":
            self._look_phase(request, data)
        elif event == "result":
            pil = data.get("pil")
            if pil is not None:
                try:
                    self._last_shot_pil = pil.copy()
                    self._last_shot_ts = self._app_runtime['time'].time()
                except Exception as ex:
                    self._app_runtime['log']("[看看屏幕] 缓存截图失败: %s" % type(ex).__name__, self._app_runtime['logging'].WARNING)
            self._look_phase(request, data["text"])
            if not data.get("fallback"):
                shot_path = ""
                if pil is not None and (self.cfg.get("look_screen") or {}).get("save_shot"):
                    shot_path = self._save_look_shot(pil)
                self._on_look_to_chat("(框选)", data["text"], data.get("desc", "") + "\x00" + shot_path)
                try:
                    self._screen_memory.save(data.get("scene", "general"), data.get("state", ""), data["text"])
                except Exception as ex:
                    self._app_runtime['log']("[看看屏幕] 保存看屏记忆失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)

    def _begin_region_select(self, pet=None):
        """右键「看看屏幕」入口：记录前台窗口 → 检查 → 隐藏 → 框选 → 后续流程。

        关键：get_fg_info() 必须在框选开始前调用，否则拿到的是截图工具窗口。
        """
        speaker = pet or self.main_pet
        if self._look_request is not None:
            self._new_look_request()  # 忙碌反馈，不重新取前台信息或截图。
            return False

        # ① 先记前台窗口（此刻焦点还在用户的应用上）
        try:
            self._look_fg_info = self._app_runtime['SV'].get_fg_info()
            self._app_runtime['log']("[看看屏幕] 前台窗口: %s / %s"
                % (self._look_fg_info[0] or "无", self._look_fg_info[1] or "无"))
        except Exception as ex:
            self._look_fg_info = ("", "")
            self._app_runtime['log']("[看看屏幕] 取前台窗口失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

        # ② 视觉配置检查
        ok, tip = self._vision_ready_check()
        if not ok:
            self.say_main(tip)
            return False

        # ③ 冷却（防止连点反复弹遮罩）
        now = self._app_runtime['time'].time()
        if now - getattr(self, "_look_last", 0.0) < self._app_runtime['LOOK_SCREEN_COOLDOWN']:
            self.say_main("请等 %d 秒再看屏。" % max(1, self._app_runtime['math'].ceil(self._app_runtime['LOOK_SCREEN_COOLDOWN'] - (now - self._look_last))))
            return False
        self._look_last = now
        request = self._new_look_request()
        self._look_phase(request, "准备框选；Esc 或右键可取消。")

        # ④ 记住原本可见的宠物，稍后恢复
        self._look_was_visible = [w for w in self.pets if w.isVisible()]
        for w in self._look_was_visible:
            self.set_visible(w.pet_id, False, "capture")

        # ⑤ 等窗口真正消失后再截底图（否则会拍到桌宠）
        self._app_runtime['QTimer'].singleShot(150, lambda: self._do_region_select(request))
        return True

    def _do_region_select(self, request=None):
        """截底图 → 弹遮罩。"""
        request = request or self._look_request
        if request is None or not self._look_current(request):
            return
        try:
            screen = self._screen_under_cursor()
            pix, dpr = self._grab_screen_pixmap(screen)
            if pix is None or pix.isNull():
                self._restore_after_select()
                self._look_phase(request, "截图失败；请再次看看屏幕。")
                self._look_request = None
                return
            geo = screen.geometry()
            # 底图缩到逻辑尺寸显示，选区坐标即逻辑像素
            disp = pix.scaled(geo.width(), geo.height(),
                              self._app_runtime['Qt'].AspectRatioMode.IgnoreAspectRatio,
                              self._app_runtime['Qt'].TransformationMode.SmoothTransformation)
            from petcore.region_select import RegionSelectOverlay
            ov = RegionSelectOverlay(disp, geo)
            ov.selected.connect(lambda r, d=dpr, p=pix, req=request: self._on_region_selected(r, d, p, req))
            ov.cancelled.connect(lambda req=request: self._on_region_cancelled(req))
            # 保留引用，防止被 GC
            self._region_overlay = ov
            ov.showFullScreen()
            ov.activateWindow()
            ov.setFocus()
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 打开框选失败: %s" % ex, self._app_runtime['logging'].WARNING)
            self._release_region_overlay()
            self._restore_after_select()
            self._look_phase(request, "框选打开失败；请再次看看屏幕。")
            self._look_request = None

    def _release_region_overlay(self):
        """释放遮罩与截图（不落盘）。"""
        ov = getattr(self, "_region_overlay", None)
        if ov is not None:
            try:
                ov._base = None
                ov.hide()
                ov.deleteLater()
            except Exception as ex:
                self._app_runtime['log']("[%s] %s 失败: %s: %s"
                    % (__name__, "_release_region_overlay", type(ex).__name__, ex),
                    self._app_runtime['logging'].WARNING)
        self._region_overlay = None

    def _on_region_cancelled(self, request=None):
        """取消：不发请求，用口吻回一句。"""
        if request is not None and not self._look_current(request):
            return
        if self._look_request is not None:
            self.cancel_look_screen()
            return
        self._release_region_overlay()
        self._restore_after_select()
        pool = ["不看了吗？", "哼，不看就不看。", "……那你叫我看干嘛。",
                "笨蛋主人，耍我玩呢？", "不看啦？那我自己玩去了。"]
        self.say_main(self._pick_line(pool, "look_cancel") or "不看了吗？")

    def _on_region_selected(self, rect, dpr, base_pix, request=None):
        """框选完成：裁剪 → 缩放 → 走视觉 + 聊天两步流程。"""
        request = request or self._look_request
        if request is not None and (not self._look_current(request) or request["running"]):
            return False
        try:
            region = None
            try:
                # 逻辑坐标 × dpr = 物理像素
                x = int(round(rect.x() * dpr))
                y = int(round(rect.y() * dpr))
                w = int(round(rect.width() * dpr))
                h = int(round(rect.height() * dpr))
                if w < self._app_runtime['LOOK_SCREEN_MIN_SELECTION'] or h < self._app_runtime['LOOK_SCREEN_MIN_SELECTION']:
                    self._on_region_cancelled()
                    return
                img = base_pix.toImage()
                region = img.copy(self._app_runtime['QRect'](x, y, w, h))
                if region.isNull():
                    self._on_region_cancelled()
                    return
                # 缩放到长边 ≤ 1024
                rw, rh = region.width(), region.height()
                mx = max(rw, rh)
                _side, _q, _t = self._vision_limits()
                if mx > _side:
                    k = _side / float(mx)
                    region = region.scaled(max(1, int(rw * k)), max(1, int(rh * k)),
                                           self._app_runtime['Qt'].AspectRatioMode.KeepAspectRatio,
                                           self._app_runtime['Qt'].TransformationMode.SmoothTransformation)
                self._app_runtime['log']("[看看屏幕] 已准备 %d×%d 选区" % (region.width(), region.height()))
            finally:
                # 无论成功与否，立刻释放底图
                base_pix = None
            self._release_region_overlay()
            self._restore_after_select()
            if region is None or region.isNull():
                self.say_main("选区怪怪的，再试一次吧")
                self._look_request = None
                return False
            self._run_look_screen(region, request)
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 处理选区失败: %s" % ex, self._app_runtime['logging'].WARNING)
            self._release_region_overlay()
            self._restore_after_select()
            self.say_main("瞧不清呢……")
            self._look_request = None

    def _save_look_shot(self, pil_img):
        """把这次看屏的截图存到用户数据目录，返回路径（失败返回 ""）。

        只在「把截图原图也存进聊天记录」开启时调用。
        文件名带时间戳，最多保留最近 50 张，避免无限增长。
        """
        try:
            import os as _os
            d = _os.path.join(self._app_runtime['APP_DIR'], "look_shots")
            _os.makedirs(d, exist_ok=True)
            fn = self._app_runtime['time'].strftime("%Y%m%d_%H%M%S") + ".jpg"
            path = _os.path.join(d, fn)
            img = pil_img
            w, h = img.size
            mx = max(w, h)
            if mx > 1600:
                s = 1600.0 / mx
                img = img.resize((max(1, int(w * s)), max(1, int(h * s))))
            img.save(path, "JPEG", quality=85)
            # 只保留最近 50 张
            try:
                files = sorted(
                    (_os.path.join(d, f) for f in _os.listdir(d)
                     if f.lower().endswith((".jpg", ".png"))),
                    key=lambda x: _os.path.getmtime(x))
                for old in files[:-50]:
                    try:
                        _os.remove(old)
                    except Exception:
                        pass
            except Exception:
                pass
            return path
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 保存截图失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return ""

    def _run_look_screen(self, image, request=None):
        """两步流程：analyze_screen（视觉+OCR+场景）→ 聊天模型按人设回复。

        analyze_screen 内部会：
          - 按前台窗口/标题分类场景，选对应提示词
          - 预处理图片（小选区放大）
          - 非聊天场景做 OCR，结果作为【参考文字】给视觉模型
          - 组装给聊天模型的消息（含上次看屏 + 避免重复的角度）
        """
        request = request or self._new_look_request()
        if request is None or not self._look_current(request) or request["running"]:
            return False
        request["running"] = True
        base, key, model = self._vision_cfg()
        _side, _quality, _timeout = self._vision_limits()
        _suffix, vis_tokens = self._vision_style_cfg()
        self._look_phase(request, "正在处理选区并识别画面；原菜单可取消。")

        # QImage → PIL.Image（只在内存）
        holder = {"pil": None, "fg": getattr(self, "_look_fg_info", ("", "")),
                  "shot_path": ""}
        try:
            buf = self._app_runtime['QBuffer']()
            buf.open(self._app_runtime['QIODevice'].OpenModeFlag.WriteOnly)
            image.save(buf, "PNG")          # 无损转出，后面由 SV 统一压 JPEG
            raw_png = bytes(buf.data())
            buf.close()
            image = None
            from PIL import Image as _PILImage
            holder["pil"] = _PILImage.open(self._app_runtime['io'].BytesIO(raw_png)).convert("RGB")
            # 缓存与可选截图保存延后到主线程接受结果，取消不能留下本次结果。
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 图片转换失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            self.say_main("截图处理失败了呢……")
            self._look_request = None
            return False

        # 用户自定义视觉提示词（空则 None，交给场景提示词）
        _rule = (self.cfg.get("look_screen") or {}).get("vision_system") or ""
        _override = None
        if _rule.strip() and not self._app_runtime['is_default_vision_system'](_rule):
            _override = _rule.strip()

        def vision_call(messages):
            """视觉请求（OpenAI 兼容 messages），返回字符串。temperature=0.2。"""
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            self._look_event.emit((request, "phase", "正在请求视觉识别；原菜单可取消。"))
            payload = {
                "model": model,
                "messages": messages,
                "max_tokens": vis_tokens,
                "temperature": 0.2,
            }
            request["sent"] = True
            r = self._app_runtime['requests'].post(
                self._app_runtime['vision_join'](base, "chat/completions"),
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"},
                json=payload, timeout=_timeout)
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            if r.status_code != 200:
                raise RuntimeError(self._app_runtime['_http_error_message'](r.status_code, r.text,
                                                      kind="vision"))
            d = r.json()
            ch = (d.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            txt = (msg.get("content") or "").strip()
            if not txt and ch.get("finish_reason") == "length":
                # token 不够，加大重试一次
                payload["max_tokens"] = min(self._app_runtime['VISION_TOKENS_MAX'], vis_tokens * 2)
                if request["cancel"].is_set():
                    raise InterruptedError("看屏已取消")
                r2 = self._app_runtime['requests'].post(
                    self._app_runtime['vision_join'](base, "chat/completions"),
                    headers={"Authorization": "Bearer " + key,
                             "Content-Type": "application/json"},
                    json=payload, timeout=_timeout)
                if request["cancel"].is_set():
                    raise InterruptedError("看屏已取消")
                if r2.status_code == 200:
                    m2 = (r2.json().get("choices") or [{}])[0].get("message") or {}
                    txt = (m2.get("content") or "").strip()
            if not txt:
                reason = (msg.get("reasoning_content") or "").strip()
                if reason:
                    txt = reason.split(chr(10))[-1].strip()[:80]
            return txt

        def run():
            try:
                pil = holder["pil"]
                fg = holder["fg"]
                if pil is None:
                    return
                if request["cancel"].is_set():
                    return
                chat_msg, scene, state = self._app_runtime['SV'].analyze_screen(
                    pil, fg, self._screen_memory, vision_call,
                    is_selection=True,
                    vision_system_override=_override)
                if request["cancel"].is_set():
                    return
                self._app_runtime['log']("[看看屏幕] 场景=%s 状态=%s" % (scene, (state or "")[:30]))
                if not chat_msg:
                    self._look_event.emit((request, "error", "未得到画面识别结果；请重新框选。"))
                    return
                self._look_screen_to_chat_desc(
                    chat_msg, scene, state,
                    request=request, pil=pil)
            except Exception as ex:
                if request["cancel"].is_set():
                    return
                self._app_runtime['log']("[看看屏幕] analyze_screen 失败: %s: %s"
                    % (type(ex).__name__, self._app_runtime['mask_secrets'](str(ex))), self._app_runtime['logging'].WARNING)
                self._look_event.emit((request, "error", "画面识别失败；请检查视觉服务后重试。"))
            finally:
                holder["pil"] = None
                self._look_event.emit((request, "ended", None))

        try:
            self._app_runtime['threading'].Thread(target=run, daemon=True).start()
            return True
        except Exception:
            holder["pil"] = None
            self._look_request = None
            self.say_main("看屏任务启动失败；请重试。")
            return False

    def _look_screen_to_chat(self, title, text, ok=True, desc=None,
                             shot_path=""):
        """把「看看屏幕」的结果写进聊天（**线程安全入口**）。

        可能在 worker 线程被调用，因此只 emit 信号；
        真正的 UI/落盘在 _on_look_to_chat 里（主线程执行）。
        """
        try:
            self.look_to_chat.emit(str(title or ""), str(text or ""),
                                   str(desc or "") + "\x00" + str(shot_path or ""))
            return True
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 发信号失败: %s" % ex, self._app_runtime['logging'].WARNING)
            return False

    def _on_look_to_chat(self, title, text, desc):
        """主线程：把结果写进聊天窗口/文件。

        默认**不写**「[屏幕解析] …」到历史（只用于本次回复）；
        高级设置里开启「保存屏幕描述到聊天记录」后才写描述；
        开启「把截图原图也存进聊天记录」后，还会带一张截图缩略图。
        """
        try:
            # desc 里可能带 \x00 分隔的截图路径
            shot_path = ""
            if isinstance(desc, str) and "\x00" in desc:
                desc, shot_path = desc.split("\x00", 1)
            user_line = "[看看屏幕] %s" % (title or "框选")
            save_desc = bool((self.cfg.get("look_screen") or {}).get("save_desc", False))
            save_shot = bool((self.cfg.get("look_screen") or {}).get("save_shot", False))
            if not save_shot:
                shot_path = ""
            pairs = []
            if desc and save_desc:
                pairs.append(("user", "[屏幕解析] " + desc))
            pairs.append(("user", user_line))
            pairs.append(("assistant", text))

            cw = self.chat_window
            if cw is not None:
                for role, content in pairs:
                    # 截图挂在第一条 user 消息上
                    img = shot_path if (role == "user"
                                        and content == user_line) else None
                    cw.append_external(role, content, image_path=img)
                self._app_runtime['log']("[看看屏幕] 已同步到聊天（描述%s写入，截图%s）"
                    % ("已" if (desc and save_desc) else "未",
                       "已" if shot_path else "未"))
                return
            if self._append_pairs_to_chat_file(pairs, shot_path=shot_path):
                self._app_runtime['log']("[看看屏幕] 已写入聊天记录（描述%s写入，截图%s）"
                    % ("已" if (desc and save_desc) else "未",
                       "已" if shot_path else "未"))
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 写聊天失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _look_screen_to_chat_desc(self, chat_msg, scene="general", state="",
                                  shot_path="", request=None, pil=None):
        """把 analyze_screen 组装好的消息交给聊天模型，用大肥鱼人设回一句。"""
        try:
            self._ask_chat_for_look(chat_msg, chat_msg, scene=scene, state=state,
                                    shot_path=shot_path, request=request, pil=pil)
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 交给聊天失败: %s: %s"
                % (type(ex).__name__, self._app_runtime['mask_secrets'](str(ex))), self._app_runtime['logging'].WARNING)
            if request is not None:
                self._look_event.emit((request, "error", "看屏回复处理失败；请重试。"))
            else:
                self.say_main(chat_msg[:80])

    def _ask_chat_for_look(self, line, desc, scene="general", state="",
                           shot_path="", request=None, pil=None):
        """把 [屏幕观察] 交给聊天模型，用大肥鱼人设回一句。

        - system 末尾追加 CHAT_LOOK_RULES（只在看屏路径）
        - temperature 0.9 / top_p 0.95（更活泼，减少模板化）
        - 反套路：新回复开头两字若与最近 3 次相同，重新生成一次（最多重试 1 次）
        - 回复经 postprocess_reply 处理
        - 成功后 mem.save(scene, state, reply)
        聊天 Key 不可用（未配置/失效/网络错误）时降级显示视觉描述。
        """
        key = (self.cfg.get("ds_api_key") or "").strip()
        if not key:
            self._look_fallback(desc, "未配置聊天 Key", request=request, pil=pil)
            return
        if request is not None:
            if request["cancel"].is_set():
                return
            self._look_event.emit((request, "phase", "画面已识别，正在生成回复；原菜单可取消。"))
        persona = self._app_runtime['persona_from_cfg'](self.cfg)
        sys_text = self._app_runtime['build_system_prompt'](persona)
        try:
            sys_text = self.memory.system_content(sys_text)
        except Exception as ex:
            self._app_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_ask_chat_for_look", type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
        # 只在看屏路径追加规则
        sys_text = sys_text + self._app_runtime['SV'].CHAT_LOOK_RULES
        max_tokens = int(self.cfg.get("max_tokens", self._app_runtime['MAX_TOKENS_DEFAULT']))
        base_url, _ck, model = self._chat_cfg()
        mem = self._screen_memory

        # 最近 3 次回复的开头两字（反套路比对用）
        recent_heads = set()
        try:
            for rp in (mem.recent_replies() or [])[-3:]:
                h = self._app_runtime['SV'].reply_head(rp)
                if h:
                    recent_heads.add(h)
        except Exception:
            pass

        def _ask_once(extra_hint=""):
            """发一次聊天请求，返回 (text, why)。"""
            user_msg = line + (("\n" + extra_hint) if extra_hint else "")
            messages = [
                {"role": "system", "content": sys_text},
                {"role": "user", "content": user_msg},
            ]
            try:
                if request is not None and request["cancel"].is_set():
                    return "", "已取消"
                if request is not None:
                    request["sent"] = True
                r = self._app_runtime['requests'].post(
                    base_url.rstrip("/") + "/chat/completions",
                    headers={"Authorization": "Bearer " + key,
                             "Content-Type": "application/json"},
                    json={"model": model, "messages": messages,
                          "max_tokens": max_tokens,
                          "temperature": 0.9,
                          "top_p": 0.95},
                    timeout=120)
                if request is not None and request["cancel"].is_set():
                    return "", "已取消"
                if r.status_code == 200:
                    try:
                        return (r.json()["choices"][0]["message"]["content"] or "").strip(), ""
                    except Exception:
                        return "", ""
                why = "HTTP %s" % r.status_code
                self._app_runtime['log']("[看看屏幕] 聊天模型不可用（%s），降级显示视觉描述" % why)
                return "", why
            except Exception as ex:
                why = type(ex).__name__
                self._app_runtime['log']("[看看屏幕] 聊天请求失败（%s），降级显示视觉描述" % why)
                return "", why

        def run():
            text, why = _ask_once()
            if request is not None and request["cancel"].is_set():
                return
            # 反套路：开头与最近 3 次撞了 → 重生成一次
            if text and recent_heads:
                head = self._app_runtime['SV'].reply_head(text)
                if head and head in recent_heads:
                    self._app_runtime['log']("[看看屏幕] 开头「%s」与最近重复，重新生成一次" % head)
                    hint = ("（上一次你的开头是「%s」，和之前重复了。"
                            "这次换一个完全不同的开头和句式，不要用“哼”“笨蛋主人”"
                            "“才不是”开头，直接说画面里的东西。）" % head)
                    text2, why2 = _ask_once(hint)
                    if text2:
                        head2 = self._app_runtime['SV'].reply_head(text2)
                        # 新回复开头也不撞才采用；仍撞就保留第一次的
                        if head2 and head2 not in recent_heads:
                            text = text2
                        else:
                            self._app_runtime['log']("[看看屏幕] 重试后开头「%s」仍重复，保留原回复" % head2)
                    elif why2:
                        why = why2

            if text:
                text = self._app_runtime['SV'].postprocess_reply(text)
                if request is not None:
                    self._look_event.emit((request, "result", {"text": text, "desc": desc,
                        "scene": scene, "state": state, "pil": pil}))
                    return
                self.say_main(text)
                self._look_screen_to_chat("(框选)", text, ok=True, desc=desc,
                                          shot_path=shot_path)
                try:
                    mem.save(scene, state, text)
                except Exception as ex:
                    self._app_runtime['log']("[看看屏幕] 保存看屏记忆失败: %s: %s"
                        % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            else:
                self._look_fallback(desc, why, request=request, pil=pil)

        if request is not None:
            run()  # 同一个后台任务，两阶段不再另开并行任务。
        else:
            self._app_runtime['threading'].Thread(target=run, daemon=True).start()

    def _look_fallback(self, desc, why="", request=None, pil=None):
        """聊天模型不可用时：把视觉描述用人设口吻显示（不写历史）。"""
        if why:
            self._app_runtime['log']("[看看屏幕] 降级原因：%s" % why)
        text = "唔……我看到了：" + (desc or "（看不清）")
        if len(text) > 120:
            text = text[:118] + "…"
        if request is not None:
            self._look_event.emit((request, "result", {"text": text, "fallback": True, "pil": pil}))
            return
        # 只显示气泡，不写聊天历史
        self.say_main(text)
