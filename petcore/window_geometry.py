# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.ui.window_geometry。"""
import sys as _sys
from petcore.ui import window_geometry as _impl

_sys.modules[__name__] = _impl
