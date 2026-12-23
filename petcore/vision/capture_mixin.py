# -*- coding: utf-8 -*-
"""vision_capture_mixin.py — 屏幕截图

从 app_vision.VisionDomain 抽出的截图部分，职责只有一件：
把「当前该截哪块屏、截多大」算清楚并返回 QPixmap。

拆出来的理由：截图与「工具调度 / 看屏流程 / 聊天降级」无耦合，
两个方法自成一个完整的小闭环（选屏 → 按物理像素截）。

依赖约定（与原实现完全一致）：
  - `self._app_runtime`   —— 宿主模块 globals()，提供 Qt 与 log

不读配置、不发网络请求、不碰线程。
"""


class VisionCaptureMixin:
    """屏幕截图。混入到 PetApp 上，方法名与原 VisionDomain 完全一致。"""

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
            from petcore.vision.call_screen import (
                get_foreground_window_info,
                is_private_window,
            )
            from petcore.vision.privacy_guard import (
                is_privacy_blocked_now,
                resolve_widget_hwnd,
                transient_capture_hide,
            )
            if is_privacy_blocked_now():
                self._app_runtime['log']("[看看屏幕] 当前处于隐私避嫌态，已阻断截屏")
                return None, 1.0
            fg_title, fg_proc, _fg_box = get_foreground_window_info()
            if is_private_window(fg_title, fg_proc):
                self._app_runtime['log']("[看看屏幕] 前台命中隐私窗口黑名单，已阻断截屏")
                return None, 1.0

            geo = screen.geometry()          # 逻辑像素
            dpr = float(screen.devicePixelRatio() or 1.0)
            # 按物理尺寸截，避免高 DPI 模糊
            pw = int(round(geo.width() * dpr))
            ph = int(round(geo.height() * dpr))
            pet_hwnd = resolve_widget_hwnd(
                getattr(self, "pet_win", None) or getattr(self, "win", None)
            )
            with transient_capture_hide(pet_hwnd):
                shot = screen.grabWindow(0, 0, 0, pw, ph)
            if shot is None or shot.isNull():
                return None, dpr
            return shot, dpr
        except Exception as ex:
            self._app_runtime['log']("[看看屏幕] 截图失败: %s" % ex, self._app_runtime['logging'].WARNING)
            return None, 1.0
