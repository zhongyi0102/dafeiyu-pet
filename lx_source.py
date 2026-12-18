# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.voice.lx_source（过渡期保留）。"""
import sys
from petcore.voice import lx_source as _impl

sys.modules[__name__] = _impl
