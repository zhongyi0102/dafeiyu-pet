# -*- coding: utf-8 -*-
"""看看屏幕 —— 视觉 Key 自动识别。

流程（全部在后台线程跑，不阻塞界面）：
  1. 按 Key 前缀匹配服务商；分不出来就依次试候选地址的 GET {base}/models
  2. 拿到该 Key 能访问的全部模型
  3. 剔除明显不是对话的（embed/rerank/tts/whisper...）
  4. 名字带 vision/vl/4v/omni/gemini/claude/qwen 的排前面
  5. 真实验证：发一张 32×32 PNG + 文字 "ok"，返回 200 才算可用
  6. 验证通过一个就立刻回调（边验证边出现）

本模块只依赖标准库 + requests + Pillow，不依赖 UI。
"""
import re
import logging
import io
import threading

import requests

from petcore import http_client

# 32×32 纯色 PNG（代码生成，不读磁盘）
_TEST_PNG_CACHE = {}


def make_test_png(size=32):
    """生成一张 32×32 PNG 的**原始字节**（base64 data URL 用），带缓存。

    注意：返回 bytes，不是 data URL。转 data URL 请走
    `image_b64.to_data_url(make_test_png())`，MIME 由字节头嗅探。
    """
    key = int(size)
    if key in _TEST_PNG_CACHE:
        return _TEST_PNG_CACHE[key]
    from PIL import Image
    im = Image.new("RGB", (key, key), (200, 40, 60))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    data = buf.getvalue()
    _TEST_PNG_CACHE[key] = data
    return data



def guess_base_by_prefix(key):
    """按 Key 格式/前缀猜服务商地址；猜不出返回 None。

    优先精确格式（如智谱的 32位hex.16~48位），再退回字符串前缀。
    """
    from petcore.consts import VISION_KEY_PREFIXES, VISION_KEY_PATTERNS
    k = (key or "").strip()
    if not k:
        return None
    # 1) 精确格式（正则）
    for pat, base in VISION_KEY_PATTERNS:
        try:
            if pat.match(k):
                return base
        except Exception:
            continue
    # 2) 普通字符串前缀
    for prefix, base in VISION_KEY_PREFIXES:
        if k.startswith(prefix):
            return base
    return None

def list_models(base, key, timeout=None):
    """GET {base}/models。返回 (ok, [模型名], 错误说明)。"""
    from petcore.consts import VISION_LIST_TIMEOUT, vision_join
    if timeout is None:
        timeout = VISION_LIST_TIMEOUT
    url = vision_join(base, "models")
    try:
        r = http_client.get_json(url, key=key, timeout=timeout)
    except Exception as ex:
        return False, [], "连不上 %s（%s）" % (url, str(ex)[:60])
    if r.status_code == 401:
        return False, [], "Key 无效（401）"
    if r.status_code != 200:
        return False, [], "HTTP %s" % r.status_code
    try:
        data = r.json()
    except Exception:
        return False, [], "返回不是 JSON"
    items = data.get("data")
    if not isinstance(items, list):
        # 有些服务商直接返回 {"models": [...]}
        items = data.get("models") if isinstance(data.get("models"), list) else []
    names = []
    for it in items:
        if isinstance(it, dict):
            n = it.get("id") or it.get("name")
            if n:
                names.append(str(n))
        elif isinstance(it, str):
            names.append(it)
    return True, names, ""


def list_model_details(base, key, timeout=None):
    """GET {base}/models，保留完整元数据。

    返回 (ok, [dict], 错误说明)。每个 dict 至少有 id，可能还有：
      modalities.input   ["text","image","video","pdf"]  ← 能看图的依据
      reasoning          bool
      reasoning_levels   ["low","high","max"]
      context_length     int
      pricing            {prompt, completion, ...}

    与 list_models 的区别：那个只返回名字（保持向后兼容，不改它）。
    """
    from petcore.consts import VISION_LIST_TIMEOUT, vision_join
    if timeout is None:
        timeout = VISION_LIST_TIMEOUT
    url = vision_join(base, "models")
    try:
        r = http_client.get_json(url, key=key, timeout=timeout)
    except Exception as ex:
        return False, [], "连不上 %s（%s）" % (url, str(ex)[:60])
    if r.status_code == 401:
        return False, [], "Key 无效（401）"
    if r.status_code != 200:
        return False, [], "HTTP %s" % r.status_code
    try:
        data = r.json()
    except Exception:
        return False, [], "返回不是 JSON"
    items = data.get("data")
    if not isinstance(items, list):
        items = data.get("models") if isinstance(data.get("models"), list) else []
    out = []
    for it in items:
        if isinstance(it, dict):
            mid = it.get("id") or it.get("name")
            if mid:
                d = dict(it)
                d["id"] = str(mid)
                out.append(d)
        elif isinstance(it, str):
            out.append({"id": it})
    return True, out, ""


