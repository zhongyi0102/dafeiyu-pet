# -*- coding: utf-8 -*-
"""llm_services.py — 通用的多服务多 Key 管理（聊天 + 视觉共用）

为什么需要这一层
----------------
聊天和视觉用的是同一类东西：base_url + key + model。
原来两处各有一套平铺字段：
  聊天：ds_base_url / ds_api_key / ds_model
  视觉：vision_base / vision_key / vision_model

用户有多个中转站时，两边都要手动换，非常麻烦。

设计来源（照抄成熟实现）
------------------------
- API Key Manager（MIT）：同一供应商可挂多个 Key（标签 + 掩码 + 主 Key）
- llm-key-pool（MIT）：429 自动轮换 Key
- OpenRouter / LiteLLM：服务与模型的能力元数据

本模块只做**数据与解析**，不碰 Qt、不发网络、不读写文件。

配置结构（聊天与视觉各一套，互相独立）
--------------------------------------
cfg["chat_services"]   = [service, ...]    # 聊天用
cfg["chat_active_service"] = "svc-1"
cfg["chat_active_model"]   = "deepseek-chat"

cfg["vision_services"] = [service, ...]    # 视觉用（沿用旧键名，向后兼容）
cfg["vision_active_service"] = "svc-a"

service = {
  "id": "svc-1",
  "label": "A 中转站",
  "base": "https://api-119.supxh.xin",
  "api_format": "openai",          # openai / anthropic / gemini
  "keys": [
    {"key": "sk-xxx", "label": "主号", "primary": True},
    {"key": "sk-yyy", "label": "备用"}
  ],
  "models": ["claude-sonnet-4-5"],  # 勾选保留的
  "active": True
}

两套用途的差别只在「配置键前缀」和「旧字段名」，所以用 Scope 参数区分。
"""

import logging
import re

_log = logging.getLogger(__name__)

API_FORMATS = ("openai", "anthropic", "gemini")


class Scope:
    """一套配置的作用域（决定读哪组配置键、旧字段怎么迁移）。"""

    def __init__(self, services_key, active_key, active_model_key,
                 legacy_base, legacy_key, legacy_model, default_label):
        self.services_key = services_key
        self.active_key = active_key
        self.active_model_key = active_model_key
        self.legacy_base = legacy_base
        self.legacy_key = legacy_key
        self.legacy_model = legacy_model
        self.default_label = default_label


# 聊天侧：旧字段 ds_base_url / ds_api_key / ds_model（顶层，不在 look_screen 里）
CHAT = Scope(
    services_key="chat_services",
    active_key="chat_active_service",
    active_model_key="chat_active_model",
    legacy_base="ds_base_url",
    legacy_key="ds_api_key",
    legacy_model="ds_model",
    default_label="默认聊天服务",
)

# 视觉侧：旧字段在 look_screen 子对象里
VISION = Scope(
    services_key="vision_services",
    active_key="vision_active_service",
    active_model_key="vision_active_model",
    legacy_base="vision_base",
    legacy_key="vision_key",
    legacy_model="vision_model",
    default_label="默认视觉服务",
)


# ── 基础工具 ────────────────────────────────────────────────────────

def _as_str(v, default=""):
    try:
        return str(v or "").strip()
    except Exception:
        return default


def _as_list(v):
    return list(v) if isinstance(v, (list, tuple)) else []


def _legacy_dict(cfg, scope):
    """取旧字段所在的字典。

    聊天的旧字段在 cfg 顶层；视觉的在 cfg["look_screen"]。
    """
    if scope is VISION:
        return (cfg or {}).get("look_screen") or {}
    return cfg or {}


# ── 规范化 ──────────────────────────────────────────────────────────

