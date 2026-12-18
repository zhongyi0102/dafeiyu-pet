# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.app.self_reflect（过渡期保留）。"""
import sys
from petcore.app import self_reflect as _impl

sys.modules[__name__] = _impl
