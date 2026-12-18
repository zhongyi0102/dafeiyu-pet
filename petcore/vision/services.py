# -*- coding: utf-8 -*-
"""vision_services.py — 多服务多 Key 的数据模型

解决的问题
----------
现在只有单一 `vision_base` / `vision_key` / `vision_model`，换服务要手动重填。
用户有多个中转站（A、B、Magpie 网关…），每次切换都要复制粘贴。

设计来源（照抄成熟实现）
------------------------
- API Key Manager（MIT, Electron）：
  同一供应商可挂多个 Key（标签 + 掩码 + 主 Key 标记），
  按 API 格式推导端点，勾选保留模型。
- llm-key-pool（MIT）：
  429 自动轮换 Key，热重载配置。

数据模型
--------
cfg["vision_services"] = [
  {
    "id": "svc-a",                    # 稳定标识，改显示名不动它
    "label": "A 中转站",               # 设置页显示名
    "base": "https://api-119.supxh.xin",
    "api_format": "openai",           # openai / anthropic / gemini
    "keys": [
      {"key": "sk-xxx", "label": "主号", "primary": True},
      {"key": "sk-yyy", "label": "备用"}
    ],
    "models": ["claude-sonnet-4-5"],  # 勾选保留的模型
    "active": True                    # 当前是否启用
  }
]

cfg["vision_active_service"] = "svc-a"   # 当前用哪个服务
cfg["vision_active_model"] = "claude-sonnet-4-5"

向后兼容
--------
旧配置（vision_base / vision_key / vision_model 三个平铺字段）在
`migrate_from_legacy()` 里自动转成单服务结构，用户无感升级。

纯逻辑模块：不依赖 Qt、不发网络、不读写文件。
"""

import logging

_log = logging.getLogger(__name__)

# 支持的 API 格式
API_FORMATS = ("openai", "anthropic", "gemini")

# 常见格式的默认端点后缀（用于智能补全 base）
_FORMAT_SUFFIX = {
    "openai": "/v1",
    "anthropic": "",       # Anthropic 原生就是 https://api.anthropic.com
    "gemini": "",          # Gemini 走 generateContent，不用 /v1
}


def _as_str(v, default=""):
    try:
        return str(v or "").strip()
    except Exception:
        return default


def _as_list(v):
    if isinstance(v, (list, tuple)):
        return list(v)
    return []


def normalize_key(raw):
    """规范化单个 Key。返回 dict 或 None（无效时）。"""
    if isinstance(raw, str):
        k = _as_str(raw)
        if not k:
            return None
        return {"key": k, "label": "", "primary": False}
    if not isinstance(raw, dict):
        return None
    k = _as_str(raw.get("key"))
    if not k:
        return None
    return {
        "key": k,
        "label": _as_str(raw.get("label")),
        "primary": bool(raw.get("primary")),
    }


def normalize_service(raw, index=0):
    """规范化单个服务。返回 dict 或 None（无效时）。

    规则：
    - 必须有 base 和至少一个有效 key
    - 恰好一个 key 会被标为 primary（多个 primary 时保留第一个）
    - api_format 非法时回落 openai
    - base 末尾斜杠去掉
    """
    if not isinstance(raw, dict):
        return None
    base = _as_str(raw.get("base")).rstrip("/")
    if not base:
        return None

    keys = []
    for k in _as_list(raw.get("keys")):
        nk = normalize_key(k)
        if nk:
            keys.append(nk)
    if not keys:
        return None

    # 保证恰好一个 primary
    primaries = [i for i, k in enumerate(keys) if k["primary"]]
    if len(primaries) > 1:
        for i in primaries[1:]:
            keys[i]["primary"] = False
    elif not primaries:
        keys[0]["primary"] = True

    fmt = _as_str(raw.get("api_format")).lower()
    if fmt not in API_FORMATS:
        fmt = "openai"

    sid = _as_str(raw.get("id")) or ("svc-%d" % (index + 1))
    label = _as_str(raw.get("label")) or sid

    models = []
    for m in _as_list(raw.get("models")):
        s = _as_str(m)
        if s and s not in models:
            models.append(s)

    return {
        "id": sid,
        "label": label,
        "base": base,
        "api_format": fmt,
        "keys": keys,
        "models": models,
        "active": bool(raw.get("active", True)),
    }


def normalize_services(raw):
    """规范化服务列表。去重 id、剔除无效项。"""
    out = []
    seen = set()
    for i, item in enumerate(_as_list(raw)):
        s = normalize_service(item, i)
        if not s:
            continue
        # id 去重
        base_id = s["id"]
        n = 1
        while s["id"] in seen:
            n += 1
            s["id"] = "%s-%d" % (base_id, n)
        seen.add(s["id"])
        out.append(s)
    return out


def migrate_from_legacy(cfg):
    """把旧的平铺配置转成服务列表。返回 (services, active_id)。

    旧结构：
      look_screen.vision_base / vision_key / vision_model

    只在「没有任何服务」且「旧字段有值」时才迁移，
    避免覆盖用户已有的服务列表。
    """
    services = normalize_services((cfg or {}).get("vision_services"))
    if services:
        return services, _as_str((cfg or {}).get("vision_active_service"))

    ls = (cfg or {}).get("look_screen") or {}
    base = _as_str(ls.get("vision_base")).rstrip("/")
    key = _as_str(ls.get("vision_key"))
    model = _as_str(ls.get("vision_model"))
    if not base or not key:
        return [], ""

    svc = normalize_service({
        "id": "svc-legacy",
        "label": "默认服务",
        "base": base,
        "api_format": "openai",
        "keys": [{"key": key, "label": "默认", "primary": True}],
        "models": [model] if model else [],
        "active": True,
    })
    if not svc:
        return [], ""
    return [svc], svc["id"]


