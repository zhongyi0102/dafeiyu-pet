# -*- coding: utf-8 -*-
"""pet_lifecycle_controls.py — 多宠管理与窗口可见性/退出生命周期协作。

从 controls.py 拆出，全部接收 app 实例（self），通过 EXPORT 绑定回 ControlsDomain。
行为、日志格式、异常兜底与原 controls.py 逐行等价。
"""
from __future__ import annotations


def add_pet(self):
    """添加一只新宠物（自动分配 id，错开位置）。"""
    used = {p.get("id") for p in (self.cfg.get("pets") or [])}
    n = 1
    while ("pet%d" % n) in used:
        n += 1
    pid = "pet%d" % n
    base = self.main_pet
    x, y = 300, 300
    if base is not None:
        geo = base._work_area()
        step = max(200, int(base.width()) + 24)
        occupied = [(p.x(), p.y()) for p in (self.pets or []) if p is not None]
        # 优先向左或向右寻找不与现有宠物重叠的空位，避免靠右边缘时叠在主宠身上
        cands = []
        for k in range(1, 8):
            cands.append((base.x() - step * k, base.y()))
            cands.append((base.x() + step * k, base.y()))
        chosen = None
        for cx, cy in cands:
            cx = max(geo.left() + 20, min(geo.right() - 260, cx))
            cy = max(geo.top() + 20, min(geo.bottom() - 340, cy))
            if all(abs(cx - ox) >= 140 or abs(cy - oy) >= 140 for ox, oy in occupied):
                chosen = (cx, cy)
                break
        x, y = chosen if chosen is not None else (
            max(geo.left() + 20, min(geo.right() - 260, base.x() - step)),
            max(geo.top() + 20, min(geo.bottom() - 340, base.y())),
        )
    pet_cfg = {"id": pid, "name": self._app_runtime['default_pet_name'](len(self.cfg.get("pets") or [])),
               "size": 0.7, "x": int(x), "y": int(y),
               "mode": "wander", "display": True, "outfit": ""}
    # 构造时不显示，只有成功落盘才加入正在运行的宠物列表。
    try:
        w = self._app_runtime['PetWindow'](self, pet_cfg, initially_hidden=True)
    except Exception as ex:
        self._app_runtime['log']("[宠物] 创建失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].ERROR)
        return False
    pet_cfg["x"], pet_cfg["y"] = w.x(), w.y()
    pets = self._pets_config_snapshot()
    pets.append(pet_cfg)
    if not self._save_pets_config(pets):
        w.set_animation_visible(False)
        w.food_panel.deleteLater()
        w.deleteLater()
        return False
    self.pets.append(w)
    if not self._app_runtime['TEST_MODE']:
        w.show()
        if hasattr(self, "screen_avoid_enabled") and self.screen_avoid_enabled():
            self._app_runtime['QTimer'].singleShot(
                250, lambda: self.avoid_screen_content(force=False, on_window_change=True),
            )
    self._publish_pet_state(pid, self.get_pet_state(pid), "add")
    self.say_main("新伙伴 %s 来啦" % pid)
    self._app_runtime['log']("[宠物] 添加 %s" % pid)
    if self.settings_window is not None and self.settings_window.isVisible():
        self.settings_window.reload()
    return w


def rename_pet(self, pet_id, new_name):
    """修改指定宠物的显示名称并持久化。"""
    nm = str(new_name or "").strip()[:24]
    if not nm:
        return False
    ok = self.save_pet_changes(pet_id, {"name": nm})
    if ok:
        w = self.get_pet(pet_id)
        if w is not None and isinstance(getattr(w, "pet", None), dict):
            w.pet["name"] = nm
        self._app_runtime['log']("[宠物] 重命名 %s -> %s" % (pet_id, nm))
    return ok


def deoverlap_initial_pets(self):
    """启动时检测旧配置中重合的宠物坐标，自动横向错开防止叠在一起。"""
    placed = []
    for p in (self.pets or []):
        if p is None:
            continue
        cx, cy = p.x(), p.y()
        if any(abs(cx - ox) < 130 and abs(cy - oy) < 130 for ox, oy in placed):
            geo = p._work_area()
            step = max(180, p.width() + 24)
            chosen = None
            for k in range(1, 8):
                for tx in (cx - step * k, cx + step * k):
                    tx = max(geo.left() + 16, min(geo.right() - p.width() - 16, tx))
                    if all(abs(tx - ox) >= 130 or abs(cy - oy) >= 130 for ox, oy in placed):
                        chosen = (tx, cy)
                        break
                if chosen is not None:
                    break
            if chosen is not None:
                p.set_position(int(chosen[0]), int(chosen[1]))
                cx, cy = p.x(), p.y()
        placed.append((cx, cy))


def spread_pets(self):
    """一键散开：将所有可见宠物在当前屏幕横向整齐排开，避免互相重叠。"""
    vis = [p for p in (self.pets or []) if p is not None and p.isVisible()]
    if not vis:
        vis = [p for p in (self.pets or []) if p is not None]
    if not vis:
        return False
    geo = vis[0]._work_area()
    gap = 28
    total_w = sum(p.width() for p in vis) + gap * max(0, len(vis) - 1)
    cur_x = max(geo.left() + 24, geo.right() - 24 - total_w)
    if total_w > geo.width() - 48:
        cur_x = geo.left() + 24
        step_x = max(120, (geo.width() - 48 - vis[-1].width()) // max(1, len(vis) - 1))
    else:
        step_x = None
    for idx, p in enumerate(vis):
        ty = max(geo.top() + 20, geo.bottom() - p.height() - 12)
        tx = cur_x if step_x is None else (geo.left() + 24 + idx * step_x)
        p.set_position(int(tx), int(ty))
        if step_x is None:
            cur_x += p.width() + gap
    return True


def remove_pet(self, pet_id):
    """删除一只宠物；main 不可删，且至少保留一只。"""
    if pet_id == "main":
        return False
    if self.get_pet(pet_id) is self.main_pet:
        return False
    if len(self.cfg.get("pets") or []) <= 1:
        return False
    pets = self._pets_config_snapshot()
    remaining = [p for p in pets if p.get("id") != pet_id]
    if len(remaining) == len(pets) or not self._save_pets_config(remaining):
        return False
    w = self.get_pet(pet_id)
    if w is not None:
        try:
            w.set_animation_visible(False)
            w.hide()
            w.food_panel.deleteLater()
            w.deleteLater()
        except Exception:
            pass
        self.pets = [p for p in self.pets if p is not w]
    self._publish_pet_state(pet_id, "removed", "remove")
    self._app_runtime['log']("[宠物] 删除 %s" % pet_id)
    if self.settings_window is not None and self.settings_window.isVisible():
        self.settings_window.reload()
    return True


def get_pet_state(self, pet_id):
    """返回该宠物当前状态：VISIBLE / HIDDEN / TEMP_HIDDEN。

    判定顺序（以 PetWindow 真实可见性为准）：
      1. 窗口真实可见 → VISIBLE
      2. 不可见且被截屏守卫临时隐藏 → TEMP_HIDDEN
      3. 其余不可见 → HIDDEN（配置里 display=false）
    """
    w = self.get_pet(pet_id)
    if w is None:
        return self._app_runtime['PET_HIDDEN']
    # 1) 真实可见就是 VISIBLE（无论配置怎么写）
    try:
        if w.isVisible():
            return self._app_runtime['PET_VISIBLE']
    except Exception:
        pass
    # 2) 不可见：区分临时隐藏与手动隐藏
    if self._capture_hidden:
        return self._app_runtime['PET_TEMP_HIDDEN']
    return self._app_runtime['PET_HIDDEN']


def pet_mode_text(self, pet_id):
    """模式 → 中文文字。"""
    w = self.get_pet(pet_id)
    mode = (w.mode if w is not None else
            (self._pet_cfg(pet_id) or {}).get("mode", "wander"))
    return self._app_runtime['PET_MODE_TEXT'].get(mode, self._app_runtime['PET_MODE_TEXT']["wander"])


def pet_name(self, pet_id):
    """宠物名字（缺省时按序号补）。"""
    cfg = self._pet_cfg(pet_id) or {}
    name = (cfg.get("name") or "").strip()
    if name:
        return name
    ids = [x.get("id") for x in (self.cfg.get("pets") or [])]
    try:
        return self._app_runtime['default_pet_name'](ids.index(pet_id))
    except ValueError:
        return pet_id


def _pet_cfg(self, pet_id):
    for x in (self.cfg.get("pets") or []):
        if x.get("id") == pet_id:
            return x
    return None


def set_visible(self, pet_id, visible, reason="manual"):
    """所有显示/隐藏操作的唯一入口。

    visible=True  → 显示（并写入 display=true）
    visible=False → 隐藏；reason 决定是否写配置：
                    manual / tray / settings → 写 display=false（HIDDEN）
                    capture                  → 不写配置（TEMP_HIDDEN）
    """
    w = self.get_pet(pet_id)
    if w is None:
        return False
    temp = reason == "capture"
    if not temp and not self.save_pet_changes(pet_id, {"display": bool(visible)}):
        return False
    # 临时隐藏要打上"当前处于临时隐藏"的标记，get_pet_state 靠它区分
    if temp:
        self._capture_hidden = not visible
    if visible:
        if not self._app_runtime['TEST_MODE']:
            try:
                w.show()
                w.raise_()
            except Exception:
                pass
        w.set_animation_visible(True)
    else:
        try:
            w.hide()
        except Exception:
            pass
        w.set_animation_visible(False)
    state = self.get_pet_state(pet_id)
    self._app_runtime['log']("[显示] %s -> %s（%s）" % (pet_id, state, reason))
    self.pet_state_changed.emit(pet_id, state, reason)
    return True


def toggle_visible(self, pet=None):
    """按当前状态取反（不改文字、不自己算状态）。"""
    pet = pet or self.main_pet
    if pet is None:
        return
    pid = pet.pet_id
    cur = self.get_pet_state(pid)
    if cur == self._app_runtime['PET_VISIBLE']:
        self.set_visible(pid, False, "tray")
    else:
        # HIDDEN 或 TEMP_HIDDEN 都走"显示"
        self.set_visible(pid, True, "tray")


def restart_app(self):
    """先确认允许退出，再启动新进程并清理旧进程。

    新进程带 --restart 参数，轮询等待本进程释放单实例 Mutex。
    """
    if getattr(self, "_exit_pending", False):
        return False
    self._exit_pending = True
    if not self._can_exit_app():
        self._exit_pending = False
        return False
    try:
        exe, args = self._app_runtime['desktop_launch_command'](restart=True)
        flags = getattr(self._app_runtime['subprocess'], "CREATE_NO_WINDOW", 0)
        self._app_runtime['subprocess'].Popen([exe] + args, cwd=self._app_runtime['APP_DIR'], creationflags=flags,
                         close_fds=True)
        self._app_runtime['log']("[重启] 已启动新进程：%s %s" % (exe, " ".join(args)))
        try:
            self.say_main("重启中…")
        except Exception:
            pass
    except Exception as ex:
        self._exit_pending = False
        self._app_runtime['log']("[重启] 启动新进程失败: %s: %s"
            % (type(ex).__name__, self._app_runtime['mask_secrets'](str(ex))), self._app_runtime['logging'].ERROR)
        try:
            if not self._app_runtime['TEST_MODE']:
                self._app_runtime['QMessageBox'].warning(self.main_pet, "重启失败",
                                    "无法启动新进程。当前桌宠与未保存输入仍保留，请稍后重试。")
        except Exception:
            pass
        return False
    # 新进程已有 --restart 的 Mutex 等待；不再延迟后重复询问草稿，
    # 避免等待期间又发生编辑或再次点击重启。
    self._finish_app_exit()
    return True


def quit_app(self):
    """退出被取消时不停止任何服务；确认后才进行清理。"""
    if getattr(self, "_exit_pending", False):
        return False
    self._exit_pending = True
    if not self._can_exit_app():
        self._exit_pending = False
        return False
    self._finish_app_exit()
    return True


def _can_exit_app(self):
    """复用待办草稿确认，不先清空输入、不先停止服务。"""
    island = getattr(self, "_island", None)
    manager = getattr(island, "todo_manager", None)
    try:
        if manager is not None:
            if manager.form.dirty and self._capture_hidden:
                self._app_runtime['log']("[退出] 截图隐藏中存在待办草稿，本次取消；恢复后保存或确认放弃。")
                return False
            if not manager.can_leave():
                self._app_runtime['log']("[退出] 用户保留待办草稿，本次取消；服务仍运行。")
                return False
        return True
    except Exception as ex:
        self._app_runtime['log']("[退出] 草稿检查失败，本次取消: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)
        return False


def _finish_app_exit(self):
    """仅在退出已批准后调用；保存清理后直接结束事件循环。"""
    self._app_runtime['log']("[退出] 已批准，开始保存与服务清理。")
    self.cancel_look_screen(notify=False)
    if hasattr(self, "shutdown_screen_avoid"):
        self.shutdown_screen_avoid()
    island = getattr(self, "_island", None)
    manager = getattr(island, "todo_manager", None)
    if manager is not None:
        manager._quit()  # 保留输入直到进程退出，避免 closeEvent 再次否决。
    for name in ("_island", "_weather_service", "_ocr_service"):
        service = getattr(self, name, None)
        if service is not None:
            try:
                service.stop()
            except Exception as ex:
                self._app_runtime['log']("退出服务清理失败: %s: %s" % (name, self._app_runtime['mask_secrets'](str(ex))), self._app_runtime['logging'].WARNING)
    try:
        if self.settings_window is not None:
            self.settings_window.close()
            self.settings_window = None
    except Exception as ex:
        self._app_runtime['log']("退出设置清理失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)
    try:
        if self.chat_window is not None:
            try:
                self.chat_window.shutdown()
            finally:
                self.chat_window.hide()  # 聊天 closeEvent 也会 ignore，退出时先隐藏。
    except Exception as ex:
        self._app_runtime['log']("退出聊天清理失败: %s" % self._app_runtime['mask_secrets'](str(ex)), self._app_runtime['logging'].WARNING)
    self.save_cfg()
    if self.tray is not None:
        self.tray.hide()
    # QApplication.quit() 会再向所有顶层窗口发送 Close 事件；任意
    # ignore() 都能让已停服务的旧实例继续占锁。草稿已在 _can_exit_app
    # 确认，配置/聊天亦已显式保存，不能再次走可否决的关闭流程。
    self._app_runtime['log']("[退出] 保存与服务清理完成，结束事件循环。")
    self._app_runtime['QApplication'].exit(0)


EXPORT = {
    "add_pet": add_pet,
    "rename_pet": rename_pet,
    "deoverlap_initial_pets": deoverlap_initial_pets,
    "spread_pets": spread_pets,
    "remove_pet": remove_pet,
    "get_pet_state": get_pet_state,
    "pet_mode_text": pet_mode_text,
    "pet_name": pet_name,
    "_pet_cfg": _pet_cfg,
    "set_visible": set_visible,
    "toggle_visible": toggle_visible,
    "restart_app": restart_app,
    "quit_app": quit_app,
    "_can_exit_app": _can_exit_app,
    "_finish_app_exit": _finish_app_exit,
}
