# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.proactive.engine（过渡期保留）。"""
import sys
from petcore.proactive import engine as _impl

sys.modules[__name__] = _impl
