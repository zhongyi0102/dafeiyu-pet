# -*- coding: utf-8 -*-
"""本地毫秒级「看屏找空位」防遮挡引擎（零 Qt 依赖、零 token、纯 Pillow）。

核心升级（局部极差 Ink-Map + 动态空白列整队排版）：
1. 降采样至 480w 灰度图，先抹平宠物自身占位（防未开截屏隐藏时「自己躲自己」）；
2. 用 3×3 邻域极差 (MaxFilter - MinFilter >= 6) 构建「UI 内容覆盖图 (Ink-Map)」：
   连白底上的极浅灰按钮框 (#F3F4F6) 和浅灰小字都能 100% 检出，只有真正的纯色留白才为 0；
3. 不再写死贴屏幕最外缘 x=16（避免压住软件左侧目录栏与右上角面板），而是全屏扫描
   真正的零内容空白竖列/空白块，在空白带内部做垂直/水平对齐列队，严格零遮挡文字！
"""
from PIL import Image, ImageChops, ImageDraw, ImageFilter

_TOP_BAR_PX = 52
_STAY_INK_THRESH = 0.015  # 当前位置内容像素占比 <= 1.5% 视为已在纯空白区


def _pet_body_dims(p: dict) -> tuple[int, int, int]:
    pw, ph = max(40, int(p["w"])), max(40, int(p["h"]))
    bh = max(0, int(p.get("bubble_h", 0)))
    by_off = min(bh, max(0, ph - 40))
    return pw, ph, by_off


