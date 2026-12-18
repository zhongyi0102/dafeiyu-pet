# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.todo.render（过渡期保留）。"""
import sys
from petcore.todo import render as _impl

sys.modules[__name__] = _impl
