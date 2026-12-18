# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.app.dream（过渡期保留）。"""
import sys
from petcore.app import dream as _impl

sys.modules[__name__] = _impl
