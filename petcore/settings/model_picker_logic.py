# -*- coding: utf-8 -*-
"""模型选择器的纯逻辑层（零 Qt，可被 UI 与测试同时复用）。

为什么单独一个模块：
  标签推导 + 筛选排序是**纯数据变换**，不该拖进 PySide6 依赖。
  拆出来后可被单测直接覆盖，也让弹窗只负责「画」。
"""

# 模型名 → 能力标签的关键词表（只看模型 ID 字符串即可推导的大致能力）
_VISION_KEYS = ("vision", "vl", "4v", "4.5v", "4.6v", "4o",
                "gemini", "claude-3", "claude-4", "pixtral", "qvq",
                "glm-4v", "claude")
_FREE_KEYS = ("free", "flash", "air", "lite", "nano")
_REASON_KEYS = ("reasoner", "r1", "o1", "o3", "thinking", "qwq")

# 标签显示顺序（徽章渲染按这个顺序排，避免「已验证」永远在最右）
_TAG_ORDER = ("已验证", "看图", "免费", "推理")


from collections.abc import Mapping


def _caps_has_vision(caps):
    """兼容 dict/Mapping（{'vision': True}）、字符串（'vision'/'看图'）、集合/列表与布尔值。"""
    if isinstance(caps, Mapping):
        return bool(caps.get("vision"))
    if isinstance(caps, str):
        low = caps.lower()
        return any(k in low for k in ("vision", "image", "vl", "看图", "多模态"))
    if isinstance(caps, (list, tuple, set, frozenset)):
        return any(_caps_has_vision(x) for x in caps)
    return caps is True


def infer_model_tags(model_id, *, caps=None, verified=False):
    """按模型 ID + 可选能力字典推导能力标签。

    判定顺序（都命中时按 _TAG_ORDER 展示）：
      1. 「已验证」：调用方显式传 verified=True（已实测可用）
      2. 「看图」：caps["vision"] 为真，或模型名含视觉关键词
      3. 「免费」：模型名含免费关键词（flash/lite/mini…）
      4. 「推理」：模型名含推理关键词（reasoner/o1/qwq…）

    caps 是服务商元数据（/models/{id} 的能力字典），有它就优先信它；
    没有才退回「按名字猜」。
    """
    mid = str(model_id or "")
    low = mid.lower()
    tags = []

    if verified:
        tags.append("已验证")

    is_vision = _caps_has_vision(caps)
    if not is_vision:
        is_vision = any(k in low for k in _VISION_KEYS)
    if is_vision:
        tags.append("看图")

    if any(k in low for k in _FREE_KEYS):
        tags.append("免费")

    if any(k in low for k in _REASON_KEYS):
        tags.append("推理")

    # 按统一展示顺序重排（命中的才保留）
    order = {t: i for i, t in enumerate(_TAG_ORDER)}
    return sorted(set(tags), key=lambda t: order.get(t, 99))


def _mode_matches_tags(mode, tags):
    """模式 → 是否命中当前标签集合（all 恒真）。"""
    if mode == "all":
        return True
    if mode == "vision":
        return "看图" in tags
    if mode == "free":
        return "免费" in tags
    if mode == "verified":
        return "已验证" in tags
    return True


def _sort_key(item, mode):
    """排序键：当前选中置顶 → 已验证优先 → 看图优先（仅 vision 模式）→ 名称升序。

    置顶用 -1 而不是 -2 之类的魔法数，配合名称升序做二级排序，
    保证「同分」时仍按字母序稳定排列。
    """
    top = -1 if item["selected"] else 0
    verified_rank = 0 if item["verified"] else 1
    vision_rank = 0 if (mode == "vision" and "看图" in item["tags"]) else 1
    return (top, verified_rank, vision_rank, item["id"].lower())


def filter_and_sort_models(models, *, query="", mode="all", current="",
                           caps_map=None, verified_set=None):
    """过滤 + 排序模型列表，返回给 UI 的统一结构。

    返回 [{"id", "tags", "selected", "verified"}]：
      - id       模型名（去重后保留全部，**不截断**）
      - tags     infer_model_tags 的结果
      - selected 是否为当前选中（current 命中）
      - verified 是否在 verified_set 里（已实测可用）

    query 不区分大小写子串过滤，匹配模型 ID 或任一标签。
    """
    caps_map = caps_map or {}
    verified_set = verified_set or set()
    q = str(query or "").strip().lower()

    seen = set()
    items = []
    for m in models or []:
        mid = str(m or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)

        tags = infer_model_tags(
            mid, caps=caps_map.get(mid), verified=mid in verified_set)
        if not _mode_matches_tags(mode, tags):
            continue
        if q and not (q in mid.lower() or any(q in t for t in tags)):
            continue

        items.append({
            "id": mid,
            "tags": tags,
            "selected": bool(current) and mid == str(current).strip(),
            "verified": mid in verified_set,
        })

    items.sort(key=lambda it: _sort_key(it, mode))
    return items