# 模型名含这些词的，大概率能看图（按 low 匹配，不区分大小写）。
# 只在 /models 不返回 modalities 时作为二级回退使用。
VISION_NAME_HINTS = (
    "gemini",          # gemini 全系默认多模态
    "claude",          # claude 3+ 全系
    "gpt-4o", "gpt-4.1", "gpt-5",
    "gpt-4-turbo",     # 带 vision 的老模型
    "vision", "vl", "omni",
    "glm-4v", "glm-5v", "glm-4.5v",
    "qwen-vl", "qvq",
    "grok-vision", "grok-2-vision", "grok-3",
    "doubao-1.5-vision",
    "pixtral",
    "llama-3.2", "llama-4",   # 11B/90B 视觉版
    "step-1v", "step-3",
    "internvl",
    "deepseek-vl",
)

# 短词（两个字母）必须走边界匹配，否则 "vl" 会误中 "resolve"/"evolve" 这类单词。
# 边界定义：前后不能是小写字母（"-"、"_"、数字、字符串首尾都算边界），
# 这样 "qwen-vl-max"、"qwen_vl"、"qwen2.5vl"、"vl" 都能命中，"resolver" 不会。
_VISION_SHORT_HINTS = ("vl",)
_VISION_SHORT_RE = re.compile(r"(?<![a-z])vl(?![a-z])")


def _vision_by_name(model_id):
    """按模型名猜「能不能看图」。命中 VISION_NAME_HINTS 任一关键词即 True。"""
    low = str(model_id or "").strip().lower()
    if not low:
        return False
    for hint in VISION_NAME_HINTS:
        if hint in _VISION_SHORT_HINTS:
            if _VISION_SHORT_RE.search(low):
                return True
            continue
        if hint in low:
            return True
    return False


