# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.vision.ocr_service（过渡期保留）。"""
import sys
from petcore.vision import ocr_service as _impl

sys.modules[__name__] = _impl