def guess_api_format(base):
    """从 base 猜 API 格式（给新加服务时用）。"""
    b = _as_str(base).lower()
    if "anthropic" in b:
        return "anthropic"
    if "generativelanguage" in b or "gemini" in b:
        return "gemini"
    return "openai"


def ensure_v1(base, api_format="openai"):
    """智能补全 /v1（成熟实现的做法：兼容带不带都行）。

    - openai 格式：末尾没有 /v1 且没有其它版本段时补 /v1
    - 已经含 /v1 / /v2 / /openai 等段时不补
    - anthropic / gemini 不补
    """
    b = _as_str(base).rstrip("/")
    if not b:
        return b
    if api_format != "openai":
        return b
    low = b.lower()
    for seg in ("/v1", "/v2", "/v3", "/openai", "/api"):
        if low.endswith(seg):
            return b
    return b + "/v1"


def get_service(services, sid):
    """按 id 取服务。找不到返回 None。"""
    for s in _as_list(services):
        if isinstance(s, dict) and s.get("id") == sid:
            return s
    return None


def active_service(services, active_id=""):
    """取当前启用的服务。

    优先按 active_id 精确匹配；找不到就用第一个 active=True 的；
    再找不到就用第一个。
    """
    services = _as_list(services)
    s = get_service(services, active_id)
    if s:
        return s
    for x in services:
        if isinstance(x, dict) and x.get("active", True):
            return x
    return services[0] if services else None


def primary_key(service):
    """取服务的主 Key。没有 primary 时取第一个。"""
    if not isinstance(service, dict):
        return ""
    keys = [k for k in _as_list(service.get("keys")) if isinstance(k, dict)]
    if not keys:
        return ""
    for k in keys:
        if k.get("primary"):
            return _as_str(k.get("key"))
    return _as_str(keys[0].get("key"))


def all_keys(service):
    """按「主 Key 优先」返回所有 Key 字符串（供 429 轮换用）。"""
    if not isinstance(service, dict):
        return []
    keys = [k for k in _as_list(service.get("keys")) if isinstance(k, dict)]
    prim = [k for k in keys if k.get("primary")]
    rest = [k for k in keys if not k.get("primary")]
    return [_as_str(k.get("key")) for k in (prim + rest) if _as_str(k.get("key"))]


def mask_key(key, keep_head=8, keep_tail=4):
    """掩码显示 Key（成熟实现的通用做法）。"""
    k = _as_str(key)
    if not k:
        return ""
    if len(k) <= keep_head + keep_tail + 3:
        return "***"
    return k[:keep_head] + "***" + k[-keep_tail:]


def add_service(services, label, base, key, api_format=""):
    """新增一个服务。返回 (新列表, 新服务 id)。"""
    cur = normalize_services(services)
    fmt = _as_str(api_format).lower()
    if fmt not in API_FORMATS:
        fmt = guess_api_format(base)
    # 生成不重复 id
    n = len(cur) + 1
    sid = "svc-%d" % n
    existing = {s["id"] for s in cur}
    while sid in existing:
        n += 1
        sid = "svc-%d" % n
    svc = normalize_service({
        "id": sid,
        "label": _as_str(label) or ("服务 %d" % n),
        "base": base,
        "api_format": fmt,
        "keys": [{"key": key, "label": "默认", "primary": True}],
        "models": [],
        "active": True,
    })
    if not svc:
        return cur, ""
    cur.append(svc)
    return cur, sid


def remove_service(services, sid):
    """删除服务。返回新列表。"""
    return [s for s in normalize_services(services) if s.get("id") != sid]


def set_primary_key(service, key_value):
    """把指定 Key 设为主 Key。原地修改并返回。"""
    if not isinstance(service, dict):
        return service
    target = _as_str(key_value)
    for k in _as_list(service.get("keys")):
        if isinstance(k, dict):
            k["primary"] = (_as_str(k.get("key")) == target)
    return service


def toggle_model(service, model):
    """勾选/取消勾选模型。返回 (service, 是否已勾选)。"""
    if not isinstance(service, dict):
        return service, False
    m = _as_str(model)
    if not m:
        return service, False
    models = _as_list(service.get("models"))
    if m in models:
        models = [x for x in models if x != m]
        added = False
    else:
        models.append(m)
        added = True
    service["models"] = models
    return service, added


def summarize(services, active_id=""):
    """一行摘要，给设置页顶部显示。"""
    services = _as_list(services)
    if not services:
        return "未配置视觉服务"
    s = active_service(services, active_id)
    if not s:
        return "未配置视觉服务"
    nk = len(_as_list(s.get("keys")))
    nm = len(_as_list(s.get("models")))
    return "%s · %d 个 Key · %d 个模型（共 %d 个服务）" % (
        s.get("label") or s.get("id"), nk, nm, len(services))
