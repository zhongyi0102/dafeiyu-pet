# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.vision.config_mixin（过渡期保留）。"""
import sys
from petcore.vision import config_mixin as _impl

sys.modules[__name__] = _impl
