"""信息岛显示偏好和定位的纯计算；Qt 已处理系统 DPI，不重复乘像素比。"""

DEFAULT_DISPLAY = {"dock": "top", "size": 100, "offset": 0,
                   "screen_mode": "pet", "screen_id": "",
                   "custom_width": 0, "custom_height": 0,
                   "compact_mode": False, "last_segment": "overview"}
SEGMENT_KEYS = ("overview", "daily", "music", "status")
CUSTOM_WIDTH_RANGE = (360, 680)
CUSTOM_HEIGHT_RANGE = (220, 620)
COMPACT_WIDTH = 360
COMPACT_MAX_WIDTH = 380
COMPACT_HEIGHT = 320


def display_options(value):
    value = value if isinstance(value, dict) else {}
    result = dict(DEFAULT_DISPLAY)
    for key, choices in (("dock", ("top", "left", "right")),
                         ("screen_mode", ("pet", "primary", "fixed")),
                         ("last_segment", SEGMENT_KEYS)):
        if value.get(key) in choices:
            result[key] = value[key]
    for key, low, high in (("size", 80, 140), ("offset", -100, 100)):
        number = value.get(key)
        if isinstance(number, int) and not isinstance(number, bool):
            result[key] = max(low, min(high, number))
    for key, (low, high) in (("custom_width", CUSTOM_WIDTH_RANGE),
                             ("custom_height", CUSTOM_HEIGHT_RANGE)):
        number = value.get(key)
        if isinstance(number, int) and not isinstance(number, bool):
            result[key] = 0 if number == 0 else max(low, min(high, number))
    if isinstance(value.get("compact_mode"), bool):
        result["compact_mode"] = value["compact_mode"]
    result["size"] = (result["size"] + 2) // 5 * 5
    identity = value.get("screen_id")
    if isinstance(identity, str):
        result["screen_id"] = identity[:1024]
    return result


def placement(area, options, expanded=False, reminder=False, minimal=False, content_height=None,
              content_width=None):
    """返回逻辑坐标 (x, y, width, height)；用最大提醒面板预留移动范围。"""
    x, y, width, height = area
    options = display_options(options)
    scale = options["size"] / 100
    gap = min(8, max(0, (min(width, height) - 1) // 2))
    free_w, free_h = max(1, width - 2 * gap), max(1, height - 2 * gap)
    panel_w, panel_h = min(round(460 * scale), free_w), min(round(540 * scale), free_h)
    compact = bool(options["compact_mode"]) and expanded and not reminder
    if compact:
        compact_w = min(options["custom_width"] or COMPACT_WIDTH, COMPACT_MAX_WIDTH)
        panel_w = min(round(compact_w * scale), free_w)
    elif expanded and not reminder:
        base_w = options["custom_width"] if options["custom_width"] > 0 else 460
        if content_width is not None:
            base_w = max(base_w, content_width)
        panel_w = min(round(base_w * scale), free_w)
    if expanded:
        normal_height = 540 if reminder else 410
        if not reminder:
            cap = (COMPACT_HEIGHT if compact else
                   options["custom_height"] if options["custom_height"] > 0 else 410)
            normal_height = max(120, min(cap, content_height)) if content_height is not None else cap
        w, h = panel_w, min(round(normal_height * scale), free_h)
    elif options["dock"] == "top":
        w, h = min(round(280 * scale), free_w), min(round(44 * scale), free_h)
    else:
        w, h = min(round(44 * scale), free_w), min(round(128 * scale), free_h)
    if minimal and not expanded:
        thickness = max(4, round(6 * scale))
        if options["dock"] == "top":
            h = min(thickness, free_h)
        else:
            w = min(thickness, free_w)
    offset = options["offset"] / 100
    if options["dock"] == "top":
        center = x + width / 2 + max(0, (free_w - panel_w) / 2) * offset
        left, top = round(center - w / 2), y if minimal and not expanded else y + gap
    else:
        center = y + height / 2 + max(0, (free_h - panel_h) / 2) * offset
        left = x if options["dock"] == "left" else x + width - w
        top = round(center - h / 2)
    return (max(x, min(x + max(0, width - w), left)),
            max(y, min(y + max(0, height - h), top)), w, h)


SNAP_SIDE_MAX_TOUCH = 140
SNAP_SIDE_RATIO = 0.16
SNAP_TOP_BAND = 90


def snap_edge_for_point(area, point, options=None):
    """根据松手位置判定停靠边并换算 offset（-100..100）。

    area = (x, y, width, height)，point = (px, py)。
    靠近左右缘且比距顶缘更近（或不在顶部 90px 贴顶带内）时吸附对应侧边，否则吸附顶部。
    """
    x, y, width, height = area
    px, py = point
    left, right, top = px - x, (x + width) - px, py - y
    side_touch = min(left, right) < min(SNAP_SIDE_MAX_TOUCH, width * SNAP_SIDE_RATIO)
    if side_touch and (min(left, right) < top or top > SNAP_TOP_BAND):
        dock = "left" if left <= right else "right"
    else:
        dock = "top"
    base = dict(options) if isinstance(options, dict) else {}
    scaled = display_options(dict(base, dock=dock, offset=0))["size"] / 100
    gap = min(8, max(0, (min(width, height) - 1) // 2))
    if dock == "top":
        free = max(1, width - 2 * gap)
        room = max(0.0, (free - min(round(460 * scaled), free)) / 2)
        centre = px - (x + width / 2)
    else:
        free = max(1, height - 2 * gap)
        room = max(0.0, (free - min(round(540 * scaled), free)) / 2)
        centre = py - (y + height / 2)
    offset = 0 if room <= 0 else max(-100, min(100, round(centre * 100 / room)))
    return {"dock": dock, "offset": offset}


def offset_for_delta(area, options, delta, *, expanded=False, content_width=None):
    """沿停靠边的逻辑位移转为相对位置；与展开预留范围共用同一几何。"""
    options = display_options(options)
    axis = 0 if options["dock"] == "top" else 1
    low = placement(area, dict(options, offset=-100), expanded=expanded, content_width=content_width)[axis]
    high = placement(area, dict(options, offset=100), expanded=expanded, content_width=content_width)[axis]
    span = high - low
    if span <= 0:
        return options["offset"]
    return max(-100, min(100, round(options["offset"] + delta * 200 / span)))


def screen_identity(screen):
    """优先使用硬件序列号；无序列号时以型号与 Qt 屏幕名兜底。"""
    serial = screen.serialNumber().strip()
    parts = [screen.manufacturer(), screen.model(), serial or screen.name()]
    return "|".join(parts)


def select_screen(screens, primary, pet_screen, options):
    options = display_options(options)
    if options["screen_mode"] == "fixed":
        selected = next((screen for screen in screens
                         if screen_identity(screen) == options["screen_id"]), None)
        if selected is not None:
            return selected
    elif options["screen_mode"] == "pet" and pet_screen in screens:
        return pet_screen
    return primary if primary in screens else next(iter(screens), None)
