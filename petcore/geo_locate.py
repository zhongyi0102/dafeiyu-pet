# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.app.geo_locate。"""
import sys as _sys
from petcore.app import geo_locate as _impl

_sys.modules[__name__] = _impl
