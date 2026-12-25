from petcore.timeouts import LOOK_REPLY
# -*- coding: utf-8 -*-
"""vision_reply_mixin.py — 看屏结果的聊天降级

从 app_vision.VisionDomain 抽出的「聊天降级」一块，职责只有一件：
把视觉识别得到的结果交给聊天模型按人设回一句；聊天不可用时降级
显示视觉描述（不写历史）。

拆出来的理由：这一块与「看屏主流程」（发起请求 / 框选 / 视觉调用 /
事件流转 / 保存截图）只通过**实例状态**（`self._look_request`、
`self._look_event`、`self.cfg`）耦合，不依赖 VisionLookMixin 的任何方法；
反过来看屏主流程依赖本块的 `_look_screen_to_chat_desc`。因此 MRO 顺序是
Look → Reply，本块放在最外层。

依赖约定（与原实现完全一致，方法体逐字未改）：
  - `self._app_runtime`         —— 宿主模块 globals()，提供 requests/log/SV/
                                   threading/persona_from_cfg/build_system_prompt
  - `self.cfg`                  —— PetApp 持有的配置 dict
  - `self._chat_cfg`            —— VisionDomain 自留的聊天配置读取
  - `self._screen_memory`       —— 看屏记忆（桌宠.py 初始化）
  - `self.look_to_chat`         —— Signal(str, str, str)
  - `self.chat_window`          —— 聊天窗口（可为 None）
  - `self._append_pairs_to_chat_file` —— chat_history 提供
  - `self._look_event`          —— Signal，事件回传给主线程的 _on_look_event
  - `self.say_main`             —— 气泡输出
"""


