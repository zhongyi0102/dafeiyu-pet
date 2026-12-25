# -*- coding: utf-8 -*-
"""folia_client.py — Folia Stage API 纯逻辑客户端、自动拉起与 Token 安全绑定。

职责（严格零 Qt、仅标准库）：
- 配置原子读写（<app_dir>/data/state/folia_config.json，兼容读取 app.cfg["folia_cfg"]）
- Token 强制脱敏（日志、异常、聊天回显均绝不出现明文 Token）
- Stage API HTTP 封装（health / player_status / search / play / control / get_queue）
- 本地 Folia 进程自动拉起与就绪轮询（ensure_running）
- 聊天内 `/folia 绑定|测试|状态|解绑` 指令解析与执行
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

LOG = logging.getLogger(__name__)

DEFAULT_FOLIA_BASE_URL = "http://127.0.0.1:32107"
DEFAULT_FOLIA_EXE_PATH = r"D:\Program Files\folia\Folia.exe"
DEFAULT_FOLIA_CONFIG: dict[str, Any] = {
    "base_url": DEFAULT_FOLIA_BASE_URL,
    "token": "",
    "exe_path": DEFAULT_FOLIA_EXE_PATH,
    "auto_launch": True,
    "enabled": True,
}
_VALID_CONTROL_ACTIONS = frozenset({"play", "resume", "pause", "toggle", "next", "prev", "previous", "volume"})


def mask_token(token: str) -> str:
    """将 Token 脱敏为 `***` 或前 2 位+`***`，绝不返回完整明文。"""
    tok = str(token or "").strip()
    if not tok:
        return ""
    if len(tok) <= 4:
        return "***"
    return f"{tok[:2]}***"


def redact_token_in_text(text: str, token: str) -> str:
    """将文本中出现的完整 Token 替换为 `***`，防止日志或异常泄露密钥。"""
    src = str(text or "")
    tok = str(token or "").strip()
    if not src or not tok:
        return src
    return src.replace(tok, "***")


def is_allowed_base_url(url: str) -> bool:
    """仅允许本机回环地址（127.0.0.1 / localhost / ::1）或显式局域网私有地址。"""
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local)


def folia_config_path(app_dir: str) -> str:
    return os.path.join(os.path.abspath(str(app_dir)), "data", "state", "folia_config.json")


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".folia_cfg_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError as exc:
            LOG.debug("[folia_client] 设置配置文件权限跳过: %s", exc)
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError as rm_exc:
            LOG.debug("[folia_client] 清理临时配置文件失败: %s", rm_exc)
        raise


def _normalize_config(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(DEFAULT_FOLIA_CONFIG)
    base_url = str(raw.get("base_url") or DEFAULT_FOLIA_BASE_URL).strip().rstrip("/")
    out["base_url"] = base_url or DEFAULT_FOLIA_BASE_URL
    out["token"] = str(raw.get("token") or "").strip()
    exe_path = raw.get("exe_path")
    out["exe_path"] = str(exe_path).strip() if exe_path is not None else DEFAULT_FOLIA_EXE_PATH
    if "auto_launch" in raw:
        out["auto_launch"] = bool(raw.get("auto_launch"))
    if "enabled" in raw:
        out["enabled"] = bool(raw.get("enabled"))
    return out


def load_folia_config(app_dir: str, *, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """读取 Folia 配置：默认值 <- app.cfg['folia_cfg'] <- folia_config.json。"""
    merged: dict[str, Any] = dict(DEFAULT_FOLIA_CONFIG)
    if isinstance(cfg, dict) and isinstance(cfg.get("folia_cfg"), dict):
        merged.update(cfg["folia_cfg"])

    path = folia_config_path(app_dir)
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                merged.update(data)
        except (OSError, ValueError) as exc:
            LOG.warning("[folia_client] 读取 folia_config.json 失败，使用默认配置: %s", exc)
    return _normalize_config(merged)


def save_folia_config(app_dir: str, patch: dict[str, Any]) -> dict[str, Any]:
    """原子保存 Folia 配置到 `<app_dir>/data/state/folia_config.json`。"""
    current = load_folia_config(app_dir)
    if isinstance(patch, dict):
        for key in DEFAULT_FOLIA_CONFIG:
            if key in patch:
                current[key] = patch[key]
    normalized = _normalize_config(current)
    _atomic_write_json(folia_config_path(app_dir), normalized)
    return normalized


def _unwrap_data(payload: Any) -> Any:
    if isinstance(payload, dict) and "data" in payload and payload["data"] is not None:
        return payload["data"]
    return payload


def _extract_artist(item: dict[str, Any]) -> str:
    artist = item.get("artist") or item.get("singer") or item.get("author")
    if isinstance(artist, list):
        names = [
            str(a.get("name") if isinstance(a, dict) else a).strip()
            for a in artist
            if a
        ]
        return " / ".join(n for n in names if n)
    if isinstance(artist, dict):
        return str(artist.get("name") or "").strip()
    if artist:
        return str(artist).strip()
    artists = item.get("artists")
    if isinstance(artists, list):
        names = [
            str(a.get("name") if isinstance(a, dict) else a).strip()
            for a in artists
            if a
        ]
        return " / ".join(n for n in names if n)
    return ""


def _normalize_track(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {"id": "", "title": str(item or ""), "artist": "", "album": "", "source": "", "raw": item}
    album_val = item.get("album") or item.get("albumName") or ""
    if isinstance(album_val, dict):
        album_val = album_val.get("name") or ""
    track_id = item.get("songRef") or item.get("id") or item.get("trackId") or item.get("songId") or ""
    title = item.get("title") or item.get("name") or item.get("songName") or ""
    source = item.get("source") or item.get("platform") or item.get("provider") or ""
    return {
        "id": str(track_id).strip(),
        "song_ref": str(item.get("songRef") or "").strip(),
        "title": str(title).strip(),
        "artist": _extract_artist(item),
        "album": str(album_val).strip(),
        "source": str(source).strip(),
        "raw": item,
    }


def _extract_track_list(payload: Any) -> list[dict[str, Any]]:
    data = _unwrap_data(payload)
    candidates: Any = None
    if isinstance(data, list):
        candidates = data
    elif isinstance(data, dict):
        for key in ("tracks", "results", "list", "items", "queue", "songs", "data"):
            val = data.get(key)
            if isinstance(val, list):
                candidates = val
                break
    if not isinstance(candidates, list):
        return []
    return [_normalize_track(item) for item in candidates]


class FoliaStageClient:
    """Folia Stage API 客户端（标准库 HTTP + 自动拉起）。"""

    def __init__(
        self,
        base_url: str = DEFAULT_FOLIA_BASE_URL,
        token: str = "",
        *,
        exe_path: str = "",
        timeout_sec: float = 3.5,
        transport: Callable[..., dict[str, Any]] | None = None,
        launcher: Callable[[str], Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.base_url = str(base_url or DEFAULT_FOLIA_BASE_URL).strip().rstrip("/")
        self.token = str(token or "").strip()
        self.exe_path = str(exe_path or "").strip()
        self.timeout_sec = max(0.2, float(timeout_sec or 3.5))
        self._transport = transport
        self._launcher = launcher
        self._sleep = sleep_fn or time.sleep

    def _safe_error(self, msg: Any) -> str:
        return redact_token_in_text(str(msg or "unknown error"), self.token)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not is_allowed_base_url(self.base_url):
            return {"ok": False, "error": "仅允许本机回环或局域网地址", "status_code": 0}

        url = f"{self.base_url}/{str(path or '').lstrip('/')}"
        req_timeout = max(0.2, float(timeout if timeout is not None else self.timeout_sec))
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        if self._transport is not None:
            return self._call_custom_transport(method, url, payload, headers, req_timeout)

        if os.environ.get("DFY_TEST_MODE") == "1":
            return {
                "ok": False,
                "error": "测试模式下未注入 transport，已阻止真实外部连接",
                "status_code": 0,
            }

        return self._call_urllib(method, url, payload, headers, req_timeout)

    def _call_custom_transport(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        try:
            res = self._transport(method.upper(), url, payload, headers, timeout)  # type: ignore[misc]
        except Exception as exc:
            err = self._safe_error(exc)
            LOG.debug("[folia_client] transport 请求失败 %s %s: %s", method, url, err)
            return {"ok": False, "error": err, "status_code": 0}
        if not isinstance(res, dict):
            return {"ok": True, "status_code": 200, "data": res}
        status_code = int(res.get("status_code", 200) or 200)
        if res.get("ok") is False or status_code >= 400:
            return {
                "ok": False,
                "status_code": status_code,
                "error": self._safe_error(res.get("error") or f"HTTP {status_code}"),
                "data": res.get("data"),
            }
        data = res.get("data") if "data" in res else res
        return {"ok": True, "status_code": status_code, "data": data}

    def _call_urllib(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status_code = int(getattr(resp, "status", 200) or 200)
                raw_bytes = resp.read()
                text = raw_bytes.decode("utf-8", errors="replace").strip()
                parsed = json.loads(text) if text else {}
                if isinstance(parsed, dict) and parsed.get("ok") is False:
                    return {
                        "ok": False,
                        "status_code": status_code,
                        "error": self._safe_error(parsed.get("error") or parsed.get("message") or "request failed"),
                        "data": parsed,
                    }
                return {"ok": True, "status_code": status_code, "data": parsed}
        except urllib.error.HTTPError as exc:
            detail = f"HTTP {exc.code}"
            try:
                err_body = exc.read().decode("utf-8", errors="replace").strip()
                if err_body:
                    detail = f"HTTP {exc.code}: {err_body[:200]}"
            except OSError as read_exc:
                LOG.debug("[folia_client] 读取 HTTP 错误响应体失败: %s", read_exc)
            safe_detail = self._safe_error(detail)
            LOG.debug("[folia_client] HTTP 错误 %s %s: %s", method, url, safe_detail)
            return {"ok": False, "status_code": int(exc.code), "error": safe_detail}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            safe_err = self._safe_error(exc)
            LOG.debug("[folia_client] 网络或解析异常 %s %s: %s", method, url, safe_err)
            return {"ok": False, "status_code": 0, "error": safe_err}

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/stage/health")

    def player_status(self) -> dict[str, Any]:
        res = self._request("GET", "/stage/player/status")
        if not res.get("ok"):
            return {
                "ok": False,
                "playing": False,
                "title": "",
                "artist": "",
                "album": "",
                "volume": None,
                "raw": res.get("data"),
                "error": str(res.get("error") or ""),
                "status_code": int(res.get("status_code", 0) or 0),
            }
        raw = _unwrap_data(res.get("data"))
        status_dict = raw if isinstance(raw, dict) else {}
        track_src = (
            status_dict.get("track")
            or status_dict.get("current")
            or status_dict.get("currentTrack")
            or status_dict.get("song")
            or status_dict
        )
        norm_track = _normalize_track(track_src)
        playing_val = status_dict.get("playing")
        if playing_val is None:
            playing_val = status_dict.get("isPlaying")
        if playing_val is None:
            state_str = status_dict.get("playerState") or status_dict.get("state")
            if isinstance(state_str, str):
                playing_val = state_str.strip().lower() == "playing"
        return {
            "ok": True,
            "playing": bool(playing_val),
            "title": norm_track["title"],
            "artist": norm_track["artist"],
            "album": norm_track["album"],
            "source": norm_track["source"],
            "volume": status_dict.get("volume"),
            "raw": raw,
        }

    def search(self, keyword: str, *, limit: int = 5, provider: str = "") -> dict[str, Any]:
        kw = str(keyword or "").strip()
        if not kw:
            return {"ok": False, "tracks": [], "error": "搜索关键词不能为空", "status_code": 0}
        lim = max(1, int(limit or 5))
        body: dict[str, Any] = {"query": kw, "keyword": kw, "limit": lim}
        prov = str(provider or "").strip()
        search_timeout = max(self.timeout_sec, 6.5)
        if prov:
            body["provider"] = prov
        res = self._request("POST", "/stage/player/search", body, timeout=search_timeout)
        degraded_from_hub = False
        if not res.get("ok") and not prov and "provider is not registered" in str(res.get("error") or "").lower():
            # 优先走本地聚合音源（Folium 2.0 第三方源全局 ID: folium.<modId>.<localId>）
            fallback_provs: list[str] = ["folium.lxmusic-hub.lxmusic-hub", "lxmusic-hub"]
            try:
                st = self.player_status()
                cur_src = str(st.get("source") or "").strip()
                if cur_src and cur_src not in fallback_provs:
                    fallback_provs.append(cur_src)
            except Exception as exc:
                LOG.debug("[folia_client] 探测当前音源失败: %s", exc)
            for cand in ("lxmusic", "qq", "local"):
                if cand not in fallback_provs:
                    fallback_provs.append(cand)
            hub_missing = False
            for cand in fallback_provs:
                retry_body = dict(body, provider=cand)
                retry_res = self._request("POST", "/stage/player/search", retry_body, timeout=search_timeout)
                if retry_res.get("ok"):
                    res = retry_res
                    if hub_missing and cand not in ("folium.lxmusic-hub.lxmusic-hub", "lxmusic-hub"):
                        degraded_from_hub = True
                    break
                if cand in ("folium.lxmusic-hub.lxmusic-hub", "lxmusic-hub") and "provider is not registered" in str(retry_res.get("error") or "").lower():
                    hub_missing = True
                if "provider is not registered" not in str(retry_res.get("error") or "").lower():
                    res = retry_res
        if not res.get("ok"):
            err_msg = str(res.get("error") or "")
            err_code = (
                "NO_PROVIDER_ENABLED"
                if "provider is not registered" in err_msg.lower()
                else ""
            )
            return {
                "ok": False,
                "tracks": [],
                "error": err_msg,
                "error_code": err_code,
                "status_code": int(res.get("status_code", 0) or 0),
            }
        tracks = _extract_track_list(res.get("data"))[:lim]
        return {"ok": True, "tracks": tracks, "degraded_from_hub": degraded_from_hub, "raw": res.get("data")}

    def play(self, track: dict[str, Any] | str, *, append_to_queue: bool = False) -> dict[str, Any]:
        if isinstance(track, dict):
            raw_obj = track.get("raw") if isinstance(track.get("raw"), dict) else dict(track)
            song_ref = str(
                track.get("song_ref")
                or raw_obj.get("songRef")
                or ""
            ).strip()
            raw_sid = str(raw_obj.get("songId") or track.get("id") or raw_obj.get("id") or "").strip()
            prov = str(track.get("source") or raw_obj.get("provider") or raw_obj.get("source") or "").strip()
            if not song_ref and raw_sid:
                if prov and ":" not in raw_sid:
                    song_ref = f"{prov}:{raw_sid}"
                elif prov and not raw_sid.startswith(f"{prov}:"):
                    song_ref = f"{prov}:{raw_sid}"
                else:
                    song_ref = raw_sid
            payload: dict[str, Any] = {
                "appendToQueue": bool(append_to_queue),
            }
            if song_ref:
                payload["songId"] = song_ref
                payload["id"] = raw_sid or song_ref
            elif raw_sid:
                payload["songId"] = raw_sid
                payload["id"] = raw_sid
        else:
            val = str(track or "").strip()
            if not val:
                return {"ok": False, "error": "播放曲目不能为空", "status_code": 0}
            payload = {"songId": val, "id": val, "appendToQueue": bool(append_to_queue)}
        play_timeout = max(self.timeout_sec, 12.0)
        return self._request("POST", "/stage/player/play", payload, timeout=play_timeout)

    def control(self, action: str, *, value: Any = None) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        if act not in _VALID_CONTROL_ACTIONS:
            return {"ok": False, "action": act, "error": f"不支持的播放控制指令: {act}", "status_code": 0}
        wire_action = {"play": "resume", "previous": "prev"}.get(act, act)
        payload: dict[str, Any] = {"action": wire_action}
        if value is not None:
            payload["value"] = value
        res = self._request("POST", "/stage/player/control", payload)
        res["action"] = act
        return res

    def get_queue(self) -> dict[str, Any]:
        res = self._request("GET", "/stage/player/queue")
        if not res.get("ok"):
            return {
                "ok": False,
                "tracks": [],
                "error": str(res.get("error") or ""),
                "status_code": int(res.get("status_code", 0) or 0),
            }
        tracks = _extract_track_list(res.get("data"))
        return {"ok": True, "tracks": tracks, "raw": res.get("data")}

    def ensure_running(self, *, wait_sec: float = 6.0) -> dict[str, Any]:
        first = self.health()
        if first.get("ok"):
            return {"ok": True, "launched": False, "error": ""}

        if not self.exe_path:
            return {"ok": False, "launched": False, "error": "未配置 Folia 程序路径"}

        if self._launcher is not None:
            try:
                self._launcher(self.exe_path)
            except Exception as exc:
                err = self._safe_error(exc)
                LOG.warning("[folia_client] 自定义 launcher 启动失败: %s", err)
                return {"ok": False, "launched": False, "error": err}
        else:
            if os.environ.get("DFY_TEST_MODE") == "1":
                return {"ok": False, "launched": False, "error": "测试模式下已阻止拉起真实 Folia 进程"}
            if not os.path.isfile(self.exe_path):
                return {"ok": False, "launched": False, "error": f"未找到 Folia 程序: {self.exe_path}"}
            try:
                subprocess.Popen(
                    [self.exe_path],
                    cwd=os.path.dirname(self.exe_path) or None,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                err = self._safe_error(exc)
                LOG.warning("[folia_client] 拉起 Folia 失败: %s", err)
                return {"ok": False, "launched": False, "error": err}

        deadline = time.monotonic() + max(0.0, float(wait_sec or 0.0))
        while True:
            check = self.health()
            if check.get("ok"):
                return {"ok": True, "launched": True, "error": ""}
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "launched": True,
                    "error": "已尝试启动 Folia，但等待 Stage API 就绪超时",
                }
            self._sleep(0.4)


from petcore.life.folia_admin import (  # noqa: E402, F401
    handle_folia_admin_command,
    parse_folia_admin_command,
)
