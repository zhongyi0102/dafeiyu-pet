# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.chat.search_export（过渡期保留）。"""
import sys
from petcore.chat import search_export as _impl

sys.modules[__name__] = _impl
