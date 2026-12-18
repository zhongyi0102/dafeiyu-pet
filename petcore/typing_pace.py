# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.proactive.typing_pace（过渡期保留）。"""
import sys
from petcore.proactive import typing_pace as _impl

sys.modules[__name__] = _impl
