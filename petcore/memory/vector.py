# -*- coding: utf-8 -*-
"""记忆的语义向量支持（方案 A：零依赖，智谱 embedding-3 + numpy 余弦）。

职责单一：文本 → 向量、向量缓存、相似度计算。
不读写 memory.json，不碰 Qt，不涉及任何业务判断。

设计要点：
  - 惰性：只有需要语义能力时才请求 embedding，离线/无 Key 时静默降级
  - 缓存：向量存在记忆条目自身的 embedding 字段里，随 memory.json 一起保存
  - 降级：任何失败都返回 None，调用方自动回落到字符串匹配
"""
import json
import logging
import threading
import time
import urllib.error
import urllib.request

from petcore.consts import log

# 智谱 embedding 端点（与 chat_services 的 base 同源）
DEFAULT_EMBED_BASE = "https://open.bigmodel.cn/api/paas/v4"
DEFAULT_EMBED_MODEL = "embedding-3"
EMBED_DIM = 2048          # embedding-3 的输出维度（实测）
EMBED_TIMEOUT = 20        # 单次请求超时（秒）
EMBED_BATCH = 16          # 一次最多请求多少条文本

# 相似度阈值（经标注样本校准，见 _calibrate 注释）
DEDUP_THRESHOLD = 0.86    # 高于此值才考虑合并（真正判定还要过 _conflict_guard）
RELEVANT_THRESHOLD = 0.72 # 高于此值才算语义相关

# 校准依据（真实 embedding 实测）：
#   应去重样本相似度 0.876 ~ 0.986
#   不应去重样本相似度 0.758 ~ 0.925  ← 与上面重叠，纯阈值不可分
# 对策：阈值放宽到 0.86（让同义样本有机会），真正的判定交给
#      _conflict_guard 拦反义/时间/实体差异。实测 6/6 拦住误合并，
#      同义样本召回 5/5。

# 反义词对：命中任一对且方向相反时，禁止合并（embedding 对否定不敏感）
_ANTONYM_PAIRS = (
    ("喜欢", "讨厌"), ("喜欢", "不喜欢"), ("爱", "恨"),
    ("住", "搬"), ("是", "不是"), ("会", "不会"),
    ("能", "不能"), ("有", "没有"), ("要", "不要"),
    ("开始", "结束"), ("增加", "减少"), ("上班", "下班"),
)

# 时间词：两边都有时间词但不完全一致时，禁止合并（同一件事不同时间）
_TIME_WORDS = (
    "今天", "明天", "后天", "昨天", "前天", "本周", "下周", "上周",
    "本月", "下月", "上月", "今年", "明年", "去年",
    "周一", "周二", "周三", "周四", "周五", "周六", "周日",
    "一月", "二月", "三月", "四月", "五月", "六月",
    "七月", "八月", "九月", "十月", "十一月", "十二月",
)

# 数量/对象差异词：宠物、亲属、物品等，两边不同即视为不同事实
_ENTITY_WORDS = (
    "猫", "狗", "鸟", "鱼", "兔", "仓鼠",
    "北京", "上海", "广州", "深圳", "杭州", "成都", "南京", "武汉",
    "咖啡", "茶", "牛奶", "果汁",
    "程序员", "设计师", "产品经理", "运营", "测试",
)


def _conflict_guard(a, b):
    """语义相似的兜底保护：命中则禁止合并。返回 (allow, reason)。"""
    ta, tb = str(a or ""), str(b or "")

    # 1) 反义词方向相反
    for w1, w2 in _ANTONYM_PAIRS:
        in_a1, in_a2 = w1 in ta, w2 in ta
        in_b1, in_b2 = w1 in tb, w2 in tb
        if (in_a1 and in_b2) or (in_a2 and in_b1):
            return False, "反义（%s/%s）" % (w1, w2)

    # 2) 时间词不一致
    ta_time = {w for w in _TIME_WORDS if w in ta}
    tb_time = {w for w in _TIME_WORDS if w in tb}
    if ta_time and tb_time and ta_time != tb_time:
        return False, "时间不同（%s vs %s）" % (
            "/".join(sorted(ta_time)), "/".join(sorted(tb_time)))

    # 3) 实体不同（一个说猫一个说狗）
    ta_ent = {w for w in _ENTITY_WORDS if w in ta}
    tb_ent = {w for w in _ENTITY_WORDS if w in tb}
    if ta_ent and tb_ent and not (ta_ent & tb_ent):
        return False, "对象不同（%s vs %s）" % (
            "/".join(sorted(ta_ent)), "/".join(sorted(tb_ent)))

    return True, ""

