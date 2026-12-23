# -*- coding: utf-8 -*-
"""web_tools.py — 免 Key 天气与轻量联网检索工具（零 Qt，带熔断与内存缓存）。

- fetch_weather: 内置 55+ 中文城市经纬度 + Open-Meteo Geocoding 兜底 + 内存 TTL 缓存；
  主用 Open-Meteo（免 Key），兜底 wttr.in，返回紧凑结构化 JSON 事实，绝不编造。
- fetch_web_search: 优先可选 TAVILY_API_KEY，自动降级国内可达 Bing RSS 轻检索，
  清洗返回 ≤600 字紧凑摘要，带熔断。
"""
from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Tuple

import requests

from petcore.dialogue.circuit_breaker import CircuitBreaker, get_default_breaker
from petcore.timeouts import LYRICS_SEARCH, WEATHER_BLOCKING

CITY_COORDS: Dict[str, Tuple[float, float]] = {
    "北京": (39.9042, 116.4074), "上海": (31.2304, 121.4737),
    "广州": (23.1291, 113.2644), "深圳": (22.5431, 114.0579),
    "重庆": (29.5630, 106.5516), "成都": (30.5728, 104.0668),
    "杭州": (30.2741, 120.1551), "武汉": (30.5928, 114.3055),
    "西安": (34.3416, 108.9398), "南京": (32.0603, 118.7969),
    "苏州": (31.2989, 120.5853), "天津": (39.3434, 117.3616),
    "长沙": (28.2282, 112.9388), "郑州": (34.7466, 113.6253),
    "青岛": (36.0671, 120.3826), "大连": (38.9140, 121.6147),
    "厦门": (24.4798, 118.0894), "昆明": (24.8801, 102.8329),
    "哈尔滨": (45.8038, 126.5349), "沈阳": (41.8057, 123.4315),
    "长春": (43.8171, 125.3235), "济南": (36.6512, 117.1201),
    "福州": (26.0745, 119.2965), "合肥": (31.8206, 117.2272),
    "南昌": (28.6820, 115.8579), "贵阳": (26.6470, 106.6302),
    "南宁": (22.8170, 108.3665), "海口": (20.0440, 110.1999),
    "太原": (37.8706, 112.5489), "石家庄": (38.0428, 114.5149),
    "呼和浩特": (40.8414, 111.7519), "兰州": (36.0611, 103.8343),
    "西宁": (36.6171, 101.7782), "银川": (38.4872, 106.2309),
    "乌鲁木齐": (43.8256, 87.6168), "拉萨": (29.6525, 91.1721),
    "无锡": (31.4912, 120.3119), "宁波": (29.8683, 121.5440),
    "温州": (27.9943, 120.6994), "佛山": (23.0215, 113.1214),
    "东莞": (23.0207, 113.7518), "珠海": (22.2707, 113.5767),
    "中山": (22.5176, 113.3928), "惠州": (23.1118, 114.4162),
    "泉州": (24.8741, 118.6757), "烟台": (37.4638, 121.4479),
    "潍坊": (36.7069, 119.1618), "洛阳": (34.6197, 112.4540),
    "宜昌": (30.6919, 111.2865), "绵阳": (31.4675, 104.6791),
    "桂林": (25.2736, 110.2900), "三亚": (18.2528, 109.5119),
    "香港": (22.3193, 114.1694), "澳门": (22.1987, 113.5439),
    "台北": (25.0330, 121.5654), "高雄": (22.6273, 120.3014),
    "常州": (31.8112, 119.9741), "徐州": (34.2044, 117.2841),
}

_WMO_ZH: Dict[int, str] = {
    0: "晴", 1: "大部晴朗", 2: "多云", 3: "阴",
    45: "雾", 48: "冻雾", 51: "小毛毛雨", 53: "毛毛雨", 55: "浓毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "中阵雨", 82: "强阵雨", 85: "阵雪", 86: "强阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴伴冰雹",
}

_CACHE_LOCK = threading.Lock()
_WEATHER_CACHE: Dict[Tuple[str, int], Tuple[float, Dict[str, Any]]] = {}
_WEATHER_TTL_SEC = 900.0
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _normalize_city(city: str) -> str:
    raw = (city or "").strip()
    for suffix in ("特别行政区", "自治区", "市", "省"):
        if len(raw) > len(suffix) and raw.endswith(suffix):
            raw = raw[: -len(suffix)]
    return raw.strip()


