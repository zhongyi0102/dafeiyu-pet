# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.todo.remind_bubble（过渡期保留）。"""
import sys
from petcore.todo import remind_bubble as _impl

sys.modules[__name__] = _impl
