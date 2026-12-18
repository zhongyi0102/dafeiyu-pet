# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.proactive.mood_panel（过渡期保留）。"""
import sys
from petcore.proactive import mood_panel as _impl

sys.modules[__name__] = _impl
