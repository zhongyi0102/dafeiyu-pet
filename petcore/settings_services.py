# -*- coding: utf-8 -*-
"""服务类设置页聚合 Mixin（已按领域拆分为独立模块）。"""

from petcore.settings_reminder import ReminderSettingsPage
from petcore.settings_ocr_island import OcrIslandSettingsPage
from petcore.settings_voice import VoiceSettingsPage


class ServiceSettingsPages(
    ReminderSettingsPage,
    OcrIslandSettingsPage,
    VoiceSettingsPage,
):
    pass
