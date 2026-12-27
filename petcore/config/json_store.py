# -*- coding: utf-8 -*-
"""json_store.py — 统一的 JSON 落盘与读取。

只管两件事：**原子写**与**坏数据不崩**。业务语义仍由各调用点决定
（存什么字段、坏了回落到什么默认值）。

为什么要有这个模块
------------------
项目里原先有 8 处各自手写「临时文件 + os.replace」，缩进宽度、
建目录时机、异常吞掉的范围各不相同，改一处容易漏其余。集中到
这里后，原子性只有一种实现。

约定
----
- 写入一律 UTF-8 **无 BOM**（BOM 会让本项目的配置与 profile 解析失败）
- 写入一律先写 ``<path>.tmp`` 再 ``os.replace``，避免半截文件
- 父目录不存在时自动创建
- 读失败（不存在 / 不是 JSON / 顶层类型不符）一律返回调用方给的默认值，
  **不抛异常**——状态文件坏了不该让程序起不来

用法::

    from petcore import json_store

    data = json_store.load(path, {})            # 坏了就给 {}
    json_store.save(path, data)                 # 原子写，缩进 2
    json_store.save(cfg_path, cfg, indent=4)    # 配置沿用 4 空格

需要「损坏时先备份再回落」的调用点（如 config.json）自行在 load 前
判断文件是否存在，或直接用 ``load_or_backup``。
"""

import json
import os
import shutil
import time


def load(path, default=None):
    """读 JSON；任何失败都返回 ``default``，不抛异常。

    只接受 dict / list 这类容器作为有效结果——标量顶层（数字、字符串）
    通常意味着文件被写坏，按失败处理。
    """
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, UnicodeDecodeError):
        return default
    if not isinstance(data, (dict, list)):
        return default
    return data


def save(path, data, indent=2):
    """原子写 JSON，返回是否成功。

    ``indent`` 默认 2（状态文件）；配置文件用 4 以保持历史可读性。
    失败返回 False 并把原因留给调用点记日志，不在这里打印。
    """
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=indent)
        os.replace(temporary, path)
        return True
    except (OSError, TypeError, ValueError):
        _discard_tmp(path)
        return False


def load_or_backup(path, default=None):
    """读 JSON；文件存在但读不出来时先改名备份，再返回 ``default``。

    用于「坏了也不能丢用户数据」的场景（config.json 等）。备份文件名带
    时间戳，不会被下一次写入覆盖。
    """
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        if isinstance(data, (dict, list)):
            return data
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    try:
        shutil.copy2(path, "%s.broken-%s" % (path, time.strftime("%Y%m%d%H%M%S")))
    except OSError:
        pass
    return default


def _discard_tmp(path):
    """写入失败时清掉半截临时文件，避免下次误读。"""
    try:
        os.remove(path + ".tmp")
    except OSError:
        pass
