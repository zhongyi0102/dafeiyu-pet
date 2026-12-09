"""wttr.in 实况与预报：主线程缓存/节流，网络只在后台运行。

沿用项目原服务，不引入定位、Key 或新的请求依赖。
状态边界参考岛仔 weather.rs（MIT，见灵动岛接入说明），实现自写。
"""
import datetime
import json
import math
import os
import threading
import time
from urllib.parse import quote

import requests
from PySide6.QtCore import QObject, Signal
from petcore import json_store
from petcore.consts import log, mask_secrets
from petcore.timeouts import WEATHER_BLOCKING
from weather_cn import weather_cn


FRESH_SECONDS = 900
MIN_REQUEST_SECONDS = 30
RETRY_SECONDS = 120
MAX_BYTES = 1024 * 1024


def number(value, minimum, maximum):
    if isinstance(value, bool):
        raise ValueError("天气数值无效")
    value = float(value)
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("天气数值超出范围")
    return value


def parse_weather(city, data, fetched_at=None):
    """只提取可验证的数字与中文描述，不猜测缺失预报。"""
    current = data["current_condition"][0]
    description = (current.get("weatherDesc") or [{}])[0].get("value", "")
    result = {"city": city, "fetched_at": time.time() if fetched_at is None else fetched_at,
              "temperature": number(current["temp_C"], -100, 70),
              "description": weather_cn(description) or "天气现象未知", "days": []}
    for source, target, limits in (("FeelsLikeC", "feels_like", (-120, 90)),
                                    ("humidity", "humidity", (0, 100)),
                                    ("windspeedKmph", "wind", (0, 500))):
        try:
            result[target] = number(current[source], *limits)
        except (KeyError, ValueError, TypeError):
            pass
    for day in (data.get("weather") or [])[:7]:
        try:
            date = datetime.date.fromisoformat(day["date"]).isoformat()
            high = number(day["maxtempC"], -100, 70)
            low = number(day["mintempC"], -100, 70)
            if high < low or any(row["date"] == date for row in result["days"]):
                continue
            hours = day.get("hourly") or []
            # 昼间最接近中午的实际观测条目代表天气描述；不假定索引位置。
            daytime = min(hours, key=lambda hour: abs(float(hour.get("time", 1200)) - 1200)) if hours else {}
            raw = (daytime.get("weatherDesc") or [{}])[0].get("value", "")
            row = {"date": date, "high": high, "low": low,
                   "description": weather_cn(raw) or "未知"}
            probabilities = []
            for hour in hours:
                try:
                    probabilities.append(number(hour["chanceofrain"], 0, 100))
                except (KeyError, ValueError, TypeError):
                    pass
            if probabilities:
                row["rain"] = max(probabilities)
            result["days"].append(row)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    result["days"].sort(key=lambda row: row["date"])
    return result


def validate_snapshot(snapshot, city):
    if not isinstance(snapshot, dict) or snapshot.get("city") != city:
        raise ValueError("缓存城市不匹配")
    clean = {"city": city, "fetched_at": number(snapshot["fetched_at"], 1, time.time()+300),
             "temperature": number(snapshot["temperature"], -100, 70),
             "description": str(snapshot.get("description") or "未知")[:40], "days": []}
    for field, limits in (("feels_like", (-120, 90)), ("humidity", (0, 100)), ("wind", (0, 500))):
        if field in snapshot:
            clean[field] = number(snapshot[field], *limits)
    for row in snapshot.get("days", [])[:7]:
        day = {"date": datetime.date.fromisoformat(row["date"]).isoformat(),
               "high": number(row["high"], -100, 70), "low": number(row["low"], -100, 70),
               "description": str(row.get("description") or "未知")[:40]}
        if day["high"] < day["low"]:
            raise ValueError("缓存高低温错误")
        if "rain" in row:
            day["rain"] = number(row["rain"], 0, 100)
        clean["days"].append(day)
    return clean


