# -*- coding: utf-8 -*-
"""petcore.memory.user_portrait — 活的主人画像（A18 防幻觉模式）。

在长期陪伴中，从对话里渐进沉淀对主人的结构化理解，并作为动态用户侧上下文按需注入
（绝不改动静态 system prompt 前缀，以保持前缀缓存稳定）。

三条 A18 铁律
-------------
1. **单次观察不写死**：同一维度的同一条观察需重复出现 ≥2 次（``CONFIRM_COUNT = 2``）
   才晋升到正式画像；用户手动编辑可通过 ``force=True`` 立即生效。
2. **保留历史版本**：每次正式变更前保存快照（最多 12 版），支持随时回滚。
3. **纯逻辑零 Qt**：不依赖 PySide6，仅使用标准库与 ``petcore.json_store``。
"""

import json
import logging
import os
import re
import time

from petcore import json_store

_log = logging.getLogger(__name__)

DIMENSIONS = ("routine", "comfort_style", "current_focus", "likes_dislikes")

DIMENSION_LABELS = {
    "routine": "作息与生活节奏",
    "comfort_style": "情绪安抚偏好",
    "current_focus": "近期挂心主线",
    "likes_dislikes": "喜好与雷区",
}

CONFIRM_COUNT = 2
MAX_ITEMS_PER_DIM = 3
MAX_ITEM_CHARS = 60
MAX_HISTORY = 12
PORTRAIT_FILENAME = "user_portrait.json"

_PUNCT_RE = re.compile(r"[\s，。、；：！？,.;:!?「」『』\"'（）()【】\[\]…—\-]+")
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.I | re.S)
_LINE_RE = re.compile(
    r"^(?:[-•*·]|\d+[.、)])?\s*[\[【(（]?\s*"
    r"(routine|comfort_style|current_focus|likes_dislikes)"
    r"\s*[\]】)）]?\s*[:：=\-—]\s*(.+)$",
    re.I,
)


