# -*- coding: utf-8 -*-
"""app_screen_watch.py — 主动看屏的领域方法

挂在 PetApp 上（Mixin）。职责只有一件：
**判断「现在该不该看一眼屏幕」，该看就把截图交给现有的主动搭话链路。**

设计要点
--------
1. **复用而非重写**：截图走 `_pro_grab_fullscreen_jpg`（已有，含桌宠自动隐藏），
   说话走 `_pro_fire`（已有，含视觉观察 → 聊天模型 → 气泡）。
   本模块只负责「什么时候看」这个决策。

2. **默认关闭**：`cfg["proactive_screen"]["enabled"]` 默认 False，
   用户显式开启后才存在定时器。

3. **三种感知模式**（来自 beilu-eye）：
   - passive 被动：截图存 pending，不自动触发
   - active  主动：变化够大就真看
   - quiet   安静：完全不看

4. **四层漏斗**在 `proactive_screen.ScreenWatchState.gate()` 里，本模块只喂输入。

不依赖 Qt 控件，只用宿主提供的 `_app_runtime`。
"""


class ScreenWatchDomain:
    """主动看屏。重活在后台线程，主线程只做判定。"""

    # ── 配置与状态 ────────────────────────────────────────────
    def screen_watch_cfg(self):
        """读配置（补齐/夹紧）。"""
        try:
            raw = self.cfg.get("proactive_screen")
            return self._app_runtime['PS'].normalize_cfg(raw)
        except Exception as ex:
            self._app_runtime['log']("[主动看屏] 读配置失败: %s: %s"
                % (type(ex).__name__, ex))
            return self._app_runtime['PS'].normalize_cfg(None)

    def _screen_watch_state(self):
        """惰性创建状态对象（从 cfg 恢复频控）。"""
        st = getattr(self, "_sw_state", None)
        if st is None:
            try:
                st = self._app_runtime['PS'].ScreenWatchState(self.screen_watch_cfg())
            except Exception:
                return None
            try:
                st.restore(self.cfg.get("proactive_screen_state"))
            except Exception:
                pass
            self._sw_state = st
        return st

    def _screen_watch_save(self):
        """把频控快照写回 cfg。"""
        try:
            st = getattr(self, "_sw_state", None)
            if st is not None:
                self.cfg["proactive_screen_state"] = st.snapshot()
        except Exception:
            pass

    # ── 主 tick ───────────────────────────────────────────────
    def _screen_watch_tick(self):
        """定时检查：四层漏斗 → 截图 → 交给主动搭话链路。"""
        try:
            cfg = self.screen_watch_cfg()
            if not cfg.get("enabled"):
                return
            st = self._screen_watch_state()
            if st is None:
                return
            st.cfg = cfg

            # 收集漏斗输入
            pet = getattr(self, "main_pet", None)
            visible = bool(pet is not None and pet.isVisible())

            try:
                dnd = bool(self._in_dnd())
            except Exception:
                dnd = False
            try:
                sleeping = getattr(pet, "_idle_stage", "normal") == "sleep"
            except Exception:
                sleeping = False
            # 全屏检测：复用截屏守卫的结论
            fullscreen = False
            try:
                fullscreen = bool(getattr(self, "_capture_guard_full", False))
            except Exception:
                pass

            # 前台窗口
            title = proc = ""
            try:
                title, proc = self._app_runtime['SV'].get_fg_info()
            except Exception:
                pass

            # 闲置秒数
            idle = 0.0
            try:
                idle = float(self._app_runtime['PRO'].input_idle_seconds() or 0)
            except Exception:
                pass

            ok, why = st.gate(visible, proc, title, idle, dnd=dnd,
                              sleeping=sleeping, fullscreen=fullscreen)
            if not ok:
                self._app_runtime['log']("[主动看屏] 跳过：%s" % why,
                    self._app_runtime['logging'].DEBUG)
                return

            # 通过漏斗 → 截图（主线程，因为要 QPixmap）
            self._screen_watch_capture(cfg, st, title, proc, idle)

        except Exception as ex:
            self._app_runtime['log']("[主动看屏] tick 异常: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)

    # ── 截图与分流 ────────────────────────────────────────────
    def _screen_watch_capture(self, cfg, st, title, proc, idle):
        """截图并决定后续动作。

        注意：截图必须在主线程（`_pro_grab_fullscreen_jpg` 用 QPixmap），
        但它内部已经做了隐藏桌宠 + 抓屏，耗时约 50-200ms。
        为不卡动画，只在漏斗全部通过后才调用——正常情况下每分钟最多一次。
        """
        try:
            _pix, pil = self._pro_grab_fullscreen_jpg()
            if pil is None:
                return

            # 变化检测（纯 CPU，毫秒级）
            try:
                h = self._app_runtime['PS'].image_dhash(pil)
                if not st.changed(h):
                    st.mark_skipped()
                    self._app_runtime['log']("[主动看屏] 画面未变化，跳过",
                        self._app_runtime['logging'].DEBUG)
                    return
            except Exception:
                pass

            mode = cfg.get("mode", "passive")

            if mode == "passive":
                # 被动：存着不触发，等主动搭话取用
                st.put_pending(pil, (title, proc))
                self._app_runtime['log']("[主动看屏] 已存 pending（被动模式）",
                    self._app_runtime['logging'].DEBUG)
                return

            # active：真看。复用主动搭话链路（它内部含视觉观察 + 聊天 + 气泡）
            st.mark_fired()
            info = {"title": title, "proc": proc}
            try:
                self._pro_fire(cfg, info, idle, welcome=False, shot_img=pil)
            except Exception as ex:
                self._app_runtime['log']("[主动看屏] 触发失败: %s: %s"
                    % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
        except Exception as ex:
            self._app_runtime['log']("[主动看屏] 截图失败: %s: %s"
                % (type(ex).__name__, ex), self._app_runtime['logging'].WARNING)
        finally:
            self._screen_watch_save()

    # ── 供别处取用 pending ────────────────────────────────────
    def screen_watch_take_pending(self):
        """取走被动模式存下的截图（过期返回 None）。

        主动搭话想用「最近那一屏」时可以调它，避免重复截图。
        """
        st = getattr(self, "_sw_state", None)
        if st is None:
            return None
        try:
            return st.take_pending()
        except Exception:
            return None
