# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.pet.particles（过渡期保留）。"""
import sys
from petcore.pet import particles as _impl

sys.modules[__name__] = _impl
