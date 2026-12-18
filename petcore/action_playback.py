# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.pet.action_playback（过渡期保留）。"""
import sys
from petcore.pet import action_playback as _impl

sys.modules[__name__] = _impl