def model_caps(info):
    """从 /models 返回的单个模型元数据里提取能力标签。

    返回 dict：
      vision          bool    能不能看图
      vision_source   str     "modalities" | "name" | "none"（判定依据）
      vision_unknown  bool    True = 元数据没写、名字也猜不出，真实能力未知
      modalities      [str]   输入模态
      reasoning       str     "" | "toggle" | "low/high/max"（档位列表）
      context         int     上下文长度，0 = 未知
      cheap           bool    是否带价格信息

    三级回退（很多网关不返回 modalities，只靠一级会全判成「不能看图」）：
      ① ``modalities.input`` 明确写了 → 直接用（最准）
      ② 没写 → 按模型名猜（VISION_NAME_HINTS）
      ③ 猜不出 → vision=False 且 vision_unknown=True，由调用方决定要不要实发图验证
    """
    caps = {"vision": False, "modalities": [], "reasoning": "",
            "context": 0, "cheap": False,
            "vision_source": "none", "vision_unknown": False,
            "modalities_out": [], "text_out": False}
    if not isinstance(info, dict):
        return caps

    # ---- 输入模态（一级：元数据明说） ----
    # 三种命名都要认，各家 /models 返回的字段名不同：
    #   OpenRouter   architecture.input_modalities  ["text","image"]
    #   LiteLLM      supported_modalities           ["text","image","audio"]
    #   多数网关      modalities.input               ["text","image"]
    _inp = None
    _arch = info.get("architecture")
    if isinstance(_arch, dict):
        v = _arch.get("input_modalities")
        if isinstance(v, list):
            _inp = v
    if _inp is None:
        v = info.get("supported_modalities")
        if isinstance(v, list):
            _inp = v
    if _inp is None:
        mod = info.get("modalities")
        if isinstance(mod, dict):
            v = mod.get("input")
            if isinstance(v, list):
                _inp = v
    if _inp is not None:
        caps["modalities"] = [str(x) for x in _inp if x]
        caps["vision"] = "image" in caps["modalities"]
        caps["vision_source"] = "modalities"

    # ---- 输出模态（判断「是不是对话模型」，聊天测试的免费快速路径用）----
    # 各家字段名不同，与输入模态同样三种命名都要认
    _out = None
    _arch2 = info.get("architecture")
    if isinstance(_arch2, dict):
        v = _arch2.get("output_modalities")
        if isinstance(v, list):
            _out = v
    if _out is None:
        mod2 = info.get("modalities")
        if isinstance(mod2, dict):
            v = mod2.get("output")
            if isinstance(v, list):
                _out = v
    if _out is not None:
        caps["modalities_out"] = [str(x) for x in _out if x]
        # 输出含 text → 能当对话模型用
        caps["text_out"] = "text" in caps["modalities_out"]
    else:
        # 元数据没写输出模态：没法判，交给真实验证
        caps["modalities_out"] = []
        caps["text_out"] = False

    # LiteLLM 还有布尔位，字段缺失时也能判
    if caps["vision_source"] != "modalities" and info.get("supports_vision") is True:
        caps["vision"] = True
        caps["vision_source"] = "modalities"

    # ---- 二级/三级回退：元数据没说，就按名字猜 ----
    if caps["vision_source"] != "modalities":
        if _vision_by_name(info.get("id")):
            caps["vision"] = True
            caps["vision_source"] = "name"
        else:
            caps["vision_source"] = "none"
            caps["vision_unknown"] = True

    # ---- 推理能力 ----
    lv = info.get("reasoning_levels")
    if isinstance(lv, list) and lv:
        caps["reasoning"] = "/".join(str(x) for x in lv[:4])
    elif info.get("reasoning") is True:
        caps["reasoning"] = "toggle"

    # ---- 上下文 ----
    for k in ("context_length", "context_window", "max_input_tokens"):
        v = info.get(k)
        if isinstance(v, (int, float)) and v > 0:
            caps["context"] = int(v)
            break

    # ---- 价格 ----
    p = info.get("pricing")
    if isinstance(p, dict) and p:
        caps["cheap"] = True
    return caps


