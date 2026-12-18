# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.todo.reminder_status（过渡期保留）。"""
import sys
from petcore.todo import reminder_status as _impl

sys.modules[__name__] = _impl
