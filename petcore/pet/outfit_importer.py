# -*- coding: utf-8 -*-
"""三视图自动抠底切图导入器（零 Qt 依赖，纯 Pillow + 标准库）。

支持将白底/浅灰底的 `FRONT / SIDE / BACK` 水平三视图拼图自动拆分为：
  sprites/outfits/<outfit_id>/正面.png
  sprites/outfits/<outfit_id>/侧面.png
  sprites/outfits/<outfit_id>/背面.png
  sprites/outfits/<outfit_id>/outfit.json

核心要点：
- 仅从图像外边界执行洪水填充（Edge Flood-Fill），完整保留人物内部的白色围裙/白袜/蕾丝；
- 自动跳过顶部标题栏与底部 `FRONT / SIDE / BACK` 英文标签；
- 自动按列投影谷底将左/中/右三视角精准切分并紧裁剪对齐高度。
"""
from collections import deque
import os
import re

from PIL import Image

from petcore import json_store
from petcore.pet.outfits import (
    DEFAULT_ADULT_SCALE,
    FORM_ADULT,
    FORM_CHIBI,
    OUTFIT_META_FILENAME,
    VALID_FORMS,
    outfits_dir_for,
)

_VIEW_NAMES = ("正面", "侧面", "背面")


def sanitize_outfit_id(name: str, fallback: str = "custom_outfit") -> str:
    """将用户输入或文件名规范为安全的文件夹名。"""
    s = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(name or "").strip()).strip("_")
    return (s[:40] or fallback)


def _sample_bg_rgb(px, w: int, h: int) -> tuple[int, int, int]:
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1)]
    rs = sorted(px[x, y][0] for x, y in pts)
    gs = sorted(px[x, y][1] for x, y in pts)
    bs = sorted(px[x, y][2] for x, y in pts)
    mid = len(pts) // 2
    return rs[mid], gs[mid], bs[mid]


def _color_dist(rgb, bg) -> int:
    return max(abs(rgb[0] - bg[0]), abs(rgb[1] - bg[1]), abs(rgb[2] - bg[2]))


