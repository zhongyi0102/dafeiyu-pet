# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.vision.region_select（过渡期保留）。"""
import sys
from petcore.vision import region_select as _impl

sys.modules[__name__] = _impl