def _as_str(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _norm_key(text: str) -> str:
    """归一化观察文本作为去重与计数键。"""
    cleaned = _PUNCT_RE.sub("", _as_str(text))
    return cleaned.lower()[:MAX_ITEM_CHARS]


def _empty_dimensions() -> dict[str, list[str]]:
    return {dim: [] for dim in DIMENSIONS}


def _normalize_dimensions(raw) -> dict[str, list[str]]:
    dims = _empty_dimensions()
    if not isinstance(raw, dict):
        return dims
    for dim in DIMENSIONS:
        items = raw.get(dim)
        if not isinstance(items, list):
            continue
        cleaned: list[str] = []
        seen_keys: set[str] = set()
        for item in items:
            text = _as_str(item)[:MAX_ITEM_CHARS]
            key = _norm_key(text)
            if not text or not key or key in seen_keys:
                continue
            seen_keys.add(key)
            cleaned.append(text)
        dims[dim] = cleaned[-MAX_ITEMS_PER_DIM:]
    return dims


def _normalize_seen(raw) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in raw.items():
        ks = _as_str(k)
        if not ks:
            continue
        try:
            cnt = int(v)
        except (TypeError, ValueError):
            continue
        if cnt > 0:
            out[ks] = cnt
    return out


def _normalize_state(raw) -> dict:
    if not isinstance(raw, dict):
        return {
            "dimensions": _empty_dimensions(),
            "seen": {},
            "history": [],
            "updated_at": "",
        }
    hist = raw.get("history")
    history = [h for h in hist if isinstance(h, dict)][-MAX_HISTORY:] if isinstance(hist, list) else []
    return {
        "dimensions": _normalize_dimensions(raw.get("dimensions")),
        "seen": _normalize_seen(raw.get("seen")),
        "history": history,
        "updated_at": _as_str(raw.get("updated_at")),
    }


def portrait_path(app_dir) -> str:
    """返回主人画像 JSON 路径（优先复用 consts.DATA_MEMORY_DIR）。"""
    base = os.fspath(app_dir) if app_dir else ""
    try:
        from petcore import consts as _consts

        if base and os.path.abspath(base) == os.path.abspath(_consts.APP_DIR):
            return os.path.join(_consts.DATA_MEMORY_DIR, PORTRAIT_FILENAME)
    except (ImportError, AttributeError, OSError) as exc:
        _log.debug("consts 不可用，回退到默认画像路径: %s", exc)
    return os.path.join(base, "data", "memory", PORTRAIT_FILENAME)


def load_portrait(app_dir) -> dict:
    """读取主人画像状态，损坏或不存在时返回规范空结构。"""
    raw = json_store.load(portrait_path(app_dir), {})
    return _normalize_state(raw)


def save_portrait(app_dir, state: dict) -> None:
    """原子保存主人画像状态。"""
    normalized = _normalize_state(state)
    ok = json_store.save(portrait_path(app_dir), normalized)
    if not ok:
        _log.warning("保存主人画像失败: %s", portrait_path(app_dir))


def observe_portrait(
    app_dir,
    observations: list[dict],
    *,
    force: bool = False,
) -> tuple[list[dict], dict]:
    """提交一批关于主人的新观察，按 A18 规则决定暂存或晋升。

    observations: [{"dim": "<dimension>", "text": "..."}]
    force=True: 用户手动编辑，跳过重复计数直接晋升。
    返回 (本次晋升条目列表, 最新状态)。
    """
    state = load_portrait(app_dir)
    dims = state["dimensions"]
    before = {dim: list(dims[dim]) for dim in DIMENSIONS}
    seen = dict(state["seen"])
    adopted: list[dict] = []

    for obs in (observations or []):
        if not isinstance(obs, dict):
            continue
        dim = _as_str(obs.get("dim")).lower()
        if dim not in DIMENSIONS:
            continue
        text = _as_str(obs.get("text"))[:MAX_ITEM_CHARS]
        if len(text) < 2:
            continue
        norm = _norm_key(text)
        if not norm:
            continue

        seen_key = f"{dim}:{norm}"
        cnt = int(seen.get(seen_key) or 0) + 1
        seen[seen_key] = max(cnt, CONFIRM_COUNT) if force else cnt

        if not force and cnt < CONFIRM_COUNT:
            _log.info("[画像] 首次观察（暂存待确认）[%s]: %s", dim, text[:30])
            continue
        if any(_norm_key(existing) == norm for existing in dims[dim]):
            continue

        dims[dim].append(text)
        if len(dims[dim]) > MAX_ITEMS_PER_DIM:
            dims[dim] = dims[dim][-MAX_ITEMS_PER_DIM:]
        adopted.append({"dim": dim, "text": text})

    if adopted:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        state["history"].append({
            "ts": now,
            "before": before,
            "added": adopted,
        })
        state["history"] = state["history"][-MAX_HISTORY:]
        state["updated_at"] = now

    state["dimensions"] = dims
    state["seen"] = seen
    save_portrait(app_dir, state)
    return adopted, state


def rollback_portrait(app_dir, steps: int = 1) -> bool:
    """回滚主人画像到之前的历史快照，成功返回 True。"""
    if steps is None or int(steps) < 1:
        return False
    state = load_portrait(app_dir)
    hist = list(state.get("history") or [])
    if not hist:
        return False
    n = min(int(steps), len(hist))
    entry = hist[-n]
    state["dimensions"] = _normalize_dimensions(entry.get("before"))
    state["history"] = hist[:-n]
    state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_portrait(app_dir, state)
    return True


_EXTRACT_HEADER = """你在整理对主人的长期了解，从最近对话里提取**明确、稳定、可复用**的个人特征。

允许的 4 个维度（dim 只能取以下英文键名）：
- routine: 作息与生活节奏（如常熬夜、早起习惯）
- comfort_style: 情绪安抚偏好（如累了喜欢安静陪着、喜欢被哄、喜欢直接给方案）
- current_focus: 近期挂心的主线大事（项目、考试、目标）
- likes_dislikes: 喜好与雷区（爱吃、爱听、讨厌被催）

要求：
1. 只提取主人明确表达或反复流露的信息，没有把握就不要编造。
2. 每条不超过 30 字，最多输出 4 条。
3. 严格输出 JSON 数组，例如：[{"dim": "routine", "text": "经常凌晨一点后才睡"}]
4. 没有新发现就输出 []。"""


def build_portrait_extract_prompt(
    recent_lines: list[str],
    existing_portrait: dict | None = None,
) -> str:
    """组装主人画像提取提示词。"""
    parts = [_EXTRACT_HEADER]

    if isinstance(existing_portrait, dict):
        dims = _normalize_dimensions(
            existing_portrait.get("dimensions", existing_portrait)
        )
        existing_rows = [
            f"- {dim}（{DIMENSION_LABELS[dim]}）: {'；'.join(dims[dim])}"
            for dim in DIMENSIONS
            if dims[dim]
        ]
        if existing_rows:
            parts.append("已有画像（避免重复输出同类条目）：\n" + "\n".join(existing_rows))

    lines = [_as_str(x)[:120] for x in (recent_lines or []) if _as_str(x)][-20:]
    dialog = "\n".join("- " + ln for ln in lines) if lines else "（最近暂无对话）"
    parts.append("最近的对话：\n" + dialog)
    return "\n\n".join(parts)


def _append_valid_obs(
    out: list[dict],
    seen_keys: set[str],
    dim_raw,
    text_raw,
) -> None:
    dim = _as_str(dim_raw).lower()
    if dim not in DIMENSIONS:
        return
    text = _as_str(text_raw)[:MAX_ITEM_CHARS]
    if len(text) < 2:
        return
    norm = _norm_key(text)
    if not norm:
        return
    key = f"{dim}:{norm}"
    if key in seen_keys:
        return
    seen_keys.add(key)
    out.append({"dim": dim, "text": text})


def _extract_from_json_obj(data) -> list[dict]:
    out: list[dict] = []
    seen_keys: set[str] = set()
    if isinstance(data, dict):
        if "observations" in data and isinstance(data["observations"], list):
            data = data["observations"]
        elif "dim" in data and "text" in data:
            data = [data]
        else:
            for dim in DIMENSIONS:
                val = data.get(dim)
                if isinstance(val, list):
                    for item in val:
                        _append_valid_obs(out, seen_keys, dim, item)
                elif isinstance(val, str):
                    _append_valid_obs(out, seen_keys, dim, val)
            return out

    if isinstance(data, list):
        for entry in data:
            if isinstance(entry, dict):
                _append_valid_obs(
                    out,
                    seen_keys,
                    entry.get("dim") or entry.get("dimension"),
                    entry.get("text") or entry.get("value"),
                )
    return out


def _try_parse_json(text: str):
    candidates = [text]
    for match in _FENCE_RE.finditer(text):
        candidates.insert(0, match.group(1).strip())

    for cand in candidates:
        if not cand:
            continue
        try:
            return json.loads(cand)
        except ValueError:
            pass
        for left, right in (("[", "]"), ("{", "}")):
            start = cand.find(left)
            end = cand.rfind(right)
            if 0 <= start < end:
                try:
                    return json.loads(cand[start : end + 1])
                except ValueError:
                    pass
    return None


def parse_portrait_reply(raw_text: str) -> list[dict]:
    """解析模型输出为主人画像观察列表，兼容 JSON 代码块与容错逐行格式。"""
    text = _as_str(raw_text)
    if not text or text.upper() in ("NONE", "[NONE]", "[]", "{}"):
        return []

    parsed = _try_parse_json(text)
    if parsed is not None:
        return _extract_from_json_obj(parsed)

    out: list[dict] = []
    seen_keys: set[str] = set()
    for line in text.splitlines():
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        _append_valid_obs(out, seen_keys, m.group(1), m.group(2))
    return out


def render_portrait_context(app_dir, *, max_chars: int = 240) -> str:
    """将主人画像渲染为紧凑的动态用户侧上下文；为空时返回空串。"""
    if max_chars <= 0:
        return ""
    dims = load_portrait(app_dir).get("dimensions") or {}
    rows = [
        f"{DIMENSION_LABELS[dim]}：{'；'.join(dims[dim])}"
        for dim in DIMENSIONS
        if dims.get(dim)
    ]
    if not rows:
        return ""

    header = "[主人画像]"
    if len(header) >= max_chars:
        return header[:max_chars]

    lines = [header]
    used = len(header)
    for row in rows:
        need = 1 + len(row)
        if used + need <= max_chars:
            lines.append(row)
            used += need
            continue
        remain = max_chars - used - 1
        if remain >= 4:
            lines.append(row[: remain - 1] + "…")
        break
    return "\n".join(lines)