def normalize_key(raw):
    """规范化单个 Key。返回 dict 或 None。"""
    if isinstance(raw, str):
        k = _as_str(raw)
        return {"key": k, "label": "", "primary": False} if k else None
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
    """规范化单个服务。返回 dict 或 None。"""
    if not isinstance(raw, dict):
        return None
    base = _as_str(raw.get("base")).rstrip("/")
    if not base:
        return None

    keys = [nk for nk in (normalize_key(k) for k in _as_list(raw.get("keys"))) if nk]
    if not keys:
        return None

    # 恰好一个 primary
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
    """规范化服务列表，id 去重。"""
    out = []
    seen = set()
    for i, item in enumerate(_as_list(raw)):
        s = normalize_service(item, i)
        if not s:
            continue
        base_id = s["id"]
        n = 1
        while s["id"] in seen:
            n += 1
            s["id"] = "%s-%d" % (base_id, n)
        seen.add(s["id"])
        out.append(s)
    return out


# ── 旧配置迁移 ──────────────────────────────────────────────────────

def migrate_from_legacy(cfg, scope):
    """旧平铺配置 → 服务列表。返回 (services, active_id)。

    只在「没有服务」且「旧字段有值」时迁移，绝不覆盖已有服务。
    """
    services = normalize_services((cfg or {}).get(scope.services_key))
    if services:
        return services, _as_str((cfg or {}).get(scope.active_key))

    d = _legacy_dict(cfg, scope)
    base = _as_str(d.get(scope.legacy_base)).rstrip("/")
    key = _as_str(d.get(scope.legacy_key))
    model = _as_str(d.get(scope.legacy_model))
    if not base or not key:
        return [], ""

    svc = normalize_service({
        "id": "svc-legacy",
        "label": scope.default_label,
        "base": base,
        "api_format": guess_api_format(base),
        "keys": [{"key": key, "label": "默认", "primary": True}],
        "models": [model] if model else [],
        "active": True,
    })
    if not svc:
        return [], ""
    return [svc], svc["id"]


# ── 地址工具 ────────────────────────────────────────────────────────

def guess_api_format(base):
    b = _as_str(base).lower()
    if "anthropic" in b:
        return "anthropic"
    if "generativelanguage" in b or "gemini" in b:
        return "gemini"
    return "openai"


def strip_endpoint(base):
    """剥掉用户误填的端点路径，只保留到版本段。

    用户经常把完整端点整条粘进来：
      https://chuan.sylu.cc/v1/chat/completions
    而代码后面会自己拼 /chat/completions，不剥就会变成
      .../v1/chat/completions/v1/chat/completions   ← HTTP 404

    剥掉的已知后缀（从长到短匹配）：
      /chat/completions  /completions  /messages  /responses
      /embeddings  /models
    """
    b = _as_str(base).rstrip("/")
    if not b:
        return b
    for suf in ("/chat/completions", "/completions", "/messages",
                "/responses", "/embeddings", "/models"):
        if b.lower().endswith(suf):
            b = b[: -len(suf)].rstrip("/")
            break
    return b


def ensure_v1(base, api_format="openai"):
    """把 base 规范化成「到版本段为止」的地址。

    处理常见填法：
      https://x.com                        → https://x.com/v1
      https://x.com/v1                     → 不变
      https://x.com/v1/chat/completions    → https://x.com/v1（先剥端点再判）
      https://open.bigmodel.cn/api/paas/v4 → 不变（/v4 已是版本段）
      .../v1beta/openai                    → 不变（Gemini 兼容层）
    anthropic / gemini 格式不补 /v1。
    """
    b = strip_endpoint(base)
    if not b or api_format != "openai":
        return b
    low = b.lower()
    # 已带版本段的不补：/v1 /v2 /v3 /v4 /v5、/v1beta、/openai、/api
    if re.search(r"/v\d+[a-z]*$", low):
        return b
    for seg in ("/openai", "/api"):
        if low.endswith(seg):
            return b
    return b + "/v1"


# ── 查询 ────────────────────────────────────────────────────────────

def get_service(services, sid):
    for s in _as_list(services):
        if isinstance(s, dict) and s.get("id") == sid:
            return s
    return None


