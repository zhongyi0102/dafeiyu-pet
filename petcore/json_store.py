# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.config.json_store。"""
import sys as _sys
from petcore.config import json_store as _impl

_sys.modules[__name__] = _impl
