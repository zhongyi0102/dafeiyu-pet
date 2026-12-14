# -*- coding: utf-8 -*-
"""本地毫秒级「看屏找空位」防遮挡与增量监测引擎（零 Qt 依赖、零 token、零硬编码界面比例）。

核心机制（适配任意软件布局）：
1. 高分边缘最大池化 (800w Max-Min Pool -> 360w 积分图)：完整保留 1px 浅灰表格线、图表网格线与卡片边框；
2. 界面拓扑结构评估（零硬编码坐标）：
   - 纵向内容流夹心度 sandwich_v = min(上方内容密度, 下方内容密度)：自动避开正文段落间隙、聊天流与输入框上方空白；
   - 四向容器包围度 enc4 = min(上, 下, 左, 右)：自动识破四面被卡片/坐标轴包围的空白图表或对话框内部；
   - 浮动前台窗避让 fg_rect：非最大化软件优先停在活动窗口外侧桌面；
3. 实时增量策略（有问题才改，没问题保持现状）：
   - 64x36 宠物掩膜灰度指纹：屏蔽宠物自身动画与气泡变化，仅外部界面变化时触发；
   - 单宠健康锁定与滞回防抖：已在纯净留白区的宠物 0px 不动；满屏密集界面无空白时退居边缘并标记 dense（触发礼貌半透明），绝不反复横跳。
"""
from PIL import Image, ImageChops, ImageDraw, ImageFilter

_TOP_BAR_PX = 52
_BOT_BAR_PX = 28
_STAY_INK_THRESH = 0.020
_POLITE_OPACITY_INK = 0.045
_MIN_MOVE_PX = 56
_SETTLE_COOLDOWN_SEC = 4.5
_REPEAT_WINDOW_SEC = 15.0
_QUIET_COOLDOWN_SEC = 12.0
_SCENE_CUT_RATIO = 0.22


def _pet_body_dims(p: dict) -> tuple[int, int, int]:
    pw, ph = max(40, int(p["w"])), max(40, int(p["h"]))
    bh = max(0, int(p.get("bubble_h", 0)))
    by_off = min(bh, max(0, ph - 40))
    return pw, ph, by_off


def pet_roi_fingerprints(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pet_specs: list[dict],
    pad_px: int = 24,
) -> dict[str, bytes]:
    """仅对每只宠物外围 pad_px 局部环带提取 24x24 灰度指纹（屏蔽宠物自身矩形），屏幕别处变动 0 触发。"""
    sl, st, sw, sh = screen_rect
    iw, ih = screen_img.size
    if sw <= 0 or sh <= 0 or iw <= 0 or ih <= 0:
        return {}
    rx, ry = iw / float(sw), ih / float(sh)
    fps: dict[str, bytes] = {}
    for p in pet_specs:
        pid = str(p["id"])
        px, py = int(p.get("x", sl)), int(p.get("y", st))
        pw, ph, by_off = _pet_body_dims(p)
        bx, by, bw, bh = px, py + by_off, pw, max(40, ph - by_off)
        lx0, ly0 = max(sl, bx - pad_px), max(st, by - pad_px)
        lx1, ly1 = min(sl + sw, bx + bw + pad_px), min(st + sh, by + bh + pad_px)
        if lx1 <= lx0 + 4 or ly1 <= ly0 + 4:
            continue
        ix0 = max(0, min(iw - 1, int(round((lx0 - sl) * rx))))
        iy0 = max(0, min(ih - 1, int(round((ly0 - st) * ry))))
        ix1 = max(ix0 + 1, min(iw, int(round((lx1 - sl) * rx))))
        iy1 = max(iy0 + 1, min(ih, int(round((ly1 - st) * ry))))
        crop = screen_img.crop((ix0, iy0, ix1, iy1)).convert("L").resize((24, 24), Image.Resampling.BILINEAR)
        # 涂灰宠物自身身体占位，防止自身动画/表情误触
        cw, ch = float(lx1 - lx0), float(ly1 - ly0)
        mx0 = max(0, min(23, int((bx - lx0) / cw * 24) - 1))
        my0 = max(0, min(23, int((by - ly0) / ch * 24) - 1))
        mx1 = max(mx0, min(23, int((bx + bw - lx0) / cw * 24) + 1))
        my1 = max(my0, min(23, int((by + bh - ly0) / ch * 24) + 1))
        ImageDraw.Draw(crop).rectangle((mx0, my0, mx1, my1), fill=128)
        fps[pid] = crop.tobytes()
    return fps