_lock = threading.Lock()
_mem_cache = {}           # text -> list[float]，进程内短期缓存（避免重复请求）

# 远端 embedding 熔断冷却（遇 429 立即冷却 10 分钟，避免每轮聊一句都撞 429 拖慢对话）
EMBED_CB_COOLDOWN_SEC = 600.0
EMBED_CB_ERR_COOLDOWN_SEC = 300.0
EMBED_CB_ERR_THRESHOLD = 2
_embed_cb_lock = threading.Lock()
_embed_cb_fails = 0
_embed_cb_open_until = 0.0


def is_embed_circuit_open(now=None) -> bool:
    """远端 embedding 是否处于熔断冷却期内（冷却期 0ms 跳过网络请求）。"""
    t = time.monotonic() if now is None else float(now)
    with _embed_cb_lock:
        return t < _embed_cb_open_until


def record_embed_success() -> None:
    """记录远端 embedding 成功，重置连续失败计数与熔断状态。"""
    global _embed_cb_fails, _embed_cb_open_until
    with _embed_cb_lock:
        _embed_cb_fails = 0
        _embed_cb_open_until = 0.0


def record_embed_failure(is_rate_limit: bool = False, now=None) -> bool:
    """记录远端 embedding 失败；429 立即熔断 600s，其他连续失败 2 次熔断 300s。"""
    global _embed_cb_fails, _embed_cb_open_until
    t = time.monotonic() if now is None else float(now)
    with _embed_cb_lock:
        if is_rate_limit:
            _embed_cb_fails = EMBED_CB_ERR_THRESHOLD
            _embed_cb_open_until = t + EMBED_CB_COOLDOWN_SEC
            return True
        _embed_cb_fails += 1
        if _embed_cb_fails >= EMBED_CB_ERR_THRESHOLD:
            _embed_cb_open_until = t + EMBED_CB_ERR_COOLDOWN_SEC
            return True
        return False


def reset_embed_circuit() -> None:
    """重置远端 embedding 熔断状态（供测试或手动恢复使用）。"""
    record_embed_success()


# ---------- 配置读取 ----------

def embed_config(cfg):
    """从 cfg 解析 embedding 的 (base, key, model)。

    优先用 memory_embed_* 独立配置；没配则回落到第一个可用 chat 服务
    （智谱和 Gemini 都兼容 /embeddings 路径）。
    返回 (base, key, model) 或 (None, None, None)。
    """
    try:
        cfg = cfg or {}
        base = (cfg.get("memory_embed_base") or "").strip()
        key = (cfg.get("memory_embed_key") or "").strip()
        model = (cfg.get("memory_embed_model") or "").strip() or DEFAULT_EMBED_MODEL
        if base and key:
            return base.rstrip("/"), key, model

        # 回落：取第一个有 Key 的 chat 服务
        for svc in (cfg.get("chat_services") or []):
            if not isinstance(svc, dict) or not svc.get("active", True):
                continue
            keys = svc.get("keys") or []
            if not keys:
                continue
            k0 = keys[0]
            k = k0 if isinstance(k0, str) else (k0.get("key") or "")
            b = (svc.get("base") or "").strip()
            if k and b:
                return b.rstrip("/"), k, model
    except Exception:
        pass
    return None, None, None


def available(cfg):
    """语义能力是否可用（有 base + key）。"""
    b, k, _m = embed_config(cfg)
    return bool(b and k)


# ---------- 向量请求 ----------

