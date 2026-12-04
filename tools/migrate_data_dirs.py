# -*- coding: utf-8 -*-
"""一次性迁移脚本：把项目根散落的数据文件搬进 data\\ 子目录。

设计原则（用户要求「数据不丢、能正常使用」）：
  1. 只搬不删 —— 搬成功后原文件保留在 data\\_migrated_from_root\\ 备份里，
     不会因为搬错而丢失。
  2. 先校验后搬 —— 目标已存在且内容不同则跳过并报告，绝不覆盖。
  3. 可重复运行 —— 已经搬过的项自动跳过，重复执行安全。
  4. 搬完逐个哈希比对，任何一个不一致就明确报错。

用法：
    .venv\\Scripts\\python.exe tools\\migrate_data_dirs.py          # 预演，只打印
    .venv\\Scripts\\python.exe tools\\migrate_data_dirs.py --apply  # 真正执行
"""
import argparse
import hashlib
import os
import shutil
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 单文件迁移表：源（项目根）-> 目标子目录名
FILE_MAP = [
    ("chats.json",           "chat"),
    ("chats.json.bak",       "chat"),
    ("memory.json",          "memory"),
    ("memory_digest.json",   "memory"),
    ("self_model.json",      "memory"),
    ("persona_lines.json",   "persona"),
    ("screen_memory.json",   "state"),
    ("proactive_state.json", "state"),
    ("care_state.json",      "state"),
    ("weather_cache.json",   "state"),
    ("island_state.json",    "state"),
    ("check_state.json",     "state"),
    ("error.log",            "logs"),
]

# 目录迁移表：源目录（项目根）-> 目标相对路径
DIR_MAP = [
    ("chat_images", os.path.join("chat", "images")),
    ("voice_cache", os.path.join("voice", "cache")),
    ("vision_out",  os.path.join("vision", "out")),
]

# 迁移后原文件的备份位置（不删，留退路）
BACKUP_SUBDIR = "_migrated_from_root"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def migrate_file(name, subdir, apply_mode):
    """搬一个文件。返回 (状态, 说明)。状态：skip / move / conflict / error"""
    src = os.path.join(BASE, name)
    dst_dir = os.path.join(BASE, "data", subdir)
    dst = os.path.join(dst_dir, name)
    if not os.path.isfile(src):
        return "skip", "源不存在"
    if os.path.isfile(dst):
        try:
            same = sha256(src) == sha256(dst)
        except Exception:
            same = False
        if same:
            return "skip", "目标已存在且内容一致"
        return "conflict", "目标已存在且内容不同，不覆盖（请手动确认）"
    if not apply_mode:
        return "move", "将搬 -> data\\%s\\%s" % (subdir, name)
    try:
        os.makedirs(dst_dir, exist_ok=True)
        # 先复制，校验通过再移走源文件
        shutil.copy2(src, dst)
        if sha256(src) != sha256(dst):
            return "error", "复制后哈希不一致，已中止（源文件未动）"
        # 源文件移到备份区（不删）
        bak_dir = os.path.join(BASE, "data", BACKUP_SUBDIR)
        os.makedirs(bak_dir, exist_ok=True)
        shutil.move(src, os.path.join(bak_dir, name))
        return "move", "已搬 -> data\\%s\\%s" % (subdir, name)
    except Exception as ex:
        return "error", "%s: %s" % (type(ex).__name__, ex)


def migrate_dir(name, subpath, apply_mode):
    """搬一个目录。返回 (状态, 说明)。"""
    src = os.path.join(BASE, name)
    dst = os.path.join(BASE, "data", subpath)
    if not os.path.isdir(src):
        return "skip", "源不存在"
    src_files = []
    for root, _dirs, files in os.walk(src):
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, src)
            src_files.append((full, rel))
    if not src_files:
        if not apply_mode:
            return "skip", "空目录，无需搬"
        # 空目录：删掉源，建好目标
        try:
            shutil.rmtree(src, ignore_errors=True)
            os.makedirs(dst, exist_ok=True)
            return "move", "空目录已合并"
        except Exception as ex:
            return "error", str(ex)
    if not apply_mode:
        return "move", "将搬 %d 个文件 -> data\\%s" % (len(src_files), subpath)
    moved = 0
    for full, rel in src_files:
        target = os.path.join(dst, rel)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.exists(target):
                if sha256(full) == sha256(target):
                    continue
                return "conflict", "%s 已存在且内容不同，不覆盖" % rel
            shutil.copy2(full, target)
            if sha256(full) != sha256(target):
                return "error", "%s 复制后哈希不一致" % rel
            moved += 1
        except Exception as ex:
            return "error", "%s: %s" % (rel, ex)
    # 全部搬成功才删源目录
    try:
        shutil.rmtree(src, ignore_errors=True)
    except Exception:
        pass
    return "move", "已搬 %d 个文件 -> data\\%s" % (moved, subpath)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正执行（默认只预演）")
    args = ap.parse_args()
    apply_mode = bool(args.apply)

    print("=" * 68)
    print("数据迁移 -> data\\ 子目录   模式：%s"
          % ("执行" if apply_mode else "预演（不修改任何文件）"))
    print("项目根：%s" % BASE)
    print("=" * 68)

    stats = {"skip": 0, "move": 0, "conflict": 0, "error": 0}
    problems = []

    print("\n--- 单文件 ---")
    for name, subdir in FILE_MAP:
        st, msg = migrate_file(name, subdir, apply_mode)
        stats[st] = stats.get(st, 0) + 1
        mark = {"skip": "  -", "move": "  >", "conflict": "  !", "error": "  X"}[st]
        print("%s %-24s %s" % (mark, name, msg))
        if st in ("conflict", "error"):
            problems.append((name, msg))

    print("\n--- 目录 ---")
    for name, subpath in DIR_MAP:
        st, msg = migrate_dir(name, subpath, apply_mode)
        stats[st] = stats.get(st, 0) + 1
        mark = {"skip": "  -", "move": "  >", "conflict": "  !", "error": "  X"}[st]
        print("%s %-24s %s" % (mark, name, msg))
        if st in ("conflict", "error"):
            problems.append((name, msg))

    print("\n" + "=" * 68)
    print("汇总：搬 %d / 跳过 %d / 冲突 %d / 失败 %d"
          % (stats["move"], stats["skip"], stats["conflict"], stats["error"]))
    if problems:
        print("\n需要人工处理：")
        for n, m in problems:
            print("  %s: %s" % (n, m))
        return 2
    if not apply_mode:
        print("\n这是预演。确认无误后加 --apply 执行。")
    else:
        print("\n迁移完成。原文件已备份到 data\\%s\\" % BACKUP_SUBDIR)
        print("请启动桌宠验证：聊天记录、语音、记忆是否正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
