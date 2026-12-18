# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.island.avoidance（过渡期保留）。"""
import sys
from petcore.island import avoidance as _impl

sys.modules[__name__] = _impl