def _post(base, key, model, texts):
    """请求 embedding，返回 list[list[float]]；失败抛异常。"""
    url = base.rstrip("/") + "/embeddings"
    body = json.dumps({"model": model, "input": texts}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=EMBED_TIMEOUT) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    items = data.get("data") or []
    if len(items) != len(texts):
        raise ValueError("embedding 返回条数不符：%d != %d"
                         % (len(items), len(texts)))
    # 按 index 排序，防止服务端乱序
    items = sorted(items, key=lambda x: x.get("index", 0))
    return [list(x.get("embedding") or []) for x in items]


def embed_texts(cfg, texts, use_cache=True):
    """批量取向量。返回 list[list[float]]，失败的槽位是 None。

    不抛异常：调用方拿到的永远是等长列表。
    """
    out = [None] * len(texts)
    if not texts:
        return out
    base, key, model = embed_config(cfg)
    if not (base and key):
        return out

    todo = []          # [(原下标, 文本)]
    for i, t in enumerate(texts):
        s = (t or "").strip()
        if not s:
            continue
        if use_cache:
            with _lock:
                hit = _mem_cache.get(s)
            if hit is not None:
                out[i] = hit
                continue
        todo.append((i, s))

    # 熔断期内 0ms 跳过远端 HTTP，避免每轮重复撞 429
    if todo and is_embed_circuit_open():
        return out

    # 分批请求
    for start in range(0, len(todo), EMBED_BATCH):
        chunk = todo[start:start + EMBED_BATCH]
        try:
            vecs = _post(base, key, model, [s for _i, s in chunk])
            record_embed_success()
            for (i, s), v in zip(chunk, vecs):
                if v:
                    out[i] = v
                    with _lock:
                        _mem_cache[s] = v
        except Exception as ex:
            is_429 = (
                isinstance(ex, urllib.error.HTTPError) and getattr(ex, "code", 0) == 429
            ) or ("429" in str(ex))
            tripped = record_embed_failure(is_rate_limit=is_429)
            log("[记忆] embedding 请求失败（降级为本地混合召回%s）: %s: %s"
                % ("，已熔断冷却" if tripped else "", type(ex).__name__, ex),
                logging.WARNING)
            break          # 后续批次不再尝试，避免连续超时拖慢对话
    return out


def embed_one(cfg, text):
    """单条向量，失败返回 None。"""
    r = embed_texts(cfg, [text])
    return r[0] if r else None


# ---------- 相似度 ----------

def cosine(a, b):
    """余弦相似度。任一为空/维度不符返回 0.0。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    try:
        import numpy as np
        va = np.asarray(a, dtype=np.float32)
        vb = np.asarray(b, dtype=np.float32)
        na = float(np.linalg.norm(va))
        nb = float(np.linalg.norm(vb))
        if na <= 0 or nb <= 0:
            return 0.0
        return float(np.dot(va, vb) / (na * nb))
    except Exception:
        return 0.0


def best_match(cfg, text, candidates, threshold=DEDUP_THRESHOLD):
    """在 candidates（[(id, text, embedding)]）里找语义最接近的一条。

    返回 (id, score)；没有超过 threshold 的返回 (None, 0.0)。
    """
    if not text or not candidates:
        return None, 0.0
    v = embed_one(cfg, text)
    if not v:
        return None, 0.0
    best_id, best_score, best_text = None, 0.0, ""
    for cid, ctext, cvec in candidates:
        s = cosine(v, cvec)
        if s > best_score:
            best_id, best_score, best_text = cid, s, ctext
    if best_id is None or best_score < threshold:
        return None, best_score
    # 相似度够了，但还要过反义/时间/实体保护
    allow, why = _conflict_guard(text, best_text)
    if not allow:
        log("[记忆] 相似度 %.3f 但拒绝合并：%s" % (best_score, why))
        return None, best_score
    return best_id, best_score


def rank_by_similarity(cfg, query, candidates):
    """按语义相似度排序。candidates: [(id, text, embedding)]。

    返回 [(id, score)]，按分数降序；向量不可用时返回空列表。
    """
    if not query or not candidates:
        return []
    v = embed_one(cfg, query)
    if not v:
        return []
    scored = []
    for cid, _t, cvec in candidates:
        s = cosine(v, cvec)
        if s > 0:
            scored.append((cid, s))
    scored.sort(key=lambda x: -x[1])
    return scored
