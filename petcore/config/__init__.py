# -*- coding: utf-8 -*-
"""petcore.config — 配置领域子包（默认值 / 校验 / 迁移 / 持久化 / 事务，零 Qt 依赖）。"""
from petcore.config.defaults import CONFIG_VERSION, VALID_MODES, default_config, default_pet_name  # noqa: F401
from petcore.config.store import load_config_safe  # noqa: F401
from petcore.config.validate import migrate_and_validate  # noqa: F401
