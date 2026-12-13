# -*- coding: utf-8 -*-
"""现有动作职责，保持宿主状态、调用入口及原动画行为。"""


class AppActionDomain:

    def play_action(self, pet=None, name=None):
        """点播一个动作（菜单「动作」用）；移动类会真实走一段。"""
        pet = pet or self.main_pet
        if pet is None or name not in self._app_runtime['ACTIONS']:
            return
        spec = self._app_runtime['ACTIONS'][name]
        pet.target = None
        pet._start_chain_action(name)
        if spec.get("moves"):
            # 移动类：真实走一段（不受"原地待着"限制，这是用户主动点播）
            pet._pick_move_target()
        self._app_runtime['log']("[动作] 点播 %s（%s）" % (name, spec.get("category")))
        label = self._app_runtime['ACTION_LABELS'].get(name) or name
        try:
            import random as _rnd
            from petcore.custom_actions import custom_lines as _clines
            lines = _clines(name)
            pet.say(_rnd.choice(lines) if lines else ("播放：" + label))
        except Exception:
            pet.say("播放：" + label)

    def _build_action_menu(self, menu, pet):
        """动作 → 分类 → 具体动作；新增动作只要登记 ACTIONS 就自动出现。

        有帧序列的动作会在菜单里标上「帧」，方便调试每个帧动作。
        """
        action_menu = menu.addMenu("动作")
        try:
            from petcore import proc_actions as _PA
            fun_sub = action_menu.addMenu("趣味动作（全皮肤）")
            for akey in _PA.MENU_PROC_ACTIONS:
                lbl = _PA.PROC_ACTIONS[akey]["label"]
                fun_sub.addAction(lbl, lambda _=False, a=akey, p=pet: p.play_proc_action(a))
        except Exception:
            pass
        by_cat = {}
        for name, spec in self._app_runtime['ACTIONS'].items():
            by_cat.setdefault(spec.get("category", "其他"), []).append(name)
        order = [c for c in self._app_runtime['ACTION_CATEGORY_LABELS'] if c in by_cat]
        order += [c for c in by_cat if c not in order]
        for cat in order:
            cat_label = self._app_runtime['ACTION_CATEGORY_LABELS'].get(cat, cat)
            sub = action_menu.addMenu(cat_label)
            for name in by_cat[cat]:
                label = self._app_runtime['ACTION_LABELS'].get(name) or name
                if self._app_runtime['action_has_frames'](name):
                    label += "  【帧】"
                a = sub.addAction(label)
                a.triggered.connect(lambda _=False, n=name, p=pet: self.play_action(p, n))
        # 调试项（帧动作计数 / 释放帧缓存）不再进菜单：
        # 功能方法保留（_reload_frames_from_menu 可被代码调用），
        # 只是不出现在右键菜单里。

        # ---- 时节特效并入动作子菜单（启用开关 + 各特效 + 停止）----
        action_menu.addSeparator()
        fc = self._fx_cfg()
        fe = action_menu.addAction("启用时节特效")
        fe.setCheckable(True)
        fe.setChecked(self.is_enabled("seasonal_fx"))
        fe.triggered.connect(lambda on: self.set_feature("seasonal_fx", on))
        fa = action_menu.addAction("按日期自动触发")
        fa.setCheckable(True)
        fa.setChecked(fc["auto"])
        fa.triggered.connect(lambda on: self.set_fx_auto(on))
        fx_sub = action_menu.addMenu("播放特效")
        for fname, fspec in self._app_runtime['SEASONAL_EFFECTS'].items():
            fx_sub.addAction(fspec["label"],
                             lambda _=False, n=fname: self.play_fx(n))
        action_menu.addAction("停止当前特效", self.stop_fx)
        action_menu.addSeparator()
        action_menu.addAction("重新加载动作包", self._reload_custom_actions_from_menu)
        action_menu.addAction("打开动作素材目录", self._open_anim_dir_from_menu)
        return action_menu

    def _reload_custom_actions_from_menu(self):
        """热重载 sprites/anim 下的新动作与 custom_actions.json，无需重启。"""
        try:
            from petcore import consts as _C, custom_actions as _CA
            self._app_runtime['_FRAME_CACHE'].clear()
            for w in self.pets:
                w._stop_frame_anim()
            info = _CA.reload_custom_actions(
                _C.FRAME_ANIM_DIR, _C.ACTIONS,
                _C.ACTION_LABELS, _C.ACTION_CATEGORY_LABELS,
            )
            self.say_main("动作包已重载（自定义 %d 个）" % info.get("count", 0))
            self._app_runtime['log']("[动作包] 热重载完成: %s" % info)
        except Exception as ex:
            self._app_runtime['log']("[动作包] 重载失败: %s" % ex)

    def _open_anim_dir_from_menu(self):
        """在资源管理器打开 sprites/anim/，方便直接放入新动作 PNG 序列帧。"""
        try:
            import os as _os
            from PySide6.QtCore import QUrl as _QUrl
            from PySide6.QtGui import QDesktopServices as _QDS
            from petcore import consts as _C
            _os.makedirs(_C.FRAME_ANIM_DIR, exist_ok=True)
            _QDS.openUrl(_QUrl.fromLocalFile(_C.FRAME_ANIM_DIR))
        except Exception:
            pass

    def _reload_frames_from_menu(self):
        self._app_runtime['_FRAME_CACHE'].clear()
        for w in self.pets:
            w._stop_frame_anim()
        self.say_main("帧缓存已清空，下次播放时重新加载")
        self._app_runtime['log']("[帧动画] 菜单触发：清空缓存")

    def _mood_action(self, user_text, reply_text):
        """按聊天内容判断情绪，播一个对应动作（带冷却，不打断工作状态动画）。

        user_text: 用户这轮说的话
        reply_text: 宠物这轮的回复
        返回命中的情绪名或 ""。
        """
        try:
            # 只在「真正在干活」时让路；success/error 是终态，情绪可以覆盖
            if getattr(self, "_work_state", "idle") in ("thinking", "working"):
                return ""
            # 睡着时不播情绪动作（_idle_stage 定义在 PetWindow 上，
            # 这里通过 main_pet 取；取不到就当没睡，保持原行为）
            try:
                if getattr(self.main_pet, "_idle_stage", "normal") == "sleep":
                    return ""
            except Exception:
                pass
            now = self._app_runtime['time'].time()
            last = getattr(self, "_mood_last", 0.0)
            text = ((user_text or "") + " " + (reply_text or "")).lower()
            if not text.strip():
                return ""
            for name, keys, act, cool in self._app_runtime['MOOD_ACTIONS']:
                if not any(k.lower() in text for k in keys):
                    continue
                # 该情绪自己的冷却
                cd = getattr(self, "_mood_cd", {})
                if now - float(cd.get(name, 0.0)) < cool:
                    return ""
                # 全局冷却
                if now - last < self._app_runtime['MOOD_COOLDOWN_DEFAULT']:
                    return ""
                pet = self.main_pet
                if pet is None or act not in self._app_runtime['ACTIONS']:
                    return ""
                # 停掉 success/error 的回 idle 定时器，避免 2.2s 后把情绪动作打断
                try:
                    self._work_hold_timer.stop()
                except Exception:
                    pass
                self._work_state = "idle"
                pet._start_chain_action(act)
                # 情绪动作要「一眼看出来」：跳过与待机几乎一样的开头帧，
                # 直接从 25% 处起播（害羞的蹲下捂脸、跳舞的抬手都在前中段）
                frames = pet._frame_list(act) or []
                if frames:
                    try:
                        pet._start_frame_anim(act, start_index=len(frames) // 4)
                    except Exception:
                        pass
                # 情绪动作播短一点（6 秒），尽快回到待机，避免拖沓
                pet.chain_dur = min(pet.chain_dur, 6.0)
                cd[name] = now
                self._mood_cd = cd
                self._mood_last = now
                self._app_runtime['log']("[情绪] %s -> %s" % (name, act))
                return name
        except Exception as ex:
            self._app_runtime['log']("[情绪] 判断失败: %s: %s" % (type(ex).__name__, ex),
                self._app_runtime['logging'].WARNING)
        return ""

    def set_work_state(self, state):
        """切换工作状态（thinking/working/waiting/success/error/idle）。

        照 dsh-pet：状态无变化不重复播（签名比对防刷屏）。
        """
        if state not in self._app_runtime['WORK_STATES']:
            return
        if state == self._work_state:
            return
        self._work_state = state
        act, loop, _msg = self._app_runtime['WORK_STATES'][state]
        self._app_runtime['log']("[工作状态] -> %s%s" % (state, ("（%s）" % act) if act else ""))
        if self.main_pet is None:
            return
        if act is None:
            # 回空闲：停掉状态动画，让动画链继续
            self.main_pet._stop_frame_anim()
            self.main_pet.chain_elapsed = 0.0
            self._work_hold_timer.stop()
            return
        pet = self.main_pet
        if not pet._start_frame_anim(act):
            return
        pet.chain_action = act
        pet.chain_dur = float(self._app_runtime['ACTIONS'].get(act, {}).get("duration", 10.0))
        pet.chain_elapsed = 0.0
        # 终态动画播一会儿后自动回 idle
        self._work_hold_timer.stop()
        if state in ("success", "error"):
            self._work_hold_timer.start(int(self._app_runtime['WORK_RESULT_HOLD'] * 1000))

    def _work_hold_timeout(self):
        self.set_work_state("idle")
