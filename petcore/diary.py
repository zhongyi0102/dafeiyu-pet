# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.memory.diary（过渡期保留）。"""
import sys
from petcore.memory import diary as _impl

sys.modules[__name__] = _impl
