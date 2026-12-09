# -*- coding: utf-8 -*-
"""可扩展自定义动作包（纯逻辑，零 Qt 依赖）。

借鉴 DyberPet 声明式动作配置思路：
1. 方式 A（零配置）：把 PNG 序列帧直接放进 `sprites/anim/<新动作名>/` 即可自动发现。
2. 方式 B（精细配置）：在 `sprites/anim/custom_actions.json` 声明中文名、帧率、循环、
   绑定槽位（head_pat / poke_belly / music / coding / night / edge_peek / perch）与台词。
"""
import os

from petcore import json_store

CUSTOM_CONFIG_FILENAME = "custom_actions.json"
CUSTOM_CATEGORY = "custom"
CUSTOM_CATEGORY_LABEL = "自定义动作"

VALID_SLOTS = (
    "idle",
    "head_pat",
    "poke_belly",
    "music",
    "coding",
    "night",
    "rain",
    "edge_peek",
    "perch",
)

# 保留目录前缀：喂食/余额/工作/时节特效由专用系统管理，不当作普通自定义动作扫描
_RESERVED_PREFIXES = ("eat_", "bal_", "work_", "fx_")
_RESERVED_NAMES = frozenset(("drag", "walk", "hop", "happy_jump", "shy", "tickle", "tsundere", "wave"))

_LOADED_CUSTOM_NAMES: set[str] = set()
_SLOT_ACTIONS: dict[str, list[str]] = {s: [] for s in VALID_SLOTS}
_CUSTOM_LINES: dict[str, list[str]] = {}


def _dir_has_png(path: str) -> bool:
    try:
        for e in os.scandir(path):
            if e.is_file() and e.name.lower().endswith(".png"):
                return True
    except OSError:
        pass
    return False


def _norm_duration(val) -> float:
    """ACTIONS['duration'] 约定为单个秒数 float；若配置了 [lo, hi] 则取区间均值。"""
    if isinstance(val, (list, tuple)) and len(val) == 2:
        try:
            lo, hi = float(val[0]), float(val[1])
            if lo > 0 and hi >= lo:
                return round((lo + hi) / 2.0, 2)
        except (TypeError, ValueError):
            pass
    elif isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
        return float(val)
    return 8.0


def _build_spec(name: str, raw: dict) -> tuple[dict, str, list[str], list[str]]:
    cfg = raw if isinstance(raw, dict) else {}
    label = str(cfg.get("label") or name).strip() or name
    cat = str(cfg.get("category") or CUSTOM_CATEGORY).strip() or CUSTOM_CATEGORY
    try:
        fps = max(1.0, min(60.0, float(cfg.get("fps") or 12.0)))
    except (TypeError, ValueError):
        fps = 12.0
    tier = str(cfg.get("tier") or "small").strip()
    if tier not in ("small", "medium", "large"):
        tier = "small"
    spec = {
        "category": cat,
        "duration": _norm_duration(cfg.get("duration")),
        "tier": tier,
        "fps": fps,
        "loop": bool(cfg.get("loop", True)),
        "hold_last": bool(cfg.get("hold_last", True)),
        "moves": bool(cfg.get("moves", False)),
        "frames_dir": str(cfg.get("frames_dir") or name),
        "custom": True,
    }
    slots_raw = cfg.get("slots")
    slots = []
    if isinstance(slots_raw, list):
        slots = [str(s).strip() for s in slots_raw if str(s).strip() in VALID_SLOTS]
    lines_raw = cfg.get("lines")
    lines = []
    if isinstance(lines_raw, list):
        lines = [str(x).strip() for x in lines_raw if str(x).strip()]
    return spec, label, slots, lines


def reload_custom_actions(
    anim_dir: str,
    actions_dict: dict,
    labels_dict: dict,
    category_labels_dict: dict,
) -> dict:
    """扫描 anim_dir 与 custom_actions.json，热加载自定义动作到运行时字典。

    绝不覆盖或删除内置动作；再次调用时会自动清理已移除的旧自定义动作。
    """
    global _LOADED_CUSTOM_NAMES, _SLOT_ACTIONS, _CUSTOM_LINES

    # 1) 撤销上次注册的纯自定义动作（不动内置动作）
    for old in list(_LOADED_CUSTOM_NAMES):
        if (actions_dict.get(old) or {}).get("custom"):
            actions_dict.pop(old, None)
            labels_dict.pop(old, None)
    _LOADED_CUSTOM_NAMES = set()
    _SLOT_ACTIONS = {s: [] for s in VALID_SLOTS}
    _CUSTOM_LINES = {}

    if not anim_dir or not os.path.isdir(anim_dir):
        return {"loaded": [], "count": 0}

    cfg_path = os.path.join(anim_dir, CUSTOM_CONFIG_FILENAME)
    raw_cfg = json_store.load(cfg_path, {}) if os.path.isfile(cfg_path) else {}
    declared = raw_cfg.get("actions") if isinstance(raw_cfg, dict) else {}
    if not isinstance(declared, dict):
        declared = {}

    # 2) 合并：显式声明 + 自动扫描未登记的 PNG 子目录
    candidates: dict[str, dict] = {}
    for name, meta in declared.items():
        if isinstance(name, str) and name.strip():
            candidates[name.strip()] = meta if isinstance(meta, dict) else {}

    try:
        for entry in os.scandir(anim_dir):
            if not entry.is_dir():
                continue
            name = entry.name
            if name in candidates or name in actions_dict or name in _RESERVED_NAMES:
                continue
            if any(name.startswith(p) for p in _RESERVED_PREFIXES):
                continue
            if _dir_has_png(entry.path):
                candidates[name] = {}
    except OSError:
        pass

    loaded = []
    for name, meta in sorted(candidates.items()):
        fdir = str((meta or {}).get("frames_dir") or name)
        full_dir = fdir if os.path.isabs(fdir) else os.path.join(anim_dir, fdir)
        if not os.path.isdir(full_dir) or not _dir_has_png(full_dir):
            continue
        spec, label, slots, lines = _build_spec(name, meta)
        # 若用户为内置动作绑定了槽位或台词，保留内置 spec，仅登记槽位与台词
        if name not in actions_dict:
            actions_dict[name] = spec
            labels_dict[name] = label
            _LOADED_CUSTOM_NAMES.add(name)
        for s in slots:
            if name not in _SLOT_ACTIONS[s]:
                _SLOT_ACTIONS[s].append(name)
        if lines:
            _CUSTOM_LINES[name] = lines
        loaded.append(name)

    if _LOADED_CUSTOM_NAMES and CUSTOM_CATEGORY not in category_labels_dict:
        category_labels_dict[CUSTOM_CATEGORY] = CUSTOM_CATEGORY_LABEL

    return {"loaded": loaded, "count": len(loaded)}


def slot_actions(slot: str, fallback: tuple = ()) -> list[str]:
    """返回指定槽位可用动作列表（优先用户自定义动作，其次内置兜底）。"""
    out = list(_SLOT_ACTIONS.get(slot) or [])
    for name in fallback:
        if name not in out:
            out.append(name)
    return out


def custom_lines(action_name: str) -> list[str]:
    """返回自定义动作配置的专属气泡台词列表。"""
    return list(_CUSTOM_LINES.get(action_name) or [])
