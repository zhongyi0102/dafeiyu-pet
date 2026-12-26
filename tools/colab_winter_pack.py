# -*- coding: utf-8 -*-
"""Colab Pro 冬装换皮任务包：pack 打包绿幕驱动视频与参考图，unpack 校验入库。"""
import argparse
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import cv2
import numpy as np
from PIL import Image

SAMPLE_ACTIONS = ("fx_winter", "eat_candy", "idle_dance")
IMAGE_EXTS = (".png", ".webp", ".jpg", ".jpeg", ".bmp")
PREFER_TAGS = ("fx_", "eat_", "drink_", "play_", "work_", "bal_")
GREEN = (0, 255, 0)
DEFAULT_FPS = 12
DEFAULT_SPRITES = r"E:\dafeiyu-pet\sprites"
DEFAULT_ACTIONS_JSON = r"E:\dafeiyu-pet\assets\data\actions.json"
DEFAULT_OUT_ZIP = r"E:\Caches\tmp\chibi_winter_colab_pack.zip"


def _natural_key(name):
    """文件名自然排序键，保证 2 排在 10 前。"""
    key = []
    for tok in re.split(r"(\d+)", str(name).lower()):
        if tok.isdigit():
            key.append((1, int(tok), tok))
        elif tok:
            key.append((0, 0, tok))
    return key


def _safe_name(name):
    """规范目录名，拒绝空名与路径穿越。"""
    s = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(name or "").strip()).strip("_")
    if not s:
        raise ValueError("名称不能为空")
    return s[:60]


def _image_files(directory):
    """列出目录内全部有效图片帧（自然排序）。"""
    d = Path(directory)
    if not d.is_dir():
        return []
    files = [p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    return sorted(files, key=lambda p: _natural_key(p.name))


def _load_actions_json(path):
    """读取 actions.json 的 ACTIONS 表，缺失时返回空表。"""
    p = Path(path)
    if not p.is_file():
        return {}
    with p.open("r", encoding="utf-8") as f:
        data = json.load(f)
    acts = data.get("ACTIONS", data) if isinstance(data, dict) else {}
    return acts if isinstance(acts, dict) else {}


def _available_actions(sprite_dir):
    """扫描 sprites/anim 下所有含图片帧的动作名。"""
    anim_dir = Path(sprite_dir) / "anim"
    if not anim_dir.is_dir():
        return []
    names = [p.name for p in anim_dir.iterdir() if p.is_dir() and _image_files(p)]
    return sorted(names, key=_natural_key)


def _select_actions(sprite_dir, mode, actions_meta):
    """按 sample/all 模式选择动作并解析真实 fps/loop/replace 标记。"""
    available = _available_actions(sprite_dir)
    if mode == "sample":
        names = [n for n in SAMPLE_ACTIONS if n in available]
    else:
        names = available
    if not names:
        raise ValueError("未找到可打包的动作帧: %s" % sprite_dir)
    rows = []
    for name in names:
        meta = actions_meta.get(name) or {}
        try:
            fps = int(meta.get("fps") or DEFAULT_FPS)
        except (TypeError, ValueError):
            fps = DEFAULT_FPS
        fps = max(1, fps)
        prefer = any(tag in name for tag in PREFER_TAGS)
        rows.append({
            "name": name,
            "fps": fps,
            "loop": bool(meta.get("loop", False)),
            "prefer_replace": prefer,
            "replace_strategy": "prefer_replace" if prefer else "replace",
            "frames": _image_files(Path(sprite_dir) / "anim" / name),
        })
    return rows


def _action_scale(paths, canvas_size):
    """按动作最大画幅计算统一缩放比，保证帧间比例不抖动。"""
    max_w = max_h = 1
    for p in paths:
        with Image.open(p) as im:
            max_w = max(max_w, im.width)
            max_h = max(max_h, im.height)
    pad = max(8, int(round(canvas_size * 0.08)))
    inner = max(1, canvas_size - pad * 2)
    return min(inner / float(max_w), inner / float(max_h)), pad


def _compose_green(path, canvas_size, scale):
    """将单帧居中合成到 512x512 纯绿幕，保留完整透明边缘。"""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
    nw = max(1, int(round(rgba.width * scale)))
    nh = max(1, int(round(rgba.height * scale)))
    if (nw, nh) != rgba.size:
        rgba = rgba.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (*GREEN, 255))
    x = (canvas_size - nw) // 2
    y = (canvas_size - nh) // 2
    canvas.alpha_composite(rgba, (max(0, x), max(0, y)))
    return np.asarray(canvas.convert("RGB"), dtype=np.uint8)


