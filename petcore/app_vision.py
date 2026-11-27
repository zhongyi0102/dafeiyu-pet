# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


from petcore.vision_capture_mixin import VisionCaptureMixin
from petcore.vision_config_mixin import VisionConfigMixin
from petcore.vision_look_mixin import VisionLookMixin
from petcore.vision_reply_mixin import VisionReplyMixin
from petcore.vision_tools_mixin import VisionToolsMixin


class VisionDomain(VisionConfigMixin, VisionCaptureMixin, VisionToolsMixin,
                   VisionLookMixin, VisionReplyMixin):
    """视觉领域入口。

    所有实现已分到 5 个 mixin，本类只保留聊天配置相关方法
    （_purge_default_vision_system / _migrate_chat_cfg / _chat_cfg /
    _chat_cfg_raw —— 见文件末尾说明），方法名与行为完全不变，
    PetApp 的 MRO 与调用点零改动。

    MRO 顺序 = 依赖方向（上游在前）：
      - VisionConfigMixin   ：_vision_cfg / _vision_style_cfg /
                              _vision_system_cfg / _vision_limits /
                              _vision_ready_check
      - VisionCaptureMixin  ：_screen_under_cursor / _grab_screen_pixmap
      - VisionToolsMixin    ：_vision_tool_shot / _vision_tool_call /
                              run_vision_tool
      - VisionLookMixin     ：_new_look_request / cancel_look_screen /
                              _on_look_event / _begin_region_select /
                              _do_region_select / _release_region_overlay /
                              _on_region_cancelled / _on_region_selected /
                              _save_look_shot / _run_look_screen
      - VisionReplyMixin    ：_look_screen_to_chat / _on_look_to_chat /
                              _look_screen_to_chat_desc / _ask_chat_for_look /
                              _look_fallback

    本类剩：聊天配置迁移（4 个方法）。

    为什么 chat_* 四个留在这里而不搬去聊天侧：
      - `_migrate_chat_cfg` / `_purge_default_vision_system` 是**启动期配置
        整形**，由 桌宠.py 启动流程直接调用，和视觉/看屏是同一套 cfg 读写。
      - `_chat_cfg` / `_chat_cfg_raw` 是 chat / chat_memory / chat_requests /
        settings_chat / settings_persona / app_proactive / app_reminders 共 7 个
        模块的公共读取入口，搬走会改动整个聊天侧（不在本次写作用域）。
      - VisionReplyMixin._ask_chat_for_look 也依赖 `self._chat_cfg`，
        所以它必须留在 MRO 可达的位置。
    """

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

        多服务支持：配了 chat_services 就从当前服务解析，
        没配就回落旧的 chat_base / ds_api_key / chat_model 三字段。
        解析异常一律回落旧字段，绝不让聊天崩。
        """
        try:
            from petcore import llm_services as _LS
            base, key, model = _LS.resolve(self.cfg, _LS.CHAT)
            if base and key:
                return base, key, model
        except Exception:
            pass
        base = (self.cfg.get("chat_base") or "").strip()
        key = (self.cfg.get("ds_api_key") or "").strip()
        model = (self.cfg.get("chat_model") or "").strip()
        return base, key, model

    def _chat_keys(self):
        """当前聊天服务的所有 Key（主 Key 优先），供 429 轮换用。"""
        try:
            from petcore import llm_services as _LS
            ks = _LS.resolve_keys(self.cfg, _LS.CHAT)
            if ks:
                return ks
        except Exception:
            pass
        k = (self.cfg.get("ds_api_key") or "").strip()
        return [k] if k else []

    def _chat_cfg_raw(self):
        """界面上要显示的值（迁移后应始终有值）。"""
        return self._chat_cfg()
