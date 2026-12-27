# -*- coding: utf-8 -*-
"""兼容重导出壳：模块已归位至 petcore.app.bluetooth_provider。"""
import sys as _sys
from petcore.app import bluetooth_provider as _impl

_sys.modules[__name__] = _impl
