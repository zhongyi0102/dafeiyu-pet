# -*- coding: utf-8 -*-
"""配置落盘与原失败回滚事务，不负责设置界面或运行副作用。

配置与窗口仍由PetApp持有，路径显式注入；保留原字段替换、可见坐标
捕获和宠物引用同步顺序，兼容方法继续由PetApp提供。
"""
import json
import logging
import os

from petcore.consts import log, mask_secrets


class ConfigTransactions:
    def __init__(self, app, path):
        self.app = app
        self.path = path

    def save_cfg(self, *, capture_positions=True):
        try:
            data = dict(self.app.cfg)
            # 只改待写副本，失败不能把未保存的坐标混进原配置。
            data["pets"] = [dict(p) for p in self.app.cfg.get("pets", [])]
            if capture_positions:
                positions = {w.pet_id: (w.x(), w.y()) for w in self.app.pets if w.isVisible()}
                for pet in data["pets"]:
                    if pet.get("id") in positions:
                        pet["x"], pet["y"] = positions[pet["id"]]
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
            os.replace(tmp, self.path)
            for original, saved in zip(self.app.cfg.get("pets", []), data["pets"]):
                for key in ("x", "y"):
                    if key in saved:
                        original[key] = saved[key]
            return True
        except Exception as ex:
            log("保存配置失败: %s" % mask_secrets(str(ex)), logging.ERROR)
            return False

    def save_settings_changes(self, changes, *, capture_positions=True):
        """保存替换后的配置字段；调用方须先复制嵌套对象，成功后再应用副作用。"""
        missing = object()
        previous = {key: self.app.cfg.get(key, missing) for key in changes}
        self.app.cfg.update(changes)
        try:
            saved = (self.app.save_cfg() if capture_positions else
                     self.app.save_cfg(capture_positions=False))
        except Exception as ex:
            log("[设置] 保存失败: %s" % mask_secrets(str(ex)), logging.WARNING)
            saved = False
        if not saved:
            for key, value in previous.items():
                if value is missing:
                    self.app.cfg.pop(key, None)
                else:
                    self.app.cfg[key] = value
        elif "city" in changes:
            self.app._publish_weather_state()
        return bool(saved)

    def _pets_config_snapshot(self):
        pets = [dict(p) for p in self.app.cfg.get("pets", [])]
        positions = {w.pet_id: (w.x(), w.y()) for w in self.app.pets if w.isVisible()}
        for pet in pets:
            if pet.get("id") in positions:
                pet["x"], pet["y"] = positions[pet["id"]]
        return pets

    def _save_pets_config(self, pets):
        """宠物列表与窗口引用一起提交，预先计算的坐标不被旧窗口覆盖。"""
        if not self.app.save_settings_changes({"pets": pets}, capture_positions=False):
            return False
        by_id = {p["id"]: p for p in pets}
        for window in self.app.pets:
            if window.pet_id in by_id:
                window.pet = by_id[window.pet_id]
        self.app._publish_pet_state()
        return True

    def save_pet_changes(self, pet_id, changes):
        pets = self.app._pets_config_snapshot()
        for pet in pets:
            if pet.get("id") == pet_id:
                pet.update(changes)
                return self.app._save_pets_config(pets)
        return False
