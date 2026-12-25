# -*- coding: utf-8 -*-
"""vision_look_mixin.py — 看屏主流程

从 app_vision.VisionDomain 抽出的「看屏主流程」一块，职责只有一件：
发起看屏请求 → 记前台窗口 → 框选 → 视觉调用 → 事件流转 → 保存截图。

拆出来的理由：这 10 个方法自成一个完整闭环（第 01 步到收尾全部串在
`self._look_request` 上），对外只暴露两个入口：
  - `_begin_region_select`（右键「看看屏幕」）
  - `cancel_look_screen` / `_new_look_request`（取消与占位）

依赖约定（与原实现完全一致，方法体逐字未改）：
  - `self._app_runtime`          —— 宿主模块 globals()，提供 Qt/QTimer/QBuffer/
                                    QIODevice/QRect/requests/io/time/math/logging
  - `self.cfg`                   —— PetApp 持有的配置 dict
  - `self._vision_cfg` / `self._vision_limits` / `self._vision_style_cfg` /
    `self._vision_ready_check`   —— VisionConfigMixin
  - `self._screen_under_cursor` / `self._grab_screen_pixmap` —— VisionCaptureMixin
  - `self._look_screen_to_chat_desc` —— VisionReplyMixin（下游，本块只调它）
  - `self._look_current` / `self._look_phase` —— 桌宠.py 提供
  - `self._restore_after_select` —— app_controls 提供
  - `self._pick_line`            —— app_controls 提供
  - `self._screen_memory`        —— 桌宠.py 初始化
  - `self._look_event` / `self.look_to_chat` —— Signal，事件回主线程
  - `self._region_overlay` / `self._look_request` / `self._look_serial` /
    `self._look_last` / `self._look_was_visible` / `self._look_fg_info` /
    `self._look_status` / `self._last_shot_pil` / `self._last_shot_ts`
    —— 实例状态（PetApp 初始化，本块只读写）

依赖方向：本块 → VisionReplyMixin（单向）。VisionReplyMixin 只读
`self._look_request` / `self._look_event` 这两个实例属性，不调用本块任何
方法，因此 MRO 中 Reply 必须排在本块之后。
"""


