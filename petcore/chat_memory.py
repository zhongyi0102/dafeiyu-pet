# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.chat.memory（过渡期保留）。"""
import sys
from petcore.chat import memory as _impl

sys.modules[__name__] = _impl
