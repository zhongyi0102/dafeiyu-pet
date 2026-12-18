# -*- coding: utf-8 -*-
"""整套服装与形态衣橱纯逻辑模块（零 Qt 依赖）。

目录规范：`sprites/outfits/<outfit_id>/`
  - 必需：`正面.png`
  - 可选：`侧面.png`、`背面.png`、`anim/<动作名>/*.png`
  - 可选：`outfit.json`
    {
      "label": "中文名",
      "form": "chibi" | "adult",
      "scale_hint": 1.0,
      "lines": ["换装台词1", ...]
    }
"""
import os
import shutil

from petcore import json_store

DEFAULT_OUTFIT_ID = "default"
DEFAULT_OUTFIT_LABEL = "经典女仆装（默认）"
OUTFIT_META_FILENAME = "outfit.json"
OUTFIT_IMAGE_EXTS = (".webp", ".png")
BUILTIN_OUTFIT_IDS = frozenset((
    DEFAULT_OUTFIT_ID,
    "adult_black_gown", "adult_claude", "adult_gemini", "adult_gpt",
    "adult_long_maid", "adult_maid",
    "chibi_claude", "chibi_gemini", "chibi_gpt", "chibi_winter",
))


def is_builtin_outfit(outfit_id: str) -> bool:
    """判断是否为内置保护套装（允许重命名，禁止被误删）。"""
    oid = (outfit_id or "").strip() or DEFAULT_OUTFIT_ID
    return oid in BUILTIN_OUTFIT_IDS

FORM_CHIBI = "chibi"
FORM_ADULT = "adult"
VALID_FORMS = (FORM_CHIBI, FORM_ADULT)
FORM_LABELS = {FORM_CHIBI: "Q 版", FORM_ADULT: "成人版"}
DEFAULT_ADULT_SCALE = 1.32


def outfits_dir_for(sprite_dir: str) -> str:
    return os.path.join(sprite_dir, "outfits")


def _find_view_file(directory: str, stem: str) -> str:
    """在目录内查找视角图（优先 .webp，兼容旧 .png）；找不到返回空串。"""
    for ext in OUTFIT_IMAGE_EXTS:
        p = os.path.join(directory, f"{stem}{ext}")
        if os.path.isfile(p):
            return p
    return ""


def _normalize_form(raw_form, outfit_id: str) -> str:
    f = str(raw_form or "").strip().lower()
    if f in VALID_FORMS:
        return f
    if str(outfit_id or "").lower().startswith("adult"):
        return FORM_ADULT
    return FORM_CHIBI


def _normalize_scale(raw_scale, form: str) -> float:
    try:
        v = float(raw_scale)
        if 0.6 <= v <= 2.2:
            return round(v, 3)
    except (TypeError, ValueError):
        pass
    return DEFAULT_ADULT_SCALE if form == FORM_ADULT else 1.0


def list_outfits(sprite_dir: str, form: str | None = None) -> list[dict]:
    """扫描所有可用整套服装（第 0 项恒为默认 Q 版套装）。可按 form 过滤。"""
    out = [{
        "id": DEFAULT_OUTFIT_ID,
        "label": DEFAULT_OUTFIT_LABEL,
        "form": FORM_CHIBI,
        "scale_hint": 1.0,
        "dir": sprite_dir,
        "preview": _find_view_file(sprite_dir, "正面") or os.path.join(sprite_dir, "正面.png"),
        "lines": ["换回熟悉的女仆装啦～"],
    }]
    odir = outfits_dir_for(sprite_dir)
    if os.path.isdir(odir):
        try:
            entries = sorted(os.scandir(odir), key=lambda e: e.name.lower())
        except OSError:
            entries = []
        for e in entries:
            if not e.is_dir():
                continue
            front = _find_view_file(e.path, "正面")
            if not front:
                continue
            meta_path = os.path.join(e.path, OUTFIT_META_FILENAME)
            meta = json_store.load(meta_path, {}) if os.path.isfile(meta_path) else {}
            if not isinstance(meta, dict):
                meta = {}
            label = str(meta.get("label") or e.name).strip() or e.name
            fm = _normalize_form(meta.get("form"), e.name)
            sc = _normalize_scale(meta.get("scale_hint"), fm)
            raw_lines = meta.get("lines")
            lines = [str(x).strip() for x in raw_lines if str(x).strip()] if isinstance(raw_lines, list) else []
            out.append({
                "id": e.name,
                "label": label,
                "form": fm,
                "scale_hint": sc,
                "dir": e.path,
                "preview": front,
                "lines": lines,
            })
    if form in VALID_FORMS:
        return [it for it in out if it["form"] == form]
    return out


