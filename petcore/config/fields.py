# -*- coding: utf-8 -*-
"""config_fields.py — 单个配置字段的校验器。

从 ``config_validate.py`` 拆出。这里只有**纯函数**：给定一个原始值，
返回校验后的值并把问题记进 ``issues``。不读文件、不改全局状态。

与 config_validate.py 的分工
---------------------------
- ``config_fields.py``   「一个字段怎么校验」——可单独测试
- ``config_validate.py`` 「所有字段按什么顺序校验」——编排

两者共享 ``_Ctx``：迁移步骤把上下文传进来，字段校验器直接往里写。

为什么用延迟导入
----------------
``petcore.consts`` 末尾 re-export 本模块的函数，两者在顶层互相 import
会形成循环。因此这里不 import consts 的常量，而是在用到时通过
``_consts()`` 取（模块有缓存，开销可忽略）。
"""

import math
import re

from petcore.config import defaults as _CD


def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts


CONFIG_VERSION = _CD.CONFIG_VERSION
VALID_MODES = _CD.VALID_MODES

default_config = _CD.default_config
_default_pet = _CD._default_pet
_default_remind_extras = _CD._default_remind_extras
default_pet_name = _CD.default_pet_name


def _valid_sizes():
    """尺寸档位取值，来自 consts.SIZE_LEVELS。"""
    return tuple(_consts().SIZE_LEVELS.values())



class _Ctx:
    """一次迁移的上下文：目标配置 + 是否需要写回 + 问题清单。"""

    __slots__ = ("cfg", "changed", "issues", "raw", "sf")

    def __init__(self, raw):
        self.raw = raw
        self.cfg = default_config()
        self.changed = False
        self.issues = []
        self.sf = None

    def issue(self, name):
        self.issues.append(name)


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _coerce_pet(raw, issues, idx):
    """校验单个 pets[i]，出错字段回落默认值并记录"""
    out = _default_pet("pet%d" % (idx + 1))
    if not isinstance(raw, dict):
        issues.append("pets[%d] 不是对象，已用默认宠物" % idx)
        return out
    pid = raw.get("id")
    if isinstance(pid, str) and pid.strip():
        out["id"] = pid.strip()[:40]
    else:
        issues.append("pets[%d].id" % idx)

    # name：缺省时按序号自动补（主宠物 / 小鱼 2 / 小鱼 3 …）
    nm = raw.get("name")
    if isinstance(nm, str) and nm.strip():
        out["name"] = nm.strip()[:24]
    elif nm is not None:
        issues.append("pets[%d].name" % idx)
    else:
        out["name"] = default_pet_name(idx)

    size = raw.get("size")
    if _is_number(size):
        size = float(size)
        best = min(_valid_sizes(), key=lambda s: abs(s - size))
        out["size"] = best if abs(best - size) < 0.06 else best
    else:
        issues.append("pets[%d].size" % idx)

    for key in ("x", "y"):
        v = raw.get(key)
        if v is None:
            out[key] = None
        elif isinstance(v, int) and not isinstance(v, bool):
            out[key] = v
        else:
            issues.append("pets[%d].%s" % (idx, key))
            out[key] = None

    mode = raw.get("mode")
    if mode in VALID_MODES:
        out["mode"] = mode
    else:
        issues.append("pets[%d].mode" % idx)

    disp = raw.get("display", True)
    if isinstance(disp, bool):
        out["display"] = disp
    else:
        issues.append("pets[%d].display" % idx)

    oft = raw.get("outfit", "")
    if isinstance(oft, str):
        out["outfit"] = oft.strip()[:64]
    elif oft is not None:
        issues.append("pets[%d].outfit" % idx)

    pe = raw.get("perch_enabled")
    if isinstance(pe, bool) or pe is None:
        out["perch_enabled"] = pe
    else:
        issues.append("pets[%d].perch_enabled" % idx)

    ps = raw.get("perch_side", "")
    if isinstance(ps, str) and ps in ("", "auto", "top", "right", "left", "bottom"):
        out["perch_side"] = ps
    elif ps is not None:
        issues.append("pets[%d].perch_side" % idx)

    pr = raw.get("perch_ratio", -1.0)
    if _is_number(pr) and -1.0 <= float(pr) <= 1.0:
        out["perch_ratio"] = float(pr)
    elif pr is not None:
        issues.append("pets[%d].perch_ratio" % idx)

    pco = raw.get("perch_corner_offset")
    if isinstance(pco, (list, tuple)) and len(pco) == 2 and all(_is_number(x) for x in pco):
        out["perch_corner_offset"] = [float(pco[0]), float(pco[1])]
    elif pco is not None:
        issues.append("pets[%d].perch_corner_offset" % idx)

    pl = raw.get("pos_locked", False)
    if isinstance(pl, bool):
        out["pos_locked"] = pl
    elif pl is not None:
        issues.append("pets[%d].pos_locked" % idx)
    return out


def _valid_hhmm(v, default):
    """校验 "HH:MM" 格式。"""
    if not isinstance(v, str):
        return default
    t = v.strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", t)
    if not m:
        return default
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return "%02d:%02d" % (hh, mm)
    return default


