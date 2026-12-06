# -*- coding: utf-8 -*-
"""geo_locate.py — IP 定位（设置城市「自动定位」用）

ip-api.com 免费接口（45 次/分钟，非商用）：
  http://ip-api.com/json/?fields=city&lang=zh-CN
返回 {"city": "重庆"} —— 中文城市名，直接可填进 cfg["city"]。

为什么不用 GPS：桌面应用没有移动端那套定位权限链路，Windows
定位服务要用户授权且经常拿不到；IP 定位一次 HTTP、秒回、城市级
精度，对「她在哪个城市」这个用途足够。

纯逻辑模块：不依赖 Qt。失败一律返回 None，绝不抛。
"""

import logging

import requests

_log = logging.getLogger(__name__)

GEO_URL = "http://ip-api.com/json/"
GEO_TIMEOUT = (2, 4)          # (连接, 读取) 秒——跨区出口慢就快速失败，别让用户干等


def locate_city(url=GEO_URL, timeout=GEO_TIMEOUT, get=None):
    """按出口 IP 定位城市名（中文）。失败返回 None。

    get：requests.get 替身（测试注入），默认 requests.get。
    """
    try:
        getter = get or requests.get
        r = getter(url + "?fields=city&lang=zh-CN", timeout=timeout)
        if getattr(r, "status_code", 0) != 200:
            _log.debug("[定位] HTTP %s", getattr(r, "status_code", 0))
            return None
        city = (r.json() or {}).get("city") or ""
        city = str(city).strip()
        if not city or len(city) > 80:
            return None
        return city
    except Exception as ex:
        _log.debug("[定位] 失败: %s: %s", type(ex).__name__, ex)
        return None
