# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.island.theme（过渡期保留）。"""
import sys
from petcore.island import theme as _impl

sys.modules[__name__] = _impl
