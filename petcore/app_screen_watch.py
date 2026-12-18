# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.proactive.screen_watch（过渡期保留）。"""
import sys
from petcore.proactive import screen_watch as _impl

sys.modules[__name__] = _impl
