# -*- coding: utf-8 -*-
"""兼容桩：已迁移至 petcore.todo.app_reminder_delivery（过渡期保留）。"""
import sys
from petcore.todo import app_reminder_delivery as _impl

sys.modules[__name__] = _impl