class VisionReplyMixin(object):
    """看屏结果的聊天降级：交给聊天模型生成回复，失败显示视觉描述。"""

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
            # 「上下文与感知」页开关：关闭时看屏回复只显示气泡，不进聊天历史
            if not bool((self.cfg.get("context_inject") or {}).get(
                    "lookback_write", True)):
                return
            self._log_visual_timeline_summary(desc, text)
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

        分五段：前置校验 → system 组装 → 单次请求 → 反套路重试 → 结果处理。
        """
        key = (self.cfg.get("ds_api_key") or "").strip()
        if not key:
            self._look_fallback(desc, "未配置聊天 Key", request=request, pil=pil)
            return
        if request is not None:
            if request["cancel"].is_set():
                return
            self._look_event.emit(
                (request, "phase", "画面已识别，正在生成回复；原菜单可取消。"))

        ctx = self._look_chat_context(key)
        ctx.update({"line": line, "desc": desc, "scene": scene, "state": state,
                    "shot_path": shot_path, "request": request, "pil": pil})

        if request is not None:
            # 同一个后台任务，两阶段不再另开并行任务。
            self._look_chat_run(ctx)
        else:
            self._app_runtime['threading'].Thread(
                target=lambda: self._look_chat_run(ctx), daemon=True).start()

    def _look_chat_context(self, key):
        """组装 system 提示词与请求参数，返回上下文 dict。"""
        persona = self._app_runtime['persona_from_cfg'](self.cfg)
        sys_text = self._app_runtime['build_system_prompt'](persona, cfg=self.cfg)
        try:
            sys_text = self.memory.system_content(sys_text)
        except Exception as ex:
            self._app_runtime['log']("[%s] %s 失败: %s: %s"
                % (__name__, "_ask_chat_for_look", type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
        # 只在看屏路径追加规则
        sys_text = sys_text + self._app_runtime['SV'].CHAT_LOOK_RULES
        max_tokens = int(self.cfg.get("max_tokens",
                                      self._app_runtime['MAX_TOKENS_DEFAULT']))
        base_url, _ck, model = self._chat_cfg()

        # 最近 3 次回复的开头两字（反套路比对用）
        recent_heads = set()
        try:
            for rp in (self._screen_memory.recent_replies() or [])[-3:]:
                h = self._app_runtime['SV'].reply_head(rp)
                if h:
                    recent_heads.add(h)
        except Exception:
            pass

        return {"key": key, "sys_text": sys_text, "max_tokens": max_tokens,
                "base_url": base_url, "model": model,
                "mem": self._screen_memory, "recent_heads": recent_heads}

    def _look_chat_once(self, ctx, extra_hint=""):
        """发一次聊天请求，返回 (text, why)。"""
        request = ctx["request"]
        user_msg = ctx["line"] + (("\n" + extra_hint) if extra_hint else "")
        messages = [
            {"role": "system", "content": ctx["sys_text"]},
            {"role": "user", "content": user_msg},
        ]
        try:
            if request is not None and request["cancel"].is_set():
                return "", "已取消"
            if request is not None:
                request["sent"] = True
            r = self._app_runtime['requests'].post(
                ctx["base_url"].rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + ctx["key"],
                         "Content-Type": "application/json"},
                json={"model": ctx["model"], "messages": messages,
                      "max_tokens": ctx["max_tokens"],
                      "temperature": 0.9,
                      "top_p": 0.95},
                timeout=LOOK_REPLY)
            if request is not None and request["cancel"].is_set():
                return "", "已取消"
            if r.status_code == 200:
                try:
                    return (r.json()["choices"][0]["message"]["content"]
                            or "").strip(), ""
                except Exception:
                    return "", ""
            why = "HTTP %s" % r.status_code
            self._app_runtime['log'](
                "[看看屏幕] 聊天模型不可用（%s），降级显示视觉描述" % why)
            return "", why
        except Exception as ex:
            why = type(ex).__name__
            self._app_runtime['log'](
                "[看看屏幕] 聊天请求失败（%s），降级显示视觉描述" % why)
            return "", why

    def _look_chat_run(self, ctx):
        """线程主体：请求 → 反套路重试 → 处理结果。"""
        request = ctx["request"]
        text, why = self._look_chat_once(ctx)
        if request is not None and request["cancel"].is_set():
            return
        text, why = self._look_anti_template(ctx, text, why)

        if text:
            clean_text, stage_acts = text, []
            try:
                from petcore.dialogue.stage_direction import (
                    strip_stage_directions,
                    trigger_stage_motion,
                )
                clean_text, stage_acts = strip_stage_directions(text)
                if clean_text:
                    text = clean_text
                if stage_acts:
                    trigger_stage_motion(self, stage_acts)
            except Exception as ex:
                self._app_runtime['log'](
                    "[看看屏幕] 舞台动作处理失败，按原文继续: %s: %s"
                    % (type(ex).__name__, ex),
                    self._app_runtime['logging'].DEBUG)
            text = self._app_runtime['SV'].postprocess_reply(text)
            self._look_chat_deliver(ctx, text)
        else:
            self._look_fallback(ctx["desc"], why,
                                request=request, pil=ctx["pil"])

    def _look_anti_template(self, ctx, text, why):
        """反套路：开头与最近 3 次撞了 → 重生成一次。返回 (text, why)。"""
        recent_heads = ctx["recent_heads"]
        if not (text and recent_heads):
            return text, why
        head = self._app_runtime['SV'].reply_head(text)
        if not (head and head in recent_heads):
            return text, why
        self._app_runtime['log'](
            "[看看屏幕] 开头「%s」与最近重复，重新生成一次" % head)
        hint = ("（上一次你的开头是「%s」，和之前重复了。"
                "这次换一个完全不同的开头和句式，不要用“哼”“笨蛋主人”"
                "“才不是”开头，直接说画面里的东西。）" % head)
        text2, why2 = self._look_chat_once(ctx, hint)
        if text2:
            head2 = self._app_runtime['SV'].reply_head(text2)
            # 新回复开头也不撞才采用；仍撞就保留第一次的
            if head2 and head2 not in recent_heads:
                return text2, why
            self._app_runtime['log'](
                "[看看屏幕] 重试后开头「%s」仍重复，保留原回复" % head2)
            return text, why
        if why2:
            return text, why2
        return text, why

    def _look_chat_deliver(self, ctx, text):
        """把回复交给 UI / 聊天记录 / 看屏记忆。"""
        request = ctx["request"]
        if request is not None:
            self._look_event.emit(
                (request, "result", {"text": text, "desc": ctx["desc"],
                                     "scene": ctx["scene"], "state": ctx["state"],
                                     "pil": ctx["pil"]}))
            return
        self.say_main(text)
        self._look_screen_to_chat("(框选)", text, ok=True, desc=ctx["desc"],
                                  shot_path=ctx["shot_path"])
        self._log_visual_timeline_summary(
            ctx.get("desc", ""),
            text,
            scene=ctx.get("scene", ""),
            state=ctx.get("state", ""),
        )
        try:
            ctx["mem"].save(ctx["scene"], ctx["state"], text)
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 保存看屏记忆失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    def _log_visual_timeline_summary(self, desc, text, *, scene="", state=""):
        """阅后即焚：把 1 句纯文本紧凑摘要写入 VisualEventTimeline，绝不常驻原图。"""
        try:
            if not bool((self.cfg.get("context_inject") or {}).get(
                    "lookback_write", True)):
                return
            from petcore.vision.privacy_guard import is_privacy_blocked_now
            if is_privacy_blocked_now():
                return
            raw = str(state or "").strip() or str(desc or "").strip() or str(text or "").strip()
            if not raw:
                return
            compact = " ".join(raw.splitlines()).strip()[:96]
            app_dir = str(self._app_runtime.get("APP_DIR") or "")
            if not app_dir:
                return
            fg = getattr(self, "_look_fg_info", None)
            app_name = ""
            win_title = ""
            if isinstance(fg, dict):
                app_name = str(fg.get("proc") or fg.get("app") or "")
                win_title = str(fg.get("title") or "")
            elif isinstance(fg, (tuple, list)) and len(fg) >= 2:
                win_title = str(fg[0] or "")
                app_name = str(fg[1] or "")
            from petcore.dialogue.runtime_hooks import get_runtime_visual_timeline
            get_runtime_visual_timeline(app_dir).log_event(
                compact,
                app_name=app_name,
                window_title=win_title,
                category=str(scene or ""),
            )
        except Exception:
            pass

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
