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
import re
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
_VALID_CONTROL_ACTIONS = frozenset({"play", "pause", "toggle", "next", "prev", "volume"})
_FOLIA_CMD_RE = re.compile(r"^[/／]folia(?:[\s\u3000]+(.*))?$", re.IGNORECASE | re.DOTALL)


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
    track_id = item.get("id") or item.get("trackId") or item.get("songId") or ""
    title = item.get("title") or item.get("name") or item.get("songName") or ""
    source = item.get("source") or item.get("platform") or item.get("provider") or ""
    return {
        "id": str(track_id).strip(),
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
        if playing_val is None and isinstance(status_dict.get("state"), str):
            playing_val = status_dict["state"].strip().lower() == "playing"
        return {
            "ok": True,
            "playing": bool(playing_val),
            "title": norm_track["title"],
            "artist": norm_track["artist"],
            "album": norm_track["album"],
            "volume": status_dict.get("volume"),
            "raw": raw,
        }

    def search(self, keyword: str, *, limit: int = 5) -> dict[str, Any]:
        kw = str(keyword or "").strip()
        if not kw:
            return {"ok": False, "tracks": [], "error": "搜索关键词不能为空", "status_code": 0}
        lim = max(1, int(limit or 5))
        res = self._request("POST", "/stage/player/search", {"keyword": kw, "limit": lim})
        if not res.get("ok"):
            return {
                "ok": False,
                "tracks": [],
                "error": str(res.get("error") or ""),
                "status_code": int(res.get("status_code", 0) or 0),
            }
        tracks = _extract_track_list(res.get("data"))[:lim]
        return {"ok": True, "tracks": tracks, "raw": res.get("data")}

    def play(self, track: dict[str, Any] | str, *, append_to_queue: bool = False) -> dict[str, Any]:
        if isinstance(track, dict):
            raw_obj = track.get("raw") if isinstance(track.get("raw"), dict) else dict(track)
            payload: dict[str, Any] = {
                "track": raw_obj,
                "appendToQueue": bool(append_to_queue),
            }
            tid = str(track.get("id") or raw_obj.get("id") or "").strip()
            if tid:
                payload["id"] = tid
        else:
            val = str(track or "").strip()
            if not val:
                return {"ok": False, "error": "播放曲目不能为空", "status_code": 0}
            payload = {"id": val, "keyword": val, "appendToQueue": bool(append_to_queue)}
        return self._request("POST", "/stage/player/play", payload)

    def control(self, action: str, *, value: Any = None) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        if act not in _VALID_CONTROL_ACTIONS:
            return {"ok": False, "action": act, "error": f"不支持的播放控制指令: {act}", "status_code": 0}
        payload: dict[str, Any] = {"action": act}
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


def parse_folia_admin_command(text: str) -> dict[str, Any] | None:
    """解析聊天内 `/folia 绑定|测试|状态|解绑` 指令，返回结构化动作与脱敏用户展示文本。"""
    stripped = str(text or "").strip()
    m = _FOLIA_CMD_RE.match(stripped)
    if not m:
        return None

    rest = (m.group(1) or "").strip()
    if not rest:
        return None
    # 兼容 `/folia 绑定<Token>`、`/folia 绑定:<Token>`、`/folia 绑定 <Token>`（无论是否忘敲空格或换行）
    bind_prefix = re.match(r"^(?:绑定|bind)(?:[\s\u3000:：]+|(?=https?://|[^\s\u3000]))(.*)$", rest, re.IGNORECASE | re.DOTALL)
    if bind_prefix:
        tail = (bind_prefix.group(1) or "").strip()
        args = [p for p in re.split(r"[\s\u3000]+", tail) if p] if tail else []
        base_url = ""
        token = ""
        if len(args) >= 2 and re.match(r"^https?://", args[0], re.IGNORECASE):
            base_url = args[0].rstrip("/")
            token = args[1]
            safe_text = f"/folia 绑定 {base_url} ***"
        elif len(args) >= 1:
            token = args[0]
            safe_text = "/folia 绑定 ***"
        else:
            safe_text = "/folia 绑定"
        return {
            "action": "bind",
            "base_url": base_url,
            "token": token,
            "safe_user_text": safe_text,
        }

    parts = [p for p in re.split(r"[\s\u3000]+", rest) if p]
    if not parts:
        return None

    sub = parts[0].lower()

    if sub in ("测试", "状态", "test", "status"):
        return {"action": "status", "safe_user_text": stripped}

    if sub in ("解绑", "清除", "unbind", "clear"):
        return {"action": "unbind", "safe_user_text": stripped}

    return None


def _build_client(cfg: dict[str, Any], client_factory: Callable[[dict[str, Any]], Any] | None) -> Any:
    if client_factory is not None:
        return client_factory(cfg)
    return FoliaStageClient(
        cfg.get("base_url") or DEFAULT_FOLIA_BASE_URL,
        cfg.get("token") or "",
        exe_path=cfg.get("exe_path") or "",
    )


def handle_folia_admin_command(
    app_dir: str,
    text: str,
    *,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """执行 `/folia` 管理指令，返回 `{handled, ok, action, safe_user_text, reply}`。"""
    cmd = parse_folia_admin_command(text)
    if not cmd:
        return {"handled": False, "ok": False, "action": "", "safe_user_text": str(text or ""), "reply": ""}

    action = cmd["action"]
    safe_user_text = cmd["safe_user_text"]

    if action == "bind":
        token = str(cmd.get("token") or "").strip()
        base_url = str(cmd.get("base_url") or "").strip()
        if not token:
            return {
                "handled": True,
                "ok": False,
                "action": "bind",
                "safe_user_text": safe_user_text,
                "reply": "格式不对哦，发 `/folia 绑定 <Token>` 或 `/folia 绑定 http://127.0.0.1:32107 <Token>` 就行。",
            }
        if base_url and not is_allowed_base_url(base_url):
            return {
                "handled": True,
                "ok": False,
                "action": "bind",
                "safe_user_text": safe_user_text,
                "reply": "为了安全，Folia 地址只允许本机回环或局域网地址哦。",
            }
        patch: dict[str, Any] = {"token": token, "enabled": True}
        if base_url:
            patch["base_url"] = base_url
        saved = save_folia_config(app_dir, patch)
        health_res = _build_client(saved, client_factory).health()
        masked = mask_token(token)
        if health_res.get("ok"):
            reply = f"Folia Token 已保存（{masked}），接口已连通，以后直接让我放歌就行。"
        else:
            reply = f"Folia Token 已保存（{masked}），现在还没连上 Folia，记得在 Folia 设置里打开 Stage API 哦。"
        return {
            "handled": True,
            "ok": bool(health_res.get("ok")),
            "action": "bind",
            "safe_user_text": safe_user_text,
            "reply": reply,
            "health": health_res,
        }

    if action == "status":
        cfg = load_folia_config(app_dir)
        client = _build_client(cfg, client_factory)
        health_res = client.health()
        tok_desc = f"已绑定（{mask_token(cfg.get('token', ''))}）" if cfg.get("token") else "未绑定"
        if health_res.get("ok"):
            st = client.player_status()
            if st.get("ok") and st.get("title"):
                state_txt = "正在播放" if st.get("playing") else "已暂停"
                artist_part = f" - {st['artist']}" if st.get("artist") else ""
                track_line = f"{state_txt}：《{st['title']}》{artist_part}"
            else:
                track_line = "当前没有正在播放的曲目"
            reply = f"Folia Stage API 已连通（{cfg['base_url']}，Token {tok_desc}），{track_line}。"
        else:
            err = redact_token_in_text(str(health_res.get("error") or "无法连接"), cfg.get("token", ""))
            reply = f"还没连上 Folia（{cfg['base_url']}，Token {tok_desc}）：{err}。"
        return {
            "handled": True,
            "ok": bool(health_res.get("ok")),
            "action": "status",
            "safe_user_text": safe_user_text,
            "reply": reply,
            "health": health_res,
        }

    if action == "unbind":
        save_folia_config(app_dir, {"token": ""})
        return {
            "handled": True,
            "ok": True,
            "action": "unbind",
            "safe_user_text": safe_user_text,
            "reply": "已清除本地保存的 Folia Token，之后要用时再发 `/folia 绑定 <Token>` 就行。",
        }

    return {"handled": False, "ok": False, "action": "", "safe_user_text": safe_user_text, "reply": ""}
