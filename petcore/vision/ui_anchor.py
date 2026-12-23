# -*- coding: utf-8 -*-
"""ui_anchor.py — OmniParser 风格确定性 UI 编号锚点生成器（纯 Python，零 Qt）。

为现有视觉 `ground_element` / `detect_elements` 输出的控件框生成：
  - 确定性阅读顺序编号 `#1 / #2 / ...`
  - 归一化 0..1000 坐标与中心点
  - 语义摘要文本与可直接对接 `ScreenHighlightHud` 的 `hud_region` / `[HUD:...]` 标记
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

_WS_RE = re.compile(r"\s+")
_NUM_REF_RE = re.compile(r"^#?(\d+)$")


def _clean_label(text: Any, max_len: int = 40) -> str:
    return _WS_RE.sub(" ", str(text or "")).strip()[:max_len]


def _normalize_box_to_1000(raw_box: Any, img_w: int, img_h: int) -> List[int] | None:
    if not isinstance(raw_box, (list, tuple)) or len(raw_box) < 4:
        return None
    if img_w <= 0 or img_h <= 0:
        return None
    try:
        vals = [float(raw_box[0]), float(raw_box[1]), float(raw_box[2]), float(raw_box[3])]
    except (TypeError, ValueError):
        return None
    x1, x2 = (vals[0], vals[2]) if vals[0] <= vals[2] else (vals[2], vals[0])
    y1, y2 = (vals[1], vals[3]) if vals[1] <= vals[3] else (vals[3], vals[1])
    nx1 = max(0, min(1000, int(round(x1 * 1000.0 / float(img_w)))))
    ny1 = max(0, min(1000, int(round(y1 * 1000.0 / float(img_h)))))
    nx2 = max(0, min(1000, int(round(x2 * 1000.0 / float(img_w)))))
    ny2 = max(0, min(1000, int(round(y2 * 1000.0 / float(img_h)))))
    if nx2 <= nx1 or ny2 <= ny1:
        return None
    return [nx1, ny1, nx2, ny2]


def _unpack_raw_items(boxes: Any) -> List[Dict[str, Any]]:
    """兼容 list[box]、list[dict]、detect_elements 输出与 ground_element 输出。"""
    if boxes is None:
        return []
    if isinstance(boxes, dict):
        if isinstance(boxes.get("elements"), list):
            return _unpack_raw_items(boxes["elements"])
        if boxes.get("found") and boxes.get("box") is not None:
            return [{"box": boxes["box"], "label": boxes.get("label") or boxes.get("name") or ""}]
        if boxes.get("box") is not None:
            return [boxes]
        return []

    out: List[Dict[str, Any]] = []
    if isinstance(boxes, (list, tuple)):
        # 兼容单个 [x1, y1, x2, y2]
        if len(boxes) == 4 and all(isinstance(v, (int, float)) for v in boxes):
            return [{"box": list(boxes), "label": ""}]
        for item in boxes:
            if isinstance(item, dict) and item.get("box") is not None:
                out.append(item)
            elif isinstance(item, (list, tuple)) and len(item) >= 4:
                out.append({"box": list(item[:4]), "label": ""})
    return out


def annotate_ui_anchors(
    boxes: Any,
    img_w: int,
    img_h: int,
    *,
    max_anchors: int = 30,
) -> Dict[str, Any]:
    """将控件框列表转换为确定性编号锚点（0..1000 归一化 + `#1/#2/...` + 语义摘要）。"""
    w = int(img_w or 0)
    h = int(img_h or 0)
    lim = max(1, min(100, int(max_anchors)))
    raw_items = _unpack_raw_items(boxes)

    parsed: List[Dict[str, Any]] = []
    for item in raw_items:
        norm = _normalize_box_to_1000(item.get("box"), w, h)
        if norm is None:
            continue
        label = _clean_label(item.get("name") or item.get("label") or "")
        role = _clean_label(item.get("role") or item.get("kind") or "", 20)
        parsed.append({"norm_box": norm, "label": label, "role": role})

    # 确定性阅读顺序：按量化行（y1 // 24）-> x1 -> y1 -> x2 -> y2 -> label
    parsed.sort(
        key=lambda p: (
            p["norm_box"][1] // 24,
            p["norm_box"][0],
            p["norm_box"][1],
            p["norm_box"][2],
            p["norm_box"][3],
            p["label"],
        )
    )

    anchors: List[Dict[str, Any]] = []
    hud_regions: List[Dict[str, Any]] = []
    summary_lines: List[str] = []

    for idx, p in enumerate(parsed[:lim], start=1):
        nx1, ny1, nx2, ny2 = p["norm_box"]
        cx = (nx1 + nx2) // 2
        cy = (ny1 + ny2) // 2
        tag = f"#{idx}"
        label = p["label"] or f"控件{idx}"
        role = p["role"]
        role_seg = f"[{role}] " if role else ""
        hud_label = f"{tag} {label}".strip()
        summary = f"{tag} {role_seg}{label} ({nx1},{ny1})-({nx2},{ny2})"
        hud_region = {"x1": nx1, "y1": ny1, "x2": nx2, "y2": ny2, "label": hud_label}
        hud_tag = f"[HUD:{nx1},{ny1},{nx2},{ny2},{hud_label}]"

        anchors.append({
            "index": idx,
            "anchor_id": tag,
            "label": label,
            "role": role,
            "norm_box": [nx1, ny1, nx2, ny2],
            "center": [cx, cy],
            "semantic_summary": summary,
            "hud_region": hud_region,
            "hud_tag": hud_tag,
        })
        hud_regions.append(hud_region)
        summary_lines.append(summary)

    return {
        "anchors": anchors,
        "summary_text": "\n".join(summary_lines),
        "hud_regions": hud_regions,
        "img_size": [w, h],
    }


def resolve_anchor(anchors: Sequence[Dict[str, Any]], ref: Any) -> Dict[str, Any] | None:
    """按编号（如 '#2' / 2）或标签关键词查找对应锚点。"""
    if not anchors:
        return None
    if isinstance(ref, int):
        for a in anchors:
            if int(a.get("index", -1)) == ref:
                return a
        return None
    text = str(ref or "").strip()
    if not text:
        return None
    m = _NUM_REF_RE.match(text)
    if m:
        target_idx = int(m.group(1))
        for a in anchors:
            if int(a.get("index", -1)) == target_idx:
                return a
        return None
    low = text.lower()
    for a in anchors:
        if low in str(a.get("label") or "").lower():
            return a
    return None
