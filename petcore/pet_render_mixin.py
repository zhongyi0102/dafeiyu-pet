# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.pet.render_mixin（过渡期保留）。"""
import sys
from petcore.pet import render_mixin as _impl

sys.modules[__name__] = _impl