def _erase_self_rects(gray: Image.Image, rects_g: list[tuple[int, int, int, int]]):
    """用每个宠物矩形外缘采样到的背景中位灰度覆盖其内部，防止自身被误判为 UI 内容。"""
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
        if samples:
            samples.sort()
            dr.rectangle((x0, y0, x1, y1), fill=int(samples[len(samples) // 2]))


def _dominant_bg_luma(gray: Image.Image) -> int:
    """用直方图取全屏占比最高的主背景灰度（如浅色界面 255 纯白、深色界面 ~24 深灰）。"""
    hist = gray.histogram()
    # 按 4 灰度分桶找峰值桶中心，抗轻微压缩抖动
    best_sum, best_idx = -1, 255
    for i in range(0, 256, 2):
        s = sum(hist[max(0, i - 1):min(256, i + 3)])
        if s > best_sum:
            best_sum, best_idx = s, min(255, i + 1)
    return best_idx


def _build_ink_integral(
    img: Image.Image,
    target_w: int = 480,
    exclude_rects_norm: list[tuple[float, float, float, float]] | None = None,
):
    """构建 UI 内容覆盖率二维积分图：文字/细分割线 (span>=4) 或异色侧边栏/卡片底色 (|v-bg|>=5) 均记 1。"""
    sw, sh = img.size
    gw = max(64, min(int(target_w), sw))
    gh = max(48, int(round(sh * gw / float(max(1, sw)))))
    gray = img.convert("L").resize((gw, gh), Image.Resampling.BILINEAR)
    if exclude_rects_norm:
        rects_g = [
            (int(lx * gw), int(ty * gh), int(rx * gw), int(by * gh))
            for lx, ty, rx, by in exclude_rects_norm
        ]
        _erase_self_rects(gray, rects_g)

    bg_luma = _dominant_bg_luma(gray)
    graw = gray.tobytes()
    hi = gray.filter(ImageFilter.MaxFilter(3))
    lo = gray.filter(ImageFilter.MinFilter(3))
    sraw = ImageChops.subtract(hi, lo).tobytes()

    integ = [[0] * (gw + 1) for _ in range(gh + 1)]
    for y in range(gh):
        row_off = y * gw
        prev = integ[y]
        curr = integ[y + 1]
        run = 0
        for x in range(gw):
            idx = row_off + x
            if sraw[idx] >= 4 or abs(graw[idx] - bg_luma) >= 5:
                run += 1
            curr[x + 1] = prev[x + 1] + run
    return integ, gw, gh


def _rect_ink_ratio(integ, gx0: int, gy0: int, gx1: int, gy1: int) -> float:
    """返回矩形内 UI 内容像素占比 ∈ [0.0, 1.0]（0.0 表示 100% 纯净空白）。"""
    area = max(1, (gx1 - gx0) * (gy1 - gy0))
    cnt = integ[gy1][gx1] - integ[gy0][gx1] - integ[gy1][gx0] + integ[gy0][gx0]
    return cnt / float(area)


def _ring_ink_ratio(integ, gw: int, gh: int, gx0: int, gy0: int, gx1: int, gy1: int, pad: int = 5) -> float:
    ox0, oy0 = max(0, gx0 - pad), max(0, gy0 - pad)
    ox1, oy1 = min(gw, gx1 + pad), min(gh, gy1 + pad)
    outer = integ[oy1][ox1] - integ[oy0][ox1] - integ[oy1][ox0] + integ[oy0][ox0]
    inner = integ[gy1][gx1] - integ[gy0][gx1] - integ[gy1][gx0] + integ[gy0][gx0]
    area = max(1, (ox1 - ox0) * (oy1 - oy0) - (gx1 - gx0) * (gy1 - gy0))
    return max(0.0, outer - inner) / float(area)


def _cur_pos_ink(integ, gw: int, gh: int, gx0: int, gy0: int, gx1: int, gy1: int, mask_self: bool) -> float:
    return _ring_ink_ratio(integ, gw, gh, gx0, gy0, gx1, gy1) if mask_self else _rect_ink_ratio(integ, gx0, gy0, gx1, gy1)


def _overlaps_any(rx: int, ry: int, rw: int, rh: int, taken: list[tuple[int, int, int, int]], pad: int = 16) -> bool:
    for tx, ty, tw, th in taken:
        if (rx < tx + tw + pad and rx + rw + pad > tx
                and ry < ty + th + pad and ry + rh + pad > ty):
            return True
    return False


def _try_pack_column(subset, integ, gw, gh, screen_rect, fixed):
    """在全屏动态扫描能同时容纳 subset 多只宠物竖排对齐的最纯净空白列（不写死 x=16！）。"""
    sl, st, sw, sh = screen_rect
    sx, sy = gw / float(sw), gh / float(sh)
    gap = 14
    dims = [_pet_body_dims(p) for p in subset]
    max_w = max(pw for pw, _, _ in dims)
    total_h = sum(ph - by for _, ph, by in dims) + gap * max(0, len(subset) - 1)
    if total_h > sh - _TOP_BAR_PX - 12:
        return None
    bw_g = max(2, min(gw - 1, int(round(max_w * sx))))
    bh_g = max(2, min(gh - 1, int(round(total_h * sy))))
    min_gy = max(0, min(gh - bh_g, int(round(_TOP_BAR_PX * sy))))

    mean_cx = sum(int(p.get("x", sl)) for p in subset) / float(len(subset))
    best_score, best_col = 1e18, None
    for gx in range(0, max(1, gw - bw_g + 1), 6):
        col_x = sl + int(round(gx / sx))
        for gy in range(min_gy, max(min_gy + 1, gh - bh_g + 1), 6):
            ink = _rect_ink_ratio(integ, gx, gy, gx + bw_g, gy + bh_g)
            if ink > 0.03:  # 整队竖列只接受 <= 3% 的极净空白走廊
                continue
            start_y = st + int(round(gy / sy))
            placements, ok = [], True
            cy = start_y
            for p, (pw, ph, by) in zip(subset, dims):
                lx = max(sl, min(sl + sw - pw, col_x + (max_w - pw) // 2))
                ly = max(st - by, min(st + sh - ph, cy - by))
                rect = (lx, ly + by, pw, ph - by)
                if _overlaps_any(rect[0], rect[1], rect[2], rect[3], fixed, pad=14):
                    ok = False
                    break
                placements.append((str(p["id"]), lx, ly, rect))
                cy += (ph - by) + gap
            if not ok:
                continue
            # 同为纯空白时，强烈偏好离本组宠物当前 X 最近的空白走廊，禁止横穿屏幕中央
            dist_x = abs(col_x - mean_cx) / float(max(1, sw)) * 0.05
            ny = (gy + bh_g * 0.5) / float(gh)
            score = ink + dist_x + (1.0 - ny) * 0.002
            if score < best_score:
                best_score, best_col = score, placements
    return best_col


def _pick_spot_for_pet(p, integ, gw, gh, screen_rect, taken, force_move, mask_self=False):
    sl, st, sw, sh = screen_rect
    sx, sy = gw / float(sw), gh / float(sh)
    pw, ph, by_off = _pet_body_dims(p)
    body_h = max(40, ph - by_off)
    cx, cy = int(p.get("x", sl)), int(p.get("y", st))

    bw_g = max(2, min(gw - 1, int(round(pw * sx))))
    bh_g = max(2, min(gh - 1, int(round(body_h * sy))))
    min_gy = max(0, min(gh - bh_g - 1, int(round(_TOP_BAR_PX * sy))))

    cur_gx = max(0, min(gw - bw_g, int(round((cx - sl) * sx))))
    cur_gy = max(0, min(gh - bh_g, int(round((cy + by_off - st) * sy))))
    cur_ink = _cur_pos_ink(integ, gw, gh, cur_gx, cur_gy, cur_gx + bw_g, cur_gy + bh_g, mask_self)
    if (not force_move and cur_ink <= _STAY_INK_THRESH
            and (cy + by_off) >= st + _TOP_BAR_PX - 12
            and not _overlaps_any(cx, cy + by_off, pw, body_h, taken)):
        return (cx, cy), (cx, cy + by_off, pw, body_h)

    best_score, best_xy = 1e18, (cx, cy)
    for gy in range(min_gy, max(min_gy + 1, gh - bh_g + 1), 6):
        for gx in range(0, max(1, gw - bw_g + 1), 6):
            ink = _rect_ink_ratio(integ, gx, gy, gx + bw_g, gy + bh_g)
            lx = max(sl, min(sl + sw - pw, sl + int(round(gx / sx))))
            ly = max(st - by_off, min(st + sh - ph, st + int(round(gy / sy)) - by_off))
            if _overlaps_any(lx, ly + by_off, pw, body_h, taken):
                continue
            # ink (0~1) 乘以 100 作为绝对主导，确保 0% 纯空白永远战胜任何带浅灰小字的边缘位置
            nx = (gx + bw_g * 0.5) / float(gw)
            ny = (gy + bh_g * 0.5) / float(gh)
            tie = (1.0 - abs(nx - 0.5) * 2.0) * 0.18 + (1.0 - ny) * 0.10
            dist_tie = (abs(lx - cx) + abs(ly - cy)) / float(max(sw, sh)) * 0.12
            score = ink * 100.0 + tie + dist_tie
            if score < best_score:
                best_score, best_xy = score, (lx, ly)
    return best_xy, (best_xy[0], best_xy[1] + body_off_safe(by_off), pw, body_h)


def body_off_safe(by_off: int) -> int:
    return max(0, int(by_off))


def _assign_slots_nearest(pets: list[dict], slots: list[tuple[int, int]]) -> dict[str, tuple[int, int]]:
    """将找出的空白槽位按最短移动距离就近分配给各宠物，彻底避免左右对调横穿屏幕中央晃眼。"""
    rem_slots = list(slots)
    assigned: dict[str, tuple[int, int]] = {}
    # 距离所有槽位最远的宠物优先挑最近槽位，减少交叉
    for p in pets:
        pid = str(p["id"])
        cx, cy = int(p.get("x", 0)), int(p.get("y", 0))
        best_i = min(
            range(len(rem_slots)),
            key=lambda i: (rem_slots[i][0] - cx) ** 2 + (rem_slots[i][1] - cy) ** 2,
        )
        assigned[pid] = rem_slots.pop(best_i)
    return assigned


def find_empty_spots(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pets: list[dict],
    *,
    force_move: bool = False,
    mask_self: bool = True,
    fixed_rects: list[tuple[int, int, int, int]] | None = None,
) -> dict[str, tuple[int, int]]:
    """为多只宠物动态寻找屏幕上真正的零遮挡空白带并就近整齐列队。"""
    if not pets:
        return {}
    sl, st, sw, sh = screen_rect
    if sw <= 0 or sh <= 0:
        return {}
    # 先在不涂白自身的原始积分图上检查每只宠物的外围环带，判断谁正压在侧边栏/文字上
    raw_integ, gw, gh = _build_ink_integral(screen_img, target_w=480, exclude_rects_norm=None)
    sx, sy = gw / float(sw), gh / float(sh)
    excl = []
    dirty_blind_rects = []
    for p in pets:
        pw, ph, by_off = _pet_body_dims(p)
        cx, cy = int(p.get("x", sl)), int(p.get("y", st))
        gx0 = max(0, min(gw - 2, int(round((cx - sl) * sx))))
        gy0 = max(0, min(gh - 2, int(round((cy + by_off - st) * sy))))
        gx1 = max(gx0 + 1, min(gw, int(round((cx + pw - sl) * sx))))
        gy1 = max(gy0 + 1, min(gh, int(round((cy + ph - st) * sy))))
        ring_ink = _ring_ink_ratio(raw_integ, gw, gh, gx0, gy0, gx1, gy1)
        if mask_self and ring_ink <= _STAY_INK_THRESH:
            # 周围环带确实是纯空白：抹平自身精灵，允许继续留在该空白区
            excl.append((
                max(0.0, (cx - sl) / float(sw)),
                max(0.0, (cy + by_off - st) / float(sh)),
                min(1.0, (cx + pw - sl) / float(sw)),
                min(1.0, (cy + ph - st) / float(sh)),
            ))
        elif mask_self:
            # 周围环带有文字/侧边栏底色：此处背后极大概率有 UI 内容，禁止涂白骗宠物留下
            dirty_blind_rects.append((cx, cy + by_off, pw, ph - by_off))

    integ = _build_ink_integral(screen_img, target_w=480, exclude_rects_norm=excl)[0] if excl else raw_integ
    fixed = list(fixed_rects or ())

    if not force_move and not dirty_blind_rects:
        cur_taken, all_clean = list(fixed), True
        for p in pets:
            pw, ph, by = _pet_body_dims(p)
            cx, cy = int(p.get("x", sl)), int(p.get("y", st))
            if (cy + by) < st + _TOP_BAR_PX - 12 or _overlaps_any(cx, cy + by, pw, ph - by, cur_taken, pad=10):
                all_clean = False
                break
            gx0 = max(0, min(gw - 2, int(round((cx - sl) * sx))))
            gy0 = max(0, min(gh - 2, int(round((cy + by - st) * sy))))
            gx1 = max(gx0 + 1, min(gw, int(round((cx + pw - sl) * sx))))
            gy1 = max(gy0 + 1, min(gh, int(round((cy + ph - st) * sy))))
            if _rect_ink_ratio(integ, gx0, gy0, gx1, gy1) > _STAY_INK_THRESH:
                all_clean = False
                break
            cur_taken.append((cx, cy + by, pw, ph - by))
        if all_clean:
            return {str(p["id"]): (int(p.get("x", sl)), int(p.get("y", st))) for p in pets}

    # 按宠物当前所在左/右半屏分组就近找空白走廊，绝不把左边宠物强行拽过中间正文去右边合队
    mid_x = sl + sw * 0.5
    left_grp = [p for p in pets if (int(p.get("x", sl)) + int(p.get("w", 100)) * 0.5) < mid_x]
    right_grp = [p for p in pets if p not in left_grp]
    results: dict[str, tuple[int, int]] = {}
    taken = list(fixed)
    for grp in (left_grp, right_grp):
        if not grp:
            continue
        grp_slots: list[tuple[int, int]] = []
        rem = list(grp)
        while len(rem) >= 2:
            packed = _try_pack_column(rem, integ, gw, gh, screen_rect, taken)
            if packed is None and len(rem) >= 3:
                packed = _try_pack_column(rem[:2], integ, gw, gh, screen_rect, taken)
            if packed is None:
                break
            done_ids = set()
            for pid, lx, ly, rect in packed:
                grp_slots.append((lx, ly))
                taken.append(rect)
                done_ids.add(pid)
            rem = [p for p in rem if str(p["id"]) not in done_ids]
        for p in rem:
            xy, rect = _pick_spot_for_pet(p, integ, gw, gh, screen_rect, taken, force_move=True, mask_self=False)
            grp_slots.append(xy)
            taken.append(rect)
        results.update(_assign_slots_nearest(grp, grp_slots))
    return results
