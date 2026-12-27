# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.ui.toggle_switch。"""
import sys as _sys
from petcore.ui import toggle_switch as _impl

_sys.modules[__name__] = _impl