def find_outfit(sprite_dir: str, outfit_id: str) -> dict:
    """按 id 查找套装；找不到时回落默认套装。"""
    oid = (outfit_id or "").strip() or DEFAULT_OUTFIT_ID
    items = list_outfits(sprite_dir)
    for it in items:
        if it["id"] == oid:
            return it
    return items[0]


def outfit_height_for(sprite_dir: str, outfit_id: str, base_mult: float, base_px: int = 340) -> int:
    """计算指定套装在给定尺寸档位下的实际像素高度（成人版自动套用 scale_hint）。"""
    info = find_outfit(sprite_dir, outfit_id)
    return max(80, int(round(base_px * float(base_mult) * float(info.get("scale_hint", 1.0)))))


def outfit_role(outfit_id: str) -> str:
    """识别套装所属角色（用于双形态切换优先变身同角色 & 自动同步默认名）。"""
    low = str(outfit_id or "").lower()
    for role in ("gemini", "claude", "gpt"):
        if role in low:
            return role
    return "dafeiyu"


def pick_toggle_form_outfit(
    sprite_dir: str,
    current_outfit_id: str,
    last_by_form: dict | None = None,
) -> dict | None:
    """在 Q 版与成人版之间一键切换：优先同角色变身，其次恢复目标形态上次套装。"""
    cur = find_outfit(sprite_dir, current_outfit_id)
    cur_role = outfit_role(cur["id"])
    target_form = FORM_ADULT if cur["form"] == FORM_CHIBI else FORM_CHIBI
    cands = list_outfits(sprite_dir, form=target_form)
    if not cands:
        return None
    same_role = [it for it in cands if outfit_role(it["id"]) == cur_role]
    pool = same_role or cands
    if isinstance(last_by_form, dict):
        wanted = str(last_by_form.get((cur_role, target_form)) or last_by_form.get(target_form) or "").strip()
        for it in pool:
            if it["id"] == wanted:
                return it
    # 大肥鱼切成人版优先选经典蓝女仆 adult_maid
    if cur_role == "dafeiyu" and target_form == FORM_ADULT:
        for it in pool:
            if it["id"] == "adult_maid":
                return it
    return pool[0]


def resolve_sprite_path(sprite_dir: str, outfit_id: str, view_name: str, height: int = 0) -> str:
    """解析指定套装的某视角图路径（兼容 .webp/.png、无预缩放版及仅提供正面图自动兜底）。"""
    info = find_outfit(sprite_dir, outfit_id)
    base = info["dir"]
    if height and height > 0:
        sized = _find_view_file(base, f"{view_name}_{int(height)}")
        if sized:
            return sized
    direct = _find_view_file(base, view_name)
    if direct:
        return direct
    front = _find_view_file(base, "正面")
    if front:
        return front
    return _find_view_file(sprite_dir, view_name) or os.path.join(sprite_dir, f"{view_name}.png")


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
        return any(f.is_file() and f.name.lower().endswith(OUTFIT_IMAGE_EXTS) for f in os.scandir(adir))
    except OSError:
        return False


def rename_outfit(sprite_dir: str, outfit_id: str, new_label: str) -> bool:
    """修改指定自定义套装的显示名称（默认套装不可改）。"""
    oid = (outfit_id or "").strip()
    lbl = (new_label or "").strip()[:32]
    if not oid or oid == DEFAULT_OUTFIT_ID or not lbl:
        return False
    target = os.path.join(outfits_dir_for(sprite_dir), oid)
    if not os.path.isdir(target):
        return False
    meta_path = os.path.join(target, OUTFIT_META_FILENAME)
    meta = json_store.load(meta_path, {}) if os.path.isfile(meta_path) else {}
    if not isinstance(meta, dict):
        meta = {}
    meta["label"] = lbl
    json_store.save(meta_path, meta)
    return True


def delete_outfit(sprite_dir: str, outfit_id: str) -> bool:
    """删除指定用户自定义套装目录（默认装与内置角色装受保护不可删除）。"""
    oid = (outfit_id or "").strip()
    if not oid or is_builtin_outfit(oid):
        return False
    odir = os.path.abspath(outfits_dir_for(sprite_dir))
    target = os.path.abspath(os.path.join(odir, oid))
    if not target.startswith(odir + os.sep) or not os.path.isdir(target):
        return False
    shutil.rmtree(target, ignore_errors=False)
    return True
