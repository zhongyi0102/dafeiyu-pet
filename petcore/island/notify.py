# -*- coding: utf-8 -*-
"""notify.py — 灵动岛触发的桌宠轻提醒（从 widget.py 拆出，保持行为不变）。"""
from __future__ import annotations

from collections.abc import Mapping
import logging
import time

LOG = logging.getLogger(__name__)


def pet_gentle_alert(window, text, *, source: str = "island_notify", urgent: bool = False):
    """桌宠轻提醒出口：统一走入口静默裁决（TEST_MODE/免打扰/一键安静），语音自动播开启时顺口念一句。"""
    app = getattr(getattr(window, "owner", None), "app", None) or getattr(window, "app", None)
    if app is None or not text:
        return
    try:
        from petcore.app import entry_sync
        suppressed, _reason = entry_sync.should_suppress_proactive_entry(app, source=source, urgent=urgent)
        if suppressed:
            return
        if hasattr(app, "say_main"):
            app.say_main(text)
        vcfg = app.voice_cfg() if hasattr(app, "voice_cfg") else {}
        cw = entry_sync.resolve_chat_window(app)
        covering = bool(cw is not None and getattr(cw, "_cover_session_id", None))
        if vcfg.get("enabled") and vcfg.get("chat_voice_autoplay", True) and not covering:
            if hasattr(app, "speak_voice"):
                app.speak_voice(text)
        entry_sync.record_proactive_entry_fire(app, source)
    except Exception as exc:
        LOG.debug("[island.notify] 轻提醒发送失败: %s", exc)


def maybe_alert_severe_weather(controller, snapshot):
    """恶劣天气或极端温度时通过桌宠轻提醒（同一预警 6 小时冷却，受免打扰保护）。"""
    if not isinstance(snapshot, Mapping):
        return
    desc = str(snapshot.get("description") or "")
    city = str(snapshot.get("city") or "")
    temp = snapshot.get("temperature")
    severe_words = ("暴雨", "雷暴", "台风", "暴雪", "冰雹", "沙尘暴", "大雾", "冻雨")
    hit = next((w for w in severe_words if w in desc), "")
    msg = ""
    tag = ""
    if hit:
        tag = hit
        msg = "%s外面%s呢，出门一定要带好伞注意安全哦～" % (city, desc)
    elif temp is not None:
        try:
            tv = float(temp)
            if tv <= 2.0:
                tag = "cold"
                msg = "%s今天只有 %g°C，好冷哦，多穿点别冻着啦～" % (city, tv)
            elif tv >= 37.0:
                tag = "hot"
                msg = "%s今天高达 %g°C，出门注意防晒多喝水呀～" % (city, tv)
        except Exception as exc:
            LOG.debug("[island.notify] 解析恶劣天气温度失败: %s", exc)
    if not msg:
        return
    now = time.time()
    hist = getattr(controller, "_weather_alert_ts", None)
    if hist is None:
        hist = {}
        controller._weather_alert_ts = hist
    key = (city, tag)
    if (now - hist.get(key, 0.0)) < 21600.0:
        return
    hist[key] = now
    window = getattr(controller, "window", None)
    alert = getattr(window, "_pet_gentle_alert", None)
    if callable(alert):
        try:
            alert(msg, source="island_weather")
        except TypeError:
            alert(msg)


def maybe_alert_low_battery(window, devices):
    """蓝牙设备电量 <= 15% 时通过桌宠轻提醒（单设备 2 小时冷却，不刷屏）。"""
    if not devices:
        return
    now = time.time()
    hist = getattr(window, "_bt_alert_ts", None)
    if hist is None:
        hist = {}
        window._bt_alert_ts = hist
    for dev in devices:
        pct = dev.get("battery")
        name = (dev.get("name") or "").strip()
        if pct is None or not name:
            continue
        try:
            pct = int(pct)
        except (TypeError, ValueError):
            continue
        if 0 < pct <= 15 and (now - hist.get(name, 0.0)) >= 7200.0:
            hist[name] = now
            pet_gentle_alert(window, "%s 电量只剩 %d%% 啦，记得充一下电哦～" % (name, pct), source="island_battery")
            break
