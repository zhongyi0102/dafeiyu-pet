# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.chat.format（过渡期保留）。"""
import sys
from petcore.chat import format as _impl

sys.modules[__name__] = _impl
