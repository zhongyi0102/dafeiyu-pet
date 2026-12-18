# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.memory.vector（过渡期保留）。"""
import sys
from petcore.memory import vector as _impl

sys.modules[__name__] = _impl
