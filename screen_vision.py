# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.vision.screen_vision（过渡期保留）。"""
import sys
from petcore.vision import screen_vision as _impl

sys.modules[__name__] = _impl
