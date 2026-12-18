# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.island.controller（过渡期保留）。"""
import sys
from petcore.island import controller as _impl

sys.modules[__name__] = _impl
