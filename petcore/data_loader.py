# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.config.data_loader。"""
import sys as _sys
from petcore.config import data_loader as _impl

_sys.modules[__name__] = _impl
