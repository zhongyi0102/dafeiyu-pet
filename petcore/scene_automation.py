# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.proactive.scene_automation（过渡期保留）。"""
import sys
from petcore.proactive import scene_automation as _impl

sys.modules[__name__] = _impl
