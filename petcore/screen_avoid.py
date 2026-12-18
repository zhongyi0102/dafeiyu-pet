# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.island.screen_avoid（过渡期保留）。"""
import sys
from petcore.island import screen_avoid as _impl

sys.modules[__name__] = _impl
