# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.config.timeouts。"""
import sys as _sys
from petcore.config import timeouts as _impl

_sys.modules[__name__] = _impl