def roi_fingerprints_changed(prev_fps: dict[str, bytes] | None, cur_fps: dict[str, bytes], thresh: float = 1.2) -> bool:
    """判断是否有任意一只宠物的周边局部 ROI 发生了视觉变化。"""
    if not prev_fps or not cur_fps:
        return bool(cur_fps)
    for pid, fp in cur_fps.items():
        old = prev_fps.get(pid)
        if old is None or fingerprint_diff(fp, old) >= thresh:
            return True
    return False


def scene_changed_ratio(fp_a: bytes | None, fp_b: bytes | None, pix_thresh: int = 14) -> float:
    """计算两帧 64x36 掩膜指纹中像素发生显著变化(|a-b|>=pix_thresh)的面积占比 ∈ [0.0, 1.0]。"""
    if not fp_a or not fp_b or len(fp_a) != len(fp_b):
        return 1.0
    changed = sum(1 for a, b in zip(fp_a, fp_b) if abs(a - b) >= pix_thresh)
    return changed / float(len(fp_a))


def decide_pet_avoid_action(
    info: dict,
    state: dict,
    now: float,
    *,
    force: bool = False,
    window_switch: bool = False,
) -> tuple[str, float, bool]:
    """实时位置监控决策：发现不对且有纯空白好位立刻调整，绝不把宠物锁死在文字/表格上。

    规则：
    1. 强制触发、切软件、或检测到整屏换界面 (window_switch=True)：立刻清零冷却并校准位置与透明度；
    2. 当前位置不对 (want_move=True) 且新位是干净纯白区 (dense=False)：
       只要未陷入 15s 内连挪 ≥ 3 次的高频死循环，立刻挪去好空位并保持 100% 清晰；
    3. 若刚挪完 4.5s 内又被盖住且无纯白好位 (dense=True)，或 15s 内已连挪 ≥ 3 次：
       先原地 0.38 半透明过渡并标记 deferred=True，冷却期满自动复查补挪。
    """
    if force or window_switch:
        state["settle_until"] = 0.0
        state["quiet_until"] = 0.0
        state["recent_moves"] = []
        state["deferred"] = False

    dense = bool(info.get("dense", False))
    cur_dirty = bool(info.get("cur_dirty", dense))
    want_move = bool(info.get("moved", False))
    in_settle = now < float(state.get("settle_until", 0.0))
    in_quiet = now < float(state.get("quiet_until", 0.0))
    has_clean_escape = want_move and (not dense)

    if not force and not window_switch:
        if in_quiet:
            if cur_dirty:
                state["deferred"] = True
                return "stay", 0.38, True
            state["deferred"] = False
            return "stay", 1.0, False
        if in_settle and not has_clean_escape:
            if cur_dirty:
                state["deferred"] = True
                return "stay", 0.38, True
            state["deferred"] = False
            return "stay", 1.0, False

    if want_move:
        recent = [t for t in (state.get("recent_moves") or []) if (now - float(t)) <= _REPEAT_WINDOW_SEC]
        if not force and not window_switch and len(recent) >= 3:
            state["recent_moves"] = recent
            state["quiet_until"] = now + _QUIET_COOLDOWN_SEC
            state["deferred"] = cur_dirty
            return "stay", (0.38 if cur_dirty else 1.0), cur_dirty
        recent.append(now)
        state["recent_moves"] = recent
        state["settle_until"] = now + _SETTLE_COOLDOWN_SEC
        state["deferred"] = False
        return "move", (0.38 if dense else 1.0), False

    state["deferred"] = False
    return "stay", (0.38 if (dense or cur_dirty) else 1.0), False


def screen_fingerprint(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pet_rects: list[tuple[int, int, int, int]] | None = None,
) -> bytes:
    """生成屏蔽了桌宠自身窗口区域的 64x36 屏幕灰度指纹（<0.4ms），自身动画不触发伪刷新。"""
    fw, fh = 64, 36
    sl, st, sw, sh = screen_rect
    thumb = screen_img.convert("L").resize((fw, fh), Image.Resampling.BILINEAR)
    if pet_rects and sw > 0 and sh > 0:
        dr = ImageDraw.Draw(thumb)
        sx, sy = fw / float(sw), fh / float(sh)
        for px, py, pw, ph in pet_rects:
            x0 = max(0, min(fw - 1, int((px - sl) * sx) - 1))
            y0 = max(0, min(fh - 1, int((py - st) * sy) - 1))
            x1 = max(x0, min(fw - 1, int((px + pw - sl) * sx) + 1))
            y1 = max(y0, min(fh - 1, int((py + ph - st) * sy) + 1))
            dr.rectangle((x0, y0, x1, y1), fill=128)
    return thumb.tobytes()


