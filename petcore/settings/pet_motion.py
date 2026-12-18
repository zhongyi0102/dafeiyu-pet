# -*- coding: utf-8 -*-
"""现有SettingsWindow领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""


class PetMotionSettingsPage:

    def _on_add_pet(self):
        """添加宠物后刷新物理组联动状态（互撞从置灰恢复可用）。"""
        self._setting_feedback(self.app.add_pet() is not False)
        self._refresh_pet_physics_state()

    def _on_physics_toggle(self, on):
        """甩抛物理开关：写配置 + 子项置灰联动。"""
        saved = self.app.set_feature("physics", bool(on))
        self._refresh_pet_physics_state()
        return saved

    def _selected_pet(self):
        row = self.pet_list.currentRow()
        cfg_list = self.app.cfg.get("pets") or []
        if 0 <= row < len(cfg_list):
            pid = cfg_list[row].get("id")
            return self.app.get_pet(pid)
        return None

    def _delete_selected_pet(self):
        pet = self._selected_pet()
        if pet is None:
            return
        if pet.pet_id == "main":
            self._settings_runtime['QMessageBox'].information(self, "删除宠物", "id 为 main 的宠物必须保留，不能删除")
            return
        ret = self._settings_runtime['QMessageBox'].question(self, "删除宠物",
                                   "确定删除宠物「%s」吗？" % pet.pet_id,
                                   self._settings_runtime['QMessageBox'].StandardButton.Yes | self._settings_runtime['QMessageBox'].StandardButton.No,
                                   self._settings_runtime['QMessageBox'].StandardButton.No)
        if ret == self._settings_runtime['QMessageBox'].StandardButton.Yes:
            self._setting_feedback(self.app.remove_pet(pet.pet_id))

    def _apply_to_selected(self, field, value):
        pet = self._selected_pet()
        if pet is None:
            return False
        if field == "size":
            saved = pet.set_size(float(value))
        elif field == "mode":
            saved = pet.set_mode(str(value))
        else:
            return False
        self._refresh_pet_controls()
        return saved

    def _apply_position(self, center=False, snap=False):
        pet = self._selected_pet()
        if pet is None:
            return
        if center:
            geo = pet._work_area()
            x = geo.left() + (geo.width() - pet.width()) // 2
            y = geo.top() + (geo.height() - pet.height()) // 2
        elif snap:
            x, y = pet.x(), pet.y()
        else:
            x, y = self.pos_x.value(), self.pos_y.value()
        saved = pet.set_position(x, y)
        self._setting_feedback(saved)
        if saved:
            self._refresh_pet_controls()
        return saved

    def _on_rename_selected_pet(self):
        pet = self._selected_pet()
        if pet is None or not hasattr(self, "pet_name_edit"):
            return
        new_name = self.pet_name_edit.text().strip()
        if not new_name:
            return
        saved = self.app.rename_pet(pet.pet_id, new_name) if hasattr(self.app, "rename_pet") else False
        self._setting_feedback(saved)
        if saved:
            self.refresh_pet_page()

    def _on_locate_selected_pet(self):
        pet = self._selected_pet()
        if pet is not None and hasattr(pet, "locate_highlight"):
            pet.locate_highlight()

    def _on_spread_pets(self):
        if hasattr(self.app, "spread_pets"):
            ok = self.app.spread_pets()
            self._setting_feedback(ok)
            self.refresh_pet_page()

    def _on_selected_perch_toggled(self, on: bool):
        pet = self._selected_pet()
        if pet is not None and hasattr(pet, "set_perch_enabled"):
            pet.set_perch_enabled(bool(on))
            self._setting_feedback(True)

    def _on_selected_perch_side_changed(self, _idx: int):
        pet = self._selected_pet()
        if pet is None or not hasattr(pet, "set_perch_side"):
            return
        side = str(self.pet_perch_side_box.currentData() or "auto")
        pet.set_perch_side(side)
        if hasattr(self, "pet_perch_sw"):
            self.pet_perch_sw.blockSignals(True)
            self.pet_perch_sw.setChecked(True)
            self.pet_perch_sw.blockSignals(False)
        self._setting_feedback(True)

    def _on_selected_perch_reset(self):
        pet = self._selected_pet()
        if pet is not None and hasattr(pet, "reset_perch_position"):
            pet.reset_perch_position()
            self._setting_feedback(True)
            self.refresh_pet_page()

    def _on_selected_lock_toggled(self, on: bool):
        pet = self._selected_pet()
        if pet is not None and hasattr(pet, "set_pos_locked"):
            pet.set_pos_locked(bool(on))
            self._setting_feedback(True)

    def _toggle_selected_visible(self):
        """按钮只做一件事：按当前状态取反调用 set_visible，不自己改文字。"""
        pet = self._selected_pet()
        if pet is None:
            return
        pid = pet.pet_id
        state = self.app.get_pet_state(pid)
        if state == self._settings_runtime['PET_TEMP_HIDDEN']:
            # 临时隐藏时按钮是灰的，正常点不到；兜底也走"显示"
            self._setting_feedback(self.app.set_visible(pid, True, "settings"))
            return
        self._setting_feedback(self.app.set_visible(pid, state != self._settings_runtime['PET_VISIBLE'], "settings"))

    def refresh_pet_page(self):
        """一次性刷新宠物页：列表文字 / 按钮文字与可用性 / X-Y 坐标。

        列表与按钮**都只通过 get_pet_state + state_text 取状态**，
        不另存字符串或布尔值。
        """
        # ---- 列表：带当前衣服头像 {名称} · {衣装} · {模式} · {状态} ----
        from PySide6.QtWidgets import QListWidgetItem
        from petcore import consts as _C
        from petcore.pet import outfits as _OF
        from petcore.settings.wardrobe import make_centered_icon, short_outfit_label
        pets_cfg = self.app.cfg.get("pets") or []
        cur_row = self.pet_list.currentRow()
        try:
            self.pet_list.blockSignals(True)
            self.pet_list.clear()
            for c in pets_cfg:
                pid = c.get("id")
                name = self.app.pet_name(pid)
                mode_text = self.app.pet_mode_text(pid)
                state_text = self.app.state_text(self.app.get_pet_state(pid))
                w = self.app.get_pet(pid)
                oid = w.current_outfit_id() if (w is not None and hasattr(w, "current_outfit_id")) else (c.get("outfit") or _OF.DEFAULT_OUTFIT_ID)
                oinfo = _OF.find_outfit(_C.SPRITE_DIR, oid)
                oshort = short_outfit_label(oinfo["label"])
                icon = make_centered_icon(oinfo.get("preview", ""), 34, 34)
                extra = w.avoid_status_label() if (w is not None and hasattr(w, "avoid_status_label")) else ""
                row_txt = "%s  ·  %s  ·  %s  ·  %s" % (name, oshort, mode_text, state_text)
                if extra:
                    row_txt += "  [%s]" % extra
                self.pet_list.addItem(QListWidgetItem(icon, row_txt))
            if pets_cfg:
                self.pet_list.setCurrentRow(max(0, min(cur_row, len(pets_cfg) - 1)))
        finally:
            self.pet_list.blockSignals(False)

        # ---- 选中项：名称 / 按钮文字 + 可用性 + 坐标 ----
        pet = self._selected_pet()
        if getattr(self, "wardrobe_section", None) is not None:
            self.wardrobe_section.sync_pet(pet)
        if hasattr(self, "pet_locate_btn"):
            self.pet_locate_btn.setEnabled(pet is not None)
        if hasattr(self, "pet_name_edit"):
            self.pet_name_edit.setEnabled(pet is not None)
            self.pet_name_edit.setText(self.app.pet_name(pet.pet_id) if pet is not None else "")
        if pet is None:
            self.pet_vis_btn.setText("隐藏这只")
            self.pet_vis_btn.setEnabled(False)
            self.pet_vis_btn.setToolTip("")
            return
        pid = pet.pet_id
        state = self.app.get_pet_state(pid)
        if state == self._settings_runtime['PET_VISIBLE']:
            self.pet_vis_btn.setText("隐藏这只")
            self.pet_vis_btn.setEnabled(True)
            self.pet_vis_btn.setToolTip("")
        elif state == self._settings_runtime['PET_HIDDEN']:
            self.pet_vis_btn.setText("显示这只")
            self.pet_vis_btn.setEnabled(True)
            self.pet_vis_btn.setToolTip("")
        else:  # PET_TEMP_HIDDEN
            self.pet_vis_btn.setText(self.app.state_text(state))
            self.pet_vis_btn.setEnabled(False)
            self.pet_vis_btn.setToolTip("当前为临时隐藏（截屏守卫），稍后会自动恢复")

        # 坐标 / 大小 / 模式 / 趴窗
        controls = [self.pet_size_box, self.pet_mode_box, self.pos_x, self.pos_y]
        if hasattr(self, "pet_perch_sw"):
            controls.extend([self.pet_perch_sw, self.pet_perch_side_box])
        if hasattr(self, "pet_lock_cb"):
            controls.append(self.pet_lock_cb)
        blocked = [c.blockSignals(True) for c in controls]
        try:
            for i in range(self.pet_size_box.count()):
                if abs(float(self.pet_size_box.itemData(i)) - float(pet.pet.get("size", 0.7))) < 1e-6:
                    self.pet_size_box.setCurrentIndex(i)
                    break
            for i in range(self.pet_mode_box.count()):
                if self.pet_mode_box.itemData(i) == pet.mode:
                    self.pet_mode_box.setCurrentIndex(i)
                    break
            self.pos_x.setValue(pet.x())
            self.pos_y.setValue(pet.y())
            if hasattr(self, "pet_perch_sw"):
                self.pet_perch_sw.setChecked(pet.perch_enabled() if hasattr(pet, "perch_enabled") else False)
                pside = pet.perch_side() if hasattr(pet, "perch_side") else "auto"
                for i in range(self.pet_perch_side_box.count()):
                    if self.pet_perch_side_box.itemData(i) == pside:
                        self.pet_perch_side_box.setCurrentIndex(i)
                        break
            if hasattr(self, "pet_lock_cb"):
                self.pet_lock_cb.setChecked(pet.pos_locked() if hasattr(pet, "pos_locked") else False)
        finally:
            for control, was_blocked in zip(controls, blocked):
                control.blockSignals(was_blocked)
        self._sync_setting_values()

    def _refresh_pet_controls(self):
        self.refresh_pet_page()

    def _on_pet_state_changed(self, pet_id, state, reason):
        """收到显示状态信号 → 刷新宠物页（只刷这一页）。"""
        try:
            row = self.list.currentRow()
            if (self.isVisible() and 0 <= row < len(self.PAGES)
                    and self.PAGES[row][0] == "pet"):
                self.refresh_pet_page()
        except Exception:
            pass

    def _on_pet_state_snapshot(self, snapshot):
        changed = snapshot.data.get("last_changed") or {}
        self._on_pet_state_changed(changed.get("id", ""), changed.get("state", ""),
                                   changed.get("reason", ""))

    def _refresh_motion_controls(self):
        """把物理/权重/tier 滑条回填成当前配置值。

        reload() 不刷这些滑条（历史上只刷功能开关/宠物/聊天/视觉），
        导致「恢复默认」后 UI 停在旧值、配置却是新值 —— 看起来像没生效。

        回填只动 box 并 blockSignals：spin 的 from_box 会同步滑条位置
        （小数 step 时滑条内部是整数刻度，由 _slider_row 的映射换算）。
        """
        try:
            ph = self.app._physics_cfg()
            for key, pair in getattr(self, "_physics_sliders", {}).items():
                s, box = pair
                v = float(ph.get(key, self._settings_runtime['DEFAULT_PHYSICS'].get(key, box.minimum())))
                box.blockSignals(True)
                box.setValue(v)
                box.blockSignals(False)
                # 手动同步滑条位置（与 _slider_row 的映射一致）
                lo = box.minimum()
                if isinstance(box.singleStep(), float) and 0 < box.singleStep() < 1:
                    scale = box.singleStep()
                    s.blockSignals(True)
                    s.setValue(int(round((v - lo) / scale)))
                    s.blockSignals(False)
                else:
                    s.blockSignals(True)
                    s.setValue(int(round(v)))
                    s.blockSignals(False)
        except Exception:
            pass
        try:
            weights = self.app.cfg.get("animation_weights") or {}
            for key, pair in getattr(self, "_anim_sliders", {}).items():
                s, box = pair
                v = float(weights.get(key, self._settings_runtime['ACTION_CATEGORY_WEIGHTS'].get(key, 5)))
                s.blockSignals(True); box.blockSignals(True)
                s.setValue(int(v)); box.setValue(v)
                s.blockSignals(False); box.blockSignals(False)
            tiers = self.app.cfg.get("animation_tiers") or {}
            for key, pair in getattr(self, "_tier_sliders", {}).items():
                s, box = pair
                v = float(tiers.get(key, self._settings_runtime['ANIMATION_TIERS_DEFAULT'].get(key, 0))) * 100.0
                s.blockSignals(True); box.blockSignals(True)
                s.setValue(int(v)); box.setValue(v)
                s.blockSignals(False); box.blockSignals(False)
        except Exception:
            pass

    def _reset_physics(self):
        if not self._save_settings({"physics": dict(self._settings_runtime['DEFAULT_PHYSICS'])}):
            return False
        self._refresh_motion_controls()
        self._sync_setting_values()
        self.app.say_main("物理参数已恢复默认")
        return True

    def _set_strength(self, key, value):
        try:
            strength = max(0.0, min(1.0, float(value)))
        except Exception:
            return False
        if not self._save_settings({key: strength}):
            return False
        label = "转向强度" if key == "turn_strength" else "代码动作强度"
        pct = int(round(float(value) * 100))
        self.app.say_main("%s：%d%%" % (label, pct))
        return True

    def _set_tier_weight(self, key, value):
        tiers = self.app.cfg.get("animation_tiers")
        if not isinstance(tiers, dict):
            tiers = dict(self._settings_runtime['ANIMATION_TIERS_DEFAULT'])
        else:
            tiers = dict(tiers)
        tiers[key] = max(0.0, min(1.0, float(value) / 100.0))
        return self._save_settings({"animation_tiers": tiers})

    def _on_debug_toggled(self, expanded):
        """展开时启动自动刷新，收起时停止并只更新标题小字。"""
        try:
            if expanded:
                self._refresh_debug()
                self._debug_timer.start()
            else:
                self._debug_timer.stop()
                self._refresh_debug()
        except Exception:
            pass

    def _refresh_debug(self):
        """显示当前待机状态 + 最近 20 个动作 + 帧动作数与内存。

        收起时只更新标题右侧的状态小字（省渲染开销）。
        """
        try:
            pet = self.app.main_pet
            if pet is None:
                return
            sec = pet._idle_seconds()
            stage = pet._idle_stage
            # 标题右侧小字：阶段 · 当前动作
            try:
                act = pet.chain_action or pet._combo or ""
                summary = stage + (" · " + str(act) if act else "")
                self._debug_section.set_summary(summary)
            except Exception:
                pass
            if not self._debug_section.is_expanded():
                return          # 收起时不填详细内容
            self._idle_state.setText(
                "待机状态：%s · 已静默 %d 秒（%d 秒后犯困 / %d 秒后坐下 / %d 秒后睡觉）\n"
                "当前动作：%s · 连招：%s · 转向中：%s"
                % (stage, int(sec),
                   int(self._settings_runtime['IDLE_BORED_AFTER']), int(self._settings_runtime['IDLE_SIT_AFTER']), int(self._settings_runtime['IDLE_SLEEP_AFTER']),
                   pet.chain_action or "-",
                   pet._combo or "-",
                   "是" if pet._turn_t > 0 else "否"))
            hist = pet._action_history[-20:]
            if hist:
                lines = ["%s" % name for _t, name in reversed(hist)]
                self._action_log.setText("最近 20 个动作（新→旧）：\n" + " → ".join(lines))
            else:
                self._action_log.setText("最近 20 个动作：暂无")
        except Exception:
            pass

    def _set_frame_anim(self, on):
        fa = self.app.cfg.get("frame_anim")
        if not isinstance(fa, dict):
            fa = {}
        else:
            fa = dict(fa)
        fa["enabled"] = bool(on)
        if not self._save_settings({"frame_anim": fa}):
            return False
        if not on:
            for w in self.app.pets:
                w._stop_frame_anim()
        self.app.say_main("帧序列动画：" + ("开" if on else "关"))
        self._refresh_frame_stat()
        return True

    def _reload_frames(self):
        self._settings_runtime['_FRAME_CACHE'].clear()
        for w in self.app.pets:
            w._stop_frame_anim()
        self._refresh_frame_stat()
        self.app.say_main("已重新扫描帧目录")

    def _clear_frames(self):
        self._settings_runtime['_FRAME_CACHE'].clear()
        for w in self.app.pets:
            w._stop_frame_anim()
        self._refresh_frame_stat()
        self.app.say_main("帧缓存已释放")

    def _refresh_frame_stat(self):
        """帧状态行已移除，保留空方法供既有调用点使用。"""

    def _set_anim_rate(self, rate):
        if not self._save_settings({"anim_rate": float(rate)}):
            return False
        self.app.say_main("播放速率 %.2gx" % float(rate))
        return True

    def _set_anim_cfg(self, key, value):
        return self._save_settings({key: value})

    def _set_anim_weight(self, key, value):
        w = self.app.cfg.get("animation_weights")
        if not isinstance(w, dict):
            w = {}
        else:
            w = dict(w)
        w[key] = max(0, min(50, float(value)))
        return self._save_settings({"animation_weights": w})

    def _reset_anim(self):
        if not self._save_settings({"animation_weights": dict(self._settings_runtime['ACTION_CATEGORY_WEIGHTS']),
                "animation_mode": "auto", "animation_tiers": dict(self._settings_runtime['ANIMATION_TIERS_DEFAULT']),
                "turn_strength": self._settings_runtime['TURN_STRENGTH_DEFAULT'], "action_strength": self._settings_runtime['ACTION_STRENGTH_DEFAULT']}):
            return False
        self._refresh_motion_controls()
        self._refresh_frame_stat()
        self._refresh_debug()
        self._sync_setting_values()
        self.app.say_main("动画参数已恢复默认")
        return True

    def _update_island_position_text(self, value):
        side = self._island_dock.currentData() != "top"
        direction = ("偏上" if side else "偏左") if value < 0 else ("偏下" if side else "偏右")
        self._island_position_value.setText("居中" if value == 0 else "%s %d%%" % (direction, abs(value)))
