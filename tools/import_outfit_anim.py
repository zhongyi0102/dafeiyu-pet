# -*- coding: utf-8 -*-
"""批量导出绿幕驱动视频 & 导入套装专属动作帧（切片 2 命令行入口）。

用法示例：
  python tools/import_outfit_anim.py export --all
  python tools/import_outfit_anim.py export --action fx_winter --overwrite
  python tools/import_outfit_anim.py import --video in.mp4 --outfit chibi_winter --action fx_winter
  python tools/import_outfit_anim.py import --dir ./videos --outfit chibi_winter
"""
import argparse
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.pet.anim_importer import (  # noqa: E402
    export_driving_video,
    import_outfit_anim_video,
    list_available_driving_actions,
)

DEFAULT_SPRITE_DIR = r"E:\dafeiyu-pet\sprites"
DEFAULT_OUT_DIR = r"E:\Caches\tmp\dfy-driving-videos"
IMPORT_EXTS = (".mp4", ".webm", ".mov", ".gif", ".webp")


def _add_sprite_dir(parser, *, suppress_default=False):
    """给解析器挂上 --sprite-dir；子命令用 SUPPRESS 避免覆盖顶层已给值。"""
    if suppress_default:
        parser.add_argument("--sprite-dir", default=argparse.SUPPRESS,
                            help="精灵素材根目录（默认 %s）" % DEFAULT_SPRITE_DIR)
    else:
        parser.add_argument("--sprite-dir", default=None,
                            help="精灵素材根目录（默认 %s）" % DEFAULT_SPRITE_DIR)


def _build_export_parser(sub):
    p = sub.add_parser("export", help="把 sprites/anim/ 动作导出为纯绿幕驱动 .mp4")
    _add_sprite_dir(p, suppress_default=True)
    p.add_argument("--action", help="单个动作名（对应 sprites/anim/<name>）")
    p.add_argument("--all", action="store_true", help="批量导出 sprites/anim/ 下全部动作")
    p.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                   help="输出目录（默认 %s）" % DEFAULT_OUT_DIR)
    p.add_argument("--fps", type=int, default=16, help="输出帧率（默认 16）")
    p.add_argument("--overwrite", action="store_true",
                   help="覆盖已存在的 mp4（默认断点跳过）")
    p.set_defaults(func=_cmd_export)


def _build_import_parser(sub):
    p = sub.add_parser("import", help="把视频/动图抠透明底导入为套装专属动作帧")
    _add_sprite_dir(p, suppress_default=True)
    p.add_argument("--video", help="单个视频/动图路径（需同时给 --action）")
    p.add_argument("--dir", dest="folder",
                   help="整目录批量导入（去后缀文件名作为动作名）")
    p.add_argument("--outfit", required=True, help="目标套装 id，如 chibi_winter")
    p.add_argument("--action", help="动作名（--video 单文件时必填）")
    p.add_argument("--mode", choices=("auto", "chroma", "rembg"), default="auto",
                   help="抠底模式（默认 auto）")
    p.add_argument("--fps", type=int, default=16, help="抽帧目标帧率（默认 16）")
    p.add_argument("--height", type=int, default=360, help="输出帧高度（默认 360）")
    p.set_defaults(func=_cmd_import)


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="import_outfit_anim.py",
        description="批量导出纯绿幕驱动视频，或将视频/动图抠底导入为套装专属动作帧。",
    )
    _add_sprite_dir(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    _build_export_parser(sub)
    _build_import_parser(sub)
    return parser


def _resolve_sprite_dir(args):
    return os.path.abspath(args.sprite_dir or DEFAULT_SPRITE_DIR)


def _export_targets(args, sprite_dir):
    if args.all:
        return list_available_driving_actions(sprite_dir)
    name = (args.action or "").strip()
    return [name] if name else []


def _cmd_export(args):
    sprite_dir = _resolve_sprite_dir(args)
    targets = _export_targets(args, sprite_dir)
    if not targets:
        print("[export] 没有可导出的动作：请指定 --action <name> 或 --all")
        return 2
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    done = skipped = failed = 0
    for action in targets:
        out_mp4 = os.path.join(out_dir, "%s.mp4" % action)
        if os.path.isfile(out_mp4) and not args.overwrite:
            skipped += 1
            print("[skip] %s 已存在（加 --overwrite 覆盖）" % out_mp4)
            continue
        try:
            info = export_driving_video(sprite_dir, action, out_mp4, fps=args.fps)
            done += 1
            print("[ok] %s -> %s (%d 帧 %dx%d @ %.0f fps)" % (
                action, out_mp4, info["frames"], info["width"], info["height"], info["fps"]))
        except Exception as ex:
            failed += 1
            print("[fail] %s: %s" % (action, ex))
    print("[export] 完成 %d，跳过 %d，失败 %d，共 %d 个动作"
          % (done, skipped, failed, len(targets)))
    return 1 if failed else 0


def _collect_import_videos(folder):
    """扫描目录内可导入的视频/动图，返回 [(动作名, 路径)]（按动作名排序）。"""
    if not os.path.isdir(folder):
        return []
    items = []
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if not e.is_file():
                    continue
                stem, ext = os.path.splitext(e.name)
                if ext.lower() in IMPORT_EXTS and stem.strip():
                    items.append((stem.strip(), e.path))
    except OSError:
        return []
    items.sort(key=lambda it: it[0].lower())
    return items


def _import_targets(args):
    if args.folder:
        return _collect_import_videos(os.path.abspath(args.folder))
    video = (args.video or "").strip()
    action = (args.action or "").strip()
    if video and action:
        return [(action, os.path.abspath(video))]
    return []


def _cmd_import(args):
    targets = _import_targets(args)
    if not targets:
        print("[import] 请指定 --video <path> --action <name>，或 --dir <folder>")
        return 2
    sprite_dir = _resolve_sprite_dir(args)
    ok = failed = 0
    for action, video in targets:
        try:
            info = import_outfit_anim_video(
                sprite_dir, args.outfit, action, video,
                mode=args.mode, target_fps=args.fps, target_h=args.height)
            ok += 1
            print("[ok] %s -> %s (%d 帧 %dx%d)" % (
                action, info["dir"], info["frames"], info["width"], info["height"]))
        except Exception as ex:
            failed += 1
            print("[fail] %s (%s): %s" % (action, video, ex))
    print("[import] 完成 %d，失败 %d，共 %d 个" % (ok, failed, len(targets)))
    return 1 if failed else 0


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