def fingerprint_diff(fp_a: bytes | None, fp_b: bytes | None) -> float:
    """返回两帧 64x36 指纹的平均像素绝对差（0.0 表示屏幕完全静止）。"""
    if not fp_a or not fp_b or len(fp_a) != len(fp_b):
        return 255.0
    total = sum(abs(a - b) for a, b in zip(fp_a, fp_b))
    return total / float(len(fp_a))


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
    """用直方图取全屏占比最高的主背景灰度（兼容浅色、护眼色与深色主题）。"""
    hist = gray.histogram()
    best_sum, best_idx = -1, 255
    for i in range(0, 256, 2):
        s = sum(hist[max(0, i - 1):min(256, i + 3)])
        if s > best_sum:
            best_sum, best_idx = s, min(255, i + 1)
    return best_idx


def _build_ink_integral(
    img: Image.Image,
    target_w: int = 360,
    exclude_rects_norm: list[tuple[float, float, float, float]] | None = None,
):
    """高分(800w)提边缘后最大池化至 360w 二维积分图：1px 极浅灰图表网格线与异色面板均 100% 检出。"""
    sw, sh = img.size
    hw = max(96, min(800, sw))
    hh = max(72, int(round(sh * hw / float(max(1, sw)))))
    hgray = img.convert("L").resize((hw, hh), Image.Resampling.BILINEAR)
    if exclude_rects_norm:
        rects_h = [
            (int(lx * hw), int(ty * hh), int(rx * hw), int(by * hh))
            for lx, ty, rx, by in exclude_rects_norm
        ]
        _erase_self_rects(hgray, rects_h)

    bg_luma = _dominant_bg_luma(hgray)
    hi = hgray.filter(ImageFilter.MaxFilter(3))
    lo = hgray.filter(ImageFilter.MinFilter(3))
    edge_hi = ImageChops.subtract(hi, lo)

    gw = max(64, min(int(target_w), hw))
    gh = max(48, int(round(sh * gw / float(max(1, sw)))))
    if gw < hw:
        edge_g = edge_hi.filter(ImageFilter.MaxFilter(3)).resize((gw, gh), Image.Resampling.BILINEAR)
        gray_g = hgray.resize((gw, gh), Image.Resampling.BILINEAR)
    else:
        edge_g, gray_g = edge_hi, hgray

    eraw, graw = edge_g.tobytes(), gray_g.tobytes()
    integ = [[0] * (gw + 1) for _ in range(gh + 1)]
    for y in range(gh):
        row_off = y * gw
        prev, curr = integ[y], integ[y + 1]
        run = 0
        for x in range(gw):
            idx = row_off + x
            if eraw[idx] >= 4 or abs(graw[idx] - bg_luma) >= 5:
                run += 1
            curr[x + 1] = prev[x + 1] + run
    return integ, gw, gh


def _rect_ink_ratio(integ, gx0: int, gy0: int, gx1: int, gy1: int) -> float:
    if gx1 <= gx0 or gy1 <= gy0:
        return 0.0
    area = max(1, (gx1 - gx0) * (gy1 - gy0))
    cnt = integ[gy1][gx1] - integ[gy0][gx1] - integ[gy1][gx0] + integ[gy0][gx0]
    return cnt / float(area)


def _ring_ink_ratio(integ, gw: int, gh: int, gx0: int, gy0: int, gx1: int, gy1: int, pad: int = 5) -> float:
    ox0, oy0 = max(0, gx0 - pad), max(0, gy0 - pad)
    ox1, oy1 = min(gw, gx1 + pad), min(gh, gy1 + pad)
    outer = integ[oy1][ox1] - integ[oy0][ox1] - integ[oy1][ox0] + integ[oy0][ox0]
    inner = integ[gy1][gx1] - integ[gy0][gx1] - integ[gy1][gx0] + integ[gy0][gx0]
    area = max(1, (ox1 - ox0) * (oy1 - oy0) - max(0, gx1 - gx0) * max(0, gy1 - gy0))
    return max(0.0, outer - inner) / float(area)


