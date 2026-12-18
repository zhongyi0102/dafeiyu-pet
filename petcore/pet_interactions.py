# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.pet.interactions（过渡期保留）。"""
import sys
from petcore.pet import interactions as _impl

sys.modules[__name__] = _impl