def caps_label(info):
    """把能力标签格式化成一行短文本，给设置页显示。

    例：[识图] [思考:low/high/max] [1M] [有价]
    没有的能力就不显示那一项。

    识图标记三态：
      vision=True                  → ``[识图]``（元数据或模型名命中）
      vision_unknown=True          → ``[识图?]``（元数据没写、名字也猜不出，待实发图验证）
      其余                         → 不显示
    """
    c = model_caps(info)
    parts = []
    if c["vision"]:
        parts.append("[识图]")
    elif c.get("vision_unknown"):
        parts.append("[识图?]")
    if c["reasoning"]:
        parts.append("[思考:%s]" % c["reasoning"])
    if c["context"] >= 1000:
        n = c["context"]
        parts.append("[%s]" % ("%dM" % (n // 1000000) if n >= 1000000
                               else "%dK" % (n // 1000)))
    if c["cheap"]:
        parts.append("[有价]")
    return " ".join(parts)


def verify_key_auth(base, name, key, timeout=None):
    """对「/models 是公开端点」的服务商做二次确认。

    返回 True=Key 有效，False=无效，None=无需确认（/models 已足够）。
    """
    from petcore.consts import VISION_PROVIDER_AUTH_PATH, vision_join
    path = VISION_PROVIDER_AUTH_PATH.get(name)
    if not path:
        return None
    from petcore.consts import VISION_PROBE_TIMEOUT
    try:
        r = http_client.get_json(vision_join(base, path), key=key,
                                 timeout=timeout or VISION_PROBE_TIMEOUT)
        return r.status_code == 200
    except Exception:
        return False



def _probe_once(name, base, key, timeout):
    """探测一个候选地址：返回 (base, name, models, err)。"""
    ok, models, err = list_models(base, key, timeout=timeout)
    if not ok:
        return base, name, [], err
    # 部分服务商 /models 是公开端点（假 Key 也 200），需二次确认
    auth = verify_key_auth(base, name, key, timeout=timeout)
    if auth is False:
        return base, name, [], "401（Key 无效）"
    return base, name, models, ""

def detect_provider(key, log=None):
    """确定服务商地址。返回 (base, provider_name, err)。

    策略（关键修复）：
      1. 先按 Key 格式精确识别（智谱 32hex.xx / Gemini AIza / OpenRouter sk-or-）
         → 命中就直接用，0 秒出结果
      2. 格式识别不出（多数 sk- 开头的 Key）：**并行**探测全部候选地址
      3. **401 不再中止循环** —— 各服务商对陌生 Key 都回 401，
         不能用它判断「Key 无效」；只有全部失败才算失败
    """
    from petcore.consts import (VISION_PROVIDERS, 
                                VISION_PROBE_TIMEOUT)

    def _log(m):
        if log:
            log(m)

    # ---- 1) 格式精确识别 ----
    base = guess_base_by_prefix(key)
    if base:
        _log("按 Key 格式识别到服务商：%s" % base)
        return base, _provider_name(base), ""

    # ---- 2) 并行探测（VISION_PROVIDERS 是 (名称, 地址)）----
    _log("格式识别不出，并行探测 %d 个候选服务商…" % len(VISION_PROVIDERS))
    results = []
    lock = threading.Lock()

    def _one(name, base):
        r = _probe_once(name, base, key, VISION_PROBE_TIMEOUT)
        with lock:
            results.append(r)

    threads = []
    for name, base in VISION_PROVIDERS:
        t = threading.Thread(target=_one, args=(name, base), daemon=True)
        threads.append(t)
        t.start()
    for t in threads:
        t.join()

    # 谁成功就用谁（保持候选表顺序，结果可预期）
    ok_list = [r for r in results if not r[3]]
    if ok_list:
        # 按 VISION_PROVIDERS 的顺序挑第一个成功的
        for name, base in VISION_PROVIDERS:
            for b, n, models, err in ok_list:
                if b == base:
                    _log("探测成功：%s（%s）" % (n, b))
                    return b, n, ""

    # ---- 3) 全部失败 ----
    errs = [(r[1], r[3]) for r in results if r[3]]
    if errs and all("401" in e for _n, e in errs):
        return "", "", ("所有候选服务商都返回 401：Key 无效，"
                        "或这是一家不在候选表里的服务商")
    if errs:
        return "", "", errs[0][1]
    return "", "", "无法识别这个 Key 属于哪家服务商"

def _provider_name(base):
    """把地址映射成服务商名。

    先精确匹配（去尾部 /），再按域名包含关系匹配
    （用户填 https://xindu.xyz 或 .../v1 都能认成「中转站」）。
    """
    from petcore.consts import VISION_PROVIDERS
    b = (base or "").rstrip("/").lower()
    if not b:
        return ""
    # 1) 精确匹配
    for name, cand in VISION_PROVIDERS:
        if cand.rstrip("/").lower() == b:
            return name
    # 2) 域名包含匹配（允许用户少写/多写 /v1）
    for name, cand in VISION_PROVIDERS:
        c = cand.rstrip("/").lower()
        # 取候选地址的 host 部分比较
        try:
            from urllib.parse import urlparse
            ch = urlparse(c).netloc
            bh = urlparse(b).netloc or b
        except Exception:
            ch, bh = c, b
        if ch and ch == bh:
            return name
    return base


def suggest_models(provider_name, listed_models):
    """给某服务商挑候选模型。

    优先：/models 里筛出来的（按 filter_and_rank 排序）；
    兜底：该服务商的已知视觉模型（/models 常不列出）。
    已知模型并入后**统一按同一规则重排**，保证默认选到最合适的。
    返回 (候选列表, 是否来自兜底)。
    """
    from petcore.consts import VISION_KNOWN_MODELS
    listed = list(listed_models or [])
    known = list(VISION_KNOWN_MODELS.get(provider_name or "", ()))
    if not listed and not known:
        # 未知服务商（中转站等）且 /models 不可用：
        # 把所有已知模型都当候选，逐个真实验证，能用哪个算哪个。
        # 注意：这会多发几个请求，但只在「地址填了 + /models 挂掉」时才走到。
        all_known = []
        for _v in VISION_KNOWN_MODELS.values():
            for _m in _v:
                if _m not in all_known:
                    all_known.append(_m)
        if all_known:
            return filter_and_rank(all_known), True
        return [], True
    if not listed:
        # 只有已知列表：也按规则排一遍
        return filter_and_rank(known), True
    # 合并后统一排序（去重）
    merged = []
    for m in known + listed:
        if m and m not in merged:
            merged.append(m)
    return filter_and_rank(merged), False


def _version_key(name):
    """从模型名提取版本号元组，用于「同档内从新到旧」排序。

    例：glm-5.3-flash → (5, 3)
        glm-4.6v-flash → (4, 6)
        glm-4v-flash   → (4, 0)
    取不到版本号的返回 (0, 0)。
    """
    m = re.search(r"(\d+)(?:\.(\d+))?", name or "")
    if not m:
        return (0, 0)
    major = int(m.group(1))
    minor = int(m.group(2)) if m.group(2) else 0
    return (major, minor)



def filter_and_rank(models, for_chat=False):
    """剔除明显非对话模型，并按「档位 → 版本号从新到旧」排序。

    参数 for_chat：
      - False（默认，视觉场景）：额外剔除「纯文本 GLM」——
        `^glm-\\d+(\\.\\d+)?$` 这类没有 v / flash 的模型不能看图。
      - True（聊天场景）：**保留**这些纯文本模型 —— 它们恰恰最适合聊天
        （glm-4.7 / glm-5.3 等）。只按 EXCLUDE_WORDS 剔除明显非对话的。

    为什么要区分：原来聊天测试也走视觉规则，把 glm-4.5/4.6/4.7/5/5.1/
    5.2/5.3 全筛掉了，只剩 glm-5-turbo 和几个 flash（实测 13 个 → 5 个）。

    排序（升序）：
      档位 0：含 "-flash" 且其后不是 "x"
      档位 1：含 "flashx"
      档位 2：其它
      档位 3：含 turbo / thinking / pro（一律最后）
      同档内：版本号从新到旧 → 偏好分 → 名字
    """
    from petcore.consts import (VISION_EXCLUDE_WORDS, VISION_PREFER_WORDS,
                                VISION_RANK_LAST_WORDS, _VISION_PLAINTEXT_GLM)
    out = []
    seen = set()
    for n in models or []:
        low = n.lower()
        if any(w in low for w in VISION_EXCLUDE_WORDS):
            continue
        # 纯文本 GLM 只在视觉场景剔除；聊天场景要保留（它们最适合聊天）
        if (not for_chat) and _VISION_PLAINTEXT_GLM.match(low) \
                and "v" not in low and "flash" not in low:
            continue
        if n in seen:
            continue
        seen.add(n)
        # ---- 主排序档位（thinking/turbo/pro 优先判断）----
        if any(w in low for w in VISION_RANK_LAST_WORDS):
            tier = 3
        elif "-flash" in low and not low.split("-flash", 1)[1].startswith("x"):
            tier = 0
        elif "flashx" in low:
            tier = 1
        else:
            tier = 2
        # ---- 偏好分 ----
        score = 0
        for i, w in enumerate(VISION_PREFER_WORDS):
            if w in low:
                score = max(score, len(VISION_PREFER_WORDS) - i)
        out.append((tier, _version_key(n), score, n))

    # 档位 → 版本号（从新到旧）→ 偏好分（高到低）→ 名字
    out.sort(key=lambda x: (x[0], -x[1][0], -x[1][1], -x[2], x[3]))
    return [n for _t, _v, _s, n in out]


# 未选中模型时优先自动挑这些厂商的（都是便宜/免费额度友好的）
_AUTO_PICK_VENDORS = (
    ("deepseek", ("deepseek",)),
    ("gemini", ("gemini", "gemma")),
)


def pick_auto_models_any(models, log=None, max_n=2):
    """未选模型时，从候选里挑前几个来验证（不限厂商、不限 flash）。

    视觉场景专用：视觉模型命名五花八门（glm-4v、qwen-vl、internvl、
    gpt-4o…），既不能限厂商也不能限 flash，否则一个都挑不出来。
    直接按候选顺序取前 max_n 个。
    返回 [(模型名, 来源标签), ...]。
    """
    cand = [m for m in (models or []) if m]
    if not cand:
        return []
    picked = [(m, "auto:first") for m in cand[:max_n]]
    if log:
        for m, _s in picked:
            log("未选中模型，自动挑：%s" % m)
    return picked


def pick_auto_models(models, log=None, max_n=2):
    """未选模型时，从候选里挑「每个厂商各一个 flash 模型」来验证。

    规则（严格）：只挑名字带 flash 的。
      - deepseek 系 → 第一个 flash；没有 flash 就跳过该厂商
      - gemini 系   → 第一个 flash；没有 flash 就跳过该厂商
    两个厂商都没有 flash 时返回空列表（调用方应提示用户手动选，
    不要自动退回去测别的模型，免得白烧额度）。

    返回 [(模型名, 来源标签), ...]。
    """
    cand = [m for m in (models or []) if m]
    if not cand:
        return []
    picked = []
    seen = set()
    for label, keys in _AUTO_PICK_VENDORS:
        vendor_flash = [m for m in cand
                        if any(k in m.lower() for k in keys)
                        and "flash" in m.lower()]
        if not vendor_flash:
            if log:
                log("未选中模型：%s 系没有 flash 模型，跳过" % label)
            continue
        chosen = vendor_flash[0]
        if chosen in seen:
            continue
        picked.append((chosen, "auto:%s" % label))
        seen.add(chosen)
        if log:
            log("未选中模型，自动挑 %s 的 flash：%s" % (label, chosen))
        if len(picked) >= max_n:
            break
    return picked


def auto_pick_hint(models):
    """自动挑选失败时给用户的提示（列出各厂商有哪些非 flash 模型可选）。"""
    cand = [m for m in (models or []) if m]
    if not cand:
        return "服务商没返回可用的模型"
    parts = []
    for label, keys in _AUTO_PICK_VENDORS:
        vs = [m for m in cand if any(k in m.lower() for k in keys)]
        if vs:
            parts.append("%s：%s" % (label, ", ".join(vs[:4])))
    tail = ("（可选：%s）" % "；".join(parts)) if parts else ""
    return ("没有可自动测试的 flash 模型，请手动选中一个再测试" + tail)


def pick_auto_model(models, log=None):
    """兼容旧调用：只返回第一个自动挑选的模型。"""
    r = pick_auto_models(models, log=log, max_n=1)
    if not r:
        return "", "候选为空"
    return r[0][0], r[0][1]


def verify_model(base, key, model, timeout=None):
    """发一张小图，返回 (可用?, 说明)。200 才算可用。"""
    from petcore.consts import VISION_VERIFY_TIMEOUT, vision_join
    from petcore import image_b64
    if timeout is None:
        timeout = VISION_VERIFY_TIMEOUT
    try:
        url, _mime = image_b64.to_data_url(make_test_png(32))
    except Exception as ex:
        return False, "造测试图失败：%s" % ex
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "ok"},
                {"type": "image_url",
                 "image_url": {"url": url}},
            ],
        }],
        "max_tokens": 16,
    }
    try:
        r = http_client.post_json(vision_join(base, "chat/completions"),
                                  payload, key=key, timeout=timeout)
    except Exception as ex:
        return False, str(ex)[:60]
    if r.status_code == 200:
        return True, ""
    if r.status_code == 401:
        return False, "401"
    return False, "HTTP %s" % r.status_code


def verify_all(base, key, models, on_found=None, should_stop=None, log=None):
    """并行验证一批模型，每通过一个就立刻回调 on_found(model)。

    用固定数量的 worker 消费队列，保证全部模型都被验证到。
    返回 (可用模型列表, 是否被中断)。
    """
    from petcore.consts import VISION_VERIFY_WORKERS
    found = []
    lock = threading.Lock()
    queue = list(models or [])
    qlock = threading.Lock()

    def _next():
        with qlock:
            return queue.pop(0) if queue else None

    def _worker():
        while True:
            if should_stop and should_stop():
                return
            m = _next()
            if m is None:
                return
            ok, why = verify_model(base, key, m)
            if ok:
                with lock:
                    found.append(m)
                if log:
                    log("验证通过：%s" % m)
                if on_found:
                    try:
                        on_found(m)
                    except Exception as ex:
                        log("[%s] %s 失败: %s: %s"
                            % (__name__, "_worker", type(ex).__name__, ex),
                            logging.WARNING)
            elif log:
                log("跳过 %s（%s）" % (m, why))

    n = max(1, min(int(VISION_VERIFY_WORKERS), len(queue) or 1))
    threads = [threading.Thread(target=_worker, daemon=True) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return found, bool(should_stop and should_stop())
