# -*- coding: utf-8 -*-
"""vision_tools_mixin.py — 视觉工具调度

从 app_vision.VisionDomain 抽出的工具调度部分，职责只有一件：
截图 → 构造 vision_call → 执行工具。

拆出来的理由：这三个方法自成一个完整闭环，与「看屏主流程」
（_run_look_screen / _new_look_request / cancel_look_screen 等）和「聊天降级」
（_ask_chat_for_look / _look_fallback）无耦合。

依赖约定（与原实现完全一致）：
  - `self._app_runtime`        —— 宿主模块 globals()，提供 Qt/log/os/io/requests
  - `self._vision_cfg` / `self._vision_limits` / `self._vision_style_cfg`
                               —— VisionConfigMixin 提供的配置读取
  - `self._last_shot_pil` / `self._last_shot_ts` / `self._prev_shot_pil`
                               —— 截图缓存，属实例状态（由 VisionDomain._on_look_event
                                  与本 mixin 自身维护）

本文件不做模块级导入：所有依赖都在方法内部延迟导入，与抽出前的导入时机完全一致。
"""


class VisionToolsMixin:
    """视觉工具调度：截图 → 构造 vision_call → 执行工具。"""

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

        按 intent 分派到各自的处理方法，公共准备（模块导入 / 截图 /
        输出目录）在这里做一次。
        """
        try:
            from petcore import vision_tools as VT
            from petcore import vision_locate as VL
        except Exception as ex:
            return False, "视觉工具不可用：%s" % ex, ""

        pil = self._vision_tool_shot()
        if pil is None:
            return False, "拿不到屏幕截图呢……", ""

        out_dir = self._vision_out_dir()

        handler = {
            "colors": self._vt_colors,
            "diff": self._vt_diff,
            "long_ocr": self._vt_long_ocr,
            "foreground": self._vt_foreground,
            "ground": self._vt_ground,
            "detect": self._vt_detect,
        }.get(intent)
        if handler is None:
            return False, "不认识的视觉任务。", ""

        try:
            return handler(pil, target, out_dir, VT, VL)
        except Exception as ex:
            self._app_runtime['log']("[视觉工具] %s 执行失败: %s: %s"
                % (intent, type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
            return False, "出错了：%s" % str(ex)[:60], ""

    def _vision_out_dir(self):
        """视觉工具输出目录（data\\vision\\out）。建不出来就退回 APP_DIR。"""
        _os = self._app_runtime['os']
        out_dir = ""
        try:
            _C = self._app_runtime.get('consts')
            if _C is not None:
                out_dir = _C.VISION_OUT_DIR
        except Exception:
            out_dir = ""
        if not out_dir:
            out_dir = _os.path.join(self._app_runtime['APP_DIR'], "data", "vision", "out")
        try:
            _os.makedirs(out_dir, exist_ok=True)
        except Exception:
            out_dir = self._app_runtime['APP_DIR']
        return out_dir

    def _vt_stamp_path(self, out_dir, prefix, ext="png"):
        """生成带时间戳的输出文件路径。"""
        return self._app_runtime['os'].path.join(
            out_dir, "%s_%d.%s" % (prefix, int(self._app_runtime['time'].time()), ext))

    def _vt_colors(self, pil, target, out_dir, VT, VL):
        """主色提取（纯本地）。"""
        cols = VT.dominant_colors(pil, top=8)
        if not cols:
            return False, "没看出什么颜色。", ""
        lines = ["这块区域的主色："]
        for c in cols[:6]:
            lines.append("  %s  占 %.0f%%" % (c["hex"], c["ratio"] * 100))
        return True, chr(10).join(lines), ""

    def _vt_diff(self, pil, target, out_dir, VT, VL):
        """像素对比（纯本地）。第一次调用只存底图。"""
        other = getattr(self, "_prev_shot_pil", None)
        if other is None:
            self._prev_shot_pil = pil.copy()
            return False, "这是第一张，再截一张我才能对比。", ""
        hp = self._vt_stamp_path(out_dir, "diff")
        r = VT.pixel_diff(other, pil, heatmap_path=hp)
        self._prev_shot_pil = pil.copy()
        txt = "两张图有 %.1f%% 的像素不一样。" % (r["ratio"] * 100)
        if r["regions"]:
            b = r["regions"][0]["box"]
            txt += (chr(10) + "最明显的区域在 (%d,%d)-(%d,%d)。"
                    % (b[0], b[1], b[2], b[3]))
        return True, txt, (r["heatmap"] or "")

    def _vt_long_ocr(self, pil, target, out_dir, VT, VL):
        """长截图分块 OCR（纯本地）。"""
        r = VT.long_screenshot_ocr(pil, chunk_h=1200, overlap=100)
        if not r["markdown"]:
            return False, "这张图里没读出文字。", ""
        return True, ("读到了（%d 段）：" % r["count"]) + chr(10) \
            + r["markdown"][:1500], ""

    def _vt_foreground(self, pil, target, out_dir, VT, VL):
        """前景抠图（纯本地）。"""
        p = self._vt_stamp_path(out_dir, "cut")
        r = VT.extract_foreground(pil, tolerance=40, out_path=p)
        if not r["path"]:
            return False, "抠图失败了……", ""
        return True, "抠好了，去掉了 %.0f%% 的背景。" % (
            r["removed_ratio"] * 100), r["path"]

    def _vt_ground(self, pil, target, out_dir, VT, VL):
        """元素定位（要视觉模型）。"""
        vc = self._vision_tool_call()
        if vc is None:
            return False, "视觉模型没配置好呢……", ""
        if not target:
            return False, "要找什么呀？说清楚点。", ""
        r = VL.ground_element(pil, target, vc)
        if not r["found"]:
            msg = "没找到「%s」。" % target
            if r["err"]:
                msg += "（%s）" % r["err"]
            return False, msg, ""
        b = r["box"]
        p = self._vt_stamp_path(out_dir, "box")
        try:
            VL.draw_boxes(pil, [b]).save(p, "PNG")
        except Exception:
            p = ""
        txt = "找到了「%s」：(%d,%d)-(%d,%d)" % (target, b[0], b[1], b[2], b[3])
        if r["label"]:
            txt += chr(10) + "看起来是：%s" % r["label"]
        return True, txt, p

    def _vt_detect(self, pil, target, out_dir, VT, VL):
        """元素清单（要视觉模型）。"""
        vc = self._vision_tool_call()
        if vc is None:
            return False, "视觉模型没配置好呢……", ""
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
        p = self._vt_stamp_path(out_dir, "det")
        try:
            VL.draw_boxes(pil, els).save(p, "PNG")
        except Exception:
            p = ""
        return True, chr(10).join(lines), p