def active_service(services, active_id=""):
    """取当前服务：精确 id → 第一个 active → 第一个。"""
    services = _as_list(services)
    s = get_service(services, active_id)
    if s:
        return s
    for x in services:
        if isinstance(x, dict) and x.get("active", True):
            return x
    return services[0] if services else None


def primary_key(service):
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
    """主 Key 优先的所有 Key（供 429 轮换）。"""
    if not isinstance(service, dict):
        return []
    keys = [k for k in _as_list(service.get("keys")) if isinstance(k, dict)]
    prim = [k for k in keys if k.get("primary")]
    rest = [k for k in keys if not k.get("primary")]
    return [_as_str(k.get("key")) for k in (prim + rest) if _as_str(k.get("key"))]


def mask_key(key, keep_head=8, keep_tail=4):
    k = _as_str(key)
    if not k:
        return ""
    if len(k) <= keep_head + keep_tail + 3:
        return "***"
    return k[:keep_head] + "***" + k[-keep_tail:]


# ── 增删改 ──────────────────────────────────────────────────────────

def add_service(services, label, base, key, api_format=""):
    """新增服务。返回 (新列表, 新 id)。"""
    cur = normalize_services(services)
    fmt = _as_str(api_format).lower()
    if fmt not in API_FORMATS:
        fmt = guess_api_format(base)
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
    return [s for s in normalize_services(services) if s.get("id") != sid]


def set_primary_key(service, key_value):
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
        service["models"] = [x for x in models if x != m]
        return service, False
    models.append(m)
    service["models"] = models
    return service, True


def summarize(services, active_id=""):
    services = _as_list(services)
    if not services:
        return "未配置服务"
    s = active_service(services, active_id)
    if not s:
        return "未配置服务"
    return "%s · %d 个 Key · %d 个模型（共 %d 个服务）" % (
        s.get("label") or s.get("id"),
        len(_as_list(s.get("keys"))),
        len(_as_list(s.get("models"))),
        len(services))


# ── 解析：给调用方用的一站式接口 ────────────────────────────────────

def resolve(cfg, scope, model=None):
    """解析出当前该用的 (base, key, model)。

    这是给「33 处平铺读取」用的兼容层：
    有服务列表时从服务解析；没有时回落旧字段。
    任何异常都回落到旧字段，绝不让调用方崩。

    model 参数：显式指定的模型优先（调用方传了就用它）。
    """
    try:
        services = normalize_services((cfg or {}).get(scope.services_key))
        if services:
            sid = _as_str((cfg or {}).get(scope.active_key))
            svc = active_service(services, sid)
            if svc:
                base = ensure_v1(svc.get("base"), svc.get("api_format"))
                key = primary_key(svc)
                if not model:
                    model = _as_str((cfg or {}).get(scope.active_model_key))
                if not model:
                    ms = _as_list(svc.get("models"))
                    model = _as_str(ms[0]) if ms else ""
                if base and key:
                    return base, key, model
    except Exception as ex:
        _log.debug("[LLM服务] 解析失败，回落旧字段: %s: %s", type(ex).__name__, ex)

    # 回落旧字段
    d = _legacy_dict(cfg, scope)
    return (_as_str(d.get(scope.legacy_base)).rstrip("/"),
            _as_str(d.get(scope.legacy_key)),
            model or _as_str(d.get(scope.legacy_model)))


def resolve_keys(cfg, scope):
    """当前服务的所有 Key（主 Key 优先），供 429 轮换。

    没有服务列表时返回单元素列表（旧 Key），空配置返回空列表。
    """
    try:
        services = normalize_services((cfg or {}).get(scope.services_key))
        if services:
            svc = active_service(services, _as_str((cfg or {}).get(scope.active_key)))
            ks = all_keys(svc) if svc else []
            if ks:
                return ks
    except Exception:
        pass
    d = _legacy_dict(cfg, scope)
    k = _as_str(d.get(scope.legacy_key))
    return [k] if k else []