def _export_video(paths, out_mp4, fps, canvas_size):
    """逐帧导出绿幕 mp4，不丢帧、不改原皮 fps。"""
    scale, _pad = _action_scale(paths, canvas_size)
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(out_mp4), cv2.VideoWriter_fourcc(*"mp4v"),
        float(fps), (canvas_size, canvas_size),
    )
    if not writer.isOpened():
        raise OSError("无法创建视频文件: %s" % out_mp4)
    try:
        for p in paths:
            rgb = _compose_green(p, canvas_size, scale)
            writer.write(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    finally:
        writer.release()
    return {"frames": len(paths), "fps": fps, "size": canvas_size}


def _make_reference(sprite_dir, outfit, out_png, canvas_size):
    """读取套装正面图，合成纯白背景 512x512 居中参考图。"""
    odir = Path(sprite_dir) / "outfits" / outfit
    front = None
    for ext in (".webp", ".png"):
        cand = odir / ("正面" + ext)
        if cand.is_file():
            front = cand
            break
    if front is None:
        raise FileNotFoundError("未找到套装正面图: %s/正面.webp|png" % odir)
    with Image.open(front) as im:
        rgba = im.convert("RGBA")
    bbox = rgba.getchannel("A").getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    pad = max(8, int(round(canvas_size * 0.07)))
    inner = max(1, canvas_size - pad * 2)
    scale = min(inner / float(max(1, rgba.width)), inner / float(max(1, rgba.height)))
    nw = max(1, min(inner, int(round(rgba.width * scale))))
    nh = max(1, min(inner, int(round(rgba.height * scale))))
    if (nw, nh) != rgba.size:
        rgba = rgba.resize((nw, nh), Image.Resampling.LANCZOS)
    bg = Image.new("RGB", (canvas_size, canvas_size), (255, 255, 255))
    bg.paste(rgba, ((canvas_size - nw) // 2, (canvas_size - nh) // 2), rgba)
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    bg.save(out_png, "PNG")
    return out_png


def _zip_tree(src_root, out_zip):
    """将临时任务包目录打成单个 zip。"""
    src_root = Path(src_root)
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src_root.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(src_root).as_posix())


def pack(args):
    """打包 sample/all 动作绿幕视频、参考图与 manifest.json。"""
    outfit = _safe_name(args.outfit)
    canvas_size = int(args.canvas_size)
    if not (64 <= canvas_size <= 4096):
        raise ValueError("canvas-size 需在 64..4096 之间")
    actions_meta = _load_actions_json(args.actions_json)
    rows = _select_actions(args.sprite_dir, args.mode, actions_meta)
    with tempfile.TemporaryDirectory(prefix="dfy_colab_pack_") as tmp:
        root = Path(tmp) / "pack"
        (root / "videos").mkdir(parents=True, exist_ok=True)
        refer_name = "refer_%s.png" % outfit
        _make_reference(args.sprite_dir, outfit, root / refer_name, canvas_size)
        manifest_actions = []
        for row in rows:
            rel_video = "videos/%s.mp4" % row["name"]
            info = _export_video(
                row["frames"], root / rel_video, row["fps"], canvas_size)
            manifest_actions.append({
                "name": row["name"],
                "fps": row["fps"],
                "frame_count": info["frames"],
                "loop": row["loop"],
                "prefer_replace": row["prefer_replace"],
                "replace_strategy": row["replace_strategy"],
                "video": rel_video,
            })
            print("[pack] %-16s %3d 帧 @ %2d fps -> %s"
                  % (row["name"], info["frames"], row["fps"], rel_video))
        manifest = {
            "outfit_id": outfit,
            "refer_image": refer_name,
            "canvas_size": canvas_size,
            "background_rgb": list(GREEN),
            "actions": manifest_actions,
        }
        with (root / "manifest.json").open("w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        _zip_tree(root, args.out_zip)
    print("[pack] 完成: %s（%d 个动作）" % (args.out_zip, len(manifest_actions)))
    return manifest


def _zip_frame_entries(zf):
    """从 zip 中收集安全的 <action>/*.webp 条目并按动作分组。"""
    groups = {}
    for info in zf.infolist():
        if info.is_dir():
            continue
        raw = info.filename.replace("\\", "/")
        if "__MACOSX" in raw or raw.startswith("/"):
            continue
        pp = PurePosixPath(raw)
        if ".." in pp.parts or len(pp.parts) < 2:
            continue
        if pp.suffix.lower() != ".webp" or pp.name.startswith("."):
            continue
        action = pp.parts[-2]
        if not action or action in (".", ".."):
            continue
        groups.setdefault(action, []).append((pp.name, info))
    return groups


def _validate_rgba_bytes(data, label):
    """校验字节流为非空合法 RGBA WebP 图像。"""
    if not data or len(data) < 12:
        raise ValueError("空帧或文件损坏: %s" % label)
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            if im.mode != "RGBA":
                raise ValueError("帧不是 RGBA 模式: %s (%s)" % (label, im.mode))
            if im.width <= 0 or im.height <= 0:
                raise ValueError("帧尺寸非法: %s" % label)
            if im.getchannel("A").getbbox() is None:
                raise ValueError("帧为全透明空图: %s" % label)
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError("无法解析帧 %s: %s" % (label, ex)) from ex


def _stage_frames(zf, groups, stage_root):
    """先将全部动作帧校验并解到临时目录，任一帧失败则整包拒绝。"""
    staged = {}
    for action in sorted(groups, key=_natural_key):
        safe_action = _safe_name(action)
        if safe_action != action:
            raise ValueError("非法动作目录名: %s" % action)
        entries = sorted(groups[action], key=lambda it: _natural_key(it[0]))
        adir = Path(stage_root) / action
        adir.mkdir(parents=True, exist_ok=True)
        names = []
        for fname, info in entries:
            if _safe_name(Path(fname).stem) != Path(fname).stem:
                raise ValueError("非法帧文件名: %s/%s" % (action, fname))
            data = zf.read(info)
            _validate_rgba_bytes(data, "%s/%s" % (action, fname))
            (adir / fname).write_bytes(data)
            names.append(fname)
        staged[action] = names
    return staged


def _clear_old_frames(directory):
    """清理目标动作目录旧的图片帧，避免尾帧残留。"""
    d = Path(directory)
    if not d.is_dir():
        return
    for p in d.iterdir():
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            try:
                p.unlink()
            except OSError:
                pass


def unpack(args):
    """解压云端结果到 sprites/outfits/<outfit>/anim/<action>/ 并校验入库。"""
    zip_path = Path(args.zip)
    if not zip_path.is_file():
        raise FileNotFoundError("结果包不存在: %s" % zip_path)
    outfit = _safe_name(args.outfit)
    target_root = Path(args.sprite_dir) / "outfits" / outfit / "anim"
    with zipfile.ZipFile(zip_path, "r") as zf:
        groups = _zip_frame_entries(zf)
        if not groups:
            raise ValueError("zip 中未找到 <action>/0001.webp ... 帧文件")
        with tempfile.TemporaryDirectory(prefix="dfy_colab_unpack_") as tmp:
            staged = _stage_frames(zf, groups, tmp)
            for action in sorted(staged, key=_natural_key):
                names = staged[action]
                src_dir = Path(tmp) / action
                dst_dir = target_root / action
                dst_dir.mkdir(parents=True, exist_ok=True)
                _clear_old_frames(dst_dir)
                for fname in names:
                    shutil.copy2(src_dir / fname, dst_dir / fname)
                print("[unpack] %-16s 导入 %3d 帧 -> %s"
                      % (action, len(names), dst_dir))
    total = sum(len(v) for v in staged.values())
    print("[unpack] 完成: %d 个动作 / %d 帧，套装=%s"
          % (len(staged), total, outfit))
    return {"outfit_id": outfit, "actions": {k: len(v) for k, v in staged.items()}}


def _build_parser():
    parser = argparse.ArgumentParser(description="Q版毛绒冬装 Colab 任务包工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_pack = sub.add_parser("pack", help="打包绿幕视频/参考图/manifest")
    p_pack.add_argument("--outfit", default="chibi_winter")
    p_pack.add_argument("--mode", choices=("sample", "all"), default="sample")
    p_pack.add_argument("--sprite-dir", default=DEFAULT_SPRITES)
    p_pack.add_argument("--actions-json", default=DEFAULT_ACTIONS_JSON)
    p_pack.add_argument("--out-zip", default=DEFAULT_OUT_ZIP)
    p_pack.add_argument("--canvas-size", type=int, default=512)
    p_unpack = sub.add_parser("unpack", help="校验并导入云端透明 WebP 帧")
    p_unpack.add_argument("--zip", required=True)
    p_unpack.add_argument("--sprite-dir", default=DEFAULT_SPRITES)
    p_unpack.add_argument("--outfit", default="chibi_winter")
    return parser


def main(argv=None):
    """CLI 入口，异常返回非零退出码。"""
    ns = _build_parser().parse_args(argv)
    try:
        if ns.cmd == "pack":
            pack(ns)
        else:
            unpack(ns)
        return 0
    except Exception as ex:
        print("[error] %s: %s" % (type(ex).__name__, ex), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