def _merge_remind_extras(cfg, raw, issues):
    """把 remind_extras 合并进 cfg（逐字段校验，非法回落默认）。

    旧 config.json 没有 remind_extras 时，全部用默认值，不影响原提醒功能。
    """
    c = _consts()
    base = _default_remind_extras()
    if not isinstance(raw, dict):
        if raw is not None:
            issues.append("remind_extras")
        cfg["remind_extras"] = base
        return
    out = base

    # snooze_min
    v = raw.get("snooze_min")
    if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 120:
        out["snooze_min"] = v
    elif v is not None:
        issues.append("remind_extras.snooze_min")

    # dnd
    dnd = raw.get("dnd")
    if isinstance(dnd, dict):
        e = dnd.get("enabled")
        if isinstance(e, bool):
            out["dnd"]["enabled"] = e
        elif e is not None:
            issues.append("remind_extras.dnd.enabled")
        out["dnd"]["start"] = _valid_hhmm(dnd.get("start"), c.DND_DEFAULT["start"])
        out["dnd"]["end"] = _valid_hhmm(dnd.get("end"), c.DND_DEFAULT["end"])
    elif dnd is not None:
        issues.append("remind_extras.dnd")

    # todos：最多 TODO_MAX 条
    todos = raw.get("todos")
    if isinstance(todos, list):
        cleaned = []
        for i, it in enumerate(todos[:c.TODO_MAX]):
            if not isinstance(it, dict):
                continue
            text = (it.get("text") or "").strip()
            if not text:
                continue
            cleaned.append({
                "id": str(it.get("id") or ("t%d" % (i + 1)))[:24],
                "text": text[:100],
                "enabled": bool(it.get("enabled", True)),
                "repeat": it.get("repeat") if it.get("repeat") in
                          [k for _l, k in c.TODO_REPEATS] else "once",
                "at": _valid_hhmm(it.get("at"), "12:00"),
                "due": (float(it.get("due") or 0) if "todo_version" not in it else
                        float(it["due"]) if _is_number(it.get("due"))
                        and math.isfinite(it["due"]) and it["due"] > 0 else 0.0),
                "notify": it.get("notify") if it.get("notify") in ("text", "sound") else "sound",
                "snoozed_until": (float(it["snoozed_until"])
                                   if _is_number(it.get("snoozed_until"))
                                   and math.isfinite(it["snoozed_until"])
                                   and it["snoozed_until"] > 0 else 0.0),
                "done": bool(it.get("done", False)),
                "notified_at": (float(it["notified_at"])
                                if _is_number(it.get("notified_at"))
                                and math.isfinite(it["notified_at"])
                                and it["notified_at"] > 0 else 0.0),
                "completed_at": (float(it["completed_at"])
                                 if _is_number(it.get("completed_at"))
                                 and math.isfinite(it["completed_at"])
                                 and it["completed_at"] > 0 else 0.0),
            })
            from petcore.todo_events import load_fields
            event_fields = load_fields(it)
            cleaned[-1].update(event_fields)
            if event_fields.get("event_error"):
                issues.append("remind_extras.todos[%d].event" % i)
        out["todos"] = cleaned
    elif todos is not None:
        issues.append("remind_extras.todos")

    # schedules：固定时刻提醒
    sch = raw.get("schedules")
    if isinstance(sch, list):
        cleaned = []
        for i, it in enumerate(sch[:c.TODO_MAX]):
            if not isinstance(it, dict):
                continue
            at = _valid_hhmm(it.get("at"), "")
            if not at:
                continue
            cleaned.append({
                "id": str(it.get("id") or ("s%d" % (i + 1)))[:24],
                "name": (it.get("name") or "定时提醒")[:40],
                "enabled": bool(it.get("enabled", True)),
                "repeat": it.get("repeat") if it.get("repeat") in
                          [k for _l, k in c.TODO_REPEATS] else "daily",
                "at": at,
                "line": (it.get("line") or "")[:120],
                "next_due": (float(it["next_due"])
                             if _is_number(it.get("next_due"))
                             and math.isfinite(it["next_due"])
                             and it["next_due"] > 0 else 0.0),
                "snoozed_until": (float(it["snoozed_until"])
                                   if _is_number(it.get("snoozed_until"))
                                   and math.isfinite(it["snoozed_until"])
                                   and it["snoozed_until"] > 0 else 0.0),
                "done": bool(it.get("done", False)),
            })
        out["schedules"] = cleaned
    elif sch is not None:
        issues.append("remind_extras.schedules")

    # done_today
    dt = raw.get("done_today")
    if isinstance(dt, dict):
        out["done_today"]["date"] = str(dt.get("date") or "")[:10]
        for k in ("water", "stand", "eyes", "todo"):
            v = dt.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                out["done_today"][k] = v
    elif dt is not None:
        issues.append("remind_extras.done_today")

    cfg["remind_extras"] = out


# ============================================================================
# 迁移子步骤 —— 顺序与原 migrate_and_validate 逐段对应，不可调换
# ============================================================================
