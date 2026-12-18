# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.voice.tts（过渡期保留）。"""
import sys
from petcore.voice import tts as _impl

sys.modules[__name__] = _impl