def remove_edge_background(img: Image.Image, tol: int = 30) -> Image.Image:
    """从图像四条边界洪水填充去除纯白/浅灰底，完整保留内部白色服饰；若原图已带透明底则直接保留。"""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()
    # 若四条边界绝大多数像素本身已透明，说明是现成透明底 PNG，跳过抠底避免误伤黑发/黑描边
    step_x, step_y = max(1, w // 40), max(1, h // 40)
    border_a = (
        [px[x, 0][3] for x in range(0, w, step_x)]
        + [px[x, h - 1][3] for x in range(0, w, step_x)]
        + [px[0, y][3] for y in range(0, h, step_y)]
        + [px[w - 1, y][3] for y in range(0, h, step_y)]
    )
    if border_a and sum(1 for a in border_a if a <= 10) / float(len(border_a)) >= 0.6:
        return rgba
    bg = _sample_bg_rgb(px, w, h)
    # 仅在背景偏亮或均匀单色时启用抠底
    visited = bytearray(w * h)
    q = deque()

    def _try_push(x: int, y: int):
        idx = y * w + x
        if visited[idx]:
            return
        r, g, b, a = px[x, y]
        if a <= 10 or _color_dist((r, g, b), bg) <= tol:
            visited[idx] = 1
            q.append((x, y))

    for x in range(w):
        _try_push(x, 0)
        _try_push(x, h - 1)
    for y in range(h):
        _try_push(0, y)
        _try_push(w - 1, y)

    while q:
        cx, cy = q.popleft()
        px[cx, cy] = (0, 0, 0, 0)
        if cx > 0:
            _try_push(cx - 1, cy)
        if cx + 1 < w:
            _try_push(cx + 1, cy)
        if cy > 0:
            _try_push(cx, cy - 1)
        if cy + 1 < h:
            _try_push(cx, cy + 1)

    # 1px 边缘柔化：把紧邻透明背景的极浅灰白过渡像素做半透明衰减，消除白边锯齿
    soft_tol = tol + 24
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            d = _color_dist((r, g, b), bg)
            if d < soft_tol and (
                visited[y * w + x - 1] or visited[y * w + x + 1]
                or visited[(y - 1) * w + x] or visited[(y + 1) * w + x]
            ):
                na = int(a * max(0.0, (d - tol) / float(soft_tol - tol)))
                px[x, y] = (r, g, b, na)
    return rgba


def _find_main_vertical_band(rgba: Image.Image) -> tuple[int, int]:
    """按行投影找到主人物所在垂直区间，自动剔除顶部标题文字与底部 FRONT/SIDE/BACK 标签。"""
    w, h = rgba.size
    alpha = rgba.getchannel("A")
    raw = alpha.tobytes()
    row_counts = [0] * h
    for y in range(h):
        row = raw[y * w:(y + 1) * w]
        row_counts[y] = sum(1 for v in row if v > 32)
    min_row = max(4, int(w * 0.012))
    bands = []
    start = None
    for y, cnt in enumerate(row_counts):
        if cnt >= min_row:
            if start is None:
                start = y
        elif start is not None:
            bands.append((start, y))
            start = None
    if start is not None:
        bands.append((start, h))
    if not bands:
        return 0, h
    # 合并中间空隙极小（<= 8px）的相邻带（避免呆毛与头顶之间微小空隙被切断）
    merged = [bands[0]]
    for s, e in bands[1:]:
        ps, pe = merged[-1]
        if s - pe <= max(8, int(h * 0.012)):
            merged[-1] = (ps, e)
        else:
            merged.append((s, e))
    # 取高度最大的主人物区
    best = max(merged, key=lambda b: b[1] - b[0])
    return best[0], best[1]


def _find_col_segments(col_counts: list[int], min_col: int, gap_tol: int) -> list[tuple[int, int]]:
    segs = []
    start = None
    for x, c in enumerate(col_counts):
        if c >= min_col:
            if start is None:
                start = x
        elif start is not None:
            segs.append((start, x))
            start = None
    if start is not None:
        segs.append((start, len(col_counts)))
    if not segs:
        return []
    merged = [segs[0]]
    for s, e in segs[1:]:
        ps, pe = merged[-1]
        if s - pe <= gap_tol:
            merged[-1] = (ps, e)
        else:
            merged.append((s, e))
    return [b for b in merged if (b[1] - b[0]) >= max(24, int(len(col_counts) * 0.06))]


def _find_split_xs(rgba: Image.Image, y0: int, y1: int) -> tuple[int, int, int]:
    """返回 (x0, x1, x2)：自动识别 3 列标准三视图或 4 列（左大头特写 + 右三视图）。"""
    w, _h = rgba.size
    alpha = rgba.crop((0, y0, w, y1)).getchannel("A")
    band_h = max(1, y1 - y0)
    raw = alpha.tobytes()
    col_counts = [0] * w
    for y in range(band_h):
        off = y * w
        for x in range(w):
            if raw[off + x] > 32:
                col_counts[x] += 1

    # 检测 4 列图（如抖音热门「左大头特写 + 右正/侧/背三视图」），自动跳过最左特写列
    segs = _find_col_segments(col_counts, max(4, int(band_h * 0.02)), max(6, int(w * 0.008)))
    if len(segs) == 4:
        x0 = (segs[0][1] + segs[1][0]) // 2
        x1 = (segs[1][1] + segs[2][0]) // 2
        x2 = (segs[2][1] + segs[3][0]) // 2
        return x0, x1, x2

    def _valley(lo_ratio: float, hi_ratio: float) -> int:
        lo = max(1, int(w * lo_ratio))
        hi = min(w - 2, int(w * hi_ratio))
        if hi <= lo:
            return (lo + hi) // 2
        best_val = min(col_counts[lo:hi + 1])
        idxs = [x for x in range(lo, hi + 1) if col_counts[x] == best_val]
        return idxs[len(idxs) // 2]

    return 0, _valley(0.24, 0.44), _valley(0.56, 0.76)


def _keep_main_body(panel: Image.Image, min_ratio: float = 0.04) -> Image.Image:
    """移除与主人物分离的漂浮小装饰/文字碎片（面积 < 最大连通块 min_ratio 的孤立块）。"""
    w, h = panel.size
    alpha = panel.getchannel("A").tobytes()
    visited = bytearray(w * h)
    comps = []
    for y in range(h):
        off = y * w
        for x in range(w):
            idx = off + x
            if visited[idx] or alpha[idx] <= 24:
                continue
            visited[idx] = 1
            q = deque([idx])
            pts = []
            while q:
                cur = q.popleft()
                pts.append(cur)
                cy, cx = divmod(cur, w)
                if cx > 0 and not visited[cur - 1] and alpha[cur - 1] > 24:
                    visited[cur - 1] = 1; q.append(cur - 1)
                if cx + 1 < w and not visited[cur + 1] and alpha[cur + 1] > 24:
                    visited[cur + 1] = 1; q.append(cur + 1)
                if cy > 0 and not visited[cur - w] and alpha[cur - w] > 24:
                    visited[cur - w] = 1; q.append(cur - w)
                if cy + 1 < h and not visited[cur + w] and alpha[cur + w] > 24:
                    visited[cur + w] = 1; q.append(cur + w)
            comps.append(pts)
    if len(comps) <= 1:
        return panel
    max_sz = max(len(c) for c in comps)
    thresh = max(12, int(max_sz * min_ratio))
    out = panel.copy()
    px = out.load()
    for c in comps:
        if len(c) < thresh:
            for cur in c:
                cy, cx = divmod(cur, w)
                px[cx, cy] = (0, 0, 0, 0)
    return out


def _trim_panel(panel: Image.Image, pad: int = 6, max_h: int = 720) -> Image.Image:
    """对单视角去孤立噪点、紧裁剪并按上限等比缩放。"""
    cleaned = _keep_main_body(panel)
    y0, y1 = _find_main_vertical_band(cleaned)
    sub = cleaned.crop((0, y0, cleaned.width, y1))
    bbox = sub.getbbox()
    if bbox:
        sub = sub.crop(bbox)
    out = Image.new("RGBA", (sub.width + pad * 2, sub.height + pad * 2), (0, 0, 0, 0))
    out.paste(sub, (pad, pad))
    if max_h and out.height > max_h:
        nw = max(1, int(round(out.width * max_h / float(out.height))))
        out = out.resize((nw, max_h), Image.Resampling.LANCZOS)
    return out


def split_turnaround_image(
    image_path: str,
    bg_tol: int = 30,
    max_h: int = 720,
    crop_ratios: tuple[float, float, float, float] | None = None,
) -> dict[str, Image.Image]:
    """将白底三视图（含 4 列左特写图或设定页子区域）拆分为 正面/侧面/背面。"""
    with Image.open(image_path) as src:
        if crop_ratios is not None:
            lx, ty, rx, by = crop_ratios
            sw, sh = src.size
            src = src.crop((int(sw * lx), int(sh * ty), int(sw * rx), int(sh * by)))
        rgba = remove_edge_background(src, tol=bg_tol)
    y0, y1 = _find_main_vertical_band(rgba)
    x0, x1, x2 = _find_split_xs(rgba, y0, y1)
    boxes = [(x0, y0, x1, y1), (x1, y0, x2, y1), (x2, y0, rgba.width, y1)]
    return {
        name: _trim_panel(rgba.crop(box), pad=6, max_h=max_h)
        for name, box in zip(_VIEW_NAMES, boxes)
    }


def import_turnaround_sheet(
    sprite_dir: str,
    image_path: str,
    outfit_id: str,
    label: str,
    *,
    form: str = FORM_ADULT,
    scale_hint: float | None = None,
    lines: list[str] | None = None,
    bg_tol: int = 30,
    max_h: int = 720,
    crop_ratios: tuple[float, float, float, float] | None = None,
) -> dict:
    """一键从三视图导入新套装到 sprites/outfits/<outfit_id>/，返回元数据摘要。"""
    oid = sanitize_outfit_id(outfit_id)
    fm = form if form in VALID_FORMS else FORM_CHIBI
    sc = float(scale_hint) if scale_hint is not None else (DEFAULT_ADULT_SCALE if fm == FORM_ADULT else 1.0)
    target_dir = os.path.join(outfits_dir_for(sprite_dir), oid)
    os.makedirs(target_dir, exist_ok=True)
    panels = split_turnaround_image(image_path, bg_tol=bg_tol, max_h=max_h, crop_ratios=crop_ratios)
    saved = {}
    for name, im in panels.items():
        p = os.path.join(target_dir, f"{name}.webp")
        im.save(p, "WEBP", quality=92, method=6)
        stale_png = os.path.join(target_dir, f"{name}.png")
        if os.path.isfile(stale_png):
            try:
                os.remove(stale_png)
            except OSError:
                pass
        saved[name] = (p, im.size)
    default_lines = (
        ["变身成人形态啦～这样陪你是不是更有安全感？", "长高了一点，但还是你的大肥鱼哦～"]
        if fm == FORM_ADULT else [f"换上「{label}」啦，好看吗？"]
    )
    meta = {
        "label": str(label or oid).strip() or oid,
        "form": fm,
        "scale_hint": round(sc, 3),
        "lines": list(lines) if lines else default_lines,
    }
    json_store.save(os.path.join(target_dir, OUTFIT_META_FILENAME), meta)
    return {"id": oid, "dir": target_dir, "meta": meta, "views": saved}
