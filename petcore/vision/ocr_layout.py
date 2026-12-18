# -*- coding: utf-8 -*-
"""本地 OCR 多策略预处理、坐标映射与排版合并纯逻辑模块（零 Qt 依赖）。

解决扁长小图、贴边文字、暗底白字（如深色横幅上的白色网址）漏检问题：
1. 智能留白补边 + 小图 2x LANCZOS 放大，避免 DBNet 检测器边缘卷积吃掉贴边文字；
2. 暗底/低置信度自动反色对比度增强复检，取总质量分更高的结果；
3. 极端超窄单行裁图走 use_det=False 直接识别兜底；
4. 自动将坐标映射回原图坐标系，按自然阅读顺序（同行合并、跨行换行）排版并识别网址。
"""
import re
from PIL import Image, ImageOps

_URL_RE = re.compile(
    r"(?:https?://[^\s<>\"'，。；！？、]+|www\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/[^\s<>\"'，。；！？、]*)?)",
    re.IGNORECASE,
)


def _sample_border_rgb(img: Image.Image) -> tuple[int, int, int]:
    w, h = img.size
    if w <= 0 or h <= 0:
        return (255, 255, 255)
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1)]
    px = img.load()
    rs = sorted(int(px[x, y][0]) for x, y in pts)
    gs = sorted(int(px[x, y][1]) for x, y in pts)
    bs = sorted(int(px[x, y][2]) for x, y in pts)
    m = len(pts) // 2
    return (rs[m], gs[m], bs[m])


def _prepare_padded_image(img: Image.Image) -> tuple[Image.Image, int, float]:
    """根据原图尺寸自动补边并按需 2x 放大，返回 (处理后 RGB 图, pad_px, scale)。"""
    rgb = img.convert("RGB")
    w, h = rgb.size
    pad = 40 if min(w, h) < 140 else 24
    bg = _sample_border_rgb(rgb)
    # 暗底条状图外围补纯白边比补深色边更容易让 DBNet 分离文字区
    luma = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    fill = (255, 255, 255) if luma < 85 else bg
    padded = ImageOps.expand(rgb, border=pad, fill=fill)
    scale = 2.0 if min(w, h) < 96 else 1.0
    if scale > 1.0:
        padded = padded.resize(
            (int(round(padded.width * scale)), int(round(padded.height * scale))),
            Image.Resampling.LANCZOS,
        )
    return padded, pad, scale


def _map_raw_results(raw, orig_w: int, orig_h: int, pad: int, scale: float) -> list[dict]:
    items = []
    if not raw:
        return items
    inv_s = 1.0 / max(1e-6, float(scale))
    for row in raw:
        if not row or len(row) < 3:
            continue
        box, text, score = row[0], str(row[1] or "").strip(), float(row[2] or 0.0)
        if not text:
            continue
        mapped = []
        for pt in box:
            ox = max(0.0, min(float(orig_w), float(pt[0]) * inv_s - pad))
            oy = max(0.0, min(float(orig_h), float(pt[1]) * inv_s - pad))
            mapped.append([round(ox, 1), round(oy, 1)])
        if len(mapped) == 4:
            items.append({"box": mapped, "text": text, "score": round(score, 4)})
    return items


def _quality_score(items: list[dict]) -> float:
    return sum(len(it["text"]) * max(0.1, float(it.get("score", 0.0))) for it in items)


