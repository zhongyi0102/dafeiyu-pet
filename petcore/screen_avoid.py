# -*- coding: utf-8 -*-
"""本地毫秒级「看屏找空位」防遮挡引擎（零 Qt 依赖、零 token、纯 Pillow）。

原理：
1. 将屏幕截图降采样到低分辨率灰度图并用 FIND_EDGES 提取文字/按钮/图标边缘能量；
2. 构建二维积分图，O(1) 评估任意候选矩形内的画面复杂度（越接近 0 越空白）；
3. 结合顶部标题栏避让、边缘留白偏好、当前位置稳态惯性及多宠互斥防重叠，
   为每只宠物挑选最不遮挡屏幕内容的空白落脚点。
"""
from PIL import Image, ImageFilter

_TOP_BAR_PX = 52
_STAY_EDGE_THRESH = 7.5
_MIN_IMPROVE_DELTA = 4.5


def _build_edge_integral(img: Image.Image, target_w: int = 240):
    """返回 (integral_2d, gw, gh, sx, sy)，integral[y+1][x+1] 为 [0..x, 0..y] 边缘能量和。"""
    sw, sh = img.size
    gw = max(32, min(int(target_w), sw))
    gh = max(24, int(round(sh * gw / float(max(1, sw)))))
    gray = img.convert("L").resize((gw, gh), Image.Resampling.BILINEAR)
    edges = gray.filter(ImageFilter.FIND_EDGES)
    raw = edges.tobytes()

    integ = [[0] * (gw + 1) for _ in range(gh + 1)]
    for y in range(gh):
        row_off = y * gw
        prev = integ[y]
        curr = integ[y + 1]
        run = 0
        for x in range(gw):
            # 过滤极微弱压缩噪点（< 14 视为纯空白）
            v = raw[row_off + x]
            run += v if v >= 14 else 0
            curr[x + 1] = prev[x + 1] + run
    return integ, gw, gh, sw / float(gw), sh / float(gh)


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


def find_empty_spots(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pets: list[dict],
    *,
    force_move: bool = False,
) -> dict[str, tuple[int, int]]:
    """为多只宠物寻找屏幕上最空白、互不重叠的落脚点。

    Args:
        screen_img: 当前屏幕截图（PIL.Image）
        screen_rect: 屏幕逻辑可用区 (left, top, width, height)
        pets: [{"id": str, "w": int, "h": int, "x": int, "y": int, "body_h": int}, ...]
        force_move: True 时忽略稳态阈值强制重找最佳空位

    Returns:
        {pet_id: (tx, ty)}
    """
    if not pets:
        return {}
    sl, st, sw, sh = screen_rect
    if sw <= 0 or sh <= 0:
        return {}
    integ, gw, gh, _sx, _sy = _build_edge_integral(screen_img, target_w=240)
    scale_x = gw / float(sw)
    scale_y = gh / float(sh)

    results: dict[str, tuple[int, int]] = {}
    taken: list[tuple[int, int, int, int]] = []
    step_g = 4  # 网格步长（逻辑约 32px）

    for p in pets:
        pid = str(p["id"])
        pw, ph = max(40, int(p["w"])), max(40, int(p["h"]))
        bh = max(0, int(p.get("bubble_h", 0)))
        cx, cy = int(p.get("x", sl)), int(p.get("y", st))

        # 仅评估身体区域（不含透明气泡区），避免误判上方空白
        body_y_off = min(bh, max(0, ph - 40))
        body_h = max(40, ph - body_y_off)
        bw_g = max(2, min(gw - 1, int(round(pw * scale_x))))
        bh_g = max(2, min(gh - 1, int(round(body_h * scale_y))))
        min_gy = max(0, min(gh - bh_g - 1, int(round(_TOP_BAR_PX * scale_y))))

        # 评估当前位置得分（若当前已在空白区且不重叠，保持不动防抖）
        cur_gx = max(0, min(gw - bw_g, int(round((cx - sl) * scale_x))))
        cur_gy = max(0, min(gh - bh_g, int(round((cy + body_y_off - st) * scale_y))))
        cur_edge = _rect_mean_edge(integ, cur_gx, cur_gy, cur_gx + bw_g, cur_gy + bh_g)
        cur_ok = (
            not force_move
            and cur_edge <= _STAY_EDGE_THRESH
            and (cy + body_y_off) >= st + _TOP_BAR_PX - 12
            and not _overlaps_any(cx, cy + body_y_off, pw, body_h, taken)
        )
        if cur_ok:
            results[pid] = (cx, cy)
            taken.append((cx, cy + body_y_off, pw, body_h))
            continue

        best_score = 1e18
        best_xy = (cx, cy)
        best_edge = cur_edge
        for gy in range(min_gy, max(min_gy + 1, gh - bh_g + 1), step_g):
            for gx in range(0, max(1, gw - bw_g + 1), step_g):
                edge = _rect_mean_edge(integ, gx, gy, gx + bw_g, gy + bh_g)
                lx = sl + int(round(gx / scale_x))
                ly = st + int(round(gy / scale_y)) - body_y_off
                lx = max(sl, min(sl + sw - pw, lx))
                ly = max(st - bh, min(st + sh - ph, ly))
                if _overlaps_any(lx, ly + body_y_off, pw, body_h, taken):
                    continue
                # 轻微边缘偏好（优先靠左右两侧/下方留白，少占正中央）+ 轻微距离惯性
                nx = (gx + bw_g * 0.5) / float(gw)
                ny = (gy + bh_g * 0.5) / float(gh)
                center_pen = (1.0 - abs(nx - 0.5) * 2.0) * 2.4 + (1.0 - ny) * 1.2
                dist_pen = (abs(lx - cx) + abs(ly - cy)) / float(max(sw, sh)) * 1.5
                score = edge + center_pen + dist_pen
                if score < best_score:
                    best_score = score
                    best_xy = (lx, ly)
                    best_edge = edge

        if not force_move and (cur_edge - best_edge) < _MIN_IMPROVE_DELTA and not _overlaps_any(cx, cy + body_y_off, pw, body_h, taken):
            best_xy = (cx, cy)
        results[pid] = best_xy
        taken.append((best_xy[0], best_xy[1] + body_y_off, pw, body_h))

    return results
