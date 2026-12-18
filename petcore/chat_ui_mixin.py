# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.chat.ui_mixin（过渡期保留）。"""
import sys
from petcore.chat import ui_mixin as _impl

sys.modules[__name__] = _impl
