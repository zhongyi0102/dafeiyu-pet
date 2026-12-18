# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.todo.commands（过渡期保留）。"""
import sys
from petcore.todo import commands as _impl

sys.modules[__name__] = _impl
