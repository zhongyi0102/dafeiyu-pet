"""灵动岛独立偏好与饮水记录；不迁移或改写桌宠原数据。"""
import datetime
import json
import os

from petcore import json_store
from petcore.island.layout import display_options
from petcore.island.avoidance import avoidance_options
from petcore.island.theme import theme_key


def _state_dir(app_dir):
    """运行状态目录（data\\state）。优先用 consts 算好的常量。"""
    try:
        from petcore import consts as _C
        if app_dir and os.path.abspath(app_dir) == os.path.abspath(_C.APP_DIR):
            return _C.DATA_STATE_DIR
    except Exception:
        pass
    return os.path.join(app_dir, "data", "state")


class IslandState:
    def __init__(self, app_dir):
        self.path = os.path.join(_state_dir(app_dir), "island_state.json")
        self.data = {"enabled": True, "water": {}, "display": display_options(None),
                     "avoidance": avoidance_options(None), "theme": "obsidian"}
        try:
            with open(self.path, encoding="utf-8") as stream:
                loaded = json.load(stream)
            if isinstance(loaded, dict):
                self.data["enabled"] = loaded.get("enabled") is not False
                if isinstance(loaded.get("water"), dict):
                    self.data["water"] = loaded["water"]
                self.data["display"] = display_options(loaded.get("display"))
                self.data["avoidance"] = avoidance_options(loaded.get("avoidance"))
                self.data["theme"] = theme_key(loaded.get("theme"))
        except (OSError, ValueError):
            pass

    def save(self):
        json_store.save(self.path, self.data)

    def set_enabled(self, enabled):
        previous = self.data["enabled"]
        self.data["enabled"] = bool(enabled)
        try:
            self.save()
        except OSError:
            self.data["enabled"] = previous
            raise

    def set_display(self, changes):
        previous = self.data["display"]
        updated = dict(previous)
        updated.update(changes)
        self.data["display"] = display_options(updated)
        try:
            self.save()
        except OSError:
            self.data["display"] = previous
            raise

    def set_avoidance(self, changes):
        previous = self.data["avoidance"]
        updated = dict(previous)
        updated.update(changes)
        self.data["avoidance"] = avoidance_options(updated)
        try:
            self.save()
        except OSError:
            self.data["avoidance"] = previous
            raise

    def set_theme(self, value):
        previous = self.data["theme"]
        self.data["theme"] = theme_key(value)
        try:
            self.save()
        except OSError:
            self.data["theme"] = previous
            raise

    def water(self, today=None):
        today = today or datetime.date.today().isoformat()
        previous = self.data["water"]
        def bounded(value, default, minimum, maximum):
            if not isinstance(value, int) or isinstance(value, bool):
                return default
            return max(minimum, min(maximum, value))
        same_day = previous.get("date") == today
        return {"date": today,
                "goal": bounded(previous.get("goal"), 2000, 500, 6000),
                "serving": bounded(previous.get("serving"), 250, 50, 1000),
                "total": bounded(previous.get("total"), 0, 0, 24000) if same_day else 0,
                "last": bounded(previous.get("last"), 0, 0, 1000) if same_day else 0}

    def drink(self, undo=False, today=None):
        previous = self.data["water"]
        record = self.water(today)
        if undo:
            record["total"] = max(0, record["total"] - record["last"])
            record["last"] = 0
        else:
            added = min(record["serving"], 24000 - record["total"])
            record["total"] += added
            record["last"] = added
        self.data["water"] = record
        try:
            self.save()
        except OSError:
            self.data["water"] = previous
            raise
        return record

    def set_water_options(self, goal, serving):
        previous = self.data["water"]
        record = self.water()
        record.update(goal=goal, serving=serving)
        self.data["water"] = record
        self.data["water"] = self.water()
        try:
            self.save()
        except OSError:
            self.data["water"] = previous
            raise