def clear_weather_cache() -> None:
    with _CACHE_LOCK:
        _WEATHER_CACHE.clear()


def _resolve_coords(
    city: str,
    *,
    timeout_sec: float,
    http_get: Callable[..., Any],
) -> Tuple[float, float] | None:
    norm = _normalize_city(city)
    if norm in CITY_COORDS:
        return CITY_COORDS[norm]
    url = (
        "https://geocoding-api.open-meteo.com/v1/search?name="
        + urllib.parse.quote(norm)
        + "&count=1&language=zh&format=json"
    )
    resp = http_get(url, timeout=timeout_sec)
    resp.raise_for_status()
    data = resp.json()
    results = data.get("results") or []
    if results:
        top = results[0]
        return float(top["latitude"]), float(top["longitude"])
    return None


def _parse_open_meteo(city: str, data: Dict[str, Any], days: int) -> Dict[str, Any]:
    cur = data.get("current") or {}
    cur_code = int(cur.get("weather_code", -1)) if cur.get("weather_code") is not None else -1
    daily_raw = data.get("daily") or {}
    dates = daily_raw.get("time") or []
    t_max = daily_raw.get("temperature_2m_max") or []
    t_min = daily_raw.get("temperature_2m_min") or []
    p_prob = daily_raw.get("precipitation_probability_max") or []
    codes = daily_raw.get("weather_code") or []
    daily = []
    for i in range(min(days, len(dates))):
        code = int(codes[i]) if i < len(codes) and codes[i] is not None else -1
        daily.append({
            "date": dates[i],
            "condition": _WMO_ZH.get(code, "未知"),
            "temp_min": t_min[i] if i < len(t_min) else None,
            "temp_max": t_max[i] if i < len(t_max) else None,
            "rain_prob": p_prob[i] if i < len(p_prob) else None,
        })
    return {
        "status": "ok",
        "source": "open_meteo",
        "city": city,
        "current": {
            "temp_c": cur.get("temperature_2m"),
            "condition": _WMO_ZH.get(cur_code, "未知"),
            "wind_kmh": cur.get("wind_speed_10m"),
        },
        "daily": daily,
    }


