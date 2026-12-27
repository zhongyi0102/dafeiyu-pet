# -*- coding: utf-8 -*-
"""data_loader.py — 静态配置与文本数据加载器（零 Qt，纯逻辑层）。

从 ``assets/data/<filename>`` 读取外置 JSON 数据并做进程级缓存，
兼容源码直接运行、``DFY_BUNDLE_DIR`` 测试隔离与 PyInstaller ``_MEIPASS`` 打包。
"""
import json
import os
import sys

_CACHE = {}


def _data_dir():
    """定位 assets/data 目录（打包态 → 测试隔离态 → 源码仓库根）。"""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", "data"))
    bundle = os.environ.get("DFY_BUNDLE_DIR")
    if bundle:
        candidates.append(os.path.join(bundle, "assets", "data"))
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates.append(os.path.join(repo_root, "assets", "data"))
    for d in candidates:
        if os.path.isdir(d):
            return d
    return candidates[-1]


def load_json(filename):
    """读取 ``assets/data/<filename>``，返回解析后的 Python 对象（带缓存）。"""
    if filename in _CACHE:
        return _CACHE[filename]
    path = os.path.join(_data_dir(), filename)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    _CACHE[filename] = data
    return data


def clear_cache():
    """清空内存缓存（仅测试用）。"""
    _CACHE.clear()
