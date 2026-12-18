# -*- coding: utf-8 -*-
"""vision_config_mixin.py — 视觉配置读取

从 app_vision.VisionDomain 抽出的配置读取部分，职责只有一件：
把 `cfg["look_screen"]` 读成调用方直接可用的值。

拆出来的理由：原 app_vision.py 928 行混了四类职责（配置读取 / 截图 /
工具调度 / 看屏流程+聊天降级），其中配置读取与其余三类无耦合，
是最容易单独成立的一块。

依赖约定（与原实现完全一致）：
  - `self.cfg`            —— PetApp 持有的配置 dict
  - `self._app_runtime`   —— 宿主模块 globals()，提供常量与纯函数

不含任何 QWidget / 网络 / 线程逻辑，纯读配置。
"""


class VisionConfigMixin:
    """视觉配置读取。混入到 PetApp 上，方法名与原 VisionDomain 完全一致。"""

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
        mt = max(self._app_runtime['VISION_TOKENS_MIN'],
                 min(self._app_runtime['VISION_TOKENS_MAX'], mt))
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
        suffix = self._app_runtime['vision_style_suffix'](
            ls.get("style") or self._app_runtime['VISION_STYLE_DEFAULT'])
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

        side = _int("max_side",
                    self._app_runtime['LOOK_SCREEN_SIDE_MIN'],
                    self._app_runtime['LOOK_SCREEN_SIDE_MAX'],
                    self._app_runtime['LOOK_SCREEN_SIDE_DEFAULT'])
        qual = _int("quality",
                    self._app_runtime['LOOK_SCREEN_QUALITY_MIN'],
                    self._app_runtime['LOOK_SCREEN_QUALITY_MAX'],
                    self._app_runtime['LOOK_SCREEN_QUALITY_DEFAULT'])
        tout = _int("timeout",
                    self._app_runtime['LOOK_SCREEN_TIMEOUT_MIN'],
                    self._app_runtime['LOOK_SCREEN_TIMEOUT_MAX'],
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