def _spot_topology_metrics(integ, gw: int, gh: int, gx0: int, gy0: int, gx1: int, gy1: int, min_gy: int, max_gy: int):
    """计算候选框的四向界面拓扑指标：(local_ink, sandwich_v, enc4, col_mean)。"""
    local = _rect_ink_ratio(integ, gx0, gy0, gx1, gy1)
    up = _rect_ink_ratio(integ, gx0, 0, gx1, max(2, gy0)) if gy0 > 2 else 0.0
    dn = _rect_ink_ratio(integ, gx0, gy1, gx1, max_gy) if max_gy > gy1 + 3 else 0.0
    bw = max(4, gx1 - gx0)
    lf = _rect_ink_ratio(integ, max(0, gx0 - bw), gy0, gx0, gy1) if gx0 > 3 else 0.0
    rt = _rect_ink_ratio(integ, gx1, gy0, min(gw, gx1 + bw), gy1) if gw > gx1 + 3 else 0.0
    sandwich_v = min(up, dn)
    enc4 = min(up, dn, lf, rt)
    col_mean = (up + dn) * 0.5
    return local, sandwich_v, enc4, col_mean


def _overlaps_any(rx: int, ry: int, rw: int, rh: int, taken: list[tuple[int, int, int, int]], pad: int = 14) -> bool:
    for tx, ty, tw, th in taken:
        if (rx < tx + tw + pad and rx + rw + pad > tx
                and ry < ty + th + pad and ry + rh + pad > ty):
            return True
    return False


def _hits_floating_fg(rx: int, ry: int, rw: int, rh: int, fg_rect, screen_rect) -> bool:
    """若前台活动窗口非最大化（占屏 < 85%），判断矩形是否压在该活动窗口上。"""
    if not fg_rect:
        return False
    fl, ft, fr, fb = fg_rect
    sl, st, sw, sh = screen_rect
    fg_area = max(0, fr - fl) * max(0, fb - ft)
    if fg_area <= 0 or fg_area >= sw * sh * 0.85:
        return False
    return (rx < fr + 8 and rx + rw + 8 > fl and ry < fb + 8 and ry + rh + 8 > ft)


