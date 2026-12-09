# -*- coding: utf-8 -*-
"""整套服装衣橱纯逻辑模块（零 Qt 依赖）。

目录规范：`sprites/outfits/<outfit_id>/`
  - 必需：`正面.png`
  - 可选：`侧面.png`、`背面.png`、`outfit.json`（{"label": "中文名", "lines": [...]}）、`anim/<动作名>/*.png`
"""
import os

from petcore import json_store

DEFAULT_OUTFIT_ID = "default"
DEFAULT_OUTFIT_LABEL = "经典女仆装（默认）"
OUTFIT_META_FILENAME = "outfit.json"


def outfits_dir_for(sprite_dir: str) -> str:
    return os.path.join(sprite_dir, "outfits")


def list_outfits(sprite_dir: str) -> list[dict]:
    """扫描所有可用整套服装（第 0 项恒为默认套装）。"""
    out = [{
        "id": DEFAULT_OUTFIT_ID,
        "label": DEFAULT_OUTFIT_LABEL,
        "dir": sprite_dir,
        "lines": ["换回熟悉的女仆装啦～"],
    }]
    odir = outfits_dir_for(sprite_dir)
    if not os.path.isdir(odir):
        return out
    try:
        entries = sorted(os.scandir(odir), key=lambda e: e.name.lower())
    except OSError:
        return out
    for e in entries:
        if not e.is_dir():
            continue
        front = os.path.join(e.path, "正面.png")
        if not os.path.isfile(front):
            continue
        meta_path = os.path.join(e.path, OUTFIT_META_FILENAME)
        meta = json_store.load(meta_path, {}) if os.path.isfile(meta_path) else {}
        if not isinstance(meta, dict):
            meta = {}
        label = str(meta.get("label") or e.name).strip() or e.name
        raw_lines = meta.get("lines")
        lines = [str(x).strip() for x in raw_lines if str(x).strip()] if isinstance(raw_lines, list) else []
        out.append({
            "id": e.name,
            "label": label,
            "dir": e.path,
            "lines": lines,
        })
    return out


def find_outfit(sprite_dir: str, outfit_id: str) -> dict:
    """按 id 查找套装；找不到时回落默认套装。"""
    oid = (outfit_id or "").strip() or DEFAULT_OUTFIT_ID
    items = list_outfits(sprite_dir)
    for it in items:
        if it["id"] == oid:
            return it
    return items[0]


def resolve_sprite_path(sprite_dir: str, outfit_id: str, view_name: str, height: int = 0) -> str:
    """解析指定套装的某视角 PNG 路径（支持无预缩放版及仅提供正面图自动兜底）。"""
    info = find_outfit(sprite_dir, outfit_id)
    base = info["dir"]
    if height and height > 0:
        sized = os.path.join(base, f"{view_name}_{int(height)}.png")
        if os.path.isfile(sized):
            return sized
    direct = os.path.join(base, f"{view_name}.png")
    if os.path.isfile(direct):
        return direct
    front = os.path.join(base, "正面.png")
    if os.path.isfile(front):
        return front
    return os.path.join(sprite_dir, f"{view_name}.png")


def outfit_has_action_frames(sprite_dir: str, outfit_id: str, action_name: str) -> bool:
    """判断非默认套装是否自带某动作的专属帧（避免混播默认女仆装动作穿帮）。"""
    oid = (outfit_id or "").strip() or DEFAULT_OUTFIT_ID
    if oid == DEFAULT_OUTFIT_ID:
        return True
    info = find_outfit(sprite_dir, oid)
    if info["id"] == DEFAULT_OUTFIT_ID:
        return True
    adir = os.path.join(info["dir"], "anim", action_name)
    if not os.path.isdir(adir):
        return False
    try:
        return any(f.is_file() and f.name.lower().endswith(".png") for f in os.scandir(adir))
    except OSError:
        return False
