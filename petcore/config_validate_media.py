# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.config.validate_media（过渡期保留）。"""
import sys
from petcore.config import validate_media as _impl

sys.modules[__name__] = _impl
