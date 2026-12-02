# -*- coding: utf-8 -*-
"""config_store.py — 配置文件的安全读取与落盘。

从 ``petcore.consts`` 拆出（原 ``load_config_safe``）。职责：
**读盘 + 备份 + 调迁移 + 返回是否需要写回**，不含字段校验本身
（那是 config_validate.py 的事）。

为什么单独成文件
----------------
这一层是「磁盘 ↔ 结构」的边界。把它和 600 行校验逻辑混在一起时，
看不出哪段碰了文件系统、哪段是纯函数。分开后：本文件只有 IO 与
备份策略，校验模块可以纯函数测试。
"""

import json
import logging
import os
import shutil

from petcore import config_defaults as _CD
from petcore import config_validate as _CV
from petcore import json_store


def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts


def load_config_safe():
    """读取 + 迁移 + 校验。整体损坏时先备份再返回默认配置。

    返回 (cfg, need_save)
    """
    c = _consts()
    config_path = c.CONFIG_PATH
    raw = None
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("config.json 顶层不是对象")
        except Exception as ex:
            _backup(config_path)
            c.log("config.json 解析失败，已备份到 config.json.bak：%s" % ex, logging.ERROR)
            return _CD.default_config(), True

    if raw is None:
        return _CD.default_config(), True

    # 迁移前先备份（仅当确实需要改结构时）
    need_backup = (not isinstance(raw.get("pets"), list)) \
        or raw.get("config_version") != _CD.CONFIG_VERSION
    cfg, changed, _issues = _CV.migrate_and_validate(raw)
    if need_backup:
        if _backup(config_path):
            c.log("config.json 结构迁移，已备份到 config.json.bak")
    return cfg, changed


def save_config(cfg, indent=4):
    """把配置原子写回磁盘。返回是否成功。"""
    return json_store.save(_consts().CONFIG_PATH, cfg, indent=indent)


def _backup(path):
    """把文件复制成 ``<path>.bak``，失败只记日志并返回 False。"""
    try:
        shutil.copy2(path, path + ".bak")
        return True
    except Exception as ex:
        _consts().log("备份 config.json 失败: %s" % ex, logging.ERROR)
        return False
