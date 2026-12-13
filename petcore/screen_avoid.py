# -*- coding: utf-8 -*-
"""本地毫秒级「看屏找空位」防遮挡引擎（零 Qt 依赖、零 token、纯 Pillow）。

原理：
1. 将屏幕截图降采样到低分辨率灰度图；若传入宠物自身占位矩形，先用周围背景中位色抹平
   宠物自身轮廓（彻底避免未开截屏隐藏时「自己躲自己」）；
2. 根据画面整体明暗（浅色/深色主题）自适应边缘噪声阈值，再用 FIND_EDGES + 二维积分图
   O(1) 评估任意候选矩形的画面复杂度；
3. 结合顶部标题栏避让、边缘留白偏好、稳态惯性与多宠防重叠，挑选最佳空白落脚点。
"""
from PIL import Image, ImageDraw, ImageFilter

_TOP_BAR_PX = 52
_STAY_EDGE_THRESH = 10.5
_MIN_IMPROVE_DELTA = 5.5


def _erase_self_rects(gray: Image.Image, rects_g: list[tuple[int, int, int, int]]):
    """用每个宠物矩形外缘采样到的背景中位灰度覆盖其内部，防止自身被误判为文字。"""
    if not rects_g:
        return
    gw, gh = gray.size
    px = gray.load()
    dr = ImageDraw.Draw(gray)
    for gx0, gy0, gx1, gy1 in rects_g:
        x0, y0 = max(0, gx0 - 1), max(0, gy0 - 1)
        x1, y1 = min(gw - 1, gx1 + 1), min(gh - 1, gy1 + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        samples = []
        if y0 > 0:
            samples.extend(px[x, y0 - 1] for x in range(x0, x1 + 1, 2))
        if y1 + 1 < gh:
            samples.extend(px[x, y1 + 1] for x in range(x0, x1 + 1, 2))
        if x0 > 0:
            samples.extend(px[x0 - 1, y] for y in range(y0, y1 + 1, 2))
        if x1 + 1 < gw:
            samples.extend(px[x1 + 1, y] for y in range(y0, y1 + 1, 2))
        if not samples:
            continue
        samples.sort()
        fill = int(samples[len(samples) // 2])
        dr.rectangle((x0, y0, x1, y1), fill=fill)


def _build_edge_integral(
    img: Image.Image,
    target_w: int = 240,
    exclude_rects_norm: list[tuple[float, float, float, float]] | None = None,
):
    """返回 (integral_2d, gw, gh)；暗色主题自动调低噪点门槛以识别深灰文字。"""
    sw, sh = img.size
    gw = max(32, min(int(target_w), sw))
    gh = max(24, int(round(sh * gw / float(max(1, sw)))))
    gray = img.convert("L").resize((gw, gh), Image.Resampling.BILINEAR)
    if exclude_rects_norm:
        rects_g = [
            (int(lx * gw), int(ty * gh), int(rx * gw), int(by * gh))
            for lx, ty, rx, by in exclude_rects_norm
        ]
        _erase_self_rects(gray, rects_g)

    graw = gray.tobytes()
    mean_luma = sum(graw[::7]) / float(max(1, len(graw[::7])))
    noise_floor = 10 if mean_luma < 85.0 else 14

    edges = gray.filter(ImageFilter.FIND_EDGES)
    raw = edges.tobytes()
    integ = [[0] * (gw + 1) for _ in range(gh + 1)]
    for y in range(gh):
        row_off = y * gw
        prev = integ[y]
        curr = integ[y + 1]
        run = 0
        for x in range(gw):
            v = raw[row_off + x]
            run += v if v >= noise_floor else 0
            curr[x + 1] = prev[x + 1] + run
    return integ, gw, gh


def _rect_mean_edge(integ, gx0: int, gy0: int, gx1: int, gy1: int) -> float:
    area = max(1, (gx1 - gx0) * (gy1 - gy0))
    total = integ[gy1][gx1] - integ[gy0][gx1] - integ[gy1][gx0] + integ[gy0][gx0]
    return total / float(area)


def _overlaps_any(rx: int, ry: int, rw: int, rh: int, taken: list[tuple[int, int, int, int]], pad: int = 16) -> bool:
    for tx, ty, tw, th in taken:
        if (rx < tx + tw + pad and rx + rw + pad > tx
                and ry < ty + th + pad and ry + rh + pad > ty):
            return True
    return False


def _ring_mean_edge(integ, gw: int, gh: int, gx0: int, gy0: int, gx1: int, gy1: int, pad: int = 3) -> float:
    """读取矩形外围环带的边缘密度（当内部被 mask_self 涂白时，靠周围背景判断背后是否压在内容区）。"""
    ox0, oy0 = max(0, gx0 - pad), max(0, gy0 - pad)
    ox1, oy1 = min(gw, gx1 + pad), min(gh, gy1 + pad)
    outer_sum = integ[oy1][ox1] - integ[oy0][ox1] - integ[oy1][ox0] + integ[oy0][ox0]
    inner_sum = integ[gy1][gx1] - integ[gy0][gx1] - integ[gy1][gx0] + integ[gy0][gx0]
    ring_area = max(1, (ox1 - ox0) * (oy1 - oy0) - (gx1 - gx0) * (gy1 - gy0))
    return max(0.0, outer_sum - inner_sum) / float(ring_area)


def _cur_pos_edge(integ, gw: int, gh: int, gx0: int, gy0: int, gx1: int, gy1: int, mask_self: bool) -> float:
    """评估宠物当前位置是否挡字：未涂白直接读内部，已涂白则读外围环带避免恒为 0 的自欺欺人。"""
    if mask_self:
        return _ring_mean_edge(integ, gw, gh, gx0, gy0, gx1, gy1, pad=3)
    return _rect_mean_edge(integ, gx0, gy0, gx1, gy1)


def _pick_spot_for_pet(p, integ, gw, gh, screen_rect, taken, force_move, mask_self=False):
    sl, st, sw, sh = screen_rect
    scale_x, scale_y = gw / float(sw), gh / float(sh)
    pw, ph = max(40, int(p["w"])), max(40, int(p["h"]))
    bh = max(0, int(p.get("bubble_h", 0)))
    cx, cy = int(p.get("x", sl)), int(p.get("y", st))

    body_y_off = min(bh, max(0, ph - 40))
    body_h = max(40, ph - body_y_off)
    bw_g = max(2, min(gw - 1, int(round(pw * scale_x))))
    bh_g = max(2, min(gh - 1, int(round(body_h * scale_y))))
    min_gy = max(0, min(gh - bh_g - 1, int(round(_TOP_BAR_PX * scale_y))))

    cur_gx = max(0, min(gw - bw_g, int(round((cx - sl) * scale_x))))
    cur_gy = max(0, min(gh - bh_g, int(round((cy + body_y_off - st) * scale_y))))
    cur_edge = _cur_pos_edge(integ, gw, gh, cur_gx, cur_gy, cur_gx + bw_g, cur_gy + bh_g, mask_self)
    cur_ok = (
        not force_move
        and cur_edge <= _STAY_EDGE_THRESH
        and (cy + body_y_off) >= st + _TOP_BAR_PX - 12
        and not _overlaps_any(cx, cy + body_y_off, pw, body_h, taken)
    )
    if cur_ok:
        return (cx, cy), (cx, cy + body_y_off, pw, body_h)

    best_score, best_xy, best_edge = 1e18, (cx, cy), cur_edge
    for gy in range(min_gy, max(min_gy + 1, gh - bh_g + 1), 4):
        for gx in range(0, max(1, gw - bw_g + 1), 4):
            edge = _rect_mean_edge(integ, gx, gy, gx + bw_g, gy + bh_g)
            lx = max(sl, min(sl + sw - pw, sl + int(round(gx / scale_x))))
            ly = max(st - bh, min(st + sh - ph, st + int(round(gy / scale_y)) - body_y_off))
            if _overlaps_any(lx, ly + body_y_off, pw, body_h, taken):
                continue
            nx = (gx + bw_g * 0.5) / float(gw)
            ny = (gy + bh_g * 0.5) / float(gh)
            center_pen = (1.0 - abs(nx - 0.5) * 2.0) * 2.4 + (1.0 - ny) * 1.2
            dist_pen = (abs(lx - cx) + abs(ly - cy)) / float(max(sw, sh)) * 1.5
            score = edge + center_pen + dist_pen
            if score < best_score:
                best_score, best_xy, best_edge = score, (lx, ly), edge

    if not force_move and (cur_edge - best_edge) < _MIN_IMPROVE_DELTA and not _overlaps_any(cx, cy + body_y_off, pw, body_h, taken):
        best_xy = (cx, cy)
    return best_xy, (best_xy[0], best_xy[1] + body_y_off, pw, body_h)


def _pet_body_dims(p: dict) -> tuple[int, int, int]:
    pw, ph = max(40, int(p["w"])), max(40, int(p["h"]))
    bh = max(0, int(p.get("bubble_h", 0)))
    by_off = min(bh, max(0, ph - 40))
    return pw, ph, by_off


def _build_vertical_lane(pets, lane_x: int, screen_rect, align_right: bool = True):
    """生成沿左/右侧竖排的对齐队形（中心线严格对齐，等间距垂直居中于留白带）。"""
    sl, st, sw, sh = screen_rect
    gap = 14
    dims = [_pet_body_dims(p) for p in pets]
    total_h = sum(ph - by for _, ph, by in dims) + gap * max(0, len(pets) - 1)
    if total_h > (sh - _TOP_BAR_PX - 16):
        return None
    cur_y = st + _TOP_BAR_PX + max(8, (sh - _TOP_BAR_PX - total_h) // 2)
    max_w = max(pw for pw, _, _ in dims)
    col_cx = (lane_x - max_w // 2) if align_right else (lane_x + max_w // 2)
    out = []
    for p, (pw, ph, by) in zip(pets, dims):
        lx = max(sl, min(sl + sw - pw, col_cx - pw // 2))
        ly = max(st - by, min(st + sh - ph, cur_y - by))
        out.append((str(p["id"]), lx, ly, (lx, ly + by, pw, ph - by)))
        cur_y += (ph - by) + gap
    return out


def _build_bottom_lane(pets, screen_rect):
    """生成紧贴屏幕底部任务栏上方的横排对齐队形（脚底严格齐平，等间距靠右排列）。"""
    sl, st, sw, sh = screen_rect
    gap = 18
    dims = [_pet_body_dims(p) for p in pets]
    total_w = sum(pw for pw, _, _ in dims) + gap * max(0, len(pets) - 1)
    if total_w > sw - 32:
        return None
    cur_x = max(sl + 16, sl + sw - 20 - total_w)
    out = []
    for p, (pw, ph, by) in zip(pets, dims):
        lx = max(sl, min(sl + sw - pw, cur_x))
        ly = max(st - by, st + sh - ph - 8)
        out.append((str(p["id"]), lx, ly, (lx, ly + by, pw, ph - by)))
        cur_x += pw + gap
    return out


def _pick_best_formation(pets, integ, gw, gh, screen_rect, fixed_rects):
    """在右侧竖排 / 底部横排 / 左侧竖排 / 左右对称双列中挑出最空白且无重叠的整齐队形。"""
    sl, st, sw, sh = screen_rect
    scale_x, scale_y = gw / float(sw), gh / float(sh)
    cands = []
    for lane in (
        _build_vertical_lane(pets, sl + sw - 16, screen_rect, align_right=True),
        _build_bottom_lane(pets, screen_rect),
        _build_vertical_lane(pets, sl + 16, screen_rect, align_right=False),
    ):
        if lane:
            cands.append(lane)
    if len(pets) >= 2:
        mid = len(pets) // 2
        left_p = _build_vertical_lane(pets[:mid], sl + 16, screen_rect, align_right=False)
        right_p = _build_vertical_lane(pets[mid:], sl + sw - 16, screen_rect, align_right=True)
        if left_p and right_p:
            cands.append(left_p + right_p)

    best_score, best_lane = 1e18, None
    for lane in cands:
        if any(_overlaps_any(r[0], r[1], r[2], r[3], fixed_rects, pad=12) for _, _, _, r in lane):
            continue
        scores = []
        for _, _lx, _ly, (rx, ry, rw, rh) in lane:
            gx0 = max(0, min(gw - 2, int(round((rx - sl) * scale_x))))
            gy0 = max(0, min(gh - 2, int(round((ry - st) * scale_y))))
            gx1 = max(gx0 + 1, min(gw, int(round((rx + rw - sl) * scale_x))))
            gy1 = max(gy0 + 1, min(gh, int(round((ry + rh - st) * scale_y))))
            scores.append(_rect_mean_edge(integ, gx0, gy0, gx1, gy1))
        avg_edge = sum(scores) / float(len(scores))
        if avg_edge < best_score:
            best_score, best_lane = avg_edge, lane
    # 仅当整齐队形的平均遮挡度足够干净（<= 14.0）时采用，否则回退逐只精细找空位
    if best_lane is not None and best_score <= 14.0:
        return {pid: (lx, ly) for pid, lx, ly, _ in best_lane}
    return None


def find_empty_spots(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pets: list[dict],
    *,
    force_move: bool = False,
    mask_self: bool = True,
    fixed_rects: list[tuple[int, int, int, int]] | None = None,
) -> dict[str, tuple[int, int]]:
    """为多只宠物寻找屏幕上最空白、整齐且互不重叠的落脚点。"""
    if not pets:
        return {}
    sl, st, sw, sh = screen_rect
    if sw <= 0 or sh <= 0:
        return {}
    excl = []
    if mask_self:
        for p in pets:
            pw, ph, by_off = _pet_body_dims(p)
            cx, cy = int(p.get("x", sl)), int(p.get("y", st))
            excl.append((
                max(0.0, (cx - sl) / float(sw)),
                max(0.0, (cy + by_off - st) / float(sh)),
                min(1.0, (cx + pw - sl) / float(sw)),
                min(1.0, (cy + ph - st) / float(sh)),
            ))
    integ, gw, gh = _build_edge_integral(screen_img, target_w=240, exclude_rects_norm=excl)
    fixed = list(fixed_rects or ())

    # 非强制模式下：若所有宠物当前已在干净空白区且无重叠，整队保持原地不动（防频繁晃眼）
    if not force_move:
        scale_x, scale_y = gw / float(sw), gh / float(sh)
        cur_taken = list(fixed)
        all_clean = True
        for p in pets:
            pw, ph, by = _pet_body_dims(p)
            cx, cy = int(p.get("x", sl)), int(p.get("y", st))
            if (cy + by) < st + _TOP_BAR_PX - 12 or _overlaps_any(cx, cy + by, pw, ph - by, cur_taken, pad=10):
                all_clean = False
                break
            gx0 = max(0, min(gw - 2, int(round((cx - sl) * scale_x))))
            gy0 = max(0, min(gh - 2, int(round((cy + by - st) * scale_y))))
            gx1 = max(gx0 + 1, min(gw, int(round((cx + pw - sl) * scale_x))))
            gy1 = max(gy0 + 1, min(gh, int(round((cy + ph - st) * scale_y))))
            if _cur_pos_edge(integ, gw, gh, gx0, gy0, gx1, gy1, mask_self) > _STAY_EDGE_THRESH:
                all_clean = False
                break
            cur_taken.append((cx, cy + by, pw, ph - by))
        if all_clean:
            return {str(p["id"]): (int(p.get("x", sl)), int(p.get("y", st))) for p in pets}

    # 多只宠物优先采用「整队对齐停靠」（右竖排 / 底横排 / 左竖排 / 左右对称）
    if len(pets) >= 2:
        formed = _pick_best_formation(pets, integ, gw, gh, screen_rect, fixed)
        if formed is not None:
            return formed

    results: dict[str, tuple[int, int]] = {}
    taken: list[tuple[int, int, int, int]] = list(fixed)
    for p in pets:
        xy, rect = _pick_spot_for_pet(p, integ, gw, gh, screen_rect, taken, force_move, mask_self=mask_self)
        results[str(p["id"])] = xy
        taken.append(rect)
    return results