class VisionLookMixin(object):
    """看屏主流程：请求 → 框选 → 视觉调用 → 事件流转 → 保存截图。"""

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
        elif event == "skipped":
            # 去重跳过：正常行为，不弹错误，只把原因写进状态栏
            self._look_phase(request, "跳过：%s" % (data or "内容未变化"))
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
                self._maybe_speak_look_result(data["text"])
                try:
                    self._screen_memory.save(data.get("scene", "general"), data.get("state", ""), data["text"])
                except Exception as ex:
                    self._app_runtime['log']("[看看屏幕] 保存看屏记忆失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)

    def _maybe_speak_look_result(self, text):
        """看屏结果顺口朗读（受语音开关、自动播、免打扰与翻唱互斥保护）。"""
        if not text or self._app_runtime.get("TEST_MODE"):
            return
        try:
            in_dnd = getattr(self, "_in_dnd", None)
            if callable(in_dnd) and in_dnd():
                return
            vcfg = self.voice_cfg()
            if not (vcfg.get("enabled") and vcfg.get("chat_voice_autoplay", True)):
                return
            cw = getattr(self, "chat_win", None)
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return
            self.speak_voice(text)
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 语音朗读跳过: %s" % ex,
                                     self._app_runtime['logging'].DEBUG)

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

        # ④ 记住原本可见的宠物与聊天窗，稍后恢复（避免聊天窗挡住背后要框选的画面）
        self._look_was_visible = [w for w in self.pets if w.isVisible()]
        for w in self._look_was_visible:
            self.set_visible(w.pet_id, False, "capture")
        cw = getattr(self, "chat_window", None) or getattr(self, "chat_win", None)
        self._look_chat_was_visible = cw if (cw is not None and cw.isVisible()) else None
        if self._look_chat_was_visible is not None:
            self._look_chat_was_visible.hide()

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
            from petcore.vision.region_select import RegionSelectOverlay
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
        cw = getattr(self, "_look_chat_was_visible", None)
        self._look_chat_was_visible = None
        if cw is not None:
            try:
                cw.show()
            except Exception as ex:
                self._app_runtime['log']("[看看屏幕] 恢复聊天窗失败: %s" % ex,
                                         self._app_runtime['logging'].WARNING)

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

        分四段：前置校验 → 图片转换 → 启动后台线程 → 线程主体。
        """
        request = request or self._new_look_request()
        if request is None or not self._look_current(request) or request["running"]:
            return False
        request["running"] = True
        cfg = self._look_screen_cfg()
        self._look_phase(request, "正在处理选区并识别画面；原菜单可取消。")

        holder = self._look_convert_image(image, request)
        if holder is None:
            return False

        try:
            self._app_runtime['threading'].Thread(
                target=lambda: self._look_screen_worker(request, holder, cfg),
                daemon=True).start()
            return True
        except Exception:
            holder["pil"] = None
            self._look_request = None
            self.say_main("看屏任务启动失败；请重试。")
            return False

    def _look_screen_cfg(self):
        """一次性取齐本次看屏需要的配置。"""
        base, key, model = self._vision_cfg()
        _side, _quality, timeout = self._vision_limits()
        _suffix, vis_tokens = self._vision_style_cfg()
        # 用户自定义视觉提示词（空则 None，交给场景提示词）
        _rule = (self.cfg.get("look_screen") or {}).get("vision_system") or ""
        override = None
        if _rule.strip() and not self._app_runtime['is_default_vision_system'](_rule):
            override = _rule.strip()
        return {"base": base, "key": key, "model": model,
                "timeout": timeout, "vis_tokens": vis_tokens,
                "override": override}

    def _look_convert_image(self, image, request):
        """QImage → PIL.Image（只在内存）。失败返回 None 并提示用户。"""
        holder = {"pil": None, "fg": getattr(self, "_look_fg_info", ("", "")),
                  "shot_path": ""}
        try:
            buf = self._app_runtime['QBuffer']()
            buf.open(self._app_runtime['QIODevice'].OpenModeFlag.WriteOnly)
            image.save(buf, "PNG")          # 无损转出，后面由 SV 统一压 JPEG
            raw_png = bytes(buf.data())
            buf.close()
            from PIL import Image as _PILImage
            holder["pil"] = _PILImage.open(
                self._app_runtime['io'].BytesIO(raw_png)).convert("RGB")
            # 缓存与可选截图保存延后到主线程接受结果，取消不能留下本次结果。
            return holder
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 图片转换失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            self.say_main("截图处理失败了呢……")
            self._look_request = None
            return None

    def _look_screen_worker(self, request, holder, cfg):
        """后台线程主体：调 analyze_screen → 交聊天模型。"""
        try:
            pil = holder["pil"]
            fg = holder["fg"]
            if pil is None:
                return
            if request["cancel"].is_set():
                return
            vision_call = self._make_vision_call(request, cfg)
            chat_msg, scene, state = self._app_runtime['SV'].analyze_screen(
                pil, fg, self._screen_memory, vision_call,
                is_selection=True,
                vision_system_override=cfg["override"])
            if request["cancel"].is_set():
                return
            self._app_runtime['log']("[看看屏幕] 场景=%s 状态=%s"
                                     % (scene, (state or "")[:30]))
            if not chat_msg:
                self._look_report_empty(request, scene, state)
                return
            self._look_screen_to_chat_desc(
                chat_msg, scene, state,
                request=request, pil=pil)
        except Exception as ex:
            if request["cancel"].is_set():
                return
            self._app_runtime['log']("[看看屏幕] analyze_screen 失败: %s: %s"
                % (type(ex).__name__, self._app_runtime['mask_secrets'](str(ex))),
                self._app_runtime['logging'].WARNING)
            self._look_event.emit((request, "error",
                                   "画面识别失败；请检查视觉服务后重试。"))
        finally:
            holder["pil"] = None
            self._look_event.emit((request, "ended", None))

    def _look_report_empty(self, request, scene, state):
        """区分两种空消息：去重跳过（正常）vs 真没识别出（要提示重试）。"""
        #   ① 去重跳过 —— analyze_screen 返回 ("", "", 原因)，
        #      这是正常行为（同一屏不必重复看），不该报错
        #   ② 真的没识别出东西 —— 才提示用户重试
        if not scene and state:
            self._app_runtime['log']("[看看屏幕] 跳过：%s" % state)
            self._look_event.emit((request, "skipped", state))
        else:
            self._look_event.emit((request, "error",
                                   "未得到画面识别结果；请重新框选。"))

    def _make_vision_call(self, request, cfg):
        """构造视觉请求函数（OpenAI 兼容 messages → 字符串）。temperature=0.2。"""
        base, key = cfg["base"], cfg["key"]
        model, timeout = cfg["model"], cfg["timeout"]
        vis_tokens = cfg["vis_tokens"]

        def vision_call(messages):
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            self._look_event.emit(
                (request, "phase", "正在请求视觉识别；原菜单可取消。"))
            payload = {
                "model": model,
                "messages": messages,
                "max_tokens": vis_tokens,
                "temperature": 0.2,
            }
            request["sent"] = True
            r = self._vision_post_with_retry(
                request,
                self._app_runtime['vision_join'](base, "chat/completions"),
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"},
                payload=payload, timeout=timeout)
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            if r.status_code != 200:
                raise RuntimeError(
                    self._app_runtime['_http_error_message'](
                        r.status_code, r.text, kind="vision"))
            d = r.json()
            ch = (d.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            txt = (msg.get("content") or "").strip()
            if not txt and ch.get("finish_reason") == "length":
                # token 不够，加大重试一次
                txt = self._vision_retry_bigger(
                    request, payload, base, key, timeout, vis_tokens)
            if not txt:
                reason = (msg.get("reasoning_content") or "").strip()
                if reason:
                    txt = reason.split(chr(10))[-1].strip()[:80]
            return txt

        return vision_call

    def _vision_post_with_retry(self, request, url, headers, payload, timeout, max_retries=1):
        """视觉请求瞬时 429/502/503/504 与代理 SSL/连接断流静默重试（可随时取消）。"""
        req_mod = self._app_runtime['requests']
        t_mod = self._app_runtime['time']
        for attempt in range(max_retries + 1):
            if request["cancel"].is_set():
                raise InterruptedError("看屏已取消")
            try:
                r = req_mod.post(url, headers=headers, json=payload, timeout=timeout)
            except Exception as ex:
                retryable = isinstance(ex, (
                    req_mod.exceptions.SSLError,
                    req_mod.exceptions.ConnectionError,
                    req_mod.exceptions.Timeout,
                ))
                if retryable and attempt < max_retries and not request["cancel"].is_set():
                    self._app_runtime['log'](
                        "[看看屏幕] 网络瞬时异常（%s），1.2s 后静默重试一次" % type(ex).__name__,
                        self._app_runtime['logging'].WARNING)
                    for _ in range(12):
                        if request["cancel"].is_set():
                            raise InterruptedError("看屏已取消")
                        t_mod.sleep(0.1)
                    continue
                raise
            if r.status_code in (429, 502, 503, 504) and attempt < max_retries:
                self._app_runtime['log'](
                    "[看看屏幕] 视觉接口临时繁忙（HTTP %s），1.2s 后静默重试一次" % r.status_code,
                    self._app_runtime['logging'].WARNING)
                for _ in range(12):
                    if request["cancel"].is_set():
                        raise InterruptedError("看屏已取消")
                    t_mod.sleep(0.1)
                continue
            return r
        return r

    def _vision_retry_bigger(self, request, payload, base, key, timeout, vis_tokens):
        """finish_reason=length 时加大 max_tokens 重试一次。"""
        payload["max_tokens"] = min(
            self._app_runtime['VISION_TOKENS_MAX'], vis_tokens * 2)
        if request["cancel"].is_set():
            raise InterruptedError("看屏已取消")
        r2 = self._app_runtime['requests'].post(
            self._app_runtime['vision_join'](base, "chat/completions"),
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"},
            json=payload, timeout=timeout)
        if request["cancel"].is_set():
            raise InterruptedError("看屏已取消")
        if r2.status_code == 200:
            m2 = (r2.json().get("choices") or [{}])[0].get("message") or {}
            return (m2.get("content") or "").strip()
        return ""
