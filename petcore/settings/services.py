# -*- coding: utf-8 -*-
"""服务类设置页聚合 Mixin（已按领域拆分为独立模块）。"""

from petcore.settings.reminder import ReminderSettingsPage
from petcore.settings.ocr_island import OcrIslandSettingsPage
from petcore.settings.voice import VoiceSettingsPage


class ServiceSettingsPages(
    ReminderSettingsPage,
    OcrIslandSettingsPage,
    VoiceSettingsPage,
):
    pass
