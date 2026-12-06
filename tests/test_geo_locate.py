# -*- coding: utf-8 -*-
"""test_geo_locate.py — IP 定位（设置城市「自动定位」）测试。

被测：petcore/geo_locate.py（纯逻辑，get 替身注入）。
"""
import pytest

from petcore.geo_locate import locate_city


class _Resp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class TestLocateCity:
    def test_成功返回中文城市(self):
        get = lambda url, timeout: _Resp(200, {"city": "重庆"})
        assert locate_city(get=get) == "重庆"

    def test_接口缺城市返回None(self):
        get = lambda url, timeout: _Resp(200, {})
        assert locate_city(get=get) is None

    def test_城市为空白返回None(self):
        get = lambda url, timeout: _Resp(200, {"city": "   "})
        assert locate_city(get=get) is None

    def test_城市过长返回None(self):
        get = lambda url, timeout: _Resp(200, {"city": "x" * 81})
        assert locate_city(get=get) is None

    def test_非200返回None(self):
        get = lambda url, timeout: _Resp(403, {"city": "重庆"})
        assert locate_city(get=get) is None

    def test_网络异常返回None不抛(self):
        def _boom(url, timeout):
            raise RuntimeError("network down")
        assert locate_city(get=_boom) is None

    def test_请求参数带中文语言(self):
        """lang=zh-CN：城市名是中文，直接可填配置。"""
        seen = {}

        def _get(url, timeout):
            seen["url"] = url
            return _Resp(200, {"city": "重庆"})

        locate_city(get=_get)
        assert "lang=zh-CN" in seen["url"]
        assert "fields=city" in seen["url"]