def recognize_with_fallback(engine, pil_img: Image.Image) -> list[dict]:
    """四级兜底识别：补边放大 -> 反色增强 -> 单行直识(use_det=False)，返回原图坐标系结果列表。"""
    import numpy as np

    rgb = pil_img.convert("RGB")
    orig_w, orig_h = rgb.size
    if orig_w < 4 or orig_h < 4:
        return []

    work, pad, scale = _prepare_padded_image(rgb)
    raw1, _ = engine(np.array(work))
    items1 = _map_raw_results(raw1, orig_w, orig_h, pad, scale)
    best = items1

    avg1 = (sum(it["score"] for it in items1) / len(items1)) if items1 else 0.0
    if not items1 or avg1 < 0.72:
        inv_img = ImageOps.autocontrast(ImageOps.invert(work))
        raw2, _ = engine(np.array(inv_img))
        items2 = _map_raw_results(raw2, orig_w, orig_h, pad, scale)
        if _quality_score(items2) > _quality_score(best):
            best = items2

    if not best:
        try:
            rec_raw, _ = engine(np.array(rgb), use_det=False, use_cls=False, use_rec=True)
            if rec_raw:
                first = rec_raw[0]
                txt = str(first[0] or "").strip() if len(first) >= 1 else ""
                sc = float(first[1] or 0.0) if len(first) >= 2 else 0.0
                if txt and sc >= 0.45:
                    best = [{
                        "box": [[2.0, 2.0], [float(orig_w - 2), 2.0],
                                [float(orig_w - 2), float(orig_h - 2)], [2.0, float(orig_h - 2)]],
                        "text": txt,
                        "score": round(sc, 4),
                    }]
        except Exception:
            pass
    return best


def item_bbox(item: dict) -> tuple[float, float, float, float]:
    """返回单个 OCR 项的外接矩形 (x0, y0, x1, y1)。"""
    box = item.get("box") or ()
    xs = [float(pt[0]) for pt in box]
    ys = [float(pt[1]) for pt in box]
    if not xs or not ys:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


def sort_and_merge_ocr_items(items: list[dict]) -> tuple[list[dict], str]:
    """按自然阅读顺序（自上而下、同行自左向右）排序并合并文本。"""
    if not items:
        return [], ""
    enriched = []
    for it in items:
        x0, y0, x1, y1 = item_bbox(it)
        enriched.append((it, x0, y0, x1, y1, (y0 + y1) * 0.5, max(8.0, y1 - y0)))
    enriched.sort(key=lambda r: (r[5], r[1]))

    lines: list[list] = []
    for row in enriched:
        placed = False
        for line in lines:
            ref_cy = sum(r[5] for r in line) / len(line)
            ref_h = min(row[6], sum(r[6] for r in line) / len(line))
            if abs(row[5] - ref_cy) <= ref_h * 0.55:
                line.append(row)
                placed = True
                break
        if not placed:
            lines.append([row])

    lines.sort(key=lambda ln: sum(r[5] for r in ln) / len(ln))
    ordered_items: list[dict] = []
    merged_lines: list[str] = []
    for ln in lines:
        ln.sort(key=lambda r: r[1])
        ordered_items.extend(r[0] for r in ln)
        merged_lines.append(" ".join(r[0]["text"] for r in ln))
    return ordered_items, "\n".join(merged_lines)


def boxes_in_selection(
    items: list[dict],
    sel_rect: tuple[float, float, float, float],
) -> list[int]:
    """返回与原图选区矩形 (sx0, sy0, sx1, sy1) 相交的所有 OCR 项索引。"""
    sx0, sy0, sx1, sy1 = sel_rect
    if sx0 > sx1:
        sx0, sx1 = sx1, sx0
    if sy0 > sy1:
        sy0, sy1 = sy1, sy0
    hits = []
    for idx, it in enumerate(items):
        x0, y0, x1, y1 = item_bbox(it)
        if x1 >= sx0 and x0 <= sx1 and y1 >= sy0 and y0 <= sy1:
            hits.append(idx)
    return hits


def extract_first_url(text: str) -> str | None:
    """从识别文本中提取首个可打开网址（自动补全 www. 的 https:// 前缀）。"""
    m = _URL_RE.search(str(text or ""))
    if not m:
        return None
    url = m.group(0).rstrip(".,;:!?)]}")
    if url.lower().startswith("www."):
        return "https://" + url
    return url