def _try_pack_column(subset, integ, gw, gh, screen_rect, fixed, fg_rect=None):
    """在全屏扫描非夹心、非四面包围的纯净开放留白走廊，将多只同侧宠物整齐竖排列队。"""
    sl, st, sw, sh = screen_rect
    sx, sy = gw / float(sw), gh / float(sh)
    gap = 12
    dims = [_pet_body_dims(p) for p in subset]
    max_w = max(pw for pw, _, _ in dims)
    total_h = sum(ph - by for _, ph, by in dims) + gap * max(0, len(subset) - 1)
    if total_h > sh - _TOP_BAR_PX - 10:
        return None
    bw_g = max(2, min(gw - 1, int(round(max_w * sx))))
    bh_g = max(2, min(gh - 1, int(round(total_h * sy))))
    min_gy = max(0, min(gh - bh_g, int(round(_TOP_BAR_PX * sy))))
    max_gy = max(min_gy + 4, gh - int(round(_BOT_BAR_PX * sy)))

    mean_cx = sum(int(p.get("x", sl)) for p in subset) / float(len(subset))
    best_score, best_col = 1e18, None
    for gx in range(0, max(1, gw - bw_g + 1), 3):
        col_x = sl + int(round(gx / sx))
        for gy in range(min_gy, max(min_gy + 1, gh - bh_g + 1), 3):
            ink, sv, enc4, cm = _spot_topology_metrics(integ, gw, gh, gx, gy, gx + bw_g, gy + bh_g, min_gy, max_gy)
            halo = _ring_ink_ratio(integ, gw, gh, gx, gy, gx + bw_g, gy + bh_g, pad=2)
            if ink > 0.020 or halo > 0.045 or sv > 0.055 or enc4 > 0.045:
                continue
            start_y = st + int(round(gy / sy))
            placements, ok, fg_hits = [], True, 0
            cy = start_y
            for p, (pw, ph, by) in zip(subset, dims):
                lx = max(sl, min(sl + sw - pw, col_x + (max_w - pw) // 2))
                ly = max(st - by, min(st + sh - ph, cy - by))
                rect = (lx, ly + by, pw, ph - by)
                if _overlaps_any(rect[0], rect[1], rect[2], rect[3], fixed, pad=12):
                    ok = False
                    break
                if _hits_floating_fg(rect[0], rect[1], rect[2], rect[3], fg_rect, screen_rect):
                    fg_hits += 1
                placements.append((str(p["id"]), lx, ly, rect, ink))
                cy += (ph - by) + gap
            if not ok:
                continue
            dist_x = abs(col_x - mean_cx) / float(max(1, sw)) * 0.65
            ny = (gy + bh_g * 0.5) / float(gh)
            score = ink * 10.0 + cm * 0.04 + fg_hits * 1.8 + dist_x + (1.0 - ny) * 0.003
            if score < best_score:
                best_score, best_col = score, placements
    return best_col


def _candidate_cost(ink: float, sv: float, enc4: float, cm: float, nx: float, ny: float, fg_hit: bool) -> float:
    fg_pen = 3.5 if fg_hit else 0.0
    edge_w = 22.0 if ink > _POLITE_OPACITY_INK else 0.14
    edge_tie = (1.0 - abs(nx - 0.5) * 2.0) * edge_w + (1.0 - ny) * 0.05
    return ink * 120.0 + sv * 38.0 + enc4 * 45.0 + cm * 0.04 + fg_pen + edge_tie


def _pick_spot_for_pet(p, integ, gw, gh, screen_rect, taken, fg_rect=None):
    """基于界面拓扑得分挑选单宠最佳停靠位：优先开放纯净留白，满屏密集时自动退居最外侧低干扰角。"""
    sl, st, sw, sh = screen_rect
    sx, sy = gw / float(sw), gh / float(sh)
    pw, ph, by_off = _pet_body_dims(p)
    body_h = max(40, ph - by_off)
    cx, cy = int(p.get("x", sl)), int(p.get("y", st))

    bw_g = max(2, min(gw - 1, int(round(pw * sx))))
    bh_g = max(2, min(gh - 1, int(round(body_h * sy))))
    min_gy = max(0, min(gh - bh_g - 1, int(round(_TOP_BAR_PX * sy))))
    max_gy = max(min_gy + 4, gh - int(round(_BOT_BAR_PX * sy)))

    best_score, best_xy, best_ink, best_cost = 1e18, (cx, cy), 1.0, 1e18
    for gy in range(min_gy, max(min_gy + 1, gh - bh_g + 1), 4):
        for gx in range(0, max(1, gw - bw_g + 1), 4):
            lx = max(sl, min(sl + sw - pw, sl + int(round(gx / sx))))
            ly = max(st - by_off, min(st + sh - ph, st + int(round(gy / sy)) - by_off))
            if _overlaps_any(lx, ly + by_off, pw, body_h, taken, pad=12):
                continue
            ink, sv, enc4, cm = _spot_topology_metrics(integ, gw, gh, gx, gy, gx + bw_g, gy + bh_g, min_gy, max_gy)
            fg_hit = _hits_floating_fg(lx, ly + by_off, pw, body_h, fg_rect, screen_rect)
            nx = (gx + bw_g * 0.5) / float(gw)
            ny = (gy + bh_g * 0.5) / float(gh)
            base_cost = _candidate_cost(ink, sv, enc4, cm, nx, ny, fg_hit)
            dist_tie = (abs(lx - cx) + abs(ly - cy)) / float(max(sw, sh)) * 0.95
            score = base_cost + dist_tie
            if score < best_score:
                best_score, best_xy, best_ink, best_cost = score, (lx, ly), ink, base_cost
    return best_xy, (best_xy[0], best_xy[1] + max(0, by_off), pw, body_h), best_ink, best_cost


def _assign_slots_nearest(pets: list[dict], slots: list[tuple[int, int, float, float]]) -> dict[str, tuple[int, int, float, float]]:
    rem_slots = list(slots)
    assigned: dict[str, tuple[int, int, float, float]] = {}
    for p in pets:
        pid = str(p["id"])
        cx, cy = int(p.get("x", 0)), int(p.get("y", 0))
        best_i = min(
            range(len(rem_slots)),
            key=lambda i: (rem_slots[i][0] - cx) ** 2 + (rem_slots[i][1] - cy) ** 2,
        )
        assigned[pid] = rem_slots.pop(best_i)
    return assigned


def _measure_pet_status(pets, raw_integ, gw, gh, screen_rect, mask_self: bool):
    sl, st, sw, sh = screen_rect
    sx, sy = gw / float(sw), gh / float(sh)
    excl, raw_inks = [], {}
    for p in pets:
        pid = str(p["id"])
        pw, ph, by_off = _pet_body_dims(p)
        cx, cy = int(p.get("x", sl)), int(p.get("y", st))
        gx0 = max(0, min(gw - 2, int(round((cx - sl) * sx))))
        gy0 = max(0, min(gh - 2, int(round((cy + by_off - st) * sy))))
        gx1 = max(gx0 + 1, min(gw, int(round((cx + pw - sl) * sx))))
        gy1 = max(gy0 + 1, min(gh, int(round((cy + ph - st) * sy))))
        cur_ink = (
            _ring_ink_ratio(raw_integ, gw, gh, gx0, gy0, gx1, gy1, pad=3)
            if mask_self else _rect_ink_ratio(raw_integ, gx0, gy0, gx1, gy1)
        )
        raw_inks[pid] = cur_ink
        if mask_self and cur_ink <= _STAY_INK_THRESH:
            excl.append((
                max(0.0, (cx - sl) / float(sw)),
                max(0.0, (cy + by_off - st) / float(sh)),
                min(1.0, (cx + pw - sl) / float(sw)),
                min(1.0, (cy + ph - st) / float(sh)),
            ))
    return excl, raw_inks


def _collect_group_slots(grp, integ, gw, gh, screen_rect, taken, fg_rect) -> list[tuple[int, int, float, float]]:
    grp_slots: list[tuple[int, int, float, float]] = []
    rem = list(grp)
    while len(rem) >= 2:
        packed = _try_pack_column(rem, integ, gw, gh, screen_rect, taken, fg_rect=fg_rect)
        if packed is None and len(rem) >= 3:
            packed = _try_pack_column(rem[:2], integ, gw, gh, screen_rect, taken, fg_rect=fg_rect)
        if packed is None:
            break
        done_ids = set()
        for pid, lx, ly, rect, p_ink in packed:
            grp_slots.append((lx, ly, p_ink, p_ink * 120.0))
            taken.append(rect)
            done_ids.add(pid)
        rem = [p for p in rem if str(p["id"]) not in done_ids]
    for p in rem:
        xy, rect, s_ink, s_cost = _pick_spot_for_pet(p, integ, gw, gh, screen_rect, taken, fg_rect=fg_rect)
        grp_slots.append((xy[0], xy[1], s_ink, s_cost))
        taken.append(rect)
    return grp_slots


def _finalize_relocated(need_move, all_slots, all_pets, screen_rect, fixed_rects, force_move, cur_meta, plan):
    sl, st = screen_rect[0], screen_rect[1]
    assigned = _assign_slots_nearest(need_move, all_slots)
    for p in need_move:
        pid = str(p["id"])
        pw, ph, by = _pet_body_dims(p)
        body_h = max(40, ph - by)
        tx, ty, new_ink, new_cost = assigned[pid]
        cx, cy = int(p.get("x", sl)), int(p.get("y", st))
        c_ink, c_cost, geom_ok = cur_meta[pid]
        other_taken = list(fixed_rects or ())
        for op in all_pets:
            oid = str(op["id"])
            if oid != pid and oid in plan:
                oxy = plan[oid]["xy"]
                opw, oph, oby = _pet_body_dims(op)
                other_taken.append((oxy[0], oxy[1] + oby, opw, max(40, oph - oby)))
        if (not force_move and geom_ok and new_ink > _STAY_INK_THRESH
                and (c_cost - new_cost) < 8.5
                and not _overlaps_any(cx, cy + by, pw, body_h, other_taken, pad=10)):
            tx, ty, new_ink = cx, cy, c_ink
        dist_xy = max(abs(tx - cx), abs(ty - cy))
        moved = (dist_xy > (16 if force_move else _MIN_MOVE_PX))
        if not moved:
            tx, ty, new_ink = cx, cy, c_ink
        plan[pid] = {
            "xy": (tx, ty),
            "ink": float(new_ink),
            "cur_ink": float(c_ink),
            "cur_dirty": bool(c_ink > _POLITE_OPACITY_INK),
            "dense": bool(new_ink > _POLITE_OPACITY_INK),
            "moved": moved,
        }


def plan_screen_avoid(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pets: list[dict],
    *,
    force_move: bool = False,
    mask_self: bool = True,
    fixed_rects: list[tuple[int, int, int, int]] | None = None,
    fg_rect: tuple[int, int, int, int] | None = None,
) -> dict[str, dict]:
    """增量式规划每只宠物的停靠方案：健康留白宠物锁定不动，仅异常遮挡宠物就近退让。"""
    if not pets:
        return {}
    sl, st, sw, sh = screen_rect
    if sw <= 0 or sh <= 0:
        return {}
    raw_integ, gw, gh = _build_ink_integral(screen_img, target_w=360, exclude_rects_norm=None)
    sx, sy = gw / float(sw), gh / float(sh)
    excl, raw_inks = _measure_pet_status(pets, raw_integ, gw, gh, screen_rect, mask_self)
    integ = _build_ink_integral(screen_img, target_w=360, exclude_rects_norm=excl)[0] if excl else raw_integ

    min_gy = max(0, min(gh - 4, int(round(_TOP_BAR_PX * sy))))
    max_gy = max(min_gy + 4, gh - int(round(_BOT_BAR_PX * sy)))
    taken = list(fixed_rects or ())
    plan: dict[str, dict] = {}
    need_move: list[dict] = []
    cur_meta: dict[str, tuple[float, float, bool]] = {}

    for p in pets:
        pid = str(p["id"])
        pw, ph, by = _pet_body_dims(p)
        body_h = max(40, ph - by)
        cx, cy = int(p.get("x", sl)), int(p.get("y", st))
        gx0 = max(0, min(gw - 2, int(round((cx - sl) * sx))))
        gy0 = max(0, min(gh - 2, int(round((cy + by - st) * sy))))
        gx1 = max(gx0 + 1, min(gw, int(round((cx + pw - sl) * sx))))
        gy1 = max(gy0 + 1, min(gh, int(round((cy + ph - st) * sy))))
        _, sv, enc4, cm = _spot_topology_metrics(integ, gw, gh, gx0, gy0, gx1, gy1, min_gy, max_gy)
        c_ink = raw_inks[pid]
        fg_hit = _hits_floating_fg(cx, cy + by, pw, body_h, fg_rect, screen_rect)
        geom_ok = (
            (cy + by) >= st + _TOP_BAR_PX - 12
            and not _overlaps_any(cx, cy + by, pw, body_h, taken, pad=10)
            and not fg_hit
        )
        nx, ny = (gx0 + gx1) * 0.5 / float(gw), (gy0 + gy1) * 0.5 / float(gh)
        cur_meta[pid] = (c_ink, _candidate_cost(c_ink, sv, enc4, cm, nx, ny, fg_hit), geom_ok)
        if not force_move and geom_ok and sv <= 0.065 and enc4 <= 0.055 and c_ink <= _STAY_INK_THRESH:
            taken.append((cx, cy + by, pw, body_h))
            plan[pid] = {
                "xy": (cx, cy), "ink": c_ink, "cur_ink": c_ink,
                "cur_dirty": False, "dense": False, "moved": False,
            }
        else:
            need_move.append(p)

    if need_move:
        mid_x = sl + sw * 0.5
        left_grp = [p for p in need_move if (int(p.get("x", sl)) + int(p.get("w", 100)) * 0.5) < mid_x]
        right_grp = [p for p in need_move if p not in left_grp]
        all_slots: list[tuple[int, int, float, float]] = []
        for grp in (left_grp, right_grp):
            if grp:
                all_slots.extend(_collect_group_slots(grp, integ, gw, gh, screen_rect, taken, fg_rect))
        _finalize_relocated(need_move, all_slots, pets, screen_rect, fixed_rects, force_move, cur_meta, plan)
    return plan


def find_empty_spots(
    screen_img: Image.Image,
    screen_rect: tuple[int, int, int, int],
    pets: list[dict],
    *,
    force_move: bool = False,
    mask_self: bool = True,
    fixed_rects: list[tuple[int, int, int, int]] | None = None,
    fg_rect: tuple[int, int, int, int] | None = None,
) -> dict[str, tuple[int, int]]:
    """兼容接口：返回 {pet_id: (tx, ty)}。"""
    res = plan_screen_avoid(
        screen_img, screen_rect, pets,
        force_move=force_move, mask_self=mask_self,
        fixed_rects=fixed_rects, fg_rect=fg_rect,
    )
    return {pid: info["xy"] for pid, info in res.items()}
