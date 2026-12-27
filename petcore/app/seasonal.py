# -*- coding: utf-8 -*-
"""现有PetApp领域方法；配置/窗口/运行状态仍由宿主持有。

原模块全局通过宿主引用读取，保留主题更新与测试替换入口；不反向导入宿主。
"""
import os

from petcore import json_store


class SeasonalDomain:

    # 节日台词：同一天最多 2 次，且两次间隔至少 4 小时
    FESTIVAL_DAILY_MAX = 2
    FESTIVAL_MIN_INTERVAL_SEC = 14400

    def _festival_state_path(self):
        app_dir = self._app_runtime['APP_DIR']
        return os.path.join(app_dir, "data", "state", "festival_state.json")

    def _festival_state_load(self):
        data = json_store.load(self._festival_state_path(), {})
        if not isinstance(data, dict):
            data = {}
        try:
            count = max(0, int(data.get("count") or 0))
        except Exception:
            count = 0
        try:
            last_ts = float(data.get("last_ts") or 0.0)
        except Exception:
            last_ts = 0.0
        return {"date": str(data.get("date") or ""),
                "count": count, "last_ts": last_ts}

    def _festival_state_save(self, state):
        try:
            return json_store.save(self._festival_state_path(), state)
        except Exception:
            return False

    def _festival_debug(self, msg):
        try:
            level = self._app_runtime['logging'].DEBUG
        except Exception:
            level = 10
        try:
            self._app_runtime['log'](msg, level)
        except Exception:
            pass

    def _festival_allowed(self, now):
        """判断此刻是否允许说节日台词。返回 (allowed, state, reason)。"""
        today = now.strftime("%Y-%m-%d")
        state = self._festival_state_load()
        allow = getattr(self, "allow_proactive_attention", None)
        if callable(allow):
            dec = allow("festival")
            if not dec.allowed:
                return False, state, dec.reason
        if state["date"] != today:
            return True, {"date": today, "count": 0, "last_ts": 0.0}, ""
        if state["count"] >= self.FESTIVAL_DAILY_MAX:
            return False, state, "今日已达 %d 次上限" % self.FESTIVAL_DAILY_MAX
        if state["last_ts"] > 0:
            try:
                elapsed = float(now.timestamp()) - state["last_ts"]
            except Exception:
                elapsed = 0.0
            if elapsed < self.FESTIVAL_MIN_INTERVAL_SEC:
                return False, state, "距上次不足 4 小时"
        return True, state, ""

    def _festival_record_say(self, now):
        today = now.strftime("%Y-%m-%d")
        state = self._festival_state_load()
        count = state["count"] if state["date"] == today else 0
        try:
            ts = float(now.timestamp())
        except Exception:
            ts = 0.0
        self._festival_state_save({
            "date": today,
            "count": count + 1,
            "last_ts": ts,
        })
        rec = getattr(self, "record_proactive_attention", None)
        if callable(rec):
            rec("festival")

    def _fx_cfg(self):
        f = self.cfg.get("seasonal_fx")
        if not isinstance(f, dict):
            f = {}
        return {"enabled": bool(f.get("enabled", self._app_runtime['SEASONAL_DEFAULT_ON'])),
                "auto": bool(f.get("auto", True))}

    def _save_fx_cfg(self, patch):
        f = self.cfg.get("seasonal_fx")
        if not isinstance(f, dict):
            f = {}
        f.update(patch)
        self.cfg["seasonal_fx"] = f
        self.save_cfg()

    def set_seasonal_fx(self, on):
        self._save_fx_cfg({"enabled": bool(on)})
        if not on:
            self.stop_fx()
        self.say_main("时节特效：" + ("开" if on else "关"))

    def set_fx_auto(self, on):
        self._save_fx_cfg({"auto": bool(on)})
        self.say_main("自动触发时节特效：" + ("开" if on else "关"))

    def stop_fx(self):
        for w in self.pets:
            w.stop_fx()

    def play_fx(self, name, pet=None):
        """播放指定时节特效（几秒后自动结束）。"""
        pet = pet or self.main_pet
        if pet is None or name not in self._app_runtime['SEASONAL_EFFECTS']:
            return
        if not self.is_enabled("seasonal_fx"):
            self.say_main("时节特效已关闭，可在「设置 → 功能开关」里打开")
            return
        rect = self._fx_screens_for_pet(pet)
        scale = 1.0
        try:
            scale = max(0.75, min(2.0, pet.cur_h / 238.0))
        except Exception:
            scale = 1.0
        pet.start_fx(self._app_runtime['SeasonalEffect'](name, rect, scale))
        label = self._app_runtime['SEASONAL_EFFECTS'][name]["label"]
        self._app_runtime['log']("[特效] 播放 %s" % label)
        self._fx_last_auto = name
        # 有对应角色动作就一起播（真实素材，比代码粒子更有节日感）
        act = self._app_runtime['SEASONAL_ACTIONS'].get(name)
        if act and act in self._app_runtime['ACTIONS']:
            pet._start_frame_anim(act)
            # 特效期间循环播放，播完整段（而不是播一次就停）
            pet._frame_loop = True
            pet._frame_hold = False
            pet.chain_action = act
            pet.chain_dur = float(self._app_runtime['ACTIONS'][act].get("duration", 2.1))
            pet.chain_elapsed = 0.0

    def _fx_due_names(self, today=None):
        """今天该触发的特效（按公历区间 / 农历表 / 万圣节等）。"""
        today = today or self._app_runtime['datetime'].date.today()
        md = today.strftime("%m-%d")
        names = []
        for name, spec in self._app_runtime['SEASONAL_EFFECTS'].items():
            trig = spec.get("trigger")
            lunar = spec.get("lunar")
            hit = False
            if trig:
                start, end = trig
                if start <= end:
                    hit = start <= md <= end
                else:                       # 跨年区间，如 12-01 ~ 02-15
                    hit = md >= start or md <= end
            if not hit and lunar:
                table = self._app_runtime['LUNAR_FESTIVAL_DATES'].get(lunar) or {}
                hit = table.get(today.year) == md
            if hit:
                names.append(name)
        return names

    def _fx_auto_tick(self):
        """定时检查：同一天只在冷却后自动播一次。"""
        if not self.is_enabled("seasonal_fx") or not self._fx_cfg()["auto"]:
            return
        if self._app_runtime['time'].time() - self._fx_last_auto_time < self._app_runtime['SEASONAL_AUTO_COOLDOWN']:
            return
        names = self._fx_due_names()
        if not names:
            return
        self.play_fx(names[0])
        self._fx_last_auto_time = self._app_runtime['time'].time()

    def _fx_startup_say(self):
        """启动时按日期触发一次。"""
        if not self.is_enabled("seasonal_fx") or not self._fx_cfg()["auto"]:
            return
        names = self._fx_due_names()
        if not names:
            return
        name = names[0]
        pet = self.main_pet
        if pet is None:
            return
        rect = self._fx_screens_for_pet(pet)
        pet.start_fx(self._app_runtime['SeasonalEffect'](name, rect, 1.0))
        self._app_runtime['log']("[特效] 启动触发 %s" % self._app_runtime['SEASONAL_EFFECTS'][name]["label"])
        self._fx_last_auto_time = self._app_runtime['time'].time()

    def _festival_names_today(self, day=None):
        """返回今天命中的节日名列表（支持提前预热 / 持续 / 过后回味三段窗口）。"""
        d = day or self._app_runtime['datetime'].date.today()
        md = d.strftime("%m-%d")
        names = []
        for name, win in self._app_runtime['FESTIVAL_MD'].items():
            if isinstance(win, str):
                win = {"md": win}
            hit, phase = self._in_window(d, win["md"], win)
            if hit:
                names.append(name)
                if phase and phase != "当天":
                    self._app_runtime['log']("[节日] %s（%s）" % (name, phase))
        for name, table in self._app_runtime['LUNAR_FESTIVAL_DATES'].items():
            if table.get(d.year) == md:
                names.append(name)
        bd = (self.cfg.get("birthday") or "").strip()
        if bd:
            try:
                parts = bd.replace("/", "-").replace(".", "-").split("-")
                if len(parts) >= 2 and f"{int(parts[-2]):02d}-{int(parts[-1]):02d}" == md:
                    names.append("生日")
            except Exception:
                pass
        return names

    def _festival_say(self, now=None):
        now = now or self._app_runtime['datetime'].datetime.now()
        allowed, _state, why = self._festival_allowed(now)
        if not allowed:
            self._festival_debug("[节日] 跳过：%s" % why)
            return False
        names = self._festival_names_today()
        if not names:
            return False
        name = names[0]
        pool = self._app_runtime['BIRTHDAY_LINES'] if name == "生日" else self._app_runtime['FESTIVAL_LINES'].get(name, [])
        if not pool:
            return False
        text = self._pick_line(pool, "festival_" + name)
        self._app_runtime['log']("[节日] %s -> %s" % (name, text))
        if self.main_pet is not None:
            self.main_pet._play_temp("sway", total=1.0)
            self.main_pet.jump_t = 0.6
        self.say_main(text)
        self._festival_record_say(now)
        return True

    def _festival_startup_say(self):
        if not self.is_enabled("festival_lines"):
            return
        now = self._app_runtime['datetime'].datetime.now()
        self._last_festival_hour = now.hour
        self._festival_say(now)

    def _festival_hourly_check(self):
        if not self.is_enabled("festival_lines"):
            return
        now = self._app_runtime['datetime'].datetime.now()
        if now.minute > 2:
            return
        if getattr(self, "_last_festival_hour", None) == now.hour:
            return
        self._last_festival_hour = now.hour
        self._festival_say(now)

    def _fx_screens_for_pet(self, pet):
        """特效区域：**宠物窗口周围一圈**（不是整屏）。

        特效是在宠物窗口的 paintEvent 里绘制的，窗口只有 ~220x310，
        若按整屏（1920x1152）撒粒子，落在窗口外的部分全都看不见。
        所以以宠物为中心取一个稍大的局部矩形，保证粒子密集可见。
        """
        try:
            # 矩形原点**相对窗口**：四周各溢出 margin（粒子可飘出窗口边缘，更有氛围）
            # paintEvent 里按 translate(rect[0], rect[1]) 对齐，粒子坐标都是矩形内部坐标
            margin = 90
            w = pet.width() + margin * 2
            h = pet.height() + margin * 2
            return (-margin, -margin, w, h)
        except Exception:
            g = self._app_runtime['QApplication'].primaryScreen().availableGeometry()
            return (g.x(), g.y(), g.width(), g.height())