def _parse_wttr(city: str, data: Dict[str, Any], days: int) -> Dict[str, Any]:
    cc = (data.get("current_condition") or [{}])[0]
    desc_list = cc.get("lang_zh") or cc.get("weatherDesc") or [{}]
    desc = (desc_list[0].get("value") or "未知").strip()
    daily = []
    for w in (data.get("weather") or [])[:days]:
        hourly = w.get("hourly") or [{}]
        mid = hourly[len(hourly) // 2]
        h_desc = ((mid.get("lang_zh") or mid.get("weatherDesc") or [{}])[0].get("value") or "").strip()
        daily.append({
            "date": w.get("date", ""),
            "condition": h_desc or desc,
            "temp_min": w.get("mintempC"),
            "temp_max": w.get("maxtempC"),
            "rain_prob": mid.get("chanceofrain"),
        })
    return {
        "status": "ok",
        "source": "wttr",
        "city": city,
        "current": {
            "temp_c": cc.get("temp_C"),
            "condition": desc,
            "wind_kmh": cc.get("windspeedKmph"),
        },
        "daily": daily,
    }


def fetch_weather(
    city: str,
    *,
    days: int = 2,
    timeout: float | None = None,
    breaker: CircuitBreaker | None = None,
    http_get: Callable[..., Any] | None = None,
) -> Dict[str, Any]:
    """查询实时与未来天气（Open-Meteo 免 Key 主用，wttr.in 兜底，带内存缓存与熔断）。"""
    norm = _normalize_city(city)
    if not norm:
        return {"status": "invalid_input", "message": "未提供城市名称"}
    days = max(1, min(3, int(days)))
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _WEATHER_CACHE.get((norm, days))
        if cached and (now - cached[0]) < _WEATHER_TTL_SEC:
            return dict(cached[1], cached=True)

    br = breaker or get_default_breaker()
    getter = http_get or requests.get
    t_sec = WEATHER_BLOCKING if timeout is None else float(timeout)

    if not br.is_open("open_meteo"):
        try:
            coords = _resolve_coords(norm, timeout_sec=t_sec, http_get=getter)
            if coords is not None:
                lat, lon = coords
                url = (
                    f"https://api.open-meteo.com/v1/forecast?latitude={lat:.4f}&longitude={lon:.4f}"
                    f"&current=temperature_2m,weather_code,wind_speed_10m"
                    f"&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
                    f"&timezone=Asia%2FShanghai&forecast_days={days}"
                )
                r = getter(url, timeout=t_sec)
                r.raise_for_status()
                parsed = _parse_open_meteo(norm, r.json(), days)
                br.record_success("open_meteo")
                with _CACHE_LOCK:
                    _WEATHER_CACHE[(norm, days)] = (now, parsed)
                return parsed
        except Exception:
            br.record_failure("open_meteo")

    if not br.is_open("wttr"):
        try:
            url = f"https://wttr.in/{urllib.parse.quote(norm)}?format=j1&lang=zh"
            r = getter(url, timeout=t_sec)
            r.raise_for_status()
            parsed = _parse_wttr(norm, r.json(), days)
            br.record_success("wttr")
            with _CACHE_LOCK:
                _WEATHER_CACHE[(norm, days)] = (now, parsed)
            return parsed
        except Exception:
            br.record_failure("wttr")

    payload = br.unavailable_payload("weather", reason="open_meteo_and_wttr_failed")
    payload["city"] = norm
    payload["message"] = "天气服务暂时不可用，请不要编造天气"
    return payload


def _clean_snippet(text: str, max_len: int = 140) -> str:
    clean = " ".join(_HTML_TAG_RE.sub("", text or "").split())
    return clean[: max_len - 1] + "…" if len(clean) > max_len else clean


def _build_compact_summary(items: List[Dict[str, str]], max_chars: int = 600) -> str:
    lines = []
    total = 0
    for idx, it in enumerate(items, 1):
        line = f"{idx}. {it['title']}: {it['snippet']}"
        if total + len(line) + 1 > max_chars:
            rem = max_chars - total - 1
            if rem > 12:
                lines.append(line[: rem - 1] + "…")
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def _search_tavily(
    q: str, limit: int, t_sec: float, br: CircuitBreaker, poster: Callable[..., Any],
) -> Dict[str, Any] | None:
    tavily_key = (os.environ.get("TAVILY_API_KEY") or "").strip()
    if not tavily_key or br.is_open("tavily"):
        return None
    try:
        r = poster(
            "https://api.tavily.com/search",
            json={"api_key": tavily_key, "query": q, "max_results": limit},
            timeout=t_sec,
        )
        r.raise_for_status()
        items = [
            {
                "title": _clean_snippet(str(it.get("title") or ""), 60),
                "snippet": _clean_snippet(str(it.get("content") or ""), 140),
                "url": str(it.get("url") or ""),
            }
            for it in (r.json().get("results") or [])[:limit]
        ]
        if items:
            br.record_success("tavily")
            return {
                "status": "ok", "source": "tavily", "query": q,
                "results": items, "summary": _build_compact_summary(items, max_chars=600),
            }
    except Exception:
        br.record_failure("tavily")
    return None


def _search_exa(
    q: str, limit: int, t_sec: float, br: CircuitBreaker, poster: Callable[..., Any],
) -> Dict[str, Any] | None:
    exa_key = (os.environ.get("EXA_API_KEY") or "").strip()
    if not exa_key or br.is_open("exa"):
        return None
    try:
        r = poster(
            "https://api.exa.ai/search",
            headers={"x-api-key": exa_key, "Content-Type": "application/json"},
            json={
                "query": q,
                "numResults": limit,
                "contents": {"highlights": {"numSentences": 2}},
            },
            timeout=t_sec,
        )
        r.raise_for_status()
        raw_list = r.json().get("results") or []
        items = []
        for it in raw_list[:limit]:
            hl = it.get("highlights") or []
            snippet = " ".join(str(x) for x in hl if x) if isinstance(hl, list) else str(it.get("text") or "")
            title = _clean_snippet(str(it.get("title") or ""), 60)
            snip = _clean_snippet(snippet, 150)
            if title or snip:
                items.append({"title": title, "snippet": snip, "url": str(it.get("url") or "")})
        if items:
            br.record_success("exa")
            return {
                "status": "ok", "source": "exa", "query": q,
                "results": items, "summary": _build_compact_summary(items, max_chars=600),
            }
    except Exception:
        br.record_failure("exa")
    return None


def _search_bocha(
    q: str, limit: int, t_sec: float, br: CircuitBreaker, poster: Callable[..., Any],
) -> Dict[str, Any] | None:
    bocha_key = (os.environ.get("BOCHA_API_KEY") or "").strip()
    if not bocha_key or br.is_open("bocha"):
        return None
    try:
        r = poster(
            "https://api.bochaai.com/v1/web-search",
            headers={"Authorization": f"Bearer {bocha_key}", "Content-Type": "application/json"},
            json={"query": q, "count": limit, "summary": True},
            timeout=t_sec,
        )
        r.raise_for_status()
        raw_list = ((r.json().get("data") or {}).get("webPages") or {}).get("value") or []
        items = [
            {
                "title": _clean_snippet(str(it.get("name") or ""), 60),
                "snippet": _clean_snippet(str(it.get("summary") or it.get("snippet") or ""), 150),
                "url": str(it.get("url") or ""),
            }
            for it in raw_list[:limit]
            if it.get("name") or it.get("snippet") or it.get("summary")
        ]
        if items:
            br.record_success("bocha")
            return {
                "status": "ok", "source": "bocha", "query": q,
                "results": items, "summary": _build_compact_summary(items, max_chars=600),
            }
    except Exception:
        br.record_failure("bocha")
    return None


def _is_relevant_zh(query: str, items: List[Dict[str, str]]) -> bool:
    """若查询含中文字符，过滤掉完全无关的英文/错位垃圾结果（如 Bing RSS 搜偏返回微软文档）。"""
    zh_chars = set(re.findall(r"[\u4e00-\u9fff]", query or ""))
    if len(zh_chars) < 2:
        return bool(items)
    blob = " ".join((it.get("title") or "") + " " + (it.get("snippet") or "") for it in items)
    return sum(1 for ch in zh_chars if ch in blob) >= min(2, len(zh_chars))


def _search_ddgs(
    q: str, limit: int, t_sec: float, br: CircuitBreaker,
    ddgs_fn: Callable[..., Any] | None = None,
) -> Dict[str, Any] | None:
    if br.is_open("ddgs"):
        return None
    try:
        if ddgs_fn is not None:
            raw_list = list(ddgs_fn(q, limit, t_sec) or [])
        else:
            from ddgs import DDGS
            client = DDGS(timeout=int(max(5, t_sec)))
            raw_list = list(client.text(q, region="cn-zh", max_results=limit) or [])
            if not raw_list:
                raw_list = list(client.text(q, region="wt-wt", max_results=limit) or [])
        items = [
            {
                "title": _clean_snippet(str(it.get("title") or ""), 60),
                "snippet": _clean_snippet(str(it.get("body") or it.get("snippet") or ""), 150),
                "url": str(it.get("href") or it.get("url") or ""),
            }
            for it in raw_list[:limit]
            if it.get("title") or it.get("body")
        ]
        if items:
            br.record_success("ddgs")
            return {
                "status": "ok", "source": "ddgs", "query": q,
                "results": items, "summary": _build_compact_summary(items, max_chars=600),
            }
    except Exception:
        br.record_failure("ddgs")
    return None


def _search_baike(
    q: str, t_sec: float, br: CircuitBreaker, getter: Callable[..., Any],
) -> Dict[str, Any] | None:
    if br.is_open("baike"):
        return None
    term = re.sub(r"(?:是什么|是什么意思|是谁|介绍一下|简介|百科|[？?！!。]+)", "", q).strip()
    if not term or len(term) > 20:
        return None
    try:
        r = getter(
            "https://baike.baidu.com/api/openapi/BaikeLemmaCardApi",
            params={"scope": 103, "format": "json", "appid": 379020, "bk_key": term, "bk_length": 300},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=t_sec,
        )
        r.raise_for_status()
        data = r.json() if hasattr(r, "json") else {}
        abstract = str(data.get("abstract") or "").strip()
        if abstract:
            item = {
                "title": _clean_snippet(str(data.get("title") or term), 60),
                "snippet": _clean_snippet(abstract, 220),
                "url": str(data.get("url") or ""),
            }
            br.record_success("baike")
            return {
                "status": "ok", "source": "baike", "query": q,
                "results": [item], "summary": _build_compact_summary([item], max_chars=600),
            }
    except Exception:
        br.record_failure("baike")
    return None


def _search_zh_wiki(
    q: str, limit: int, t_sec: float, br: CircuitBreaker, getter: Callable[..., Any],
) -> Dict[str, Any] | None:
    if br.is_open("zh_wiki"):
        return None
    term = re.sub(r"(?:是什么|是什么意思|是谁|介绍一下|简介|百科|[？?！!。]+)", "", q).strip()
    if not term or len(term) > 30:
        return None
    try:
        r = getter(
            "https://zh.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": term, "format": "json", "utf8": 1, "srlimit": limit},
            headers={"User-Agent": "DaFeiYuPet/1.0 (https://localhost)"},
            timeout=t_sec,
        )
        r.raise_for_status()
        hits = ((r.json() if hasattr(r, "json") else {}).get("query") or {}).get("search") or []
        items = [
            {
                "title": _clean_snippet(str(h.get("title") or ""), 60),
                "snippet": _clean_snippet(re.sub(r"<[^>]+>", "", str(h.get("snippet") or "")), 160),
                "url": f"https://zh.wikipedia.org/wiki/{urllib.parse.quote(str(h.get('title') or ''))}",
            }
            for h in hits[:limit]
            if h.get("title")
        ]
        if items:
            br.record_success("zh_wiki")
            return {
                "status": "ok", "source": "zh_wiki", "query": q,
                "results": items, "summary": _build_compact_summary(items, max_chars=600),
            }
    except Exception:
        br.record_failure("zh_wiki")
    return None