def summary(snapshot):
    return "%s %g°，%s" % (snapshot["city"], snapshot["temperature"], snapshot["description"])


def weather_error_message(problem):
    """只展示固定错误类别，不把地址、响应正文或异常详情放进岛。"""
    if isinstance(problem, (requests.Timeout, TimeoutError)):
        return "天气查询超时，请稍后重试。"
    if isinstance(problem, requests.ConnectionError):
        return "无法连接天气服务，请检查网络后重试。"
    if isinstance(problem, requests.HTTPError):
        response = getattr(problem, "response", None)
        status = getattr(response, "status_code", None)
        if status == 404:
            return "未找到该城市的天气，请检查城市名称。"
        if status == 429:
            return "天气服务请求过多，请稍后重试。"
        if isinstance(status, int) and status >= 500:
            return "天气服务暂时不可用，请稍后重试。"
        return "天气服务未接受请求，请稍后重试。"
    if isinstance(problem, (ValueError, TypeError, KeyError, IndexError, AttributeError)):
        return "天气服务返回的数据异常，请稍后重试。"
    return "天气查询失败，请稍后重试。"


def _state_dir(app_dir):
    """运行状态目录（data\\state）。优先用 consts 算好的常量。"""
    try:
        from petcore import consts as _C
        if app_dir and os.path.abspath(app_dir) == os.path.abspath(_C.APP_DIR):
            return _C.DATA_STATE_DIR
    except Exception:
        pass
    return os.path.join(app_dir, "data", "state")


