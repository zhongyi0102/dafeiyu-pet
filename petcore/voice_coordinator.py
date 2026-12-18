# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.voice.coordinator（过渡期保留）。"""
import sys
from petcore.voice import coordinator as _impl

sys.modules[__name__] = _impl
