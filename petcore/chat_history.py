# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.chat.history（过渡期保留）。"""
import sys
from petcore.chat import history as _impl

sys.modules[__name__] = _impl