class WeatherService(QObject):
    result = Signal(str, object, str)
    changed = Signal()

    def __init__(self, app_dir, parent=None, test_mode=False):
        super().__init__(parent)
        self.test_mode = test_mode
        self.path = os.path.join(_state_dir(app_dir), "weather_cache.json")
        self.cache = {}
        self._last_start = {}
        self._failed = set()
        self._pending = {}
        self._closed = False
        self._last_block = {}          # 同步刷新失败冷却：{city: monotonic}
        self.result.connect(self._on_result)
        try:
            if os.path.getsize(self.path) > MAX_BYTES:
                raise ValueError("天气缓存过大")
            with open(self.path, encoding="utf-8") as stream:
                data = json.load(stream)
            for city, value in list(data.items())[:5]:
                try:
                    if isinstance(city, str) and 0 < len(city) <= 80:
                        self.cache[city] = validate_snapshot(value, city)
                except (KeyError, ValueError, TypeError, AttributeError):
                    continue
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def cached(self, city):
        return self.cache.get(str(city).strip())

    def state(self, city):
        """返回指定城市的只读状态源数据；冻结由 AppState 统一完成。"""
        city = str(city or "").strip()
        return {"city": city, "snapshot": self.cached(city),
                "pending": city in self._pending}

    def _reply(self, callback, snapshot, message):
        if callable(callback) and not self._closed:
            try:
                callback(snapshot, message)
            except Exception as error:
                log("[天气] 显示回调失败：%s" % mask_secrets(str(error)))

    def request(self, city, callback, force=False):
        city = str(city or "").strip()
        if self._closed:
            return False
        snapshot = self.cached(city)
        if self.test_mode:
            self._reply(callback, snapshot, "测试模式不联网")
            return False
        if not city or len(city) > 80:
            self._reply(callback, None, "请在桌宠设置中填写有效城市")
            return False
        if city in self._pending:
            self._pending[city].append(callback)
            return True
        if not force and snapshot and 0 <= time.time()-snapshot["fetched_at"] < FRESH_SECONDS:
            self._reply(callback, snapshot, "缓存")
            return False
        interval = RETRY_SECONDS if city in self._failed else MIN_REQUEST_SECONDS
        elapsed = time.monotonic() - self._last_start.get(city, -float("inf"))
        if elapsed < interval:
            self._reply(callback, snapshot, "请 %d 秒后再刷新" % math.ceil(interval-elapsed))
            return False
        self._last_start[city] = time.monotonic()
        self._pending[city] = [callback]
        self.changed.emit()
        def work():
            value, error = None, ""
            deadline = time.monotonic() + 25
            try:
                with requests.get("https://wttr.in/" + quote(city, safe=""),
                                  params={"format": "j1"}, timeout=(5, 12), stream=True,
                                  headers={"User-Agent": "Mozilla/5.0"}) as response:
                    response.raise_for_status()
                    chunks, length = [], 0
                    for chunk in response.iter_content(65536):
                        if time.monotonic() > deadline:
                            raise TimeoutError("天气总请求时间过长")
                        length += len(chunk)
                        if length > MAX_BYTES:
                            raise ValueError("天气响应过大")
                        chunks.append(chunk)
                    value = parse_weather(city, json.loads(b"".join(chunks)))
            except Exception as problem:
                log("[天气] 查询失败：%s" % mask_secrets(str(problem)))
                error = weather_error_message(problem)
            if not self._closed:
                try:
                    self.result.emit(city, value, error)
                except RuntimeError:
                    pass  # 应用已经退出，Qt 对象可能已销毁。
        try:
            threading.Thread(target=work, daemon=True).start()
        except Exception:
            self._on_result(city, None, "天气查询未能启动")
        return True

    def refresh_blocking(self, city, timeout=WEATHER_BLOCKING):
        """同步刷新一次（短超时）：聊天前「她先看一眼天气」用。

        与 request() 的区别：本方法**阻塞调用方**直到拿到结果或超时，
        供聊天组装消息时调用（打字动画已经在放，1-3 秒的等待藏得住）。
        成功：更新缓存、落盘、发 changed（灵动岛/状态同步），返回快照。
        失败：返回 None，**绝不抛异常**——天气拿不到不能阻塞聊天；
        且失败后 30 分钟内不再重试（网络断了时每轮都等 4 秒不可接受）。
        """
        try:
            city = str(city or "").strip()
            if self._closed or self.test_mode or not city or len(city) > 80:
                return None
            # 失败冷却：30 分钟内试过且没拿到就不再试
            _last = self._last_block.get(city)
            if _last is not None and time.monotonic() - _last < 1800:
                return None
            self._last_block[city] = time.monotonic()
            with requests.get("https://wttr.in/" + quote(city, safe=""),
                              params={"format": "j1"},
                              timeout=(3, timeout),
                              headers={"User-Agent": "Mozilla/5.0"}) as response:
                response.raise_for_status()
                value = parse_weather(city, response.json())
            snapshot = validate_snapshot(value, city)
            self.cache[city] = snapshot
            self.cache = dict(sorted(self.cache.items(),
                                    key=lambda item: item[1]["fetched_at"],
                                    reverse=True)[:5])
            json_store.save(self.path, self.cache)
            self._failed.discard(city)
            self._last_block[city] = time.monotonic()
            try:
                self.changed.emit()
            except Exception:
                pass
            return snapshot
        except Exception as problem:
            try:
                log("[天气] 聊天前刷新失败：%s" % mask_secrets(str(problem)))
            except Exception:
                pass
            return None

    def _on_result(self, city, snapshot, error):
        if self._closed:
            return
        callbacks = self._pending.pop(city, [])
        if snapshot is not None:
            self._failed.discard(city)
            self.cache[city] = snapshot
            self.cache = dict(sorted(self.cache.items(), key=lambda item: item[1]["fetched_at"], reverse=True)[:5])
            if not json_store.save(self.path, self.cache):
                error = "已查询，但离线缓存保存失败"
        else:
            self._failed.add(city)
            snapshot = self.cached(city)
        self.changed.emit()
        for callback in callbacks:
            self._reply(callback, snapshot, error)

    def stop(self):
        self._closed = True
        self._pending.clear()