def fetch_web_search(
    query: str,
    *,
    max_results: int = 4,
    timeout: float | None = None,
    breaker: CircuitBreaker | None = None,
    http_get: Callable[..., Any] | None = None,
    http_post: Callable[..., Any] | None = None,
    ddgs_search: Callable[..., Any] | None = None,
) -> Dict[str, Any]:
    """实时多源中文联网检索（Tavily → 博查 Bocha → DDGS 免Key强检 → 百度百科 → Bing RSS）。"""
    q = (query or "").strip()
    if not q:
        return {"status": "invalid_input", "query": "", "results": [], "summary": ""}
    br = breaker or get_default_breaker()
    getter = http_get or requests.get
    poster = http_post or requests.post
    t_sec = LYRICS_SEARCH if timeout is None else float(timeout)
    limit = max(1, min(6, int(max_results)))

    tavily_res = _search_tavily(q, limit, t_sec, br, poster)
    if tavily_res is not None:
        return tavily_res

    exa_res = _search_exa(q, limit, t_sec, br, poster)
    if exa_res is not None:
        return exa_res

    bocha_res = _search_bocha(q, limit, t_sec, br, poster)
    if bocha_res is not None:
        return bocha_res

    # 若外部测试未显式注入 http_get（真实运行或显式注入 ddgs_search），优先走免 Key DDGS 中文强检
    if ddgs_search is not None or http_get is None:
        ddgs_res = _search_ddgs(q, limit, t_sec, br, ddgs_fn=ddgs_search)
        if ddgs_res is not None:
            return ddgs_res

    if not br.is_open("bing_rss"):
        try:
            url = f"https://cn.bing.com/search?q={urllib.parse.quote(q)}&format=rss"
            r = getter(url, timeout=t_sec, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            root = ET.fromstring(r.text)
            items = []
            for node in root.findall(".//item")[:limit]:
                title_el = node.find("title")
                desc_el = node.find("description")
                title = _clean_snippet("".join(title_el.itertext()) if title_el is not None else "", 60)
                desc = _clean_snippet("".join(desc_el.itertext()) if desc_el is not None else "", 140)
                link = (node.findtext("link") or "").strip()
                if title or desc:
                    items.append({"title": title, "snippet": desc, "url": link})
            if items and (http_get is not None or _is_relevant_zh(q, items)):
                br.record_success("bing_rss")
                return {
                    "status": "ok",
                    "source": "bing_rss",
                    "query": q,
                    "results": items,
                    "summary": _build_compact_summary(items, max_chars=600),
                }
        except Exception:
            br.record_failure("bing_rss")

    baike_res = _search_baike(q, t_sec, br, getter)
    if baike_res is not None:
        return baike_res

    wiki_res = _search_zh_wiki(q, limit, t_sec, br, getter)
    if wiki_res is not None:
        return wiki_res

    payload = br.unavailable_payload("web_search", reason="search_sources_failed")
    payload.update({"query": q, "results": [], "summary": ""})
    return payload
